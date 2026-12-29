"""Connectors: from what someone asks for to what an agent reads. The container is only pretended; test_collect.py has it."""

import asyncio
import hashlib
import json
import os

import pytest
from control_fakes import Plane
from starlette.testclient import TestClient
from test_stores import S3, FakeS3, response

from search_monkey.control.connectors import AT_ONCE, Kept
from search_monkey.control.gateway import create_gateway
from search_monkey.control.launcher import create_app as create_launcher

SITE = {"kind": "website", "address": "town.example/planning"}
NEW = {"sources": [SITE], "every": "week"}
WRITES = S3 | {"write_key_id": "GK2", "write_secret_key": "very-secret-too"}


class Storage(FakeS3):
    """One that can be written to as well."""

    def __call__(self, request):
        if request.method == "GET":
            return super().__call__(request)
        self.asked.append((request.url.path, {}, request.headers))
        key = request.url.path.removeprefix("/docs/")
        if self.status != 200:
            return response(self.status, b"<Error><Code>AccessDenied</Code></Error>")
        if request.method == "DELETE":
            self.files.pop(key)
            return response(204)
        self.files[key] = b"".join(self.read(request))
        assert request.headers["x-amz-content-sha256"] == hashlib.sha256(self.files[key]).hexdigest()
        return response(200)

    @staticmethod
    def read(request):
        async def all_of():
            return [piece async for piece in request.stream]

        import threading
        found = []
        one = threading.Thread(target=lambda: found.extend(asyncio.run(all_of())))
        one.start()
        one.join()
        return found


@pytest.fixture
def s3():
    return Storage({"hr/other.pdf": b"%PDF x"})


@pytest.fixture
def plane(tmp_path, s3):
    return Plane(tmp_path, upstream=s3)


@pytest.fixture
def operator(plane):
    return plane.client("operator")


def folder(plane, name):
    return plane.settings.data_dir / "connectors" / name


def finish(plane, name, documents, same=(), result=None, **more):
    """As the container would leave it. documents: content by address; same: addresses that have not changed."""
    out, files = folder(plane, name) / "out", {}
    job = json.loads((folder(plane, name) / "job" / "job.json").read_text())
    for i, (address, content) in enumerate(documents.items()):
        (out / f"{i:06d}").write_bytes(content)
        files[address] = {"name": f"town.example/{address}", "digest": hashlib.sha256(content).hexdigest(),
                          "size": len(content), "fetched": "2026-12-28T00:00:00Z", "file": f"{i:06d}"}
    for address in same:
        files[address] = job["known"][address] | {"file": None}
    (out / "result.json").write_text(json.dumps(
        {"files": files, "failed": {}, "failures": 0, "left_out": {}, "whole": True, "stopped": ""} | more
        if result is None else result))
    plane.driver.at_work[name]["running"] = False
    plane.connectors.tick()


def connector(plane, name):
    return next(one for one in plane.client("operator").get("/api/connectors").json()["connectors"] if one["name"] == name)


@pytest.fixture
def made(plane, operator):
    """One that has collected two documents."""
    reply = operator.post("/api/connectors", json=NEW)
    assert reply.status_code == 201, reply.text
    assert reply.json()["title"] == "town.example/planning" and reply.json()["state"] == "waiting"
    name = reply.json()["name"]
    plane.connectors.tick()
    assert connector(plane, name)["state"] == "collecting"
    finish(plane, name, {"a.pdf": b"%PDF a", "b.pdf": b"%PDF b"})
    return name


def test_an_agent_reads_what_was_collected(plane, operator, made):
    found = connector(plane, made)
    assert (found["state"], found["documents"], found["last"]["added"]) == ("good", 2, 2)
    agent = plane.create(folders={"documents": made})
    secret = plane.run(agent)
    client = TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http),
                        headers={"Authorization": f"Bearer {secret}"})
    files = client.get("/documents/documents").json()["files"]
    assert [one["name"] for one in files] == ["town.example/a.pdf", "town.example/b.pdf"]
    reply = client.get("/documents/documents/town.example/a.pdf", params={"tag": files[0]["tag"]})
    assert reply.content == b"%PDF a"
    for path, tag in (("town.example/a.pdf", "old"), ("../known.json", ""), ("%2e%2e/known.json", "")):
        assert client.get(f"/documents/documents/{path}", params={"tag": tag}).status_code in (404, 502)
    assert operator.delete(f"/api/connectors/{made}").status_code == 409  # the agent uses it
    config = plane.settings.data_dir / "agents" / agent / "config" / "agent.yaml"
    assert "remote: true" in config.read_text()


