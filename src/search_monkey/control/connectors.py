"""Connectors: they bring documents in from links and websites, and keep them up to date.

A container of its own fetches them; see src/search_monkey_connectors. It gets a list of addresses and an empty folder, and nothing
else. This part starts it when it is time, checks what it left, and puts the documents in the connector's place: a
folder on this server, or one in a bucket. An agent reads them through the control plane, like the files of a bucket.

What the container left is not trusted: it has read web pages.
"""

import asyncio
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import stat
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

import httpx
from cryptography.hazmat.primitives.serialization import load_pem_private_key, load_ssh_private_key

from search_monkey_connectors import collect, convert, flow
from search_monkey_connectors.bucket import check_key
from search_monkey_connectors.drive import check_drive_key

from .alerts import Alerts
from .db import Database
from .launcher import NO_CONNECTORS, NO_CONVERTER, Driver, LaunchError
from .passwords import Passwords, VaultError
from .settings import ControlSettings, is_agent_id
from .stores import BUCKETS, MAX_FILE, MAX_FILES, StoreError, Stores, names_of, same_bucket
from .supervisor import hash_of

AT_ONCE = 2  # connectors at work at the same time
LOOKS, LOOK_SECONDS, LOOK_KEPT = 3, 150, 900
RUN_SECONDS = collect.MAX_SECONDS + 1800  # by itself it stops before that
RETRY = (3600, 6 * 3600)  # after a run that brought nothing
CALM = 60  # seconds between the start of a run, or its end, and the next one that another system calls for
FEW = 10  # with fewer documents than this, half of them can well go at once
MAX_RESULT = 100 * 1024**2
CONVERT_SECONDS = convert.SECONDS + convert.FILE_SECONDS + 600  # by itself it stops before that
CONVERT_TRIES = 20  # containers for one run, each of which leaves out the document that ended the one before
TICK = 2.0


def check(given: dict) -> dict:
    """title and flow, as they are kept. Raises ValueError."""
    if unknown := sorted(set(given) - {"title", "flow"}):
        raise ValueError(f"Unknown setting: {', '.join(unknown)}")
    title, found = given.get("title", ""), flow.check(given.get("flow"))
    if not isinstance(title, str) or len(title.strip()) > 100 or not title.isprintable():
        raise ValueError("The name can have up to 100 characters")
    return {"title": title.strip() or usual_title(found), "flow": found}


def check_secret(step: dict, given) -> str:
    """A password or a key. Raises ValueError, without any of it."""
    if step["kind"] == "bucket":
        return check_key(step["service"], given)
    if step["kind"] == "drive":
        return check_drive_key(step, given)
    if not isinstance(given, str) or not 0 < len(given) <= 20_000:
        raise ValueError("Enter a password, or a private key")
    if not given.strip().startswith("-----BEGIN"):
        if not given.isprintable():
            raise ValueError("The password has characters that cannot be used. A private key begins with -----BEGIN")
        return given
    text = given.strip().replace("\r\n", "\n") + "\n"
    try:
        (load_ssh_private_key if "OPENSSH" in text.split("\n")[0] else load_pem_private_key)(text.encode(), None)
    except TypeError:
        raise ValueError("The key is protected with a passphrase. Use one without") from None
    except Exception as exc:
        if "password" in str(exc).lower():
            raise ValueError("The key is protected with a passphrase. Use one without") from None
        raise ValueError("The private key cannot be read. Paste all of it, with its first and last line") from None
    return text


def usual_title(found: dict) -> str:
    source = next(one for one in found["steps"] if one["kind"] in flow.SOURCES)
    if source["kind"] == "drive":
        inside = "" if "/:" in source["address"] else flow.drive_site(source["address"])[1].strip("/")
        return (unquote(inside.rpartition("/")[2]) if source["service"] == "microsoft" and inside else flow.DRIVES[source["service"]])[:100]
    if source["kind"] in ("sftp", "bucket"):
        return f"{source.get('bucket') or source['address']}/{source['folder'].strip('/')}".rstrip("/")[:100]
    parts = urlsplit(source.get("address") or source["addresses"][0])
    return (parts.netloc.removeprefix("www.") + (parts.path.rstrip("/") if "address" in source else ""))[:100]


# --- what it collected, on this server


class Kept:
    """The documents of a connector that are on this server, in the ways of a Bucket."""

    def __init__(self, folder: Path):
        self._folder = folder

    def _list(self) -> list[dict]:
        return [{"name": one["name"], "size": one["size"], "tag": one["digest"]}
                for one in sorted(read_known(self._folder).values(), key=lambda one: one["name"])
                if one["store"] == "" and (self._folder / "kept" / one["name"]).is_file()]

    async def list(self) -> list[dict]:
        return await asyncio.to_thread(self._list)

    @asynccontextmanager
    async def file(self, name: str, tag: str):
        listed = {one["name"]: one for one in await self.list()}
        if name not in listed:
            raise StoreError("There is no such file")
        if tag and listed[name]["tag"] != tag:
            raise StoreError("The file has changed meanwhile")
        try:
            file = (self._folder / "kept" / name).open("rb")
        except OSError:
            raise StoreError("There is no such file") from None
        try:
            yield _Open(file)
        finally:
            file.close()

    async def put(self, name: str, path: Path, size: int, digest: str) -> None:
        target = self._folder / "kept" / name
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            path.replace(target)
        except OSError as exc:
            raise StoreError(f"{name} cannot be kept: {exc.strerror}") from None

    async def remove(self, name: str) -> None:
        root = self._folder / "kept"
        path = root / name
        path.unlink(missing_ok=True)
        for folder in path.parents:
            if folder == root or not folder.is_dir() or any(folder.iterdir()):
                break
            folder.rmdir()


