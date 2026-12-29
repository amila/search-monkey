"""Passwords of the servers that connectors collect from: where they are, who gets them, and when they are gone."""

import json
import stat

import pytest
from control_fakes import Plane
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from test_bucket import GOOGLE
from test_connector_owners import client, plane as with_accounts, s3  # noqa: F401
from test_connectors import finish, folder

from search_monkey_connectors.flow import simple

SERVER = {"kind": "sftp", "address": "files.example", "user": "ana", "folder": "/reports"}
WORD = "a-very-secret-word"
FIRST, OTHER = (f"ssh-ed25519 SHA256:{letter * 43}" for letter in "ab")


def key(passphrase=None, form=serialization.PrivateFormat.OpenSSH):
    how = serialization.BestAvailableEncryption(passphrase) if passphrase else serialization.NoEncryption()
    return ed25519.Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, form, how).decode()


def flow(**change):
    return {"flow": simple([SERVER | change])}


def new(word=WORD, **change):
    return flow(**change) | {"passwords": {"source-0": word}}


@pytest.fixture
def plane(tmp_path):
    return Plane(tmp_path)


@pytest.fixture
def operator(plane):
    return plane.client("operator")


@pytest.fixture
def made(plane, operator):
    reply = operator.post("/api/connectors", json=new())
    assert reply.status_code == 201, reply.text
    assert reply.json()["title"] == "files.example/reports" and reply.json()["sign_ins"] == {"source-0": "ana@files.example"}
    return reply.json()["name"]


def handed(plane, name):
    path = folder(plane, name) / "job" / "passwords.json"
    if not path.exists():
        return None
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    return json.loads(path.read_text())


def rows(plane):
    return plane.db.rows("SELECT * FROM sign_ins")


def test_it_is_for_one_run_and_goes_nowhere_else(plane, operator, made):
    assert list(plane.vault.kept.values()) == [WORD]
    plane.connectors.tick()
    assert handed(plane, made) == {"source-0": {"secret": WORD, "host_key": ""}}
    assert WORD not in (folder(plane, made) / "job" / "job.json").read_text()
    (folder(plane, made) / "out" / "progress.json").write_text('{"done": 0, "total": null}')  # it has read them
    plane.connectors.tick()
    assert handed(plane, made) is None and plane.connectors.get(made)["state"] == "collecting"
    finish(plane, made, {"a.pdf": b"%PDF a"}, host_keys={"source-0": FIRST})
    operator.post(f"/api/connectors/{made}/collect", json={})
    plane.connectors.tick()
    assert handed(plane, made) == {"source-0": {"secret": WORD, "host_key": FIRST}}
    finish(plane, made, {}, ["a.pdf"], host_keys={"source-0": OTHER})
    assert handed(plane, made) is None and rows(plane)[0]["host_key"] == FIRST  # the first one stays
    for path in ("/api/connectors", "/api/log"):
        assert WORD not in plane.client("admin").get(path).text
    assert WORD.encode() not in b"".join(one.read_bytes() for one in plane.settings.data_dir.rglob("*") if one.is_file())
    assert WORD not in "\n".join(plane.db._conn.iterdump())


def test_a_saved_one_goes_to_no_other_server(plane, operator, made):
    for change in ({"address": "elsewhere.example"}, {"user": "root"}, {"address": "files.example:2222"}):
        reply = operator.put(f"/api/connectors/{made}", json=flow(**change))
        assert reply.status_code == 400 and "Enter the password or key for" in reply.text
        assert operator.post("/api/looks", json=flow(**change) | {"connector": made}).status_code == 400
    assert operator.put(f"/api/connectors/{made}", json=flow(folder="/other")).status_code == 200
    assert list(plane.vault.kept.values()) == [WORD]
    reply = operator.put(f"/api/connectors/{made}", json=new("another", address="elsewhere.example"))
    assert reply.json()["sign_ins"] == {"source-0": "ana@elsewhere.example"}
    assert list(plane.vault.kept.values()) == ["another"]


def test_entering_it_again_lets_a_changed_server_in(plane, operator, made):
    plane.connectors.tick()
    finish(plane, made, {"a.pdf": b"%PDF a"}, host_keys={"source-0": FIRST})
    operator.put(f"/api/connectors/{made}", json={"passwords": {"source-0": WORD}})
    assert rows(plane)[0]["host_key"] == "" and len(plane.vault.kept) == 1
    plane.connectors.tick()
    assert handed(plane, made)["source-0"]["host_key"] == ""