def test_it_looks_again_when_it_is_time(plane, made):
    plane.clock.now += 6 * 86400
    plane.connectors.tick()
    assert not plane.driver.at_work
    plane.clock.now += 86400
    plane.connectors.tick()
    job = json.loads((folder(plane, made) / "job" / "job.json").read_text())
    assert set(job["known"]) == {"a.pdf", "b.pdf"} and set(plane.driver.at_work) == {made}
    finish(plane, made, {"b.pdf": b"%PDF new", "c.pdf": b"%PDF c"})
    found = connector(plane, made)
    assert (found["last"]["added"], found["last"]["changed"], found["last"]["removed"]) == (1, 1, 1)
    kept = folder(plane, made) / "kept" / "town.example"
    assert {path.name: path.read_bytes() for path in kept.iterdir()} == {"b.pdf": b"%PDF new", "c.pdf": b"%PDF c"}


def test_the_last_good_copy_is_kept(plane, operator, made):
    plane.client("admin").put("/api/webhooks/chat", json={"url": "https://chat.example/x"})
    operator.post(f"/api/connectors/{made}/collect")
    plane.connectors.tick()
    finish(plane, made, {}, failed={"https://town.example/planning": "The site answered with status 500"}, failures=1, whole=False)
    found = connector(plane, made)
    assert found["state"] == "look" and "status 500" in found["note"] and found["documents"] == 2
    assert plane.told() == ["connector_needs_a_look"]
    assert found["next_at"] == pytest.approx(plane.clock.now + 3600)
    plane.clock.now += 3601
    plane.connectors.tick()
    finish(plane, made, {}, same=["a.pdf", "b.pdf"])
    assert connector(plane, made)["state"] == "good" and plane.told() == ["connector_recovered"]


def test_most_documents_go_only_when_someone_says_so(plane, operator, made):
    def again(**body):
        operator.post(f"/api/connectors/{made}/collect", json=body)
        plane.connectors.tick()

    again()
    finish(plane, made, {f"{i}.pdf": b"%PDF" + bytes([i]) for i in range(12)})
    again()
    finish(plane, made, {}, same=["1.pdf"])
    found = connector(plane, made)
    assert found["state"] == "look" and found["documents"] == 12 and found["last"]["held"] == 11
    again(remove=True)
    finish(plane, made, {}, same=["1.pdf"])
    assert connector(plane, made)["documents"] == 1 and connector(plane, made)["state"] == "good"


def test_an_incomplete_run_removes_nothing(plane, operator, made):
    operator.post(f"/api/connectors/{made}/collect")
    plane.connectors.tick()
    finish(plane, made, {"c.pdf": b"%PDF c"}, whole=False)
    assert connector(plane, made)["documents"] == 3


def file(name="town.example/x.pdf", **more):
    return {"name": name, "digest": hashlib.sha256(b"%PDF").hexdigest(), "size": 4, "file": "000009"} | more


@pytest.mark.parametrize("files", [
    None, [], {"x": None}, {"x": file("../x.pdf")}, {"x": file("/x.pdf")}, {"x": file("x/../../y.pdf")}, {"x": file(".x.pdf")},
    {"x": file("x.exe")}, {"x": file(file="../job/job.json")}, {"x": file(size=-1)}, {"x": file(digest="x")},
    {"x": file(), "y": file()}, {"x": file(size=10**12)}, {"x": file(file=None)}, {"x": file(size=5)}, {"x": file("a\nb.pdf")},
])
def test_what_the_container_left_is_not_trusted(plane, operator, made, files):
    operator.post(f"/api/connectors/{made}/collect")
    plane.connectors.tick()
    (folder(plane, made) / "out" / "000009").write_bytes(b"%PDF")
    finish(plane, made, {}, result={"files": files, "whole": True})
    found = connector(plane, made)
    assert found["state"] == "look" and found["documents"] == 2
    assert not list(folder(plane, made).glob("kept/**/x*"))


def test_links_that_it_left_are_not_followed(plane, operator, made, tmp_path):
    secret = tmp_path / "secret"
    secret.write_bytes(b"%PDF")
    operator.post(f"/api/connectors/{made}/collect")
    plane.connectors.tick()
    os.symlink(secret, folder(plane, made) / "out" / "000009")
    finish(plane, made, {}, result={"files": {"x": file()}, "whole": True})
    assert connector(plane, made)["state"] == "look" and connector(plane, made)["documents"] == 2
    operator.post(f"/api/connectors/{made}/collect")
    plane.connectors.tick()
    secret.write_text(json.dumps({"files": {}}))
    os.symlink(secret, folder(plane, made) / "out" / "result.json")
    plane.driver.at_work[made]["running"] = False
    plane.connectors.tick()
    assert "cut short" in connector(plane, made)["note"]