class _Open:
    """As much of an answer over HTTP as the gateway looks at."""

    def __init__(self, file):
        self._file = file
        self.headers = {"content-length": str(os.fstat(file.fileno()).st_size)}

    async def aiter_raw(self):
        while piece := await asyncio.to_thread(self._file.read, 1024**2):
            yield piece


class Several:
    """The documents of a connector that keeps them in more than one place, each in a folder with the name of the place."""

    def __init__(self, places: dict):
        self._places = {name or "Search Monkey": place for name, place in places.items()}

    async def list(self) -> list[dict]:
        return [one | {"name": f"{name}/{one['name']}"} for name, place in self._places.items() for one in await place.list()]

    @asynccontextmanager
    async def file(self, name: str, tag: str):
        place, _, rest = name.partition("/")
        if place not in self._places:
            raise StoreError("There is no such file")
        async with self._places[place].file(rest, tag) as found:
            yield found


def read_known(folder: Path) -> dict[str, dict]:
    """What the connector has, by address."""
    try:
        return json.loads((folder / "known.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def folder_of(data_dir: Path, name: str) -> Path:
    if not is_agent_id(name):
        raise ValueError("not a connector")
    return data_dir / "connectors" / name


def reader(data_dir: Path, db: Database, stores: Stores, name: str):
    """What an agent reads that has this connector as a datasource; None if there is no such connector."""
    row = db.row("SELECT flow FROM connectors WHERE name = ?", name)
    if row is None:
        return None
    folder = folder_of(data_dir, name)
    # Where they are, which can be another place than where they will be after a change.
    kept_in = sorted({one["store"] for one in read_known(folder).values()}) or flow.stores_of(json.loads(row["flow"]))[:1]
    places = {store: place for store in kept_in if (place := stores.bucket(store, f"{name}/") if store else Kept(folder))}
    return Several(places) if len(kept_in) > 1 else next(iter(places.values()), None)


def left_out(db: Database, stores: Stores, name: str) -> tuple[str, ...]:
    """How the names begin of what connectors put in this bucket. It is for those whom a connector is shared with, and not
    for everyone who may choose the bucket for an agent. Another store can be the same bucket."""
    all_of = {one["name"]: one for one in stores.all() if one["kind"] in BUCKETS}
    if name not in all_of:
        return ()
    mine, prefix, found = all_of[name], all_of[name]["settings"]["prefix"], []
    for row in db.rows("SELECT name, stores FROM connectors"):
        for its in filter(None, map(all_of.get, json.loads(row["stores"]))):
            if not same_bucket(its, mine):
                continue
            folder = f"{its['settings']['prefix']}{row['name']}/"
            if folder.startswith(prefix):
                found.append(folder[len(prefix):])
            elif prefix.startswith(folder):
                return ("",)  # all of it
    return tuple(found)


def may_open(connector: dict, user: str, groups) -> bool:
    return user == connector["owner"] or user in connector["people"] or not set(groups).isdisjoint(connector["groups"])


def _text_of(found: dict) -> str:
    return json.dumps(found, ensure_ascii=False)


# --- what the container left


def _left(path: Path, most: int) -> bytes | None:
    """A plain file of it, and never what a link leads to."""
    try:
        opened = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(opened, "rb") as file:
        about = os.fstat(file.fileno())
        return file.read(most) if stat.S_ISREG(about.st_mode) and about.st_size <= most else None


def _json(path: Path, most: int = MAX_RESULT) -> dict | None:
    try:
        found = json.loads(_left(path, most) or b"null")
    except (ValueError, RecursionError):
        return None
    return found if isinstance(found, dict) else None


def _text(value, most: int = 300) -> str:
    return "".join(c if c.isprintable() else " " for c in value)[:most] if isinstance(value, str) else ""


def _count(value) -> int:
    return value if type(value) is int and 0 <= value < 10**9 else 0


def _counts(value) -> dict[str, int]:
    return {_text(k, 80): _count(v) for k, v in list(value.items())[:20]} if isinstance(value, dict) else {}


def _reasons(value) -> dict[str, str]:
    return {_text(k, 500): _text(v) for k, v in list(value.items())[:20]} if isinstance(value, dict) else {}


def _good_name(name) -> bool:
    if not isinstance(name, str) or not name.isprintable() or "\\" in name:
        return False
    parts = name.split("/")
    return (len(parts) <= 10 and all(part == part.strip() and 0 < len(part.encode(errors="replace")) <= 200 and
                                     not part.startswith((".", "~$")) for part in parts)
            and PurePosixPath(name).suffix in collect.KINDS)


def _files(found, stores: list[str]) -> dict[str, dict]:
    """The documents of a result, for these stores. Raises ValueError if it was not made by collect.py as it should be."""
    if not isinstance(found, dict) or len(found) > MAX_FILES:
        raise ValueError
    files, names = {}, set()
    for address, one in found.items():
        good = (isinstance(one, dict) and _good_name(one.get("name")) and one.get("store") in stores
                and (one["store"], one["name"].casefold()) not in names
                and re.fullmatch(r"[0-9a-f]{64}", str(one.get("digest"))) and type(one.get("size")) is int
                and 0 <= one["size"] <= MAX_FILE
                and (one.get("file") is None or re.fullmatch(r"\d{6}", str(one["file"])))
                and (one.get("was") is None or (one["was"] in convert.CONVERTED and one["name"].endswith(".md"))))
        if not good:
            raise ValueError
        names.add((one["store"], one["name"].casefold()))
        files[address] = {"name": one["name"], "store": one["store"], "number": _count(one.get("number")), "digest": one["digest"], "size": one["size"], "file": one.get("file"), "was": one.get("was"),
                          **{key: _text(one.get(key)) for key in ("fetched", "etag", "modified")}}
    return files


# --- all of them


class Connectors:
    def __init__(self, settings: ControlSettings, db: Database, driver: Driver, stores: Stores, alerts: Alerts,
                 passwords: Passwords, clock=time.time, client=lambda: httpx.AsyncClient(trust_env=False)):
        self._settings, self._db, self._driver, self._stores, self._passwords = settings, db, driver, stores, passwords
        self._alerts, self._clock, self._client = alerts, clock, client
        self._looks: dict[str, dict] = {}
        self._progress: dict[str, dict] = {}
        self._lock = threading.RLock()  # of _looks
        self._converting = ""  # the connector whose documents are being converted. It takes much memory, so there is one at a time
        self._wake, self._stopping = threading.Event(), threading.Event()
        self.problem = ""

    def _folder(self, name: str) -> Path:
        return folder_of(self._settings.data_dir, name)

    # --- for the pages

    def names(self) -> list[str]:
        return [row["name"] for row in self._db.rows("SELECT name FROM connectors ORDER BY name")]

    def places(self, groups=None) -> list[str]:
        """The buckets that an administrator opened for connectors of these groups; None: of anyone."""
        return [one["name"] for one in self._stores.all() if one["for_connectors"] and (
            groups is None or one["connector_groups"] is None or not set(groups).isdisjoint(one["connector_groups"]))]

    def all(self) -> list[dict]:
        return [self._shown(row) for row in self._db.rows("SELECT * FROM connectors WHERE NOT deleted ORDER BY title")]

    def get(self, name: str) -> dict | None:
        row = self._db.row("SELECT * FROM connectors WHERE name = ? AND NOT deleted", name)
        return row and self._shown(row)

    def _shown(self, row: dict) -> dict:
        due = row["next_at"] is not None and row["next_at"] <= self._clock()
        return {
            **{key: row[key] for key in ("name", "title", "note", "last_at", "next_at", "documents",
                                         "created_at", "created_by", "owner", "stopped")},
            **{key: json.loads(row[key]) for key in ("flow", "stores", "last", "groups", "people")},
            "state": "stopped" if row["stopped"] else "collecting" if row["run"] else "waiting" if due else row["state"],
            "progress": self._progress.get(row["name"]) if row["run"] else None,
            "has_address": bool(row["call_hash"]),
            "sign_ins": {step: one["server"] for step, one in self._sign_ins(row["name"]).items()}}

    # --- passwords of the servers that documents come from

    def _sign_ins(self, name: str) -> dict[str, dict]:
        return {row["step"]: row for row in self._db.rows("SELECT * FROM sign_ins WHERE connector = ?", name)}

    def _check_secrets(self, drawn: dict, given, name: str = "", only: str | None = None) -> dict[str, str]:
        """Those that are new. One that is saved stays with its server and user: whoever may change the connector must not be
        able to have it sent elsewhere. only: this step alone."""
        servers = {one["id"]: one for one in drawn["steps"] if flow.signs_in(one) and only in (None, one["id"])}
        if not isinstance(given, dict) or set(given) - {one["id"] for one in drawn["steps"] if flow.signs_in(one)}:
            raise ValueError("passwords must have the ids of steps that need one")
        new, saved = {one["id"]: check_secret(one, given[one["id"]]) for one in drawn["steps"] if one["id"] in given}, self._sign_ins(name)
        for step, one in servers.items():
            if step not in new and (step not in saved or saved[step]["server"] != flow.signs_in(one)):
                raise ValueError(f"Enter the password or key for {flow.signs_in(one)}")
        return new

    def _keep_secrets(self, name: str, drawn: dict, new: dict[str, str]) -> None:
        servers = {one["id"]: flow.signs_in(one) for one in drawn["steps"] if flow.signs_in(one)}
        before, held = self._sign_ins(name), {step: self._passwords.keep(text) for step, text in new.items()}
        for step, secret in held.items():
            self._db.write("INSERT INTO sign_ins (connector, step, server, secret) VALUES (?, ?, ?, ?) ON CONFLICT (connector, step) DO UPDATE "
                           "SET server = excluded.server, secret = excluded.secret, host_key = ''", name, step, servers[step], secret)
        for step in before.keys() - servers.keys():
            self._db.write("DELETE FROM sign_ins WHERE connector = ? AND step = ?", name, step)
        for step, one in before.items():
            if step in new or step not in servers:
                self._passwords.forget(one["secret"])

    def _secrets_for(self, drawn: dict, name: str, new: dict[str, str] | None = None) -> dict[str, dict]:
        """What the container gets. Raises VaultError and ValueError."""
        found, saved = {}, self._sign_ins(name)
        for one in (one for one in drawn["steps"] if flow.signs_in(one)):
            step = one["id"]
            if step in (new or {}):
                found[step] = {"secret": new[step], "host_key": ""}
            elif step in saved and saved[step]["server"] == flow.signs_in(one):
                found[step] = {"secret": self._passwords.open(saved[step]["secret"]), "host_key": saved[step]["host_key"]}
            else:
                raise ValueError(f"Enter the password or key for {flow.signs_in(one)}")
        return found

    def _note_host_keys(self, name: str, found) -> None:
        """The first time decides; collect.py refuses another one after that."""
        job = _json(self._folder(name) / "job" / "job.json") or {}  # what this run went by; the connector can be another by now
        servers = {one["id"]: flow.signs_in(one) for one in job.get("flow", {}).get("steps", ()) if flow.signs_in(one)}
        for step, key in found.items() if isinstance(found, dict) else ():
            if isinstance(step, str) and isinstance(key, str) and re.fullmatch(r"[a-z0-9@.-]{3,60} SHA256:[A-Za-z0-9+/]{43}", key):
                self._db.write("UPDATE sign_ins SET host_key = ? WHERE connector = ? AND step = ? AND server = ? AND host_key = ''",
                               key, name, step, servers.get(step, ""))

    def near(self) -> list[str]:
        """Servers in private networks that an administrator allowed."""
        row = self._db.row("SELECT value FROM choices WHERE name = 'near_servers'")
        return json.loads(row["value"]) if row else []

    def set_near(self, given) -> list[str]:
        if not isinstance(given, list) or len(given) > 200:
            raise ValueError("Send servers, a list of up to 200 names")
        found = sorted({flow.host_of({"kind": "sftp", "address": flow.server(one)}) for one in given})
        self._db.write("INSERT INTO choices VALUES ('near_servers', ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value", json.dumps(found))
        return found

    def _collect(self, name: str, run: str, drawn: dict) -> None:
        near = self.near()
        self._driver.collect(name, run, any(flow.host_of(one) in near for one in drawn["steps"] if one["kind"] in flow.SOURCES))

    def can_convert(self) -> bool:
        try:
            return self._driver.can_convert()
        except LaunchError:
            return False

    def _may_convert(self, drawn: dict) -> None:
        if flow.converts(drawn) and not self.can_convert():
            raise ValueError(NO_CONVERTER)

    def create(self, given: dict, taken, who: str, owner: str, groups=None) -> dict:
        """taken: names that folders and stores have. groups: the owner's, if they matter. Raises ValueError and StoreError."""
        given = dict(given)
        secrets_given = given.pop("passwords", {})
        found = check(given)
        new = self._check_secrets(found["flow"], secrets_given)
        stores = flow.stores_of(found["flow"])
        self._may_fill(stores, groups)
        self._may_convert(found["flow"])
        slug = re.sub(r"[^a-z0-9]+", "-", found["title"].lower()).strip("-")[:40].strip("-") or "documents"
        used, name, number = {*taken, *self.names()}, slug, 2
        while name in used:
            name, number = f"{slug}-{number}", number + 1
        self._must_be_empty(stores, name)
        now = self._clock()
        # It begins when next_at is set, which is once its passwords are there.
        self._db.write(
            "INSERT INTO connectors (name, title, flow, drawn, stores, next_at, created_at, created_by, owner) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", name, found["title"], _text_of(found["flow"]), flow.drawn_by(found["flow"]),
            json.dumps(stores), None, now, who, owner)
        try:
            self._keep_secrets(name, found["flow"], new)
        except VaultError:
            self._db.write("DELETE FROM connectors WHERE name = ?", name)
            raise
        self._db.write("UPDATE connectors SET next_at = ? WHERE name = ?", now, name)
        self._wake.set()
        return self.get(name)

    def _may_fill(self, stores: list[str], groups) -> None:
        if gone := set(stores) - {"", *self.places(groups)}:
            raise ValueError(f"You cannot put documents in {min(gone)}. An administrator can allow it under Document stores")

    def _must_be_empty(self, stores: list[str], name: str) -> None:
        for store in filter(None, stores):
            if asyncio.run(self._listed([store], name)):
                raise ValueError(f"There are files in the folder {name} of {store} already. Give the connector another name")

    def change(self, name: str, given: dict, groups=None) -> dict:
        """groups: of who changes it, if they matter."""
        given = dict(given)
        secrets_given = given.pop("passwords", {})
        before = self.get(name)
        found = check({"title": before["title"], "flow": before["flow"]} | given)
        was, now_is = before["flow"], found["flow"]
        if not flow.converts(was):  # one that converts already can still be changed, such as to leave that out
            self._may_convert(now_is)
        self._may_fill([one for one in flow.stores_of(now_is) if one not in flow.stores_of(was)], groups)
        self._must_be_empty([one for one in flow.stores_of(now_is) if one not in before["stores"]], name)
        new = self._check_secrets(now_is, secrets_given, name)
        self._keep_secrets(name, now_is, new)
        again = bool(new) or flow.content_of(now_is) != flow.content_of(was)
        start, next_at = flow.start_of(now_is), before["next_at"]
        if again:
            next_at = self._clock()
        elif {**start, "x": 0, "y": 0} != {**flow.start_of(was), "x": 0, "y": 0}:
            # If it is collecting, this is set when that ends.
            after = self._clock() if start.get("at") else before["last_at"] or self._clock()
            next_at = None if before["progress"] else flow.due(start, after)
        self._db.write(
            "UPDATE connectors SET title = ?, flow = ?, stores = ?, next_at = ?, trim = max(trim, ?) WHERE name = ?",
            found["title"], _text_of(now_is), json.dumps(sorted({*before["stores"], *flow.stores_of(now_is)})), next_at, int(again), name)
        self._wake.set()
        return self.get(name)

    def collect(self, name: str, trim: bool = False) -> None:
        """Now. trim: also if most of the documents are to be removed for it."""
        if self.get(name)["stopped"]:
            raise ValueError("It is stopped. Start it again first")
        self._db.write("UPDATE connectors SET next_at = ?, trim = max(trim, ?) WHERE name = ?", self._clock(), int(trim), name)
        self._wake.set()

    def new_code(self, name: str) -> str:
        """What is secret in the address that starts it. Only its hash is kept, and the one before no longer works."""
        if flow.start_of(self.get(name)["flow"])["kind"] != "called":
            raise ValueError(f"Only a connector that starts “{flow.CALLED['called']}” has an address")
        code = secrets.token_urlsafe(32)
        self._db.write("UPDATE connectors SET call_hash = ? WHERE name = ?", hash_of(code), name)
        return code

    def called(self, code: str) -> str:
        """Another system says that there is something new. The connector's name, if this is news and not one of many calls in
        a row. Raises KeyError if there is no such address, and ValueError if it is stopped."""
        row = self._db.row("SELECT * FROM connectors WHERE call_hash = ? AND NOT deleted", hash_of(code))
        if row is None or flow.start_of(json.loads(row["flow"]))["kind"] != "called":
            raise KeyError(code)
        if row["stopped"]:
            raise ValueError("This connector is stopped")
        then = max(self._clock(), max(row["last_at"] or 0, row["run_at"]) + CALM)
        new = self._db.write("UPDATE connectors SET next_at = ? WHERE name = ? AND (next_at IS NULL OR next_at > ?)", then, row["name"], then)
        self._wake.set()
        return row["name"] if new else ""

    def delete(self, name: str) -> None:
        self._db.write("UPDATE connectors SET deleted = 1 WHERE name = ?", name)
        self._wake.set()

    # --- whose they are

    def share(self, name: str, given: dict) -> dict:
        """With these groups and people, and no others. Raises ValueError."""
        if not given or set(given) - {"groups", "people"}:
            raise ValueError("Send groups, people or both.")
        for what, who in given.items():
            self._set_shared(name, what, names_of(who, what))
        return self.get(name)

    def _set_shared(self, name: str, what: str, who: list[str]) -> None:
        assert what in ("groups", "people")
        self._db.write(f"UPDATE connectors SET {what} = ? WHERE name = ?", json.dumps(who, ensure_ascii=False), name)

    def person_gone(self, user: str) -> None:
        """Someone new may get the same name. What they made keeps working, and an administrator can take it over."""
        self._db.write("UPDATE connectors SET owner = '' WHERE owner = ?", user)
        for one in self.all():
            if user in one["people"]:
                self._set_shared(one["name"], "people", [who for who in one["people"] if who != user])

    def groups_changed(self, new_name) -> None:
        """new_name gives a group's name now, or None if it is gone. Also for the groups that may fill a bucket."""
        def now(groups: list[str]) -> list[str]:
            return sorted({name for group in groups if (name := new_name(group))})

        for one in self.all():
            if now(one["groups"]) != one["groups"]:
                self._set_shared(one["name"], "groups", now(one["groups"]))
        for one in self._stores.all():
            if one["connector_groups"] is not None and now(one["connector_groups"]) != one["connector_groups"]:
                self._stores.set_groups(one["name"], now(one["connector_groups"]))

    def stop(self, name: str, by: str) -> dict:
        """by: user or admin, or empty to start it again."""
        self._db.write("UPDATE connectors SET stopped = ? WHERE name = ?", by, name)
        self._wake.set()
        return self.get(name)

    # --- a look at what is there

    def look(self, given: dict, source: str | None, who: str, passwords=None, name: str = "") -> str:
        """source: only at this step of the flow, of which the others need not be ready then. passwords: by step. name: the
        connector whose saved ones do for the others; it must be open to this person. Raises ValueError and VaultError."""
        passwords = {} if passwords is None else passwords
        try:
            drawn, whole = flow.check(given), True
            if source is not None and source not in {one["id"] for one in drawn["steps"] if one["kind"] in flow.SOURCES}:
                raise ValueError("There is no such source")
        except ValueError:
            steps = given.get("steps") if isinstance(given, dict) else None
            step = next((one for one in steps if isinstance(one, dict) and one.get("id") == source), None) if isinstance(steps, list) else None
            if source is None or step is None or step.get("kind") not in flow.SOURCES:
                raise
            step = {key: value for key, value in flow.check_step(step).items() if key not in ("id", "x", "y")}
            drawn, whole = flow.simple([step]), False
            for one in (*drawn["steps"], *drawn["lines"]):  # it keeps its id, by which its password is known
                one |= {key: source for key, value in one.items() if value == "source-0"}
        if isinstance(passwords, dict) and source is not None:
            passwords = {step: text for step, text in passwords.items() if step == source}
        new = self._check_secrets(drawn, passwords, name, source)
        looked_at = {"steps": [one for one in drawn["steps"] if source in (None, one["id"])]}
        found = self._secrets_for(looked_at, name, new)
        with self._lock:
            if sum("found" not in one for one in self._looks.values()) >= LOOKS:
                raise ValueError("Others are looking at sites right now. Try again in a moment")
            look = f"look-{secrets.token_hex(6)}"
            self._looks[look] = {"at": self._clock(), "run": secrets.token_hex(8), "who": who, "whole": whole}
        try:
            self._prepare(look, {"flow": drawn, "source": source, "look": True, "near": self.near()}, found)
            self._collect(look, self._looks[look]["run"], looked_at)
            self._looks[look]["began"] = True
        except (LaunchError, OSError):
            self._forget(look)
            raise
        return look

    def looked(self, look: str, who: str) -> dict | None:
        """What was found, or None while it looks. Raises KeyError, also for a look of someone else."""
        with self._lock:
            if self._looks[look]["who"] != who:
                raise KeyError(look)
            self._look_after(look)
            return self._looks[look].get("found")

    def _look_after(self, look: str) -> None:
        one = self._looks[look]
        if "found" in one or "began" not in one:
            return
        found = _json(self._folder(look) / "out" / "result.json", 10**6)
        late = self._clock() - one["at"] > LOOK_SECONDS
        container = {} if found or late else next((c for c in self._driver.collectors() if c["id"] == look), {})
        if container.get("running"):
            return
        found = found or _json(self._folder(look) / "out" / "result.json", 10**6)  # it may have ended just now
        if found is None:
            one["found"] = {"problem": "The site did not answer in time." if late else f"{NO_CONNECTORS}." if container.get("no_image")
                            else "It could not be looked at."}
        else:
            first = found.get("first") if isinstance(found.get("first"), list) else []
            one["found"] = {
                "count": _count(found.get("count")), "more": found.get("more") is True, "kinds": _counts(found.get("kinds")),
                "first": [{"name": _text(f.get("name")), "kind": _text(f.get("kind"), 10)} | (
                    {"saved": _text(f.get("saved")), "store": f["store"] if isinstance(f.get("store"), str) else None} if one["whole"] else {})
                    for f in first[:10] if isinstance(f, dict)],
                **({"stores": _counts(found.get("stores")), "filtered": _count(found.get("filtered")),
                    "clashes": _count(found.get("clashes"))} if one["whole"] else {}),
                "failed": _reasons(found.get("failed")), "failures": _count(found.get("failures")),
                "left_out": _counts(found.get("left_out"))}
        self._clear(look)

    def _clear(self, look: str) -> None:
        self._driver.drop_collector(look)
        shutil.rmtree(self._folder(look), ignore_errors=True)

    def _forget(self, look: str) -> None:
        self._looks.pop(look, None)
        try:
            self._clear(look)
        except LaunchError:
            pass  # tick sees to it

    # --- the work

    def _prepare(self, name: str, job: dict, passwords: dict | None = None) -> None:
        folder = self._folder(name)
        shutil.rmtree(folder / "out", ignore_errors=True)
        shutil.rmtree(folder / "made", ignore_errors=True)
        for part in ("job", "out"):
            (folder / part).mkdir(parents=True, exist_ok=True)
        collect.write_json(folder / "job" / "job.json", job)
        self._burn(name)
        if passwords:
            path = folder / "job" / "passwords.json"
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
                json.dump(passwords, file)

    def _burn(self, name: str) -> None:
        """The passwords that a container was given, once it has read them or is no more."""
        (self._folder(name) / "job" / "passwords.json").unlink(missing_ok=True)

    async def _listed(self, stores: list[str], name: str) -> set[tuple[str, str]]:
        async with self._client() as http:
            return {(store, one["name"]) for store in stores for one in await self._place(store, name, http).list()}

    def _place(self, store: str, name: str, http):
        return self._stores.for_writing(store, f"{name}/", http) if store else Kept(self._folder(name))

    def tick(self) -> None:
        there = {one["id"]: one for one in self._driver.collectors()}
        self._converting = next((name for name, one in there.items() if one.get("converts") and one["running"]), "")
        rows = {row["name"]: row for row in self._db.rows("SELECT * FROM connectors ORDER BY next_at")}
        for name, one in there.items():
            if name not in self._looks and (name not in rows or rows[name]["run"] != one["run"] or rows[name]["deleted"]):
                self._driver.drop_collector(name)
        for look, one in list(self._looks.items()):
            if self._clock() - one["at"] > LOOK_KEPT:
                self._forget(look)
            else:
                with self._lock:
                    self._look_after(look)
        busy = 0
        for name, row in rows.items():
            if row["deleted"]:
                shutil.rmtree(self._folder(name), ignore_errors=True)
                held = [one["secret"] for one in self._sign_ins(name).values()]
                self._db.write("DELETE FROM connectors WHERE name = ?", name)
                for one in held:
                    self._passwords.forget(one)
            elif row["run"] and row["stopped"]:
                self._driver.drop_collector(name)
                self._burn(name)
                self._progress.pop(name, None)
                # What it was about to do is done once it is started again.
                self._db.write("UPDATE connectors SET run = '', trim = 0, next_at = COALESCE(next_at, ?) WHERE name = ?",
                               self._clock(), name)
            elif row["run"]:
                busy += self._watch(row, there.get(name))
        for row in self._db.rows("SELECT * FROM connectors WHERE run = '' AND NOT deleted AND stopped = '' AND next_at <= ? ORDER BY next_at",
                                 self._clock()):
            if busy >= AT_ONCE:
                break
            busy += self._start(row)

    def _start(self, row: dict) -> bool:
        name, run = row["name"], secrets.token_hex(8)
        try:
            drawn, known = json.loads(row["flow"]), {}
            if flow.converts(drawn) and not self._driver.can_convert():
                raise LaunchError(NO_CONVERTER)
            if row["drawn"] == flow.drawn_by(drawn):  # otherwise all of it gets a new name or place
                there = asyncio.run(self._listed(flow.stores_of(drawn), name))
                known = {address: one for address, one in read_known(self._folder(name)).items() if (one["store"], one["name"]) in there}
            self._prepare(name, {"flow": drawn, "known": known, "trim": bool(row["trim"]), "near": self.near()}, self._secrets_for(drawn, name))
            # Written first: a container whose run is not known would be removed.
            self._db.write("UPDATE connectors SET run = ?, run_at = ?, trim = 0, next_at = NULL WHERE name = ?",
                           run, self._clock(), name)
            self._collect(name, run, drawn)
        except (LaunchError, StoreError, VaultError, OSError, ValueError) as exc:
            self._burn(name)
            self._ended(row, f"It could not begin: {exc}", failed=True)
            return False
        self._progress[name] = {"done": 0, "total": None}
        return True

    def _watch(self, row: dict, container: dict | None) -> bool:
        """Whether it is still collecting. Converting can take hours, so the others do not wait for that."""
        name = row["name"]
        if (self._folder(name) / "made").exists():
            self._convert(row, container)
            return False
        if container and container["run"] == row["run"] and container["running"]:
            if self._clock() - row["run_at"] <= RUN_SECONDS:
                if (found := _json(self._folder(name) / "out" / "progress.json", 10**5) or {}):
                    self._burn(name)
                self._progress[name] = {"done": _count(found.get("done")), "total": _count(found.get("total")) or None}
                return True
        self._driver.drop_collector(name)  # before anything is read, so that it cannot change meanwhile
        self._burn(name)
        result = _json(self._folder(name) / "out" / "result.json")
        self._note_host_keys(name, (result or {}).get("host_keys"))
        job = _json(self._folder(name) / "job" / "job.json") or {}
        try:
            files = _files((result or {}).get("files"), flow.stores_of(job.get("flow") or {"steps": []}))
        except ValueError:
            container = container or {}
            why = (NO_CONNECTORS if container.get("no_image") else
                   "It ran out of memory" if container.get("out_of_memory") else "It was cut short")
            self._ended(row, f"{why}. The documents from before are still there.", failed=True)
        else:
            if todo := [{"file": one["file"], "suffix": one["was"], "address": address} for address, one in files.items() if one["file"] and one["was"]]:
                collect.write_json(self._folder(name) / "job" / "convert.json", {"files": todo, "tries": 0, "until": self._clock() + CONVERT_SECONDS})
                (self._folder(name) / "made").mkdir()
                self._progress[name] = {"done": 0, "total": len(todo), "converts": True}
                return False
            self._take(row, job, result, files)
        shutil.rmtree(self._folder(name) / "out", ignore_errors=True)
        return False

    def _convert(self, row: dict, container: dict | None) -> None:
        """Between collecting and putting in place: waits for its turn, and for the container that turns what came into Markdown."""
        name, folder = row["name"], self._folder(row["name"])
        plan = _json(folder / "job" / "convert.json") or {"files": [], "tries": 0, "until": 0}
        made = _json(folder / "made" / "result.json") or {}
        done = {one for one in made["done"] if isinstance(one, str)} if isinstance(made.get("done"), list) else set()
        why = made["failed"] if isinstance(made.get("failed"), dict) else {}
        self._progress[name] = {"done": len(done) + len(why), "total": len(plan["files"]), "converts": True}
        begun, late = bool(container and container.get("converts")), plan["tries"] and self._clock() > plan["until"]
        if begun and container["running"] and not late:
            return
        problem = NO_CONVERTER if begun and container.get("no_image") else ""
        if not problem and not late and made.get("over") is not True and plan["tries"] < CONVERT_TRIES:
            if self._converting not in ("", name):
                return
            if not plan["tries"]:
                plan["until"] = self._clock() + CONVERT_SECONDS
            collect.write_json(folder / "job" / "convert.json", plan | {"tries": plan["tries"] + 1})
            try:
                self._driver.convert(name, row["run"])
                self._converting = name
                return
            except LaunchError as exc:
                problem = str(exc)
        if problem:
            self._driver.drop_collector(name)
            self._ended(row, f"{problem.removesuffix('.')}. The documents from before are still there.", failed=True)
            for part in ("out", "made"):
                shutil.rmtree(folder / part, ignore_errors=True)
            return
        self._driver.drop_collector(name)  # before anything is read, so that it cannot change meanwhile
        result, job = _json(folder / "out" / "result.json"), _json(folder / "job" / "job.json") or {}
        files = _files((result or {}).get("files"), flow.stores_of(job.get("flow") or {"steps": []}))
        known, later = read_known(folder), 0
        failed = dict(result["failed"]) if isinstance(result.get("failed"), dict) else {}
        count = _count(result.get("failures"))
        for one in plan["files"]:
            address, file = one["address"], one["file"]
            if file in done:
                files[address]["made"] = True
                continue
            if file in why:
                failed[address], count = _text(why[file]), count + 1
            else:
                later += 1
            if address in known:
                files[address] = known[address] | {"file": None}  # the version from before stays
            else:
                del files[address]
        self._take(row, job, result | {"failed": failed, "failures": count}, files, later if done else 0,
                   "" if done or not plan["files"] or known else "Nothing could be converted to Markdown")
        for part in ("out", "made"):
            shutil.rmtree(folder / part, ignore_errors=True)

    def _take(self, row: dict, job: dict, result: dict, files: dict[str, dict], later: int = 0, problem: str = "") -> None:
        """Puts what is new in its place, and removes what the site no longer has, unless that is most of it. later: how many
        there was no time to convert, for which it runs again at once."""
        folder = self._folder(row["name"])
        known = read_known(folder)
        if clash := _text(result.get("clash"), 900):
            return self._ended(row, f"{clash}. Nothing was saved. Change how files are named, or what to do with the same name.")
        gone = [address for address in known if address not in files]
        failed, stopped = _reasons(result.get("failed")), _text(result.get("stopped"))
        few = not files or (len(known) >= FEW and 2 * len(gone) > len(known))
        note, held = "", 0
        # Whoever waits for files to appear is not told each time that there are none.
        calm = flow.start_of(job["flow"])["kind"] == "appears" and result.get("whole") is True and not (failed or stopped or problem)
        if not files and not (calm and not known):
            filtered = _count(result.get("filtered"))
            why = problem or ("No document fits the steps on the way" if filtered else "No documents were found there")
            note = f"Nothing could be collected. {next(iter(failed.values()), why)}."
        elif stopped:
            note = f"{stopped}."
        if result.get("whole") is not True:
            gone = []
        elif gone and few and not job.get("trim"):
            note = f"{len(gone)} of {len(known)} documents are no longer on the site. That may be a mistake, so they are kept."
            held, gone = len(gone), []
        try:
            counts = asyncio.run(self._put(row, flow.stores_of(job["flow"]), folder, known, files, gone))
        except (StoreError, VaultError, OSError) as exc:
            return self._ended(row, f"The documents could not be put in their place. {exc}", failed=True)
        # A flow that was changed meanwhile has another one, and then the next run does all of it again.
        now_is = json.loads(self._db.row("SELECT flow FROM connectors WHERE name = ?", row["name"])["flow"])
        now_in = {*flow.stores_of(now_is), *(one["store"] for one in read_known(folder).values())}
        self._db.write("UPDATE connectors SET drawn = ?, stores = ? WHERE name = ?", flow.drawn_by(job["flow"]), json.dumps(sorted(now_in)), row["name"])
        if stuck := counts.pop("stuck"):
            note = f"{note} Documents from before could not be removed from {', '.join(stuck)}.".strip()
        self._ended(row, note, failed=not files and not calm and not job.get("trim"), last=counts | {
            "held": held, "failed": failed, "failures": _count(result.get("failures")),
            "left_out": _counts(result.get("left_out")), "filtered": _count(result.get("filtered")),
            "clashes": _count(result.get("clashes")), "clashed": _reasons(result.get("clashed")), "later": later})
        if later:
            self._db.write("UPDATE connectors SET next_at = ? WHERE name = ?", self._clock(), row["name"])

    async def _put(self, row: dict, stores: list[str], folder: Path, known: dict, files: dict, gone: list[str]) -> dict:
        now, added, changed = dict(known), 0, 0
        async with self._client() as http:
            places = {store: self._place(store, row["name"], http) for store in stores}
            old, stuck = [], set()
            try:
                for address, one in files.items():
                    file, before = one.pop("file"), known.get(address)
                    if file is None:
                        if before is None or before["digest"] != one["digest"]:
                            raise StoreError("What was collected does not fit together")
                        now[address] = one | {"name": before["name"], "store": before["store"]}
                        continue
                    converted = one.pop("made", False)
                    path = folder / ("made" if converted else "out") / file
                    about = path.lstat()
                    if converted:
                        one["size"] = about.st_size
                    if not stat.S_ISREG(about.st_mode) or about.st_size != one["size"] or one["size"] > MAX_FILE:
                        raise StoreError("What was collected does not fit together")
                    # A page's digest is of its text, and the storage wants that of the file.
                    await places[one["store"]].put(one["name"], path, one["size"], await asyncio.to_thread(_digest, path))
                    now[address] = one
                    added, changed = added + (before is None), changed + (before is not None)
                    if before:
                        old.append((before["store"], before["name"]))
                old += [(one["store"], one["name"]) for one in map(now.pop, gone)]
            finally:
                collect.write_json(folder / "known.json", now)
            for store, name in sorted(set(old) - {(one["store"], one["name"]) for one in now.values()}):
                try:
                    await (places.get(store) or self._place(store, row["name"], http)).remove(name)
                except StoreError:
                    if store in places:
                        raise
                    stuck.add(store)  # a place that the flow no longer uses, and perhaps no longer may
        return {"added": added, "changed": changed, "removed": len(gone), "stuck": sorted(stuck)}

    def _ended(self, row: dict, note: str, failed: bool = False, last: dict | None = None) -> None:
        name, now = row["name"], self._clock()
        start = flow.start_of(json.loads(row["flow"]))
        next_at = flow.due(start, now)
        failures = row["failures"] + 1 if failed else 0
        if failed and start["kind"] == "appears":  # less and less often, as servers lock out who keeps trying a wrong password
            next_at = now + (flow.LOOK_AGAIN, *RETRY)[min(failures - 1, len(RETRY))]
        elif failed and start["kind"] != "asked" and failures <= len(RETRY):
            next_at = min(next_at or math.inf, now + RETRY[failures - 1])
        state = "look" if note else "good"
        self._progress.pop(name, None)
        self._db.write(
            "UPDATE connectors SET run = '', state = ?, note = ?, last = ?, last_at = ?, failures = ?, documents = ?, "
            # Someone may have asked for another run meanwhile.
            "next_at = CASE WHEN run != '' AND next_at IS NOT NULL THEN next_at ELSE ? END WHERE name = ?",
            state, note[:1000], json.dumps(last or {}), now, failures, len(read_known(self._folder(name))),
            next_at, name)
        # One that looks every few minutes would fill the log with nothing.
        if start["kind"] != "appears" or note != row["note"] or row["state"] == "new" or any((last or {}).get(one) for one in ("added", "changed", "removed")):
            self._db.log("control plane", "connector needs a look" if note else "connector collected", detail=f"{name}: {note}" if note else
                         f"{name}: {last['added']} new, {last['changed']} changed, {last['removed']} removed")
        if note and row["state"] != "look":
            self._alerts.announce("connector_needs_a_look", f"The connector {row['title']} needs a look.", f"#connectors/{name}")
        elif not note and row["state"] == "look":
            self._alerts.announce("connector_recovered", f"The connector {row['title']} is up to date again.", f"#connectors/{name}")

    def run(self) -> None:
        while not self._stopping.is_set():
            self._wake.clear()
            try:
                self.tick()
                self.problem = ""
            except Exception as exc:
                self.problem = f"{type(exc).__name__}: {exc}"
                print(f"  connectors: {self.problem}", file=sys.stderr, flush=True)
            self._wake.wait(TICK)

    def settle(self) -> None:
        """Documents from before flows were all in the one place that their connector had."""
        for row in self._db.rows("SELECT name, flow FROM connectors"):
            known = read_known(self._folder(row["name"]))
            if any("store" not in one for one in known.values()):
                store = flow.stores_of(json.loads(row["flow"]))[0]
                collect.write_json(self._folder(row["name"]) / "known.json", {a: {"store": store} | one for a, one in known.items()})

    def begin(self) -> None:
        self.settle()
        threading.Thread(target=self.run, name="connectors", daemon=True).start()

    def end(self) -> None:
        """Those at work are left running."""
        self._stopping.set()
        self._wake.set()


def _digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()
