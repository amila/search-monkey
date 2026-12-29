"""Folders of an SFTP server, with a real one on this machine."""

import errno
import io
import os
import socket
import threading
from pathlib import Path

import httpx
import pytest

paramiko = pytest.importorskip("paramiko")  # which only the image of connectors needs

from search_monkey_connectors import collect  # noqa: E402
from search_monkey_connectors.collect import Collector, Fetcher, look  # noqa: E402
from search_monkey_connectors.flow import check, simple  # noqa: E402
from search_monkey_connectors.reach import Refused, near  # noqa: E402
from search_monkey_connectors.sftp import Server  # noqa: E402

HOST_KEYS = [paramiko.RSAKey.generate(2048), paramiko.ECDSAKey.generate()]
OWN_KEY = paramiko.RSAKey.generate(2048)
STEP = {"id": "source-0", "kind": "sftp", "address": "files.example", "user": "ana", "folder": "/reports"}


def text_of(key):
    text = io.StringIO()
    key.write_private_key(text)
    return text.getvalue()


class Files(paramiko.SFTPServerInterface):
    """Of a folder on this machine."""

    def __init__(self, server, root):
        super().__init__(server)
        self.root = root

    def _do(self, what, path):
        try:
            return what(f"{self.root.path}{self.canonicalize(path)}")
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno)

    def list_folder(self, path):
        if path in self.root.closed:
            return paramiko.SFTPServer.convert_errno(errno.EACCES)
        return self._do(lambda real: [paramiko.SFTPAttributes.from_stat(os.lstat(f"{real}/{name}"), name) for name in os.listdir(real)], path)

    def stat(self, path):
        return self._do(lambda real: paramiko.SFTPAttributes.from_stat(os.stat(real)), path)

    lstat = stat

    def open(self, path, flags, attr):
        self.root.opened.append(path)
        if path in self.root.closed:
            return paramiko.SFTPServer.convert_errno(errno.EACCES)
        found = self._do(lambda real: open(real, "rb"), path)
        if isinstance(found, int):
            return found
        handle = paramiko.SFTPHandle(flags)
        handle.readfile = found
        return handle


class Door(paramiko.ServerInterface):
    def __init__(self, root):
        self.root = root

    def get_allowed_auths(self, username):
        return self.root.ways

    def check_auth_password(self, username, password):
        self.root.tried.append(password)
        good = "password" in self.root.ways and (username, password) == ("ana", "right")
        return paramiko.AUTH_SUCCESSFUL if good else paramiko.AUTH_FAILED

    def check_auth_publickey(self, username, key):
        return paramiko.AUTH_SUCCESSFUL if "publickey" in self.root.ways and key == OWN_KEY else paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED


class Site:
    def __init__(self, path: Path):
        self.path, self.closed, self.opened, self.tried = path, set(), [], []
        self.ways, self.keys, self.lines = "password,publickey", HOST_KEYS, []
        self.asked = None

    def connect(self, address, timeout):
        self.asked = address
        ours, theirs = socket.socketpair()
        transport = paramiko.Transport(theirs)
        for key in self.keys:
            transport.add_server_key(key)
        transport.set_subsystem_handler("sftp", paramiko.SFTPServer, Files, self)
        threading.Thread(target=self._serve, args=[transport], daemon=True).start()
        self.lines.append(transport)
        return ours

    def _serve(self, transport):
        try:
            transport.start_server(server=Door(self))
        except (paramiko.SSHException, EOFError):
            pass  # whoever came left again

    def server(self, secret="right", host_key="", ip="93.184.215.14", allowed=False, step=STEP):
        return Server(step["address"], step["user"], secret, host_key, allowed, lambda host, port: [ip], self.connect)

    def write(self, name, content=b"%PDF x", at=1_700_000_000):
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        os.utime(path, (at, at))


