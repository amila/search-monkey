"""Services that agents read straight, such as SharePoint or an SFTP server, in the ways of a bucket.

The library for them is only in the image of connectors, and it must not run in here or in an agent. So while an agent reads, a
container of that image fetches for it; see search_monkey_connectors/hand.py. It leaves each document in its folder, from where it is
passed on and deleted. What stays is the list of what is there, in a small database for each service, so that an agent can ask
for it as often as it likes.
"""

import asyncio
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import stat
import sys
import threading
import time
from concurrent.futures import Future
from contextlib import asynccontextmanager, closing
from itertools import count
from pathlib import Path
from urllib.parse import quote

from search_monkey_connectors import collect
from search_monkey_connectors.hand import WEB

from .connectors import MAX_FILES, _json, _near, _Open, _text, burn, folder_of, prepare
from .launcher import NO_CONNECTORS, Driver, LaunchError
from .passwords import VaultError
from .services import Services
from .settings import ControlSettings
from .stores import StoreError, _plain

AT_ONCE = 3  # services at work at the same time, of 1 GB each
LIST_AGAIN = 3600  # seconds that a list is good for
TRY_AGAIN = 600  # after something failed
IDLE = 60
RENEWED = 1800  # seconds after which a container is replaced, since what it signed in with may end
PATIENCE = 240  # seconds that an agent is kept waiting; it gives up after 300
STEP = 0.1
ALIVE_EVERY = 5
MAX_LIST = 500 * 1024**2
MAX_LINE = 200_000


class _Work:
    """What is asked of one service."""

    def __init__(self):
        self.new: list[tuple[int, dict]] = []
        self.waiting: dict[int, tuple[dict, Future]] = {}
        self.stopped = False


