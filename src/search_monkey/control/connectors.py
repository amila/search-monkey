"""Connectors: they bring documents in from links and websites, and keep them up to date.

A container of its own fetches them; see src/search_monkey_connectors. It gets a list of addresses and an empty folder, and nothing
else. This part starts it when it is time, checks what it left, and puts the documents in the connector's place: a
folder on this server, or one in a bucket. An agent reads them through the control plane, like the files of a bucket.

What the container left is not trusted: it has read web pages.
"""

import asyncio
import hashlib
import json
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
from urllib.parse import urlsplit

import httpx

from search_monkey_connectors import collect

from .alerts import Alerts
from .db import Database
from .launcher import NO_CONNECTORS, Driver, LaunchError
from .passwords import VaultError
from .settings import ControlSettings, is_agent_id
from .stores import MAX_FILE, MAX_FILES, StoreError, Stores, names_of

EVERY = {"day": 86400, "week": 7 * 86400, "asked": None}  # None: only when someone asks
MAX_SOURCES, MAX_LINKS = 20, 500
AT_ONCE = 2  # connectors at work at the same time
LOOKS, LOOK_SECONDS, LOOK_KEPT = 3, 150, 900
RUN_SECONDS = collect.MAX_SECONDS + 1800  # by itself it stops before that
RETRY = (3600, 6 * 3600)  # after a run that brought nothing
FEW = 10  # with fewer documents than this, half of them can well go at once
MAX_RESULT = 100 * 1024**2
TICK = 2.0


def check(given: dict) -> dict:
    """title, sources and every, as they are kept. Raises ValueError."""
    if unknown := sorted(set(given) - {"title", "sources", "every", "store"}):
        raise ValueError(f"Unknown setting: {', '.join(unknown)}")
    every, sources, title = given.get("every", "week"), given.get("sources"), given.get("title", "")
    if not isinstance(every, str) or every not in EVERY:
        raise ValueError(f"every must be one of: {', '.join(EVERY)}")
    if not isinstance(sources, list) or not 0 < len(sources) <= MAX_SOURCES:
        raise ValueError(f"Choose where to get documents from: one to {MAX_SOURCES} places")
    sources = [_source(one) for one in sources]
    if not isinstance(title, str) or len(title.strip()) > 100 or not title.isprintable():
        raise ValueError("The name can have up to 100 characters")
    return {"title": title.strip() or usual_title(sources), "sources": sources, "every": every}


def _source(given) -> dict:
    kind = given.get("kind") if isinstance(given, dict) else None
    if kind == "website" and set(given) == {"kind", "address"}:
        return {"kind": kind, "address": _address(given["address"])}
    if kind == "links" and set(given) == {"kind", "addresses"} and isinstance(given["addresses"], list):
        found = list(dict.fromkeys(_address(one) for one in given["addresses"]))
        if not 0 < len(found) <= MAX_LINKS:
            raise ValueError(f"A list of links needs one to {MAX_LINKS} links")
        return {"kind": kind, "addresses": found}
    raise ValueError("A source is a website with its address, or links with their addresses")


def _address(given) -> str:
    if not isinstance(given, str) or not 0 < len(given.strip()) <= 2000:
        raise ValueError("Enter an address, such as https://www.example.com/reports")
    given = given.strip()
    try:
        return collect.plain(given if "://" in given else f"https://{given}")
    except (ValueError, UnicodeError):
        raise ValueError(f"This is not the address of a web page or file: {given[:200]}") from None


def usual_title(sources: list[dict]) -> str:
    first = sources[0].get("address") or sources[0]["addresses"][0]
    parts = urlsplit(first)
    return (parts.netloc.removeprefix("www.") + (parts.path.rstrip("/") if "address" in sources[0] else ""))[:100]


# --- what it collected, on this server


class Kept:
    """The documents of a connector that are on this server, in the ways of a Bucket."""

    def __init__(self, folder: Path):
        self._folder = folder

    def _list(self) -> list[dict]:
        return [{"name": one["name"], "size": one["size"], "tag": one["digest"]}
                for one in sorted(read_known(self._folder).values(), key=lambda one: one["name"])
                if (self._folder / "kept" / one["name"]).is_file()]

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
    row = db.row("SELECT store FROM connectors WHERE name = ?", name)
    if row is None:
        return None
    return stores.bucket(row["store"], f"{name}/") if row["store"] else Kept(folder_of(data_dir, name))