@pytest.fixture
def site(tmp_path):
    found = Site(tmp_path / "there")
    found.write("reports/2026/budget.pdf", b"%PDF budget")
    found.write("reports/plan #1.docx", b"PK plan")
    found.write("reports/.hidden.pdf")
    found.write("reports/table.xlsx")
    found.write("other/secret.pdf")
    os.symlink("..", tmp_path / "there/reports/up")
    os.symlink("nowhere", tmp_path / "there/reports/lost.pdf")
    yield found
    for line in found.lines:
        line.close()


@pytest.fixture
def out(tmp_path):
    (tmp_path / "out").mkdir()
    return tmp_path / "out"


def run(site, out, known=None, step=STEP, **given):
    for one in out.iterdir():
        one.unlink()
    drawn = simple([{key: value for key, value in step.items() if key != "id"}])
    return Collector({"flow": check(drawn), "known": known or {}}, out, Fetcher(httpx.MockTransport(lambda request: None)),
                     lambda step: site.server(step=step, **given)).run()


BUDGET, PLAN = "sftp://files.example/reports/2026/budget.pdf", "sftp://files.example/reports/plan%20%231.docx"


def test_a_folder_is_collected_with_what_is_below_it(site, out):
    found = run(site, out)
    assert {address: one["name"] for address, one in found["files"].items()} == {
        BUDGET: "files.example/2026/budget.pdf", PLAN: "files.example/plan #1.docx"}
    assert (out / found["files"][BUDGET]["file"]).read_bytes() == b"%PDF budget"
    assert found["files"][BUDGET]["modified"] == "Tue, 14 Nov 2023 22:13:20 GMT"
    assert found["whole"] and not found["failed"] and found["left_out"] == {".xlsx": 1}
    assert found["host_keys"]["source-0"].split()[1].startswith("SHA256:") and len(site.lines) == 1
    assert site.asked == ("93.184.215.14", 22)


def test_only_what_is_new_or_changed_is_fetched(site, out):
    known = run(site, out)["files"]
    site.opened.clear()
    site.write("reports/2026/budget.pdf", b"%PDF new!!!", 1_800_000_000)
    site.write("reports/new.pdf")
    os.unlink(site.path / "reports/plan #1.docx")
    found = run(site, out, known)
    assert sorted(site.opened) == ["/reports/2026/budget.pdf", "/reports/new.pdf"]
    assert set(found["files"]) == {BUDGET, "sftp://files.example/reports/new.pdf"} and found["whole"]
    assert run(site, out, found["files"])["files"][BUDGET]["file"] is None


def test_it_signs_in_with_a_key(site, out):
    site.ways = "publickey"
    assert len(run(site, out, secret=text_of(OWN_KEY))["files"]) == 2
    for secret, why in (("right", "wants a key"), (text_of(HOST_KEYS[0]), "does not accept"), ("-----BEGIN X-----", "cannot be read")):
        found = run(site, out, secret=secret)
        assert not found["files"] and not found["whole"] and why in found["failed"]["sftp://files.example/reports"]


def test_a_wrong_password(site, out):
    assert "does not accept this user name and password" in run(site, out, secret="wrong")["failed"]["sftp://files.example/reports"]


def test_another_server_does_not_get_the_password(site, out):
    seen = run(site, out)["host_keys"]["source-0"]
    site.keys = [paramiko.RSAKey.generate(2048), HOST_KEYS[1]]  # it goes on with the one that is known, whatever others there are
    if seen.startswith("ecdsa"):
        assert run(site, out, host_key=seen)["files"]
    site.keys, site.tried = [paramiko.ECDSAKey.generate()], []
    found = run(site, out, host_key=seen)
    assert "is not the server that it was before" in found["failed"]["sftp://files.example/reports"] and not site.tried


@pytest.mark.parametrize("which", [0, 1])
def test_the_key_that_is_known_is_asked_for(site, which):
    site.keys = [HOST_KEYS[which]]
    with site.server() as server:
        known = server.host_key
    site.keys = HOST_KEYS
    with site.server(host_key=known) as server:
        assert server.host_key == known


