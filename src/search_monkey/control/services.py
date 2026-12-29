"""Services that connectors collect documents from, such as SharePoint, Slack or an SFTP server. An administrator adds each once,
with its key, and chooses whose connectors may use it.

What there is, and what each wants to know, is in search_monkey_connectors/services.py. Its passwords and keys are one text in the
vault. They leave it only for the container of a connector that uses the service, and for no agent.
"""

import json
import re

from search_monkey_connectors import services as known

from .passwords import Passwords
from .stores import names_of


class Services:
    def __init__(self, passwords: Passwords, db):
        self._passwords, self._db = passwords, db

    def names(self) -> list[str]:
        return [row["name"] for row in self._db.rows("SELECT name FROM services ORDER BY name")]

    def all(self) -> list[dict]:
        """Without secrets."""
        return [self._shown(row) for row in self._db.rows("SELECT * FROM services ORDER BY name")]

    def get(self, name: str) -> dict | None:
        row = self._row(name)
        return row and self._shown(row)

    def _row(self, name: str) -> dict | None:
        return self._db.row("SELECT * FROM services WHERE name = ?", name)

    @staticmethod
    def _shown(row: dict) -> dict:
        settings, one = json.loads(row["settings"]), known.about(row["kind"])
        return {"name": row["name"], "kind": row["kind"], "title": one["title"], "where": known.where(row["kind"], settings), "settings": settings,
                "near": bool(row["near"]), "groups": None if row["groups"] is None else json.loads(row["groups"]),
                "folders": bool(one.get("inside")) or one["group"] == "files", "tried": bool(one.get("tried"))}

    def usable(self, groups=None) -> list[dict]:
        """Those whose documents connectors of these groups may collect; None: of anyone."""
        return [one for one in self.all() if groups is None or one["groups"] is None or not set(groups).isdisjoint(one["groups"])]

    @staticmethod
    def _parts(given: dict) -> tuple[dict, str, bool, list[str] | None]:
        """The answers alone, then the kind, whether it is near, and whose it is. Raises ValueError."""
        given = dict(given)
        kind, near, groups = given.pop("kind", None), given.pop("near", False), given.pop("groups", None)
        if type(near) is not bool:
            raise ValueError("near must be true or false")
        return given, kind, near, None if groups is None else names_of(groups, "groups")

    def not_saved(self, given: dict) -> tuple[dict, dict]:
        """One to try before it is added: what goes in a job, and apart from that its passwords. Raises ValueError."""
        given, kind, near, _ = self._parts(given)
        settings, secret = known.check(kind, given, near)
        return {"kind": kind, "given": settings, "near": near and bool(known.hosts(kind, settings)), "host_key": ""}, secret

    def set(self, name: str, given: dict) -> dict:
        """Raises ValueError and VaultError. Without a secret in it, the present one stays, unless it would go elsewhere."""
        given, kind, near, groups = self._parts(given)
        before = self._row(name)
        if before and before["kind"] != kind:
            raise ValueError("Its kind cannot be changed. Delete it, or choose another name.")
        settings, secret = known.check(kind, given, near, held=before is not None)
        if not known.hosts(kind, settings):
            near = False
        held, host_key = before and before["secret"], before["host_key"] if before else ""
        if secret:
            held, host_key = self._passwords.keep(json.dumps(secret)), ""  # so this is also how a server with a new key is let in again
        elif before and known.goes_to(kind, settings) != known.goes_to(kind, json.loads(before["settings"])):
            raise ValueError("The password or key would go to another place now, so enter it again.")
        self._db.write(
            "INSERT INTO services (name, kind, settings, secret, host_key, near, groups) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (name) DO UPDATE "
            "SET settings = excluded.settings, secret = excluded.secret, host_key = excluded.host_key, near = excluded.near, groups = excluded.groups",
            name, kind, json.dumps(settings, ensure_ascii=False), held, host_key, int(near), None if groups is None else json.dumps(groups))
        if before and before["secret"] != held:
            self._passwords.forget(before["secret"])
        return self.get(name)

    def delete(self, name: str) -> None:
        row = self._row(name)
        self._db.write("DELETE FROM services WHERE name = ?", name)
        self._passwords.forget(row and row["secret"])

    def groups_changed(self, now) -> None:
        for row in self._db.rows("SELECT name, groups FROM services WHERE groups IS NOT NULL"):
            if (new := now(json.loads(row["groups"]))) != json.loads(row["groups"]):
                self._db.write("UPDATE services SET groups = ? WHERE name = ?", json.dumps(new), row["name"])

    # --- for the container of a connector

    def for_job(self, names: list[str]) -> tuple[dict, dict]:
        """What goes in its job, and apart from that its passwords. Raises ValueError and VaultError."""
        told, passwords = {}, {}
        for name in names:
            if (row := self._row(name)) is None:
                raise ValueError(f"The service {name} is no longer set up")
            told[name] = {"kind": row["kind"], "given": json.loads(row["settings"]), "near": bool(row["near"]), "host_key": row["host_key"]}
            passwords[name] = json.loads(self._passwords.open(row["secret"]) or "{}")
        return told, passwords

    def note_host_keys(self, told: dict, found) -> None:
        """By which a server is known again. The first one stays; layer.py refuses another one after that. told: what the run went by."""
        for name, key in found.items() if isinstance(found, dict) else ():
            if name in told and isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9+/=]{40,2000}", key):
                self._db.write("UPDATE services SET host_key = ? WHERE name = ? AND host_key = '' AND settings = ?",
                               key, name, json.dumps(told[name]["given"], ensure_ascii=False))
