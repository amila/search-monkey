"""The one place for passwords and keys with which we reach other services: model providers, document stores, webhooks.

The database keeps only a name for each. The password itself is in a vault, which is OpenBao, unless there is another
class with the methods of Vault. Nothing outside this file knows which one it is.

A name is never used twice: a password that changes gets a new one. So what was read once stays right.
"""

import json
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path
from typing import Protocol

import httpx
from cryptography.fernet import Fernet, InvalidToken

from .db import Database

MARK = b"kept:"  # what the database has instead of a password begins with this
PLACES = (  # table, column, and what names the row
    ("providers", "key", "name"), ("stores", "secret", "name"), ("write_keys", "secret", "store"), ("webhooks", "url", "name"),
    ("services", "secret", "name"), ("directories", "secret", "name"), ("add_ons", "secret", "name"),
)
SETTLED = 600  # seconds after which a password that nothing uses is not one that is just being saved
ROUND = 30  # seconds between looks at the vault
AWAY = "Saved passwords can't be reached right now. This usually passes by itself, so try again in a minute."
FOR_ADMINS = ("Saved passwords can't be reached right now, so monkeys may not be able to answer. This usually passes by itself. "
              "If it does not, whoever runs the server can start Search Monkey again with ./monkey up, "
              "and see the reason with ./monkey logs vault.")


class VaultError(Exception):
    """The vault does not give or take anything now. Says so in words for people, and in why for whoever runs it."""

    def __init__(self, message: str, why: str = ""):
        super().__init__(message)
        self.why = why


class Vault(Protocol):
    """What Search Monkey needs of a vault. All may raise VaultError."""

    def save(self, name: str, text: str) -> None: ...

    def read(self, name: str) -> str | None:
        """None: there is nothing of this name."""

    def delete(self, name: str) -> None:
        """Also when there is nothing of this name."""

    def check(self) -> None:
        """Whether it can be used at all."""


class OpenBao:
    """https://openbao.org, as deploy/vault/openbao.hcl sets it up."""

    def __init__(self, url: str, password: str, http: httpx.Client | None = None):
        self._url, self._password = url.rstrip("/"), password
        self._http = http or httpx.Client(timeout=5, trust_env=False)
        self._token = ""

    def __repr__(self) -> str:
        return f"OpenBao({self._url!r})"

    def _ask(self, method: str, path: str, token: str = "", body: dict | None = None) -> httpx.Response:
        try:
            return self._http.request(method, f"{self._url}/v1/{path}", json=body,
                                      headers={"X-Vault-Token": token} if token else {})
        except httpx.HTTPError as exc:
            raise VaultError(AWAY, f"it does not answer ({type(exc).__name__})") from None

    def _sign_in(self) -> str:
        reply = self._ask("POST", "auth/approle/login", body={"role_id": "control", "secret_id": self._password})
        self._refuse(reply, "sign in")
        self._token = reply.json()["auth"]["client_token"]
        return self._token

    @staticmethod
    def _refuse(reply: httpx.Response, what: str) -> None:
        if not reply.is_success:
            raise VaultError(AWAY, f"{what}: status {reply.status_code}")

    def _do(self, method: str, name: str, body: dict | None = None) -> httpx.Response:
        used = self._token or self._sign_in()
        reply = self._ask(method, f"passwords/{name}", used, body)
        if reply.status_code == 403:  # it lasts for an hour, and not past a new start of the vault's data
            reply = self._ask(method, f"passwords/{name}", self._sign_in(), body)
        return reply

    def save(self, name: str, text: str) -> None:
        self._refuse(self._do("POST", name, {"value": text}), "save")

    def read(self, name: str) -> str | None:
        reply = self._do("GET", name)
        if reply.status_code == 404:
            return None
        self._refuse(reply, "read")
        return reply.json()["data"]["value"]

    def delete(self, name: str) -> None:
        self._refuse(self._do("DELETE", name), "delete")

    def check(self) -> None:
        self._token or self._sign_in()
        self._refuse(self._ask("GET", "sys/health"), "health")  # this one it does not write in its log


class SealedFile:
    """A file that the master key encrypts, for Search Monkey on one's own computer. See desktop.py for that key."""

    def __init__(self, path: Path, box: Fernet):
        self._path, self._box = path, box
        self._lock = threading.Lock()

    def _all(self) -> dict[str, str]:
        try:
            return json.loads(self._box.decrypt(self._path.read_bytes()))
        except FileNotFoundError:
            return {}
        except (OSError, InvalidToken, ValueError) as exc:
            raise VaultError(AWAY, f"{self._path} cannot be read ({type(exc).__name__})") from None

    def _write(self, kept: dict[str, str]) -> None:
        new = self._path.with_name(f"{self._path.name}.new")
        try:
            new.unlink(missing_ok=True)
            with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
                file.write(self._box.encrypt(json.dumps(kept).encode()))
                file.flush()
                os.fsync(file.fileno())
            new.replace(self._path)
        except OSError as exc:
            raise VaultError(AWAY, f"{self._path} cannot be written ({exc.strerror})") from None

    def save(self, name: str, text: str) -> None:
        with self._lock:
            self._write(self._all() | {name: text})

    def read(self, name: str) -> str | None:
        return self._all().get(name)

    def delete(self, name: str) -> None:
        with self._lock:
            kept = self._all()
            if kept.pop(name, None) is not None:
                self._write(kept)

    def check(self) -> None:
        self._all()


