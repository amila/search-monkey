"""Buckets and shares: from the settings to what an agent reads, with a pretended S3."""

import asyncio
import json
from dataclasses import replace
import threading
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest
import uvicorn
from control_fakes import Plane
from starlette.testclient import TestClient

from search_monkey import ingest as ingestion
from search_monkey import remote, store
from search_monkey.config import Settings
from search_monkey.control.gateway import create_gateway
from search_monkey.control.launcher import check_share, share_options
from search_monkey.control.stores import Bucket, StoreError, signed

S3 = {"kind": "s3", "endpoint": "http://garage.lan:3900", "bucket": "docs", "prefix": "hr/", "region": "garage",
      "key_id": "GK1", "secret_key": "very-secret"}
SMB = {"kind": "smb", "host": "nas.lan", "path": "documents/hr", "user": "monkey", "password": "pass-word"}
NFS = {"kind": "nfs", "host": "10.0.0.5", "path": "/export/hr"}


class Sent(httpx.AsyncByteStream):
    def __init__(self, content):
        self.content = content

    async def __aiter__(self):
        yield self.content


def response(status, content=b""):
    """Read piece by piece, as from a network."""
    return httpx.Response(status, headers={"content-length": str(len(content))}, stream=Sent(content))


class FakeS3:
    """Two files on a page. Notes what was asked."""

    def __init__(self, files):
        self.files, self.asked, self.status, self.page = files, [], 200, 2

    def __call__(self, request):
        parts = urlsplit(str(request.url))
        path, query = unquote(parts.path), {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.asked.append((path, query, request.headers))
        if self.status != 200:
            return response(self.status, content=b"<Error><Code>AccessDenied</Code><Message>very-secret</Message></Error>")
        if "list-type" in query:
            names = sorted(name for name in self.files if name.startswith(query.get("prefix", "")))
            start = int(query.get("continuation-token", 0))
            rows = "".join(
                f"<Contents><Key>{n}</Key><ETag>\"{hash(self.files[n])}\"</ETag><Size>{len(self.files[n])}</Size></Contents>"
                for n in names[start:start + self.page])
            more = start + self.page < len(names)
            after = f"<NextContinuationToken>{start + self.page}</NextContinuationToken>" if more else ""
            return response(200, content=(
                '<?xml version="1.0"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"<IsTruncated>{str(more).lower()}</IsTruncated>{after}{rows}</ListBucketResult>").encode())
        content = self.files.get(path.removeprefix("/docs/"))
        if content is None:
            return response(404, content=b"<Error><Code>NoSuchKey</Code></Error>")
        if request.headers.get("if-match") not in (None, f'"{hash(content)}"'):
            return response(412)
        return response(200, content)


FILES = {"hr/a.pdf": b"%PDF one", "hr/deep/b c+#é.pdf": b"%PDF two", "hr/c.zip": b"text", "hr/": b"", "law/x.pdf": b"%PDF x",
         "hr/.hidden.pdf": b"%PDF", "hr/../law/x.pdf": b"%PDF x", "hr//y.pdf": b"%PDF"}


def test_the_signature_that_amazon_gives_as_an_example():
    _, headers = signed(
        "GET", "https://examplebucket.s3.amazonaws.com", "/", {"max-keys": "2", "prefix": "J"}, "us-east-1",
        "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", 1369353600)
    assert headers["authorization"].endswith("34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7")


@pytest.fixture
def s3():
    return FakeS3(dict(FILES))


@pytest.fixture
def plane(tmp_path, s3):
    return Plane(tmp_path, upstream=s3)


@pytest.fixture
def agent(plane):
    """One that reads a bucket and has uploads too, and its secret."""
    assert plane.client("admin").put("/api/stores/hr-docs", json=S3).status_code == 200
    agent = plane.create(datasources=["mine", "documents"], folders={"documents": "hr-docs"})
    return agent, plane.run(agent)


def gateway(plane, secret):
    return TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http),
                      headers={"Authorization": f"Bearer {secret}"})


def test_an_agent_gets_the_files_of_its_bucket(plane, agent, s3):
    client = gateway(plane, agent[1])
    files = client.get("/documents/documents").json()["files"]
    assert [f["name"] for f in files] == ["a.pdf", "c.zip", "deep/b c+#é.pdf"]
    reply = client.get("/documents/documents/deep/b%20c%2B%23%C3%A9.pdf", params={"tag": files[2]["tag"]})
    assert reply.content == b"%PDF two"
    assert s3.asked[-1][0] == "/docs/hr/deep/b c+#é.pdf"
    assert client.get("/documents/documents/a.pdf", params={"tag": '"old"'}).status_code == 502
    assert "changed meanwhile" in client.get("/documents/documents/a.pdf", params={"tag": '"old"'}).text
    config = plane.settings.data_dir / "agents" / agent[0] / "config"
    assert "remote: true" in (config / "agent.yaml").read_text()
    assert not any(b"very-secret" in path.read_bytes() for path in config.iterdir())


@pytest.mark.parametrize("path", [
    "/documents/mine", "/documents/other", "/documents/mine/a.pdf", "/documents/documents/..%2Flaw%2Fx.pdf",
    "/documents/documents/%2E%2E/law/x.pdf", "/documents/documents//law/x.pdf", "/documents/documents/none.pdf",
])
def test_and_nothing_else(plane, agent, path):
    reply = gateway(plane, agent[1]).get(path)
    assert reply.status_code in (404, 502) and b"%PDF" not in reply.content
    assert gateway(plane, "wrong").get(path).status_code == 401


def test_why_a_bucket_cannot_be_read(plane, agent, s3):
    admin = plane.client("admin")
    assert admin.post("/api/stores/hr-docs/test").json() == {"said": "It can be read. Documents in it: 2"}
    s3.status = 403
    reply = admin.post("/api/stores/hr-docs/test")
    assert reply.status_code == 502 and "may not read this bucket" in reply.text and "very-secret" not in reply.text


@pytest.mark.parametrize("body", [
    b"<html>hello</html>", b"nothing", b"<ListBucketResult><IsTruncated>true</IsTruncated></ListBucketResult>",
    b"<ListBucketResult><Contents><Key>a</Key><Size>x</Size></Contents></ListBucketResult>",
])
def test_a_list_that_is_none_is_not_an_empty_bucket(body):
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response(200, body)))
    settings = {"endpoint": "http://s", "bucket": "docs", "prefix": "", "region": "r", "key_id": ""}
    with pytest.raises(StoreError):
        asyncio.run(Bucket(http, settings, "").list())