def left_out(db: Database, stores: Stores, name: str) -> tuple[str, ...]:
    """How the names begin of what connectors put in this bucket. It is for those whom a connector is shared with, and not
    for everyone who may choose the bucket for an agent. Another store can be the same bucket."""
    all_of = {one["name"]: one["settings"] for one in stores.all() if one["kind"] == "s3"}
    if name not in all_of:
        return ()
    mine, found = all_of[name], []
    for row in db.rows("SELECT name, store FROM connectors WHERE store != ''"):
        its = all_of.get(row["store"])
        if its is None or any(its[one] != mine[one] for one in ("endpoint", "bucket")):
            continue
        folder = f"{its['prefix']}{row['name']}/"
        if folder.startswith(mine["prefix"]):
            found.append(folder[len(mine["prefix"]):])
        elif mine["prefix"].startswith(folder):
            return ("",)  # all of it
    return tuple(found)


def may_open(connector: dict, user: str, groups) -> bool:
    return user == connector["owner"] or user in connector["people"] or not set(groups).isdisjoint(connector["groups"])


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


def _files(found) -> dict[str, dict]:
    """The documents of a result. Raises ValueError if it was not made by collect.py as it should be."""
    if not isinstance(found, dict) or len(found) > MAX_FILES:
        raise ValueError
    files, names = {}, set()
    for address, one in found.items():
        good = (isinstance(one, dict) and _good_name(one.get("name")) and one["name"] not in names
                and re.fullmatch(r"[0-9a-f]{64}", str(one.get("digest"))) and type(one.get("size")) is int
                and 0 <= one["size"] <= MAX_FILE
                and (one.get("file") is None or re.fullmatch(r"\d{6}", str(one["file"]))))
        if not good:
            raise ValueError
        names.add(one["name"])
        files[address] = {"name": one["name"], "digest": one["digest"], "size": one["size"], "file": one.get("file"),
                          **{key: _text(one.get(key)) for key in ("fetched", "etag", "modified")}}
    return files


# --- all of them


