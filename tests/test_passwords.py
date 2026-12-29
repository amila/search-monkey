"""Passwords for other services: in the vault, and only a name in the database."""

import json

import httpx
import pytest
from control_fakes import FakeVault, Plane
from cryptography.fernet import Fernet

from search_monkey.control.db import Database
from search_monkey.control.passwords import (
    FOR_ADMINS, MARK, Caretaker, OpenBao, Passwords, Remembered, VaultError)
from search_monkey.control.reachable import trouble


@pytest.fixture
def plane(tmp_path):
    return Plane(tmp_path)


BUCKET = {"kind": "s3", "endpoint": "https://s3.example.com", "region": "eu", "bucket": "papers", "key_id": "id", "secret_key": "one"}


def held(plane, table, column):
    return [row[column] for row in plane.db.rows(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL")]


def test_the_database_has_only_names(plane):
    admin = plane.client("admin")
    assert admin.put("/api/providers/claude", json={"kind": "anthropic", "key": "sk-1"}).status_code == 200
    assert admin.put("/api/stores/papers", json=BUCKET | {"write_key_id": "w", "write_secret_key": "two"}).status_code == 200
    assert admin.put("/api/webhooks/chat", json={"url": "https://chat.example.com/hook"}).status_code == 200
    assert sorted(plane.vault.kept.values()) == ["https://chat.example.com/hook", "one", "sk-1", "two"]
    names = [name for place in (("providers", "key"), ("stores", "secret"), ("write_keys", "secret"), ("webhooks", "url"))
             for name in held(plane, *place)]
    assert len(names) == 4 and all(name.startswith(MARK) for name in names)


def test_what_is_replaced_or_deleted_leaves_the_vault(plane):
    admin = plane.client("admin")
    for key in ("sk-1", "sk-2"):
        admin.put("/api/providers/claude", json={"kind": "anthropic", "key": key})
    admin.put("/api/providers/claude", json={"kind": "anthropic", "answer_models": ["m"]})  # without a key: it stays
    admin.put("/api/stores/papers", json=BUCKET)
    same = {name: value for name, value in BUCKET.items() if name != "secret_key"}
    assert admin.put("/api/stores/papers", json=same | {"bucket": "books"}).status_code == 200
    assert admin.put("/api/stores/papers", json=same | {"endpoint": "https://else.example.com"}).status_code == 400
    admin.put("/api/webhooks/chat", json={"url": "https://chat.example.com/1"})
    admin.put("/api/webhooks/chat", json={"url": "https://chat.example.com/2"})
    assert sorted(plane.vault.kept.values()) == ["https://chat.example.com/2", "one", "sk-2"]
    for path in ("providers/claude", "stores/papers", "webhooks/chat"):
        assert admin.delete(f"/api/{path}").status_code == 200
    assert plane.vault.kept == {} and plane.db.rows("SELECT * FROM loose") == []


def test_a_vault_that_is_away(plane):
    admin = plane.client("admin")
    admin.put("/api/providers/claude", json={"kind": "anthropic", "key": "sk-1"})
    before = held(plane, "providers", "key")
    plane.vault.away = True
    refused = admin.put("/api/providers/claude", json={"kind": "anthropic", "key": "sk-2"})
    assert refused.status_code == 503 and "can't be reached" in refused.json()["error"]
    assert held(plane, "providers", "key") == before
    assert admin.post("/api/providers/claude/test").status_code == 503
    # Deleting works, and what is left in the vault goes later.
    assert admin.delete("/api/providers/claude").status_code == 200
    plane.vault.away = False
    assert list(plane.vault.kept.values()) == ["sk-1"]
    Passwords(plane.vault, plane.db, plane.settings.box).clear()
    assert plane.vault.kept == {}


def test_what_is_in_use_or_new_is_not_cleared(plane):
    passwords = Passwords(plane.vault, plane.db, plane.settings.box)
    used, new = passwords.keep("used"), passwords.keep("new")
    plane.db.write("INSERT INTO providers (name, kind, key) VALUES ('a', 'openai', ?)", used)
    plane.db.write("UPDATE loose SET since = 0 WHERE name = ?", used.removeprefix(MARK).decode())
    passwords.clear()
    passwords.forget(used)
    assert passwords.open(used) == "used" and passwords.open(new) == "new"


def test_passwords_from_before_move_in(tmp_path):
    box, vault, db = Fernet(Fernet.generate_key()), FakeVault(), Database(tmp_path / "control.db")
    old = box.encrypt(b"sk-1")
    db.write("INSERT INTO providers (name, kind, key) VALUES ('a', 'openai', ?), ('none', 'ollama', NULL), ('lost', 'openai', ?)",
             old, Fernet(Fernet.generate_key()).encrypt(b"x"))
    db.write("INSERT INTO stores VALUES ('s', 's3', '{}', ?)", box.encrypt(b"two"))
    db.write("INSERT INTO write_keys (store, secret) VALUES ('s', ?)", box.encrypt(b"three"))
    db.write("INSERT INTO webhooks (name, url, host) VALUES ('w', ?, 'h')", box.encrypt(b"four"))
    passwords = Passwords(vault, db, box)
    assert passwords.open(old) == "sk-1"  # until it has moved
    vault.away = True
    caretaker = Caretaker(vault, passwords)
    assert not caretaker.look() and caretaker.problem == ""
    assert not caretaker.look() and caretaker.problem == FOR_ADMINS
    vault.away = False
    assert caretaker.look() and caretaker.problem == ""
    assert sorted(vault.kept.values()) == ["four", "sk-1", "three", "two"]
    assert passwords.open(db.row("SELECT key FROM providers WHERE name = 'a'")["key"]) == "sk-1"
    assert not db.row("SELECT key FROM providers WHERE name = 'lost'")["key"].startswith(MARK)  # another master key: left alone
    assert passwords.move_in() == 0 and len(vault.kept) == 4
    assert db.row("SELECT detail FROM audit WHERE action = 'move passwords to the vault'")["detail"] == "4"


def test_administrators_hear_of_trouble(tmp_path):
    from search_monkey.control import app as control

    plane = Plane(tmp_path)
    caretaker = Caretaker(plane.vault, Passwords(plane.vault, plane.db, plane.settings.box))
    plane.app = control.create_app(plane.settings, plane.db, plane.driver, plane.auth, plane.supervisor, plane.http,
                                   alerts=plane.alerts, connectors=plane.connectors, caretaker=caretaker)
    plane.vault.away = True
    caretaker.look(), caretaker.look()
    assert plane.client("admin").get("/api/me").json()["problem"] == FOR_ADMINS
    assert "problem" not in plane.client("operator").get("/api/me").json()
    assert trouble(plane.vault, 2, lambda seconds: None).startswith(FOR_ADMINS)
    plane.vault.away = False
    caretaker.look()
    assert "problem" not in plane.client("admin").get("/api/me").json()
    assert trouble(plane.vault) == ""


def test_what_was_read_is_remembered():
    behind = FakeVault()
    vault = Remembered(behind)
    vault.save("a", "1")
    behind.kept["b"] = "2"
    assert vault.read("b") == "2" and vault.read("c") is None
    behind.away = True
    assert (vault.read("a"), vault.read("b")) == ("1", "2")
    with pytest.raises(VaultError):
        vault.read("c")
    behind.away = False
    vault.delete("a")
    assert vault.read("a") is None and "a" not in behind.kept


# --- OpenBao

class Bao:
    """As much of its API as we use."""

    def __init__(self):
        self.kept, self.token, self.signed_in, self.status = {}, "", 0, 0

    def __call__(self, request):
        path = request.url.path.removeprefix("/v1/")
        if self.status:
            return httpx.Response(self.status)
        if path == "sys/health":
            return httpx.Response(200, json={})
        if path == "auth/approle/login":
            if json.loads(request.content) != {"role_id": "control", "secret_id": "pass"}:
                return httpx.Response(400)
            self.signed_in += 1
            self.token = f"t{self.signed_in}"
            return httpx.Response(200, json={"auth": {"client_token": self.token}})
        if request.headers.get("x-vault-token") != self.token:
            return httpx.Response(403)
        name = path.removeprefix("passwords/")
        if request.method == "POST":
            self.kept[name] = json.loads(request.content)
        elif request.method == "DELETE":
            self.kept.pop(name, None)
        elif name in self.kept:
            return httpx.Response(200, json={"data": self.kept[name]})
        else:
            return httpx.Response(404)
        return httpx.Response(204)


def openbao(bao, password="pass"):
    return OpenBao("http://vault:8200/", password, httpx.Client(transport=httpx.MockTransport(bao)))


def test_openbao():
    bao = Bao()
    vault = openbao(bao)
    vault.check()
    vault.save("a", "sécret")
    assert vault.read("a") == "sécret" and vault.read("b") is None and bao.signed_in == 1
    bao.token = "ended"
    assert vault.read("a") == "sécret" and bao.signed_in == 2  # it signs in again by itself
    vault.delete("a")
    assert bao.kept == {}
    bao.status = 503  # locked
    for work in (vault.check, lambda: vault.save("a", "sécret"), lambda: vault.read("a"), lambda: vault.delete("a")):
        with pytest.raises(VaultError) as failed:
            work()
        assert "status 503" in failed.value.why and "sécret" not in failed.value.why
    with pytest.raises(VaultError) as failed:
        openbao(Bao(), "wrong").check()
    assert "wrong" not in failed.value.why and "pass" not in repr(vault)