# --- their settings

def test_a_place_can_be_tried_before_it_is_added(plane, s3):
    admin = plane.client("admin")
    found = admin.post("/api/trials", json={"store": S3}).json()["found"]
    assert found == {"count": 2, "first": [{"name": "a.pdf"}, {"name": "deep/b c+#é.pdf"}]}
    assert admin.post("/api/trials", json={"store": SMB}).json() == {"found": {"top": 3}}
    assert admin.post("/api/trials", json={"folder": ""}).json() == {"found": {}}
    s3.status = 403
    reply = admin.post("/api/trials", json={"store": S3})
    assert reply.status_code == 502 and "may not read this bucket" in reply.text and "very-secret" not in reply.text
    plane.driver.broken = "The host does not answer"
    assert admin.post("/api/trials", json={"store": SMB}).status_code == 502
    assert plane.client("operator").post("/api/trials", json={"store": S3}).status_code == 403
    for wrong in (S3 | {"endpoint": "x"}, SMB | {"path": "a,b"}, {"kind": "other"}, {"kind": []}, {}):
        assert admin.post("/api/trials", json={"store": wrong}).status_code == 400, wrong
    assert admin.get("/api/stores").json() == {"stores": [], "attaches": True}
    assert b"very-secret" not in b"".join(one.read_bytes() for one in plane.settings.data_dir.rglob("*") if one.is_file())


def test_settings_and_secrets(plane):
    admin, operator = plane.client("admin"), plane.client("operator")
    for name, store_ in (("bucket", S3), ("nas", SMB), ("unix", NFS)):
        saved = admin.put(f"/api/stores/{name}", json=store_)
        assert saved.status_code == 200, saved.text
    for client in (admin, operator):
        shown = client.get("/api/stores").text
        assert "very-secret" not in shown and "pass-word" not in shown
    assert "GK1" not in operator.get("/api/stores").text
    assert "very-secret" not in admin.get("/api/audit").text
    raw = str(plane.db.rows("SELECT * FROM stores"))
    assert "very-secret" not in raw and "pass-word" not in raw
    # A key that is there stays with its place.
    changed = {k: v for k, v in S3.items() if k != "secret_key"}
    assert admin.put("/api/stores/bucket", json=changed | {"prefix": "law"}).status_code == 200
    assert admin.put("/api/stores/bucket", json=changed | {"endpoint": "http://evil.example"}).status_code == 400
    assert admin.put("/api/stores/bucket", json=NFS).status_code == 400


