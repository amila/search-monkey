"""The layer over Unstructured Ingest, with the library itself. It is only in the image of connectors:

    python -m pip install -r deploy/connectors/requirements.txt
"""

import base64
import errno
import json
import os
import socket
import threading

import pytest

pytest.importorskip("unstructured_ingest")
paramiko = pytest.importorskip("paramiko")

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

from search_monkey_connectors import layer, library, services  # noqa: E402
from search_monkey_connectors.layer import Service  # noqa: E402
from search_monkey_connectors.reach import Refused  # noqa: E402


def key_text(passphrase=None):
    how = serialization.BestAvailableEncryption(passphrase) if passphrase else serialization.NoEncryption()
    return rsa.generate_private_key(65537, 2048).private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, how).decode()


def test_library_json_is_of_the_library_that_is_installed():
    assert library.described() == services.LIBRARY


GOOGLE = {"type": "service_account", "project_id": "p", "private_key_id": "1", "client_email": "a@p.iam.gserviceaccount.com", "client_id": "1",
          "token_uri": "https://oauth2.googleapis.com/token"}
FILLED = {"site": "https://x.sharepoint.com/sites/F", "url": "https://x.atlassian.net/wiki", "email": "a@b.example", "drive": "1AbCdEfGhIjKlMn", "bucket": "abc",
          "host": "h.example", "container": "abc", "channels": "C0123ABCD", "kinds": "Case", "subdomain": "abc", "projects": "HR",
          "connection": "DefaultEndpointsProtocol=https;AccountName=abc;AccountKey=YWJj;EndpointSuffix=core.windows.net"}


@pytest.mark.parametrize("kind", list(services.SERVICES))
def test_the_library_takes_what_people_are_asked_for(kind, tmp_path, monkeypatch):
    """Without a network: up to where the library would sign in."""
    import unstructured_ingest.processes.connectors  # noqa: F401  fills the registry
    from unstructured_ingest.processes.connector_registry import source_registry

    monkeypatch.setattr(source_registry[kind].indexer, "precheck", lambda self: None)
    monkeypatch.setattr(layer, "_host_key", lambda told: base64.b64encode(paramiko.RSAKey.generate(2048).asbytes()).decode())
    fields = services.SERVICES[kind]["fields"]
    given = {one["name"]: FILLED.get(one["name"], one.get("usual") or ("" if one.get("free") else "abc")) for one in fields}
    given |= {"github": {"url": "https://github.com/a/b"}, "gitlab": {"url": "https://gitlab.com/a/b"}, "discord": {"channels": "1" * 18}}.get(kind, {})
    if "account" in given:
        given["account"] = json.dumps(GOOGLE | {"private_key": key_text()})
    if kind == "box":
        app = {"clientID": "a", "clientSecret": "b", "appAuth": {"publicKeyID": "k", "privateKey": key_text(b"x"), "passphrase": "x"}}
        given["config"] = json.dumps({"boxAppSettings": app, "enterpriseID": "1"})
    settings, secret = services.check(kind, given)
    Service(kind, settings | secret, tmp_path / "room")


# --- an SFTP server on this machine


CLOSED = set()


class Files(paramiko.SFTPServerInterface):
    def __init__(self, server, root):
        super().__init__(server)
        self.root = root

    def _do(self, what, path):
        try:
            return what(f"{self.root}{self.canonicalize(path)}")
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno)

    def list_folder(self, path):
        if path.strip("/") in CLOSED:
            return paramiko.SFTPServer.convert_errno(errno.EACCES)
        return self._do(lambda real: [paramiko.SFTPAttributes.from_stat(os.stat(f"{real}/{name}"), name) for name in sorted(os.listdir(real))], path)

    def stat(self, path):
        return self._do(lambda real: paramiko.SFTPAttributes.from_stat(os.stat(real)), path)

    lstat = stat

    def open(self, path, flags, attr):
        if path.strip("/") in CLOSED:
            return paramiko.SFTPServer.convert_errno(errno.EACCES)
        found = self._do(lambda real: open(real, "rb"), path)
        if isinstance(found, int):
            return found
        handle = paramiko.SFTPHandle(flags)
        handle.readfile = found
        return handle


class Door(paramiko.ServerInterface):
    def get_allowed_auths(self, username):
        return "password"

    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL if (username, password) == ("ana", "right") else paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "there"
    for name in ("docs/2026/plan #1.pdf", "docs/v1.2/notes.md", "docs/closed.pdf", "other.pdf"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"%PDF x")
        os.utime(root / name, (1_700_000_000, 1_700_000_000))
    key, lines, door = paramiko.RSAKey.generate(2048), [], socket.create_server(("127.0.0.1", 0))

    def answer(line):
        transport = paramiko.Transport(line)
        transport.add_server_key(key)
        transport.set_subsystem_handler("sftp", paramiko.SFTPServer, Files, root)
        lines.append(transport)
        try:
            transport.start_server(server=Door())
        except (paramiko.SSHException, EOFError):
            pass  # whoever came left again

    def serve():
        while True:
            try:
                line, _ = door.accept()
            except OSError:
                return
            threading.Thread(target=answer, args=(line,), daemon=True).start()

    CLOSED.clear()
    threading.Thread(target=serve, daemon=True).start()
    yield {"host": "127.0.0.1", "port": str(door.getsockname()[1]), "user": "ana", "password": "right", "folder": "docs"}
    door.shutdown(socket.SHUT_RDWR)
    door.close()
    for one in lines:
        one.close()