class Connectors:
    def __init__(self, settings: ControlSettings, db: Database, driver: Driver, stores: Stores, alerts: Alerts,
                 clock=time.time, client=lambda: httpx.AsyncClient(trust_env=False)):
        self._settings, self._db, self._driver, self._stores = settings, db, driver, stores
        self._alerts, self._clock, self._client = alerts, clock, client
        self._looks: dict[str, dict] = {}
        self._progress: dict[str, dict] = {}
        self._lock = threading.RLock()  # of _looks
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
            **{key: row[key] for key in ("name", "title", "every", "store", "note", "last_at", "next_at", "documents",
                                         "created_at", "created_by", "owner", "stopped")},
            **{key: json.loads(row[key]) for key in ("sources", "last", "groups", "people")},
            "state": "stopped" if row["stopped"] else "collecting" if row["run"] else "waiting" if due else row["state"],
            "progress": self._progress.get(row["name"]) if row["run"] else None}

    def create(self, given: dict, taken, who: str, owner: str, groups=None) -> dict:
        """taken: names that folders and stores have. groups: the owner's, if they matter. Raises ValueError and StoreError."""
        found, store = check(given), given.get("store", "")
        if store and store not in self.places(groups):
            raise ValueError("You cannot put documents there. An administrator can allow it under Document stores")
        slug = re.sub(r"[^a-z0-9]+", "-", found["title"].lower()).strip("-")[:40].strip("-") or "documents"
        used, name, number = {*taken, *self.names()}, slug, 2
        while name in used:
            name, number = f"{slug}-{number}", number + 1
        if store and asyncio.run(self._listed(store, name)):
            raise ValueError(f"There are files in the folder {name} of that bucket already. Give the connector another name")
        now = self._clock()
        self._db.write(
            "INSERT INTO connectors (name, title, sources, every, store, next_at, created_at, created_by, owner) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            name, found["title"], json.dumps(found["sources"]), found["every"], store, now, now, who, owner)
        self._wake.set()
        return self.get(name)

    def change(self, name: str, given: dict) -> dict:
        before = self.get(name)
        if given.get("store", before["store"]) != before["store"]:
            raise ValueError("Where the documents are kept cannot be changed. Make a new connector for another place")
        found = check(given)
        again = found["sources"] != before["sources"]
        wait = EVERY[found["every"]]
        next_at = self._clock() if again else None if wait is None else (before["last_at"] or self._clock()) + wait
        if before["state"] == "collecting" and not again:
            next_at = None  # it is set when that run ends
        self._db.write("UPDATE connectors SET title = ?, sources = ?, every = ?, next_at = ?, trim = max(trim, ?) WHERE name = ?",
                       found["title"], json.dumps(found["sources"]), found["every"], next_at, int(again), name)
        self._wake.set()
        return self.get(name)

    def collect(self, name: str, trim: bool = False) -> None:
        """Now. trim: also if most of the documents are to be removed for it."""
        if self.get(name)["stopped"]:
            raise ValueError("It is stopped. Start it again first")
        self._db.write("UPDATE connectors SET next_at = ?, trim = max(trim, ?) WHERE name = ?", self._clock(), int(trim), name)
        self._wake.set()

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

    def look(self, given: list, who: str) -> str:
        sources = check({"sources": given})["sources"]
        with self._lock:
            if sum("found" not in one for one in self._looks.values()) >= LOOKS:
                raise ValueError("Others are looking at sites right now. Try again in a moment")
            look = f"look-{secrets.token_hex(6)}"
            self._looks[look] = {"at": self._clock(), "run": secrets.token_hex(8), "who": who}
        try:
            self._prepare(look, {"sources": sources, "look": True})
            self._driver.collect(look, self._looks[look]["run"])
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
                "first": [{"name": _text(f.get("name")), "kind": _text(f.get("kind"), 10)} for f in first[:10] if isinstance(f, dict)],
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

    def _prepare(self, name: str, job: dict) -> None:
        folder = self._folder(name)
        shutil.rmtree(folder / "out", ignore_errors=True)
        for part in ("job", "out"):
            (folder / part).mkdir(parents=True, exist_ok=True)
        collect.write_json(folder / "job" / "job.json", job)

    async def _listed(self, store: str, name: str) -> set[str]:
        async with self._client() as http:
            return {one["name"] for one in await self._place(store, name, http).list()}

    def _place(self, store: str, name: str, http):
        return self._stores.for_writing(store, f"{name}/", http) if store else Kept(self._folder(name))

    def tick(self) -> None:
        there = {one["id"]: one for one in self._driver.collectors()}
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
                self._db.write("DELETE FROM connectors WHERE name = ?", name)
            elif row["run"] and row["stopped"]:
                self._driver.drop_collector(name)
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
            there = asyncio.run(self._listed(row["store"], name))
            known = {address: one for address, one in read_known(self._folder(name)).items() if one["name"] in there}
            self._prepare(name, {"sources": json.loads(row["sources"]), "known": known, "trim": bool(row["trim"])})
            # Written first: a container whose run is not known would be removed.
            self._db.write("UPDATE connectors SET run = ?, run_at = ?, trim = 0, next_at = NULL WHERE name = ?",
                           run, self._clock(), name)
            self._driver.collect(name, run)
        except (LaunchError, StoreError, VaultError, OSError) as exc:
            self._ended(row, f"It could not begin: {exc}", failed=True)
            return False
        self._progress[name] = {"done": 0, "total": None}
        return True

    def _watch(self, row: dict, container: dict | None) -> bool:
        """Whether it is still at work."""
        name = row["name"]
        if container and container["run"] == row["run"] and container["running"]:
            if self._clock() - row["run_at"] <= RUN_SECONDS:
                found = _json(self._folder(name) / "out" / "progress.json", 10**5) or {}
                self._progress[name] = {"done": _count(found.get("done")), "total": _count(found.get("total")) or None}
                return True
        self._driver.drop_collector(name)  # before anything is read, so that it cannot change meanwhile
        result = _json(self._folder(name) / "out" / "result.json")
        try:
            files = _files((result or {}).get("files"))
        except ValueError:
            container = container or {}
            why = (NO_CONNECTORS if container.get("no_image") else
                   "It ran out of memory" if container.get("out_of_memory") else "It was cut short")
            self._ended(row, f"{why}. The documents from before are still there.", failed=True)
        else:
            self._take(row, result, files)
        shutil.rmtree(self._folder(name) / "out", ignore_errors=True)
        return False

    def _take(self, row: dict, result: dict, files: dict[str, dict]) -> None:
        """Puts what is new in its place, and removes what the site no longer has, unless that is most of it."""
        folder = self._folder(row["name"])
        job = _json(folder / "job" / "job.json") or {}
        known = read_known(folder)
        gone = [address for address in known if address not in files]
        failed, stopped = _reasons(result.get("failed")), _text(result.get("stopped"))
        few = not files or (len(known) >= FEW and 2 * len(gone) > len(known))
        note, held = "", 0
        if not files:
            note = f"Nothing could be collected. {next(iter(failed.values()), 'No documents were found there')}."
        elif stopped:
            note = f"{stopped}."
        if result.get("whole") is not True:
            gone = []
        elif gone and few and not job.get("trim"):
            note = f"{len(gone)} of {len(known)} documents are no longer on the site. That may be a mistake, so they are kept."
            held, gone = len(gone), []
        try:
            counts = asyncio.run(self._put(row, folder, known, files, gone))
        except (StoreError, VaultError, OSError) as exc:
            return self._ended(row, f"The documents could not be put in their place. {exc}", failed=True)
        self._ended(row, note, failed=not files and not job.get("trim"), last=counts | {
            "held": held, "failed": failed, "failures": _count(result.get("failures")),
            "left_out": _counts(result.get("left_out"))})

    async def _put(self, row: dict, folder: Path, known: dict, files: dict, gone: list[str]) -> dict:
        now, added, changed = dict(known), 0, 0
        async with self._client() as http:
            place = self._place(row["store"], row["name"], http)
            old = []
            try:
                for address, one in files.items():
                    file, before = one.pop("file"), known.get(address)
                    if file is None:
                        if before is None or before["digest"] != one["digest"]:
                            raise StoreError("What was collected does not fit together")
                        now[address] = one | {"name": before["name"]}
                        continue
                    path = folder / "out" / file
                    about = path.lstat()
                    if not stat.S_ISREG(about.st_mode) or about.st_size != one["size"]:
                        raise StoreError("What was collected does not fit together")
                    # A page's digest is of its text, and the storage wants that of the file.
                    await place.put(one["name"], path, one["size"], await asyncio.to_thread(_digest, path))
                    now[address] = one
                    added, changed = added + (before is None), changed + (before is not None)
                    if before and before["name"] != one["name"]:
                        old.append(before["name"])
                old += [now.pop(address)["name"] for address in gone]
            finally:
                collect.write_json(folder / "known.json", now)
            for name in set(old) - {one["name"] for one in now.values()}:
                await place.remove(name)
        return {"added": added, "changed": changed, "removed": len(gone)}

    def _ended(self, row: dict, note: str, failed: bool = False, last: dict | None = None) -> None:
        name, now, wait = row["name"], self._clock(), EVERY[row["every"]]
        failures = row["failures"] + 1 if failed else 0
        if failed and wait is not None:
            wait = RETRY[failures - 1] if failures <= len(RETRY) else wait
        state = "look" if note else "good"
        self._progress.pop(name, None)
        self._db.write(
            "UPDATE connectors SET run = '', state = ?, note = ?, last = ?, last_at = ?, failures = ?, documents = ?, "
            # Someone may have asked for another run meanwhile.
            "next_at = CASE WHEN run != '' AND next_at IS NOT NULL THEN next_at ELSE ? END WHERE name = ?",
            state, note[:1000], json.dumps(last or {}), now, failures, len(read_known(self._folder(name))),
            None if wait is None else now + wait, name)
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

    def begin(self) -> None:
        threading.Thread(target=self.run, name="connectors", daemon=True).start()

    def end(self) -> None:
        """Those at work are left running."""
        self._stopping.set()
        self._wake.set()


def _digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()