class Feeds:
    def __init__(self, settings: ControlSettings, driver: Driver, services: Services, clock=time.time, sleep=time.sleep):
        self._settings, self._driver, self._services, self._clock, self._sleep = settings, driver, services, clock, sleep
        self._lock, self._turns = threading.RLock(), threading.BoundedSemaphore(AT_ONCE)
        self._at_work: dict[str, _Work] = {}
        self._alone: dict[str, threading.Lock] = {}  # one container for each service, also while the one before is being removed
        self._numbers = count(1)
        self._renew: set[str] = set()  # someone asked for a new list
        self._lists: dict[str, Future] = {}  # that are being made
        self._failed: dict[tuple, tuple[float, str]] = {}

    def reader(self, name: str) -> "Feed | None":
        return Feed(self, name) if self._services.get(name) else None

    def busy(self, name: str) -> bool:
        """Whether a container of this name is one of these."""
        with self._lock:
            return name in self._at_work

    def problem(self, name: str) -> str:
        return self._failed.get((name,), (0, ""))[1]

    def renew(self, name: str) -> None:
        """The next one who asks for the list gets a new one."""
        with self._lock:
            self._renew.add(name)
            self._failed = {key: why for key, why in self._failed.items() if key[0] != name}

    def forget(self, name: str) -> None:
        """It is another place now, or none."""
        with self._lock:
            if work := self._at_work.get(name):
                work.stopped = True
            self._lists.pop(name, None)
            self.renew(name)
            self._renew.discard(name)
            self._place(name).unlink(missing_ok=True)

    def _place(self, name: str) -> Path:
        folder_of(self._settings.data_dir, name)  # checks the name
        return self._settings.data_dir / "services" / f"{name}.db"

    # --- the list

    def listing(self, name: str) -> tuple[bool, Future | None]:
        """Whether there is a list that will do, and the one being made. Raises StoreError."""
        with self._lock:
            when, why = self._failed.get((name,), (0, ""))
            try:
                age = self._clock() - self._place(name).stat().st_mtime
            except FileNotFoundError:
                age = None
            if name not in self._renew:
                if why and self._clock() - when < TRY_AGAIN:
                    raise StoreError(why)
                if age is not None and age < LIST_AGAIN:
                    return True, None
            waits = age is None or name in self._renew
            if name not in self._lists:
                self._lists[name] = self._ask(name, {"list": True})
            return not waits, self._lists[name]

    def rows(self, name: str) -> list[dict]:
        try:
            with closing(sqlite3.connect(f"file:{quote(str(self._place(name)))}?mode=ro", uri=True)) as db:
                return [{"name": one, "size": -1, "tag": tag} for one, tag in db.execute("SELECT name, tag FROM documents ORDER BY name")]
        except sqlite3.OperationalError:
            raise StoreError("The list of its documents is gone. It is made again") from None

    def _written(self, name: str, document: str, tag: str) -> str:
        try:
            with closing(sqlite3.connect(f"file:{quote(str(self._place(name)))}?mode=ro", uri=True)) as db:
                found = db.execute("SELECT tag, written FROM documents WHERE name = ?", (document,)).fetchone()
        except sqlite3.OperationalError:
            found = None
        if found is None:
            raise StoreError("There is no such file")
        if tag and found[0] != tag:
            raise StoreError("The file has changed meanwhile")
        return found[1]

    def _known(self, name: str) -> dict[str, list]:
        if not self._place(name).exists():
            return {}
        with closing(sqlite3.connect(self._place(name))) as db:
            return {one: more for one, *more in db.execute("SELECT id, mark, suffix, tag FROM documents")}

    def _take(self, name: str, listed: Path, whole: bool) -> None:
        """Makes the new list. If it broke off, what was there before stays in it, so that nothing is taken for gone."""
        place = self._place(name)
        place.parent.mkdir(exist_ok=True)
        made = place.with_suffix(".new")
        made.unlink(missing_ok=True)
        with closing(sqlite3.connect(made)) as db:
            db.execute("CREATE TABLE documents (id TEXT PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE, mark TEXT, suffix TEXT, tag TEXT, written TEXT)")
            for one in _lines(listed):
                _add(db, one)
            if not whole and place.exists():
                with closing(sqlite3.connect(place)) as old:
                    for id_, *more in old.execute("SELECT id, name, mark, suffix, tag, written FROM documents"):
                        if not db.execute("SELECT 1 FROM documents WHERE id = ?", (id_,)).fetchone():
                            _add(db, dict(zip(("id", "name", "mark", "suffix", "tag", "written"), (id_, *more))))
            db.commit()
        os.utime(made, (self._clock(),) * 2)
        made.replace(place)

    # --- one document

    def file(self, name: str, document: str, tag: str) -> Future:
        """Raises StoreError."""
        for key in ((name,), (name, document, tag)):
            when, why = self._failed.get(key, (0, ""))
            if why and self._clock() - when < TRY_AGAIN and not (len(key) == 1 and self.busy(name)):
                raise StoreError(why)  # agents ask again at every look
        return self._ask(name, {"written": self._written(name, document, tag), "document": (name, document, tag)})

    # --- one document that a connector left where it is

    @asynccontextmanager
    async def left(self, address: str, one: dict):
        """one: as the connector knows it. Raises StoreError."""
        ref = one["ref"]
        name = ref.get("service", WEB)
        ask = {"written": ref["written"], "part": ref["part"]} if "service" in ref else {"url": address, "when": one["fetched"]}
        key = (name, address, one["digest"])
        when, why = self._failed.get(key, (0, ""))
        if why and self._clock() - when < TRY_AGAIN:
            raise StoreError(why)
        if name != WEB and not self._services.get(name):
            raise StoreError("This service is no longer set up")
        found = await Feed(self, name)._wait(self._ask(name, ask | {"document": key}), "The source did not give this document in time")
        try:
            yield found
        finally:
            found.close()

    # --- the container

    def _ask(self, name: str, what: dict) -> Future:
        future: Future = Future()
        with self._lock:
            work = self._at_work.get(name)
            if begins := work is None or work.stopped:
                work = self._at_work[name] = _Work()
            work.new.append((number := next(self._numbers), what))
            work.waiting[number] = (what, future)
        if begins:
            threading.Thread(target=self._serve, args=(name, work), name=f"service {name}", daemon=True).start()
        return future

    def _serve(self, name: str, work: _Work) -> None:
        why, ended = "It was cut short", True
        with self._lock:
            alone = self._alone.setdefault(name, threading.Lock())
        with alone, self._turns:
            if not work.stopped:
                try:
                    self._run(name, work)
                    ended = False
                except (LaunchError, VaultError, StoreError, ValueError) as exc:
                    why = str(exc)
                except Exception as exc:
                    print(f"  service {name}: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                try:
                    self._driver.drop_collector(name)
                    shutil.rmtree(folder_of(self._settings.data_dir, name), ignore_errors=True)
                except LaunchError:
                    pass  # the connectors' tick sees to it
        with self._lock:
            if self._at_work.get(name) is work:
                del self._at_work[name]
            if stopped := work.stopped:
                why = "The service was changed meanwhile"
            elif ended:
                self._failed[(name,)] = (self._clock(), why)  # also for what is asked next
            left, work.waiting = list(work.waiting.values()), {}
        for what, future in left:
            self._fails(name, what, future, why, keep=not stopped)

    def _fails(self, name: str, what: dict, future: Future, why: str, keep: bool = True) -> None:
        with self._lock:
            if keep:
                self._failed[(name,) if "list" in what else what["document"]] = (self._clock(), why)
            if "list" in what and self._lists.get(name) is future:
                del self._lists[name]
                self._renew.discard(name)
            if len(self._failed) > MAX_FILES:
                self._failed.clear()
        if not future.done():
            future.set_exception(StoreError(why))

    def _run(self, name: str, work: _Work) -> None:
        """Until nobody asks any more. Raises StoreError and others, with why it ended before that."""
        folder, run = folder_of(self._settings.data_dir, name), secrets.token_hex(8)
        told, passwords = ({}, {}) if name == WEB else self._services.for_job([name])
        self._driver.drop_collector(name)
        prepare(folder, {"hand": name, "services": told}, passwords)
        asks, out = folder / "job" / "asks", folder / "out"
        asks.mkdir()
        try:
            self._driver.collect(name, run, _near(told))
            began = last = alive = self._clock()
            opened = False
            while True:
                with self._lock:
                    new, work.new = work.new, []
                    if work.stopped:
                        return
                    idle = not work.waiting
                    if idle and (self._clock() - last > IDLE or self._clock() - began > RENEWED):
                        del self._at_work[name]  # whoever asks from now on begins another one
                        return
                for number, what in new:
                    if "list" in what:
                        collect.write_json(folder / "job" / "known.json", self._known(name))
                    collect.write_json(asks / f"{number:09d}.json", {key: value for key, value in what.items() if key != "document"})
                if not opened and (out / "progress.json").exists():
                    burn(folder)
                if not opened and (said := _json(out / "opened.json", 10**5)):
                    opened = True
                    self._services.note_host_keys(told, said.get("host_keys"))
                for number, (what, future) in list(work.waiting.items()):
                    if said := _json(out / f"{number:09d}.json", 10**5):
                        for place in (asks, out):
                            (place / f"{number:09d}.json").unlink(missing_ok=True)
                        self._answer(name, out, f"{number:09d}", what, future, said)
                        with self._lock:
                            del work.waiting[number]
                        last = self._clock()
                if self._clock() - alive > ALIVE_EVERY:
                    alive = self._clock()
                    one = next((c for c in self._driver.collectors() if c["id"] == name and c["run"] == run), {})
                    if not one.get("running"):
                        raise StoreError((said := _json(out / "result.json", 10**5)) and _text(said.get("problem"), 900) or (
                            f"{NO_CONNECTORS}" if one.get("no_image") else "It ran out of memory" if one.get("out_of_memory") else "It was cut short"))
                self._sleep(STEP)
        finally:
            burn(folder)

    def _answer(self, name: str, out: Path, number: str, what: dict, future: Future, said: dict) -> None:
        why = _text(said.get("problem"), 900)
        if "list" in what:
            if not why or type(said.get("count")) is int and said["count"] > 0:
                try:
                    self._take(name, out / f"{number}.list", not why)
                except (OSError, ValueError, sqlite3.Error) as exc:
                    why = f"The list of its documents could not be kept ({type(exc).__name__})"
            (out / f"{number}.list").unlink(missing_ok=True)
            if why:
                return self._fails(name, what, future, why)
            with self._lock:
                self._failed.pop((name,), None)
                self._renew.discard(name)
                if self._lists.get(name) is future:
                    del self._lists[name]
            future.set_result(None)
            return
        path = out / number
        try:
            if why:
                raise StoreError(why)
            opened = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            file = os.fdopen(opened, "rb")
            if not stat.S_ISREG(os.fstat(opened).st_mode):
                file.close()
                raise StoreError("What was fetched is not a file")
        except (StoreError, OSError) as exc:
            self._fails(name, what, future, why or (str(exc) if isinstance(exc, StoreError) else "It could not be fetched"))
        else:
            if future.set_running_or_notify_cancel():
                future.set_result(_Fetched(file, _text(said.get("title"), 200)))
            else:
                file.close()
        finally:
            path.unlink(missing_ok=True)  # an open one can still be read


def _lines(path: Path):
    opened = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(opened, "rb") as file:
        about = os.fstat(opened)
        if not stat.S_ISREG(about.st_mode) or about.st_size > MAX_LIST:
            raise ValueError
        for number, line in enumerate(iter(lambda: file.readline(MAX_LINE + 1), b"")):
            one = json.loads(line) if len(line) <= MAX_LINE and number < MAX_FILES else None
            if not isinstance(one, dict) or not all(isinstance(one.get(key), str) for key in ("id", "name", "mark", "suffix", "tag", "written")):
                raise ValueError
            yield one


def _add(db, one: dict) -> None:
    """Two that would have the same name both stay."""
    name = one["name"]
    if not _plain(name) or not one["tag"].isprintable() or len(name) > 2000:
        return
    if db.execute("SELECT 1 FROM documents WHERE name = ?", (name,)).fetchone():
        folder, slash, last = name.rpartition("/")
        stem, dot, end = last.rpartition(".")
        other = hashlib.sha256(one["id"].encode()).hexdigest()[:8]
        name = f"{folder}{slash}" + (f"{stem}-{other}.{end}" if stem else f"{last}-{other}")
    db.execute("INSERT OR IGNORE INTO documents VALUES (?, ?, ?, ?, ?, ?)", (one["id"], name, one["mark"], one["suffix"], one["tag"], one["written"]))


class _Fetched(_Open):
    def __init__(self, file, title: str):
        super().__init__(file)
        self.close = file.close
        if title:
            self.headers["x-title"] = quote(title)


class Feed:
    """The documents of one service, in the ways of a Bucket."""

    def __init__(self, feeds: Feeds, name: str):
        self._feeds, self._name = feeds, name

    async def _wait(self, future: Future, why: str):
        waiter = asyncio.wrap_future(future)
        try:
            return await asyncio.wait_for(asyncio.shield(waiter), PATIENCE)
        except TimeoutError:
            waiter.add_done_callback(_let_go)
            raise StoreError(why) from None
        except asyncio.CancelledError:
            waiter.add_done_callback(_let_go)
            raise

    async def list(self) -> list[dict]:
        ready, making = await asyncio.to_thread(self._feeds.listing, self._name)
        if not ready:
            await self._wait(making, "The list of all its documents is still being made. That can take a while the first time")
        return await asyncio.to_thread(self._feeds.rows, self._name)

    @asynccontextmanager
    async def file(self, name: str, tag: str):
        future = await asyncio.to_thread(self._feeds.file, self._name, name, tag)
        found = await self._wait(future, "The service did not give this document in time")
        try:
            yield found
        finally:
            found.close()


def _let_go(waiter) -> None:
    """Of what came too late."""
    if not waiter.cancelled() and not waiter.exception() and waiter.result():
        waiter.result().close()