def test_documents_of_a_server(server, tmp_path):
    room = tmp_path / "room"
    opened = Service("sftp", server, room)
    found = {one.path: one for one in opened.entries()}
    assert set(found) == {"2026/plan #1.pdf", "v1.2/notes.md", "closed.pdf"}
    one = found["2026/plan #1.pdf"]
    assert (one.size, one.modified, one.url) == (6, "Tue, 14 Nov 2023 22:13:20 GMT", "") and one.mark
    [(name, file)] = opened.get(one)
    assert name == one.path and file.read_bytes() == b"%PDF x"
    CLOSED.add("docs/closed.pdf")
    with pytest.raises(Refused, match="did not accept"):
        opened.get(found["closed.pdf"])
    CLOSED.clear()
    opened.clear()
    assert not room.exists()
    assert [one.path for one in Service("sftp", server, room, "v1.2", opened.host_key).entries()] == ["notes.md"]


def test_a_document_is_found_again_from_what_was_written_of_it(server, tmp_path):
    """By another container than the one that made the list."""
    first = Service("sftp", server, tmp_path / "one")
    written = {one.path: first.written(one) for one in first.entries()}
    second = Service("sftp", server, tmp_path / "two", host_key=first.host_key)
    entry = second.again(written["2026/plan #1.pdf"])
    [(name, file)] = second.get(entry)
    assert name == entry.path == "2026/plan #1.pdf" and file.read_bytes() == b"%PDF x" and entry.mark
    assert "right" not in "".join(written.values())


def test_a_folder_that_cannot_be_listed_is_not_taken_for_empty(server, tmp_path):
    opened, found = Service("sftp", server, tmp_path / "room"), []
    CLOSED.add("docs/v1.2")
    with pytest.raises(Refused, match="did not show everything") as why:
        for one in opened.entries():
            found.append(one.path)
    assert sorted(found) == ["2026/plan #1.pdf", "closed.pdf"] and not why.value.gone
    CLOSED.clear()
    assert len(list(opened.entries())) == 3


def test_what_the_library_only_writes_in_its_log_is_noticed(server, tmp_path, monkeypatch):
    from unstructured_ingest.logger import logger

    opened = Service("sftp", server, tmp_path / "room")
    monkeypatch.setattr(opened._indexer, "run", lambda: iter([logger.error("page 7 of a notebook")][:0]))
    with pytest.raises(Refused, match="did not show everything"):
        list(opened.entries())


def test_why_it_failed_is_said_without_what_is_secret(server, tmp_path):
    for change, more, said in (({"password": "wrong-one"}, {}, "did not accept the key or password"), ({"folder": "nowhere"}, {}, "no such folder"),
                               ({"host": "nowhere.invalid"}, {}, "no server of that name"), ({"port": "1"}, {}, "cannot be reached"),
                               ({}, {"host_key": base64.b64encode(paramiko.RSAKey.generate(2048).asbytes()).decode()}, "another one than before")):
        with pytest.raises(Refused, match=said) as found:
            Service("sftp", server | change, tmp_path / "room", **more)
        assert "wrong-one" not in str(found.value) and found.value.__suppress_context__


def test_a_server_in_a_private_network_is_held_back(server, tmp_path):
    guard = type("Guard", (), {"held_back": 0})()

    def held(told):
        guard.held_back += 1
        raise PermissionError

    with pytest.MonkeyPatch.context() as patch, pytest.raises(Refused, match="private network"):
        patch.setattr(layer, "_host_key", held)
        Service("sftp", server, tmp_path / "room", guard=guard)


def test_what_takes_too_long_ends(server, tmp_path, monkeypatch):
    opened = Service("sftp", server, tmp_path / "room")
    entry = next(opened.entries())
    monkeypatch.setattr(layer, "STEP_SECONDS", 0.2)

    def stuck(**given):
        while True:
            try:
                threading.Event().wait(5)
            except Exception:  # as a library that tries again
                pass

    monkeypatch.setattr(opened._downloader, "run", stuck)
    monkeypatch.setattr(opened._downloader, "is_async", lambda: False)
    with pytest.raises(Refused, match="in time"):
        opened.get(entry)


def test_a_misspelled_library_is_not_the_usual_one():
    def drive(name):
        return type("Drive", (), {"name": name})()

    class Site:
        drives = property(lambda self: self)
        sites = property(lambda self: self)

        def get(self):
            return self

        def execute_query(self):
            return self

        def get_by_url(self, url):
            return self

        def __iter__(self):
            return iter([drive("Documents"), drive("Contracts")])

    def connection(name):
        return type("Connection", (), {"library": name, "site": "x", "get_client": lambda self: Site()})()

    layer._library_is_there(connection("Contracts"))
    with pytest.raises(Refused, match="called Contract. It has: Documents, Contracts"):
        layer._library_is_there(connection("Contract"))


def test_a_path_that_leads_out_is_left_out():
    assert layer._plain_path("/a//./b.pdf") == "a/b.pdf" and layer._plain_path("a/../../b") == ""