class Remembered:
    """A vault whose answers are kept in memory, so that monkeys go on answering while it is away for a moment."""

    def __init__(self, vault: Vault):
        self._vault = vault
        self._known: dict[str, str] = {}

    def save(self, name: str, text: str) -> None:
        self._vault.save(name, text)
        self._known[name] = text

    def read(self, name: str) -> str | None:
        if name not in self._known:
            if (found := self._vault.read(name)) is None:
                return None
            self._known[name] = found
        return self._known[name]

    def delete(self, name: str) -> None:
        self._known.pop(name, None)
        self._vault.delete(name)

    def check(self) -> None:
        self._vault.check()


class Passwords:
    """What the rest of the control plane uses. "Held" is what the database has: bytes, or None for no password."""

    def __init__(self, vault: Vault, db: Database, box: Fernet):
        self._vault, self._db, self._box = vault, db, box

    def keep(self, text: str) -> bytes:
        """What to write in the database for it. After writing, call forget() with what was there before."""
        name = secrets.token_hex(16)
        # Noted first, so that it does not stay in the vault for ever if the database never gets it.
        self._db.write("INSERT INTO loose VALUES (?, ?)", name, time.time())
        self._vault.save(name, text)
        return MARK + name.encode()

    def open(self, held: bytes | None) -> str:
        """Empty if there is none. Raises VaultError."""
        if not held:
            return ""
        if not held.startswith(MARK):  # from before there was a vault; move_in() has not come to it yet
            return self._box.decrypt(held).decode()
        found = self._vault.read(_name(held))
        if found is None:
            raise VaultError("A saved password is no longer there. An administrator can enter it again, where it was entered before.")
        return found

    def forget(self, held: bytes | None) -> None:
        """Never fails: what cannot be deleted now is deleted later. Not while the database still uses it."""
        if not held or not held.startswith(MARK):
            return
        name = _name(held)
        self._db.write("INSERT INTO loose VALUES (?, 0) ON CONFLICT (name) DO UPDATE SET since = 0", name)
        try:
            self._drop(name)
        except VaultError:
            pass

    def _drop(self, name: str) -> None:
        held = MARK + name.encode()
        if not any(self._db.row(f"SELECT 1 AS used FROM {table} WHERE {column} = ?", held) for table, column, _ in PLACES):
            self._vault.delete(name)
        self._db.write("DELETE FROM loose WHERE name = ?", name)

    def clear(self) -> None:
        """Deletes what nothing uses any more."""
        for row in self._db.rows("SELECT name FROM loose WHERE since < ?", time.time() - SETTLED):
            self._drop(row["name"])

    def move_in(self) -> int:
        """Brings passwords that an earlier version encrypted in the database into the vault. How many."""
        moved = 0
        for table, column, key in PLACES:
            for row in self._db.rows(f"SELECT {key} AS id, {column} AS held FROM {table} WHERE {column} IS NOT NULL"):
                if row["held"].startswith(MARK):
                    continue
                try:
                    text = self._box.decrypt(row["held"]).decode()
                except InvalidToken:
                    print(f"  {table} {row['id']}: its password was encrypted with another master key", file=sys.stderr, flush=True)
                    continue
                held = self.keep(text)
                if self.open(held) != text:
                    raise VaultError(AWAY, "it gave back something else than was saved")
                # Unless someone changed it in the meantime.
                if self._db.write(f"UPDATE {table} SET {column} = ? WHERE {key} = ? AND {column} = ?", held, row["id"], row["held"]):
                    moved += 1
                else:
                    self.forget(held)
        if moved:
            self._db.log("control plane", "move passwords to the vault", detail=str(moved))
        return moved


def _name(held: bytes) -> str:
    name = held.removeprefix(MARK).decode()
    if not re.fullmatch(r"[0-9a-f]{32}", name):
        raise ValueError("not a name in the vault")
    return name


class Caretaker:
    """Looks after the vault in the background: whether it is there, what has to move in, and what can go."""

    def __init__(self, vault: Vault, passwords: Passwords):
        self._vault, self._passwords = vault, passwords
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self.run, name="passwords", daemon=True)
        self._missed = 0
        self._moved_in = False

    @property
    def problem(self) -> str:
        """What administrators should know. One miss is not worth a word: it may just be starting."""
        return FOR_ADMINS if self._missed > 1 else ""

    def look(self) -> bool:
        try:
            self._vault.check()
            if not self._moved_in:
                self._passwords.move_in()
                self._moved_in = True
            self._passwords.clear()
        except VaultError as exc:
            self._missed += 1
            if self._missed == 2:
                print(f"  vault: {exc.why}", file=sys.stderr, flush=True)
            return False
        if self._missed > 1:
            print("  vault: it answers", file=sys.stderr, flush=True)
        self._missed = 0
        return True

    def run(self) -> None:
        while True:
            try:
                good = self.look()
            except Exception as exc:  # tried again at the next round
                print(f"  passwords: {type(exc).__name__}", file=sys.stderr, flush=True)
                good = False
            if self._stopping.wait(ROUND if good or self._missed > 5 else 3):
                return

    def begin(self) -> None:
        self._thread.start()

    def end(self) -> None:
        self._stopping.set()
        self._thread.join(timeout=10)