@pytest.mark.parametrize("given", [
    S3 | {"endpoint": "http://a/path"}, S3 | {"endpoint": "file:///etc"}, S3 | {"endpoint": "http://u:p@a"},
    S3 | {"bucket": "../x"}, S3 | {"prefix": "../other"}, S3 | {"extra": "x"}, {"kind": "s3"}, {"kind": "ftp"}, {}, {"kind": ["s3"]},
    SMB | {"host": "a,b"}, SMB | {"path": "/x"}, SMB | {"path": "x/../y"}, SMB | {"password": "a,uid=0"}, SMB | {"user": "a,b"},
    NFS | {"path": "x"}, NFS | {"path": "//"}, NFS | {"version": "2"}, NFS | {"password": "x"}, NFS | {"host": ""},
])
def test_settings_that_are_refused(plane, given):
    assert plane.client("admin").put("/api/stores/x", json=given).status_code == 400
    assert plane.db.rows("SELECT * FROM stores") == []


def test_names_are_used_once_and_not_deleted_while_used(plane):
    admin = plane.client("admin")
    admin.put("/api/folders/hr", json={"path": "hr"})
    assert admin.put("/api/stores/hr", json=NFS).status_code == 409
    admin.put("/api/stores/nas", json=NFS)
    assert admin.put("/api/folders/nas", json={"path": "hr"}).status_code == 409
    agent = plane.create(folders={"documents": "nas"})
    assert admin.delete("/api/stores/nas").status_code == 409
    assert admin.put(f"/api/agents/{agent}/documents/documents/a.pdf", content=b"%PDF-").status_code == 409


def test_shares_reach_the_launcher(plane):
    admin = plane.client("admin")
    admin.put("/api/stores/nas", json=SMB)
    admin.put("/api/stores/unix", json=NFS)
    agent = plane.create(datasources=["a", "b"], folders={"a": "nas", "b": "unix"})
    plane.run(agent)
    assert plane.driver.shares[agent] == {"a": {**SMB, "domain": ""}, "b": {**NFS, "version": "4"}}
    assert "at its top: 3" in admin.post("/api/stores/nas/test").text


def test_mounts_are_read_only_and_cannot_be_another_kind():
    options = share_options(check_share(SMB | {"domain": ""}))
    assert options["type"] == "cifs" and options["device"] == "//nas.lan/documents/hr"
    assert {"ro", "nosuid", "nodev", "noexec", "uid=10001"} <= set(options["o"].split(","))
    options = share_options(check_share(NFS | {"version": "3"}))
    assert options["type"] == "nfs" and {"ro", "soft", "nfsvers=3", "nolock"} <= set(options["o"].split(","))


# --- the agent's side, over a real connection