def test_without_its_image_it_says_so(plane, operator, made):
    operator.post(f"/api/connectors/{made}/collect")
    look = operator.post("/api/looks", json={"sources": [SITE]}).json()["id"]
    plane.connectors.tick()
    for name in (made, look):
        plane.driver.at_work[name] |= {"running": False, "no_image": True}
    plane.connectors.tick()
    assert "./monkey up" in connector(plane, made)["note"]
    assert "./monkey up" in operator.get(f"/api/looks/{look}").json()["found"]["problem"]


def test_documents_in_a_bucket(plane, operator, s3):
    admin = plane.client("admin")
    assert operator.post("/api/connectors", json=NEW | {"store": "docs"}).status_code == 400
    assert admin.put("/api/stores/docs", json=WRITES | {"write_secret_key": ""}).status_code == 400
    assert admin.put("/api/stores/docs", json=S3).json()["for_connectors"] is False
    assert operator.post("/api/connectors", json=NEW | {"store": "docs"}).status_code == 400
    assert admin.put("/api/stores/docs", json=WRITES).status_code == 200
    assert "very-secret" not in admin.get("/api/stores").text and operator.get("/api/connectors").json()["places"] == ["docs"]
    s3.files["hr/planning/old.pdf"] = b"%PDF"
    taken = operator.post("/api/connectors", json=NEW | {"store": "docs", "title": "Planning"})
    assert taken.status_code == 400 and "already" in taken.text
    del s3.files["hr/planning/old.pdf"]
    name = operator.post("/api/connectors", json=NEW | {"store": "docs", "title": "Planning"}).json()["name"]
    plane.connectors.tick()
    finish(plane, name, {"a.pdf": b"%PDF a", "b.pdf": b"%PDF b"})
    assert connector(plane, name)["state"] == "good", connector(plane, name)
    assert s3.files == {"hr/other.pdf": b"%PDF x", "hr/planning/town.example/a.pdf": b"%PDF a", "hr/planning/town.example/b.pdf": b"%PDF b"}
    assert "GK2" in s3.asked[-1][2]["authorization"]
    operator.post(f"/api/connectors/{name}/collect")
    plane.connectors.tick()
    finish(plane, name, {}, same=["a.pdf"])
    assert set(s3.files) == {"hr/other.pdf", "hr/planning/town.example/a.pdf"}
    # An agent reads it with the other key, and only this folder.
    agent = plane.create(folders={"documents": name})
    client = TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http),
                        headers={"Authorization": f"Bearer {plane.run(agent)}"})
    assert [one["name"] for one in client.get("/documents/documents").json()["files"]] == ["town.example/a.pdf"]
    assert "GK1" in s3.asked[-1][2]["authorization"]
    assert "put documents in it" in admin.delete("/api/stores/docs").json()["error"]
    s3.status = 403
    operator.post(f"/api/connectors/{name}/collect")
    plane.connectors.tick()
    assert "could not begin" in connector(plane, name)["note"] and connector(plane, name)["documents"] == 1


def test_a_secret_for_writing_goes_nowhere_else(plane):
    admin = plane.client("admin")
    admin.put("/api/stores/docs", json=WRITES)
    kept = {k: v for k, v in WRITES.items() if "secret" not in k}
    assert admin.put("/api/stores/docs", json=kept).json()["for_connectors"] is True
    assert admin.put("/api/stores/docs", json=kept | {"endpoint": "http://evil.example", "secret_key": "x"}).status_code == 400
    assert "very-secret-too" not in str(plane.db.rows("SELECT * FROM stores")) + str(plane.db.rows("SELECT * FROM write_keys"))
    assert admin.put("/api/stores/docs", json=kept | {"write_key_id": ""}).json()["for_connectors"] is False
    assert plane.db.rows("SELECT * FROM write_keys") == []


@pytest.mark.parametrize("change", [
    {"sources": []}, {"sources": "x"}, {"sources": [{"kind": "ftp", "address": "x"}]}, {"every": "hour"}, {"every": ["day"]},
    {"sources": [{"kind": "website", "address": "file:///etc/passwd"}]}, {"sources": [{"kind": "links", "addresses": []}]},
    {"sources": [SITE | {"more": 1}]}, {"title": 5}, {"title": "x" * 101}, {"other": 1}, {"store": "none"}, {"store": 5},
])
def test_settings_that_are_refused(plane, operator, change):
    assert operator.post("/api/connectors", json=NEW | change).status_code == 400
    assert plane.db.rows("SELECT * FROM connectors") == []


