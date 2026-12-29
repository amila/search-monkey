"""Agents that read a service straight. The container of the library is a thread here, and its service is only pretended."""

import json
import threading
import time
from pathlib import Path

import pytest
from control_fakes import Plane
from starlette.testclient import TestClient
from test_connector_owners import client, plane as with_accounts, s3  # noqa: F401

from search_monkey import remote
from search_monkey.config import Settings
from search_monkey.control import feeds as module
from search_monkey.control.gateway import create_gateway
from search_monkey_connectors import collect, hand
from search_monkey_connectors.collect import Refused
from search_monkey_connectors.hand import Hand

WORD = "a-very-secret-word"
SFTP = {"kind": "sftp", "host": "files.example", "user": "ana", "password": WORD}
SLACK = {"kind": "slack", "channels": "C0123ABCD", "token": WORD}
KEY = "A" * 68


class Entry:
    size, modified, url = 0, "", ""

    def __init__(self, path, content, mark="", id=""):
        self.path, self.content, self.mark, self.id = path, content, mark, id or path


class Pretended:
    host_key = KEY

    def __init__(self):
        self.there, self.fetched, self.breaks, self.refuses, self.opened, self.listed, self.waits = [], [], "", "", 0, 0, None
        self.kind = "sftp"

    def __call__(self, name, below, room):
        self.room = room
        self.opened += 1
        if self.refuses:
            raise Refused(self.refuses)
        return self.kind, self

    def entries(self):
        self.listed += 1
        for one in list(self.there):
            yield one
            if self.waits:
                self.waits.wait(5)
        if self.breaks:
            raise Refused(self.breaks)

    def written(self, entry):
        return json.dumps(entry.path)

    def again(self, written):
        for one in self.there:
            if one.path == json.loads(written):
                return one
        raise Refused("There is no such document", True)

    def get(self, entry):
        self.fetched.append(entry.path)
        if isinstance(entry.content, str):
            raise Refused(entry.content)
        self.clear()
        self.room.mkdir()
        (self.room / "x").write_bytes(entry.content)
        return [(entry.path, self.room / "x")]

    def clear(self):
        for one in self.room.glob("*") if self.room.exists() else ():
            one.unlink()
        if self.room.exists():
            self.room.rmdir()


@pytest.fixture
def service():
    return Pretended()


def runs(plane, service, monkeypatch):
    """Containers of this plane's driver do their work."""
    monkeypatch.setattr(module, "STEP", 0.002)
    monkeypatch.setattr(module, "ALIVE_EVERY", -1)
    monkeypatch.setattr(hand, "LOOK_EVERY", 0.002)
    plain, seen = plane.driver.collect, plane.seen = plane.driver.collect, []

    def collect_(name, run, near=False):
        plain(name, run, near)
        root = plane.settings.data_dir / "connectors" / name
        seen.append(json.loads((root / "job" / "passwords.json").read_text()))
        collect.write_json(root / "out" / "progress.json", {"done": 0})

        def work():
            try:
                Hand(root, name, service, clock=lambda: 0 if plane.driver.at_work.get(name, {}).get("run") == run else 10**6).run()
            except FileNotFoundError:
                pass  # its folder went with it
            if plane.driver.at_work.get(name, {}).get("run") == run:
                plane.driver.at_work[name]["running"] = False

        threading.Thread(target=work, daemon=True).start()

    plane.driver.collect = collect_
    return plane


@pytest.fixture
def plane(tmp_path, service, monkeypatch):
    return runs(Plane(tmp_path), service, monkeypatch)


def gateway(plane, agent):
    plane.supervisor.tick()
    plane.supervisor.settle() if hasattr(plane.supervisor, "settle") else None
    secret = plane.settings.box.decrypt(plane.db.agent(agent)["secret"]).decode()
    return TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http, plane.feeds), headers={"Authorization": f"Bearer {secret}"})


@pytest.fixture
def reads(plane, service):
    """An agent whose datasource is the service, and what it can ask the control plane."""
    assert plane.client("admin").put("/api/services/files", json=SFTP).status_code == 200
    agent = plane.create(folders={"documents": "files"})
    plane.run(agent)
    plane.agent = agent
    return gateway(plane, agent)


def listed(reads):
    return {one["name"]: one["tag"] for one in reads.get("/documents/documents").json()["files"]}


def ended(plane, name="files"):
    until = time.monotonic() + 5
    while plane.feeds.busy(name) or name in plane.driver.at_work:
        assert time.monotonic() < until
        time.sleep(0.005)