@pytest.fixture
def far(plane, agent, tmp_path):
    """The settings of an agent whose documents are fetched, and a reader for the pretended PDFs."""
    server = uvicorn.Server(uvicorn.Config(
        create_gateway(plane.settings, plane.db, plane.supervisor, plane.http), port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        pass
    port = server.servers[0].sockets[0].getsockname()[1]
    work = tmp_path / "work"
    yield Settings(
        pdf_dir=tmp_path, catalogue_path=work / "catalogue.json", index_path=":memory:", data_dir=work,
        sources=(("documents", tmp_path / "nowhere"),), remote=frozenset(["documents"]),
        documents_url=f"http://127.0.0.1:{port}/documents", gateway_secret=agent[1])
    server.should_exit = True
    thread.join()


def look(conn, settings, **options):
    remote._listed.clear()
    return ingestion.ingest(conn, settings, lambda path: [Path(path).read_text()], **options)


def fetched(s3):
    found = [path for path, query, _ in s3.asked if "list-type" not in query]
    s3.asked.clear()
    return found


def test_files_are_fetched_once_and_not_kept(far, s3):
    conn = store.connect(":memory:")
    report = look(conn, far)
    assert [(d.path, d.status) for d in report.documents] == [
        ("documents/a.pdf", "added"), ("documents/deep/b c+#é.pdf", "added")]
    assert report.unsupported == ["documents/c.zip"]
    assert len(fetched(s3)) == 2
    remote.forget_fetched(far)
    assert not (far.data_dir / remote.FETCHED).exists()
    assert not ingestion.has_changes(conn, far)
    assert [d.status for d in look(conn, far).documents] == ["unchanged"] * 2
    assert fetched(s3) == []  # the index has their text
    s3.files["hr/a.pdf"] = b"%PDF changed"
    del s3.files["hr/deep/b c+#é.pdf"]
    remote._listed.clear()
    assert ingestion.has_changes(conn, far)
    report = look(conn, far)
    assert [d.status for d in report.documents] == ["updated"] and report.removed == ["documents/deep/b c+#é.pdf"]
    assert fetched(s3) == ["/docs/hr/a.pdf"]


def test_a_bucket_that_cannot_be_reached_keeps_its_documents(far, s3):
    conn = store.connect(":memory:")
    look(conn, far)
    s3.status = 403
    remote._listed.clear()
    with pytest.raises(FileNotFoundError, match="may not read this bucket"):
        look(conn, far)
    assert len(store.list_documents(conn)) == 2


def test_a_file_that_does_not_arrive_is_tried_again(far, s3, monkeypatch):
    conn = store.connect(":memory:")
    monkeypatch.setattr(remote.RemoteFile, "fetch", lambda self: (_ for _ in ()).throw(remote.Unreachable("gone")))
    assert set(look(conn, far).failed) == {"documents/a.pdf", "documents/deep/b c+#é.pdf"}
    monkeypatch.undo()
    remote._listed.clear()
    assert ingestion.has_changes(conn, far)
    assert len(look(conn, far, watching=True).documents) == 2


def test_a_document_keeps_the_web_page_that_it_is_on(far, monkeypatch):
    conn = store.connect(":memory:")
    look(conn, far)
    assert [d.get("address") for d in store.list_documents(conn)] == [None, None]
    remote._listed.clear()
    found = remote.files(far, "documents")
    said = {name: replace(file, address=f"https://example.com/{file.stem[0]}") for name, file in found.items()}
    monkeypatch.setattr(remote, "files", lambda settings, source: said)
    assert ingestion.has_changes(conn, far)  # although no file changed
    ingestion.ingest(conn, far, lambda path: [Path(path).read_text()])
    assert [d["address"] for d in store.list_documents(conn)] == ["https://example.com/a", "https://example.com/b"]
    assert not ingestion.has_changes(conn, far)


def test_only_so_much_is_kept_during_a_run(far, monkeypatch):
    monkeypatch.setattr(remote, "KEEP", 10)
    remote._listed.clear()
    for file in remote.files(far, "documents").values():
        file.fetch()
        assert len(list((far.data_dir / remote.FETCHED).iterdir())) == 1


# --- shares that go away

def test_a_share_that_stops_answering_keeps_its_documents(tmp_path, monkeypatch):
    import errno
    import os

    for source in ("nas", "own"):
        (tmp_path / source / "deep").mkdir(parents=True)
        (tmp_path / source / "deep" / "a.pdf").write_text(source)
    settings = Settings(pdf_dir=tmp_path, catalogue_path=tmp_path / "work" / "c.json", index_path=":memory:",
                        sources=(("nas", tmp_path / "nas"), ("own", tmp_path / "own")))
    conn = store.connect(":memory:")
    look(conn, settings)
    scan = os.scandir

    def broken(path):
        if "nas/deep" in str(path):
            raise OSError(errno.EHOSTDOWN, "Host is down", str(path))
        return scan(path)

    monkeypatch.setattr(os, "scandir", broken)
    report = look(conn, settings)
    assert report.missing == ["nas"] and report.removed == []
    assert len(store.list_documents(conn)) == 2
    monkeypatch.undo()
    monkeypatch.setattr(os, "scandir", lambda path: (_ for _ in ()).throw(PermissionError(errno.EACCES, "no", str(path)))
                        if str(path) == str(tmp_path / "nas") else scan(path))
    assert look(conn, settings).missing == ["nas"]


def test_remote_is_only_for_managed_agents(tmp_path):
    from search_monkey.server.agent_config import ConfigError, load_agent

    (tmp_path / "agent.yaml").write_text("datasources: [{name: a, path: a, remote: true}]\nagent_workspace: w\n")
    with pytest.raises(ConfigError, match="control plane"):
        load_agent(tmp_path)


def test_settings_travel_to_the_worker():
    import pickle

    settings = Settings(pdf_dir=Path("x"), catalogue_path=Path("y"), index_path="z", remote=frozenset(["a"]))
    assert pickle.loads(pickle.dumps(settings)) == settings
    assert json.dumps(sorted(settings.remote)) == '["a"]'


def test_a_name_that_is_not_utf8_does_not_stop_the_rest(tmp_path, monkeypatch):
    """macOS does not let one be made, so the listing pretends."""
    import os

    from search_monkey.ingest import _readable, _visible_files

    assert _readable(os.fsdecode("Übung.pdf".encode("latin-1"))) == "Übung.pdf"
    assert _readable("Übung 日本.pdf") == "Übung 日本.pdf"
    odd = os.fsdecode("Übung.pdf".encode("latin-1"))
    monkeypatch.setattr(os, "walk", lambda folder, onerror: [(str(folder), [], [odd, "a.pdf"])])
    (tmp_path / "a.pdf").touch()
    there = (tmp_path / "a.pdf").stat()
    monkeypatch.setattr(Path, "stat", lambda self: there)
    found = _visible_files(tmp_path)
    assert list(found) == ["a.pdf", "Übung.pdf"] and found["Übung.pdf"].name == odd


def test_a_host_that_does_not_answer_is_not_given_up(plane):
    admin = plane.client("admin")
    admin.put("/api/stores/nas", json=SMB)
    plane.driver.silent.add(SMB["host"])
    reply = admin.post("/api/stores/nas/test")
    assert reply.status_code == 502 and "nas.lan does not answer" in reply.text
    agent = plane.create(folders={"documents": "nas"})
    admin.post(f"/api/agents/{agent}/start")
    plane.supervisor.tick(wait=True)
    assert "nas.lan does not answer" in admin.get(f"/api/agents/{agent}").json()["error"]
    # It is not given up, and not logged each time.
    for _ in range(20):
        plane.clock.now += 100
        plane.supervisor.tick(wait=True)
    assert len([row for row in admin.get("/api/audit").json()["entries"] if row["action"] == "agent failed"]) <= 5
    plane.driver.silent.clear()
    plane.clock.now += 100
    plane.supervisor.tick(wait=True)
    assert plane.driver.containers[agent]["running"]


def test_a_source_that_goes_away_is_told_without_any_other_change(tmp_path):
    from search_monkey.server.ingestion import Ingestion

    for name in ("nas", "own", "index"):
        (tmp_path / name).mkdir()
    settings = Settings(pdf_dir=tmp_path, catalogue_path=tmp_path / "c.json", index_path=str(tmp_path / "index"), data_dir=tmp_path,
                        sources=(("nas", tmp_path / "nas"), ("own", tmp_path / "own")))
    ingestion = Ingestion(SimpleNamespace(settings=settings, workspace=tmp_path, summaries=False, watch_minutes=0), None)
    (tmp_path / "nas").rmdir()
    ingestion._once(False, False)
    assert ingestion.state()["missing"] == ["nas"]
    (tmp_path / "nas").mkdir()
    ingestion._once(False, False)
    assert ingestion.state()["missing"] == []


def test_no_answer_crosses_to_the_control_plane(tmp_path):
    from control_fakes import FakeDriver

    from search_monkey.control import launcher

    driver = FakeDriver()
    driver.silent.add("nas.lan")
    client = launcher.LauncherClient("unused")
    client._http = TestClient(launcher.create_app(driver), base_url="http://launcher")
    share = SMB | {"domain": ""}
    with pytest.raises(launcher.NoAnswer):
        client.try_share(share)
    driver.silent.clear()
    assert client.try_share(share) == 3
    driver.broken = "no"
    with pytest.raises(launcher.LaunchError) as raised:
        client.try_share(share)
    assert not isinstance(raised.value, launcher.NoAnswer)


def test_a_file_that_cannot_be_looked_at_is_not_a_deleted_one(tmp_path, monkeypatch):
    import errno

    from search_monkey.ingest import _visible_files

    for name in ("a.pdf", "b.pdf"):
        (tmp_path / name).touch()
    (tmp_path / "gone.pdf").symlink_to(tmp_path / "nowhere")
    assert list(_visible_files(tmp_path)) == ["a.pdf", "b.pdf"]
    real = Path.stat

    def failing(self, **options):
        if self.name == "b.pdf":
            raise OSError(errno.ETIMEDOUT, "timed out", str(self))
        return real(self, **options)

    monkeypatch.setattr(Path, "stat", failing)
    with pytest.raises(OSError):
        _visible_files(tmp_path)


def test_a_share_that_breaks_off_while_a_file_is_read(tmp_path):
    folder = tmp_path / "nas"
    folder.mkdir()
    file = folder / "a.pdf"
    file.write_text("one")
    settings = Settings(pdf_dir=folder, catalogue_path=tmp_path / "work" / "c.json", index_path=":memory:")
    conn = store.connect(":memory:")

    def breaks_off(path):
        path.rename(path.with_suffix(".away"))
        raise RuntimeError("cannot load it")

    assert ingestion.ingest(conn, settings, breaks_off, watching=True).failed
    (folder / "a.away").rename(file)
    assert ingestion.has_changes(conn, settings)
    assert ingestion.ingest(conn, settings, lambda path: [path.read_text()], watching=True).documents[0].status == "added"