@pytest.mark.parametrize("ip, allowed, good", [
    ("192.168.1.9", False, False), ("192.168.1.9", True, True), ("127.0.0.1", True, False), ("169.254.169.254", True, False), ("0.0.0.0", True, False),
    ("::1", True, False), ("fd00::9", True, True), ("93.184.215.14", False, True)])
def test_a_private_network_is_only_for_servers_that_are_allowed(site, ip, allowed, good):
    if good:
        with site.server(ip=ip, allowed=allowed):
            assert site.asked[0] == ip
    else:
        with pytest.raises(Refused, match="private network"), site.server(ip=ip, allowed=allowed):
            pass
        assert site.asked is None
    assert near("10.0.0.1") and not near("8.8.8.8")


def test_what_cannot_be_read_makes_the_run_incomplete(site, out, monkeypatch):
    site.closed = {"/reports/2026"}
    found = run(site, out)
    assert set(found["files"]) == {PLAN} and not found["whole"] and "may not read" in found["failed"]["sftp://files.example/reports/2026"]
    site.closed = {"/reports/plan #1.docx"}
    found = run(site, out)
    assert set(found["files"]) == {BUDGET} and "may not read" in found["failed"][PLAN]
    site.closed = set()
    monkeypatch.setattr(collect, "MAX_FILE", 8)
    found = run(site, out)
    assert set(found["files"]) == {PLAN} and "larger than" in found["failed"][BUDGET] and not (out / "part").exists()
    found = run(site, out, step=STEP | {"folder": "/nowhere"})
    assert "cannot be read: It is not there" in found["failed"]["sftp://files.example/nowhere"] and not found["whole"]


def test_a_file_that_someone_is_still_writing_waits(site, out, monkeypatch):
    fetch = Server.fetch
    monkeypatch.setattr(Server, "fetch", lambda self, file, *more: fetch(self, file._replace(modified=file.modified - 5), *more))
    found = run(site, out)
    assert not found["files"] and "still writing" in found["failed"][BUDGET] and not found["whole"]


def test_steps_on_the_way_save_the_fetching(site, out):
    drawn = {"steps": [{"id": "s", "kind": "asked"}, STEP, {"id": "k", "kind": "keep", "words": "2026"}, {"id": "z", "kind": "storage"}],
             "lines": [{"from": a, "to": b} for a, b in (("s", "source-0"), ("source-0", "k"), ("k", "z"))]}
    found = Collector({"flow": check(drawn)}, out, Fetcher(httpx.MockTransport(lambda request: None)), lambda step: site.server()).run()
    assert set(found["files"]) == {BUDGET} and found["filtered"] == 1 and site.opened == ["/reports/2026/budget.pdf"]


def test_a_look_fetches_nothing(site, out):
    drawn = check(simple([{key: value for key, value in STEP.items() if key != "id"}]))
    found = look({"flow": drawn}, out, Fetcher(httpx.MockTransport(lambda request: None)), lambda step: site.server())
    assert found["count"] == 2 and found["kinds"] == {".pdf": 1, ".docx": 1} and not found["more"] and not site.opened
    assert {one["name"]: one["saved"] for one in found["first"]} == {
        "budget.pdf": "files.example/2026/budget.pdf", "plan #1.docx": "files.example/plan #1.docx"}
    found = look({"flow": drawn}, out, Fetcher(httpx.MockTransport(lambda request: None)), lambda step: site.server("wrong"))
    assert found["count"] == 0 and "does not accept" in found["failed"]["sftp://files.example/reports"]


def test_a_large_file_comes_whole(site, out):
    content = os.urandom(5_000_000)
    site.write("reports/large.pdf", content)
    found = run(site, out)["files"]["sftp://files.example/reports/large.pdf"]
    assert (out / found["file"]).read_bytes() == content