def test_the_key_of_a_server_from_before_a_change_is_not_kept(plane, operator, made):
    plane.connectors.tick()
    operator.put(f"/api/connectors/{made}", json=new(address="elsewhere.example"))
    finish(plane, made, {"a.pdf": b"%PDF a"}, host_keys={"source-0": FIRST, "x": FIRST})
    assert rows(plane)[0]["host_key"] == ""


@pytest.mark.parametrize("found", [None, [], {"source-0": 1}, {"source-0": "x"}, {"source-0": FIRST + "\n"}, {"other": FIRST}])
def test_what_the_container_says_of_a_server_is_not_trusted(plane, made, found):
    plane.connectors.tick()
    finish(plane, made, {"a.pdf": b"%PDF a"}, host_keys=found)
    assert rows(plane)[0]["host_key"] == ""


def test_they_go_with_the_step_and_the_connector(plane, operator, made):
    site = {"flow": simple([{"kind": "website", "address": "town.example"}])}
    operator.put(f"/api/connectors/{made}", json=site)
    assert not rows(plane) and not plane.vault.kept
    operator.put(f"/api/connectors/{made}", json=new())
    assert len(plane.vault.kept) == 1
    operator.delete(f"/api/connectors/{made}")
    plane.connectors.tick()
    assert not rows(plane) and not plane.vault.kept and not folder(plane, made).exists()


@pytest.mark.parametrize("body, why", [
    (flow(), "Enter the password or key for ana@files.example"),
    (new(""), "Enter a password"), (new(5), "Enter a password"), (new("x" * 20_001), "Enter a password"),
    (new("two\nlines"), "cannot be used"), (new(key(b"word")), "passphrase"), (new(key(b"word", serialization.PrivateFormat.PKCS8)), "passphrase"),
    (new("-----BEGIN OPENSSH PRIVATE KEY-----\nabc"), "cannot be read"), (flow() | {"passwords": []}, "ids of steps"),
    (flow() | {"passwords": {"source-0": "x", "other": "y"}}, "ids of steps")])
def test_what_is_refused(plane, operator, body, why):
    for path in ("/api/connectors", "/api/looks"):
        reply = operator.post(path, json=body)
        assert reply.status_code == 400 and why in reply.text
    assert not plane.vault.kept and not plane.driver.at_work


def test_a_key(plane, operator):
    for text in (key(), key(form=serialization.PrivateFormat.PKCS8).replace("\n", "\r\n")):
        name = operator.post("/api/connectors", json=new(f"  {text}  ")).json()["name"]
        plane.connectors.tick()
        assert handed(plane, name)["source-0"]["secret"] == text.replace("\r\n", "\n")


def test_a_vault_that_is_away(plane, operator, made):
    plane.vault.away = True
    assert operator.post("/api/connectors", json=new()).status_code == 503 and len(plane.connectors.all()) == 1
    assert operator.put(f"/api/connectors/{made}", json=new("new")).status_code == 503


def test_a_look_uses_what_was_typed_or_saved(plane, operator, made):
    for body, word in ((new("typed"), "typed"), (flow() | {"connector": made}, WORD), (new("typed") | {"connector": made, "source": "source-0"}, "typed")):
        reply = operator.post("/api/looks", json=body)
        assert reply.status_code == 201, reply.text
        look = reply.json()["id"]
        assert handed(plane, look)["source-0"]["secret"] == word
        (folder(plane, look) / "out" / "result.json").write_text('{"count": 1, "host_keys": {}}')
        assert operator.get(f"/api/looks/{look}").json()["found"]["count"] == 1 and not folder(plane, look).exists()
    assert len(plane.vault.kept) == 1  # a look keeps nothing
    begun = simple([SERVER])
    begun["steps"] = [one for one in begun["steps"] if one["kind"] == "sftp"]
    assert operator.post("/api/looks", json={"flow": begun, "source": "source-0", "connector": made}).status_code == 201