def test_an_agent_reads_a_service_like_a_bucket(plane, service, reads):
    service.there = [Entry("2026/Plan: #1.pdf", b"%PDF 1", "v1"), Entry("people.csv", b"name,town\nAna,Oslo\n", "v1"), Entry("photo.jpg", b"x", "v1"),
                     Entry(".hidden/a.pdf", b"x", "v1"), Entry("README", b"# Hi", "v1")]
    assert listed(reads) == {"2026/Plan- #1.pdf": "v1", "people.md": "v1", "photo.jpg": "v1", "README": "v1"}
    assert service.fetched == ["README"]  # what kind it is shows only inside
    reply = reads.get("/documents/documents/2026/Plan- #1.pdf".replace("#", "%23"), params={"tag": "v1"})
    assert reply.status_code == 200 and reply.content == b"%PDF 1" and reply.headers["content-length"] == "6"
    assert "name: Ana; town: Oslo" in reads.get("/documents/documents/people.md").text
    assert plane.seen == [{"files": {"password": WORD}}] and service.opened == 1  # one container did all of it
    root = plane.settings.data_dir
    assert not (root / "connectors/files/job/passwords.json").exists() and not list((root / "connectors/files/out").glob("0000*"))
    assert plane.db.row("SELECT host_key FROM services")["host_key"] == KEY
    for wrong in ("none.pdf", "2026/../x.pdf"):
        assert reads.get(f"/documents/documents/{wrong}").status_code in (404, 502)
    assert "changed meanwhile" in reads.get("/documents/documents/people.md", params={"tag": "old"}).text
    plane.clock.now += module.IDLE + 1
    ended(plane)
    assert not (root / "connectors/files").exists()
    assert WORD not in "".join(path.read_bytes().decode(errors="replace") for path in root.rglob("*") if path.is_file())


def test_the_list_is_made_again_after_an_hour_or_when_someone_asks(plane, service, reads):
    service.there = [Entry("a.pdf", b"x", "v1")]
    assert listed(reads) == {"a.pdf": "v1"}
    service.there = [Entry("a.pdf", b"y", "v2"), Entry("b.pdf", b"x", "v1")]
    assert listed(reads) == {"a.pdf": "v1"} and service.listed == 1
    plane.clock.now += module.LIST_AGAIN + 1
    assert listed(reads) == {"a.pdf": "v1"}  # nobody waits for the new one
    until = time.monotonic() + 5
    while listed(reads) != {"a.pdf": "v2", "b.pdf": "v1"}:
        assert time.monotonic() < until
        time.sleep(0.01)
    service.there = []
    assert plane.client("operator").post(f"/agents/{plane.agent}/api/ingest").status_code in (200, 502, 503)
    assert listed(reads) == {} and service.listed == 3


def test_a_list_that_breaks_off_loses_nothing(plane, service, reads):
    service.there = [Entry("a.pdf", b"x", "v1"), Entry("b.pdf", b"x", "v1")]
    listed(reads)
    service.there, service.breaks = [Entry("a.pdf", b"x", "v2"), Entry("c.pdf", b"x", "v1")], "It did not answer in time"
    plane.feeds.renew("files")
    assert "did not answer in time" in reads.get("/documents/documents").text
    [one] = plane.client("admin").get("/api/services").json()["services"]
    assert one["problem"] == "It did not answer in time"
    plane.clock.now += module.TRY_AGAIN + 1
    assert listed(reads) == {"a.pdf": "v2", "b.pdf": "v1", "c.pdf": "v1"}


def test_why_it_cannot_be_read(plane, service, reads):
    service.refuses = "SFTP server did not accept the key or password"
    for _ in range(3):
        reply = reads.get("/documents/documents")
        assert reply.status_code == 502 and "did not accept" in reply.text and WORD not in reply.text
    ended(plane)
    assert service.opened == 1  # not again at every look
    service.refuses, service.there = "", [Entry("a.pdf", "It is larger than 200 MB", "v1"), Entry("b.pdf", b"x", "v1")]
    assert plane.client("admin").put("/api/services/files", json=SFTP).status_code == 200  # someone corrected it
    assert set(listed(reads)) == {"a.pdf", "b.pdf"}
    for _ in range(2):
        assert "larger than" in reads.get("/documents/documents/a.pdf").text
    assert service.fetched == ["a.pdf"] and reads.get("/documents/documents/b.pdf").content == b"x"


def test_a_container_that_dies(plane, service, reads):
    service.waits, service.there = threading.Event(), [Entry("a.pdf", b"x", "v1")]

    def die():
        while not service.listed:
            time.sleep(0.002)
        plane.driver.at_work["files"] |= {"running": False, "out_of_memory": True}

    threading.Thread(target=die, daemon=True).start()
    assert "ran out of memory" in reads.get("/documents/documents").text
    service.waits.set()
    ended(plane)


def test_documents_come_while_a_long_list_is_made(plane, service, reads):
    service.there = [Entry("a.pdf", b"x", "v1"), Entry("b.pdf", b"y", "v1")]
    listed(reads)
    service.waits = threading.Event()
    plane.clock.now += module.LIST_AGAIN + 1
    assert set(listed(reads)) == {"a.pdf", "b.pdf"}
    timer = threading.Timer(0.1, service.waits.set)
    timer.start()
    assert reads.get("/documents/documents/b.pdf").content == b"y"