def test_change_and_delete(plane, operator, made):
    links = {"kind": "links", "addresses": ["https://a.example/x.pdf"]}
    changed = operator.put(f"/api/connectors/{made}", json={"title": "Town", "sources": [links], "every": "asked"}).json()
    assert changed["title"] == "Town" and changed["state"] == "waiting" and changed["name"] == made
    plane.connectors.tick()
    finish(plane, made, {"x.pdf": b"%PDF x"})  # other places: what came from the old ones goes
    assert connector(plane, made)["documents"] == 1 and connector(plane, made)["next_at"] is None
    assert operator.put(f"/api/connectors/{made}", json=NEW | {"store": "docs"}).status_code == 400
    assert plane.client("admin").put(f"/api/folders/{made}", json={"path": "hr"}).status_code == 409
    assert plane.client("admin").put(f"/api/stores/{made}", json=S3).status_code == 409
    operator.post(f"/api/connectors/{made}/collect")
    plane.connectors.tick()
    assert operator.delete(f"/api/connectors/{made}").status_code == 200
    assert operator.get("/api/connectors").json()["connectors"] == []
    plane.connectors.tick()
    assert not plane.driver.at_work and not folder(plane, made).exists()
    assert plane.db.rows("SELECT * FROM connectors") == []


def test_only_some_at_once_and_strays_are_removed(plane, operator):
    names = [operator.post("/api/connectors", json=NEW).json()["name"] for _ in range(3)]
    assert len(set(names)) == 3
    plane.driver.at_work["stray"] = {"id": "stray", "run": "x", "running": True, "out_of_memory": False}
    plane.connectors.tick()
    assert len(plane.driver.at_work) == AT_ONCE and "stray" not in plane.driver.at_work
    first = next(iter(plane.driver.at_work))
    (folder(plane, first) / "out" / "progress.json").write_text('{"done": 18, "total": 43}')
    plane.connectors.tick()
    assert connector(plane, first)["progress"] == {"done": 18, "total": 43}
    plane.clock.now += 8 * 3600  # it hangs
    plane.connectors.tick()
    assert connector(plane, first)["state"] == "look"


def test_a_look_at_what_is_there(plane, operator):
    look = operator.post("/api/looks", json={"sources": [SITE]}).json()["id"]
    assert operator.get(f"/api/looks/{look}").json() == {"found": None}
    plane.connectors.tick()
    assert look in plane.driver.at_work
    (folder(plane, look) / "out" / "result.json").write_text(json.dumps({
        "count": 43, "more": True, "kinds": {".pdf": 12, ".html": 31}, "first": [{"name": "Plan", "kind": ".pdf"}, 5],
        "failed": {}, "failures": 0, "left_out": {".docx": 2}}))
    found = operator.get(f"/api/looks/{look}").json()["found"]
    assert found["count"] == 43 and found["first"] == [{"name": "Plan", "kind": ".pdf"}] and found["left_out"] == {".docx": 2}
    assert not plane.driver.at_work and not folder(plane, look).exists()
    assert operator.get(f"/api/looks/{look}").json()["found"] == found
    assert operator.get("/api/looks/other").status_code == 404
    late = operator.post("/api/looks", json={"sources": [SITE]}).json()["id"]
    plane.clock.now += 200
    assert "in time" in operator.get(f"/api/looks/{late}").json()["found"]["problem"]


def test_a_launcher_that_does_not_answer(plane, operator, made):
    plane.driver.broken = "no Docker"
    assert operator.post("/api/looks", json={"sources": [SITE]}).status_code == 503
    assert not plane.connectors._looks
    assert connector(plane, made)["state"] == "good"  # the page still works


def test_the_launcher_takes_only_names_and_runs(plane):
    client = TestClient(create_launcher(plane.driver))
    run = "0123456789abcdef"
    assert client.post("/connectors/town/collect", json={"run": run}).status_code == 200
    assert client.get("/connectors").json()["result"][0]["run"] == run
    for path, body in (("/connectors/..%2Fx/collect", {"run": run}), ("/connectors/town/collect", {"run": "x"}),
                       ("/connectors/town/collect", []), ("/connectors/town/other", {"run": run})):
        assert client.post(path, json=body).status_code in (400, 404)
    assert client.post("/connectors/town/drop").status_code == 200 and not plane.driver.at_work


def test_nothing_is_kept_in_a_folder_left_empty(tmp_path):
    kept = Kept(tmp_path)
    (tmp_path / "x").write_bytes(b"1")
    asyncio.run(kept.put("a/b/x.pdf", tmp_path / "x", 1, ""))
    asyncio.run(kept.remove("a/b/x.pdf"))
    assert list((tmp_path / "kept").iterdir()) == []