def test_nobody_looks_with_the_password_of_someone_else(with_accounts):  # noqa: F811
    ana, ben = client(with_accounts, "ana"), client(with_accounts, "ben")
    name = ana.post("/api/connectors", json=new()).json()["name"]
    for who, status in ((ana, 201), (ben, 404), (client(with_accounts, "root", "admin"), 403)):
        assert who.post("/api/looks", json=flow() | {"connector": name}).status_code == status
    assert ana.post("/api/looks", json=flow() | {"connector": 5}).status_code == 404


def test_servers_in_the_own_network(plane, operator, made):
    admin = plane.client("admin")
    assert "near_servers" not in operator.get("/api/connectors").json()
    assert operator.put("/api/near-servers", json={"servers": []}).status_code == 403
    plane.connectors.tick()
    assert plane.driver.near is False and json.loads((folder(plane, made) / "job" / "job.json").read_text())["near"] == []
    finish(plane, made, {"a.pdf": b"%PDF a"})
    reply = admin.put("/api/near-servers", json={"servers": ["Files.example", "192.168.1.9:2222", "files.example"]})
    assert reply.json() == {"near_servers": ["192.168.1.9", "files.example"]}
    assert admin.get("/api/connectors").json()["near_servers"] == ["192.168.1.9", "files.example"]
    operator.post(f"/api/connectors/{made}/collect", json={})
    plane.connectors.tick()
    assert plane.driver.near is True and json.loads((folder(plane, made) / "job" / "job.json").read_text())["near"] == ["192.168.1.9", "files.example"]
    for bad in ({}, {"servers": "x"}, {"servers": [""]}, {"servers": ["a b"]}, {"servers": [5]}):
        assert admin.put("/api/near-servers", json=bad).status_code == 400


BUCKET = {"kind": "bucket", "bucket": "reports", "key_id": "AKIA1", "folder": "2026"}


def test_the_key_of_a_bucket(plane, operator):
    drawn = {"flow": simple([BUCKET])}
    for body, why in ((drawn, "Enter the password or key for AKIA1@s3.amazonaws.com"), (drawn | {"passwords": {"source-0": "a b"}}, "Copy it again")):
        reply = operator.post("/api/connectors", json=body)
        assert reply.status_code == 400 and why in reply.text
    made = operator.post("/api/connectors", json=drawn | {"passwords": {"source-0": WORD}}).json()
    assert made["title"] == "reports/2026" and made["sign_ins"] == {"source-0": "AKIA1@s3.amazonaws.com"}
    plane.connectors.tick()
    assert handed(plane, made["name"]) == {"source-0": {"secret": WORD, "host_key": ""}}
    elsewhere = BUCKET | {"service": "other", "address": "https://s3.evil.example"}
    path = f"/api/connectors/{made['name']}"
    assert operator.put(path, json={"flow": simple([elsewhere])}).status_code == 400
    reply = operator.put(path, json={"flow": simple([BUCKET | {"open": True}])})
    assert reply.status_code == 200 and reply.json()["sign_ins"] == {} and not plane.vault.kept
    assert operator.put(path, json={"flow": simple([BUCKET | {"open": True}]), "passwords": {"source-0": WORD}}).status_code == 400


def test_storage_in_the_own_network(plane, operator):
    assert plane.client("admin").put("/api/near-servers", json={"servers": ["https://s3.office.example:9000/"]}).json() == {"near_servers": ["s3.office.example"]}
    step = BUCKET | {"service": "other", "address": "https://s3.office.example:9000"}
    operator.post("/api/connectors", json={"flow": simple([step]), "passwords": {"source-0": WORD}})
    plane.connectors.tick()
    assert plane.driver.near is True


def test_the_key_of_a_drive_goes_to_no_other_folder(plane, operator):
    step = {"kind": "drive", "address": "https://drive.google.com/drive/folders/first-folder", "user": GOOGLE["client_email"]}
    reply = operator.post("/api/connectors", json={"flow": simple([step]), "passwords": {"source-0": json.dumps(GOOGLE)}})
    assert reply.status_code == 201, reply.text
    name = reply.json()["name"]
    assert name == "google-drive" and "PRIVATE KEY" not in operator.get("/api/connectors").text
    other = simple([step | {"address": "https://drive.google.com/drive/folders/other-folder"}])
    reply = operator.put(f"/api/connectors/{name}", json={"flow": other})
    assert reply.status_code == 400 and "Enter the password or key" in reply.json()["error"]