def test_what_tells_nothing_of_changes_is_compared(plane, service, reads):
    service.kind = "slack"
    service.there = [Entry("general", b"first", id="1")]
    before = listed(reads)
    assert list(before) == ["general.txt"] and len(before["general.txt"]) == 64
    service.there = [Entry("general", b"second", id="1")]
    plane.feeds.renew("files")
    after = listed(reads)
    assert list(after) == ["general.txt"] and after != before


def test_two_of_the_same_name_both_stay(plane, service, reads):
    service.there = [Entry("a/Plan.csv", b"a,b\n1,2", "v1", "1"), Entry("a/plan.md", b"x", "v1", "2")]
    names = sorted(listed(reads))
    assert len(names) == 2 and names[0] == "a/Plan.md" and names[1].startswith("a/plan-")
    assert reads.get(f"/documents/documents/{names[1]}").content == b"x"


def test_connectors_leave_its_container_alone(plane, service, reads):
    service.there = [Entry("a.pdf", b"x", "v1")]
    listed(reads)
    plane.connectors.tick()
    assert "files" in plane.driver.at_work
    plane.clock.now += module.IDLE + 1
    ended(plane)
    plane.driver.at_work["files"] = {"id": "files", "run": "0" * 16, "running": True}  # left over from before a restart
    plane.connectors.tick()
    assert "files" not in plane.driver.at_work


@pytest.mark.parametrize("line", ["no json", "[]", '{"id": 1}', json.dumps({"id": "1", "name": "x" * 300_000, "mark": "", "suffix": "", "tag": "", "written": ""})])
def test_a_list_is_checked(tmp_path, line):
    (tmp_path / "x").write_text(line)
    with pytest.raises(ValueError):
        list(module._lines(tmp_path / "x"))
    (tmp_path / "link").symlink_to(tmp_path / "x")
    with pytest.raises(OSError):
        list(module._lines(tmp_path / "link"))


def test_names_that_lead_out_are_left_out(tmp_path, plane):
    lines = [{"id": str(i), "name": name, "mark": "", "suffix": "", "tag": "v", "written": "{}"} for i, name in enumerate(("../a.pdf", "a//b.pdf", "", "b.pdf"))]
    (tmp_path / "x").write_text("\n".join(map(json.dumps, lines)))
    plane.feeds._take("files", tmp_path / "x", True)
    assert [one["name"] for one in plane.feeds.rows("files")] == ["b.pdf"]


def test_only_those_groups_choose_it_and_it_stays_while_used(with_accounts):  # noqa: F811
    plane = with_accounts
    root, ana, ben = client(plane, "root", "admin"), client(plane, "ana"), client(plane, "ben", groups=["staff"])
    assert root.put("/api/services/files", json=SFTP | {"groups": ["staff"]}).status_code == 200
    given = {"name": "Files", "provider": "ollama", "model": "m", "folders": {"documents": "files"}}
    refused = ana.post("/api/agents", json=given)
    assert refused.status_code == 400 and "no server folder" in refused.text
    made = ben.post("/api/agents", json=given)
    assert made.status_code == 201
    one = root.get(f"/api/agents/{made.json()['id']}").json()
    changed = ana.put(f"/api/agents/{one['id']}", json=one["definition"] | {"version": one["version"], "description": "Hm"})
    assert changed.status_code == 200  # it may stay where it is
    kept = root.delete("/api/services/files")
    assert kept.status_code == 409 and one["id"] in kept.text


# --- on the side of the agent


class Reply:
    def __init__(self, content, **headers):
        self._left, self.headers = content, {name.replace("_", "-"): value for name, value in headers.items()}

    def read(self, size=-1):
        found, self._left = self._left, b""
        return found

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


def test_an_agent_takes_a_size_and_a_title_that_come_with_the_file(tmp_path, monkeypatch):
    settings = Settings(pdf_dir=tmp_path, catalogue_path=tmp_path / "c.json", index_path=str(tmp_path / "i"), data_dir=tmp_path)
    monkeypatch.setattr(remote, "_open", lambda *_: Reply(b"abc", content_length="3", x_title="Leave%20%C3%A9"))
    path = remote.RemoteFile(settings, "s", "123.md", -1, "v1").fetch()
    assert path.read_bytes() == b"abc" and remote.title_of(path) == "Leave é"
    monkeypatch.setattr(remote, "_open", lambda *_: Reply(b"ab", content_length="3"))
    with pytest.raises(remote.Unreachable, match="whole"):
        remote.RemoteFile(settings, "s", "123.md", -1, "v2").fetch()
    assert remote.title_of(Path("nowhere.md")) == ""
