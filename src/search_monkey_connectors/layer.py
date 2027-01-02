"""One way to use all services of Unstructured Ingest: list what is there, and fetch one document.

Nothing else imports the library, and nothing here is about one service, but for the few lines under "what the library leaves to
others". It is only in the image of connectors.

What the library says when something fails can hold a password or what a service sent, so it never leaves this file.
"""

import asyncio
import base64
import json
import logging
import os
import shutil
import signal
import socket
import threading
import warnings
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path, PurePosixPath

from .library import models
from .reach import Refused
from .services import LIBRARY, about, environment, for_library

STEP_SECONDS = 600  # for one document, or for the next one of a list


class Late(BaseException):
    """Not an Exception, so that no part of a library takes it for one that it can try again after."""


@contextmanager
def _in_time(seconds: float):
    def ring(*_):
        raise Late

    if threading.current_thread() is not threading.main_thread() or not hasattr(signal, "SIGALRM"):  # Windows has no alarm
        yield
        return
    before = signal.signal(signal.SIGALRM, ring)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


@dataclass
class Entry:
    """One document of a service, as the list has it."""

    id: str
    path: str  # below the folder that was asked for
    size: int = 0  # 0: the service does not say
    modified: str = ""  # as in the headers of a web page
    mark: str = ""  # is another one if the document has changed; empty: the service does not say
    url: str = ""
    raw: object = field(default=None, repr=False)


def _when(value) -> str:
    try:
        found = datetime.fromtimestamp(float(value), timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        try:
            found = datetime.fromisoformat(str(value))
        except ValueError:
            return ""
        found = found.replace(tzinfo=timezone.utc) if found.tzinfo is None else found.astimezone(timezone.utc)
    return format_datetime(found, usegmt=True)


def _plain_path(text: str) -> str:
    """Empty if it would lead anywhere else."""
    parts = [one for one in str(text).split("/") if one not in ("", ".")]
    return "" if ".." in parts else "/".join(parts)


class Service:
    """guard: see reach.py; without one, nothing is held back. Raises Refused, in words for people."""

    def __init__(self, kind: str, given: dict, room: Path, below: str = "", host_key: str = "", guard=None):
        self.kind, self.title, self.host_key = kind, about(kind)["title"], host_key
        self._room, self._guard = room, guard
        self._told, self._environment = for_library(kind, given, below), environment(kind, given)
        # A service that cannot begin at a folder gives all of it, and the rest is left out here.
        self._below = below if below and not about(kind).get("inside") else ""
        self._loop, self._missed = asyncio.new_event_loop(), False
        with self._plainly():
            self._build()

    def _build(self) -> None:
        warnings.filterwarnings("ignore")
        logging.disable(logging.CRITICAL)
        import unstructured_ingest.processes.connectors  # noqa: F401  fills the registry
        from unstructured_ingest.processes.connector_registry import source_registry

        entry, told = source_registry[self.kind], self._told
        for name, value in self._environment.items():  # another service of this kind may have set it before
            os.environ.pop(name, None)
            if value:
                os.environ[name] = value
        if self.kind == "sftp":
            self.host_key = told["connection"]["host_public_key"] = self.host_key or _host_key(told["connection"])
        access = models(entry)["access"](**told["access"])
        connection = entry.connection_config(access_config=access, **told["connection"])
        self._indexer = entry.indexer(connection_config=connection, index_config=entry.indexer_config(**told["index"]))
        self._indexer.precheck()
        if self.kind == "sharepoint" and connection.library:
            _library_is_there(connection)
        more = {"protocol": self._indexer.index_config.protocol} if hasattr(self._indexer.index_config, "protocol") else {}
        self._downloader = entry.downloader(connection_config=connection, **more,
                                            download_config=entry.downloader_config(download_dir=self._room, **told["download"]))

    def entries(self):
        """All documents, one after the other. Raises at the end if some could not be listed, so that they are not taken for gone."""
        self._missed = False
        with self._plainly():
            _tell_what_is_left_out(self._note)
            found = self._indexer.run_async() if self._indexer.is_async() else self._indexer.run()
        while True:
            with self._plainly():
                try:
                    one = self._loop.run_until_complete(anext(found)) if hasattr(found, "__anext__") else next(found)
                except (StopIteration, StopAsyncIteration):
                    break
                entry = self._entry(one)
            if entry and (not self._below or entry.path.startswith(f"{self._below}/")):
                yield entry
        if self._missed:
            raise Refused(f"{self.title} did not show everything: a part of it could not be listed, or may not be read")

    def _note(self, *_, **__) -> None:
        self._missed = True

    def _entry(self, one) -> Entry | None:
        names, about_it = one.source_identifiers, one.metadata
        path, start = names.relative_path or names.filename, self._told["index"].get("path", "").strip("/")
        if start and names.fullpath.strip("/").startswith(f"{start}/"):
            path = names.fullpath.strip("/").removeprefix(f"{start}/")
        if not (path := _plain_path(path)):
            return None
        size = about_it.filesize_bytes if isinstance(about_it.filesize_bytes, int) else 0
        mark = about_it.version or (f"{size} {about_it.date_modified}" if size and about_it.date_modified else "")
        url = about_it.url if str(about_it.url or "").startswith("https://") else ""
        return Entry(str(one.identifier), path, size, _when(about_it.date_modified) if about_it.date_modified else "", str(mark)[:299], url, one)

    def written(self, entry: Entry) -> str:
        """All that it takes to fetch it later, also by another container."""
        return entry.raw.model_dump_json()

    def again(self, written: str) -> Entry:
        from unstructured_ingest.data_types.file_data import file_data_from_dict

        with self._plainly():
            found = self._entry(file_data_from_dict(json.loads(written)))
        if found is None:
            raise Refused("There is no such document", True)
        return found

    def get(self, entry: Entry) -> list[tuple[str, Path]]:
        """What it is called with its folder, and the file; more than one if something belongs to it. They are there until the next call."""
        self.clear()
        self._room.mkdir(parents=True)
        with self._plainly():
            run = self._downloader
            found = self._loop.run_until_complete(run.run_async(file_data=entry.raw)) if run.is_async() else run.run(file_data=entry.raw)
            files, folder = [], str(PurePosixPath(entry.path).parent)
            for one in found if isinstance(found, list) else [found]:
                path = Path(one["path"])
                if path.is_symlink() or not path.resolve().is_relative_to(self._room.resolve()) or not path.is_file():
                    continue
                files.append((path.name if folder == "." else f"{folder}/{path.name}", path))
        if not files:
            raise Refused(f"{self.title} did not give this document")
        return files

    def clear(self) -> None:
        shutil.rmtree(self._room, ignore_errors=True)

    @contextmanager
    def _plainly(self):
        held_back = self._guard.held_back if self._guard else 0
        try:
            with _in_time(STEP_SECONDS):
                yield
        except (Refused, StopIteration, StopAsyncIteration, GeneratorExit, KeyboardInterrupt):
            raise
        except Late:
            raise Refused(f"{self.title} did not answer in time") from None
        except BaseException as exc:
            if self._guard and self._guard.held_back > held_back:
                raise Refused("This server is inside a private network. An administrator can allow that under Document stores, with “It is in our own network”") from None
            why, gone = say(exc, self.title, self.kind)
            raise Refused(why, gone) from None


# --- in words for people


def _status(exc: BaseException) -> int:
    for name in ("status_code", "status", "code"):
        if isinstance(value := getattr(exc, name, None), int) and 400 <= value < 600:
            return value
    answer = getattr(exc, "response", None)
    if isinstance(answer, dict):  # of Amazon's library
        value = answer.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return value if isinstance(value, int) else 0
    value = getattr(answer, "status_code", None) or getattr(answer, "status", None)
    return value if isinstance(value, int) else 0


KNOWN = (  # by what is in the name of a class, if it has no status
    (("Authentication", "Auth", "Permission", "Forbidden", "LoginFailure"), 401), (("NotFound", "NoSuch"), 404), (("RateLimit", "Throttl"), 429),
    (("Timeout",), 408), (("Certificate", "SSL"), 495), (("gaierror", "NameResolution", "BadHostKey"), 0))


def say(exc: BaseException, title: str, kind: str = "") -> tuple[str, bool]:
    """Why it failed, and whether it is because the thing is not there. Only from kinds and numbers of errors, never from their text."""
    chain, seen = [], exc
    while seen is not None and len(chain) < 10:
        chain.append(seen)
        seen = seen.__cause__ or seen.__context__
    if wrong := next((one for one in chain if hasattr(one, "errors") and type(one).__name__ == "ValidationError"), None):
        try:
            places = {str(each["loc"][-1]) for each in wrong.errors(include_input=False, include_context=False) if each.get("loc")}
        except (TypeError, KeyError, ValueError):
            places = set()
        known = {one["name"] for one in LIBRARY.get(kind, {"fields": ()})["fields"]}
        named = ", ".join(sorted(places & known))
        return f"{title} cannot use these settings" + (f" ({named})" if named else ". Is a key or password incomplete?"), False
    names = [type(one).__name__ for one in chain]
    if any("BadHostKey" in one for one in names):
        return ("The server is another one than before: it has a new key. If that is right, an administrator can save the service again, "
                "with its password"), False
    if any(isinstance(one, socket.gaierror) or "NameResolution" in type(one).__name__ for one in chain):
        return f"There is no server of that name for {title}", False
    codes = [_status(one) for one in chain] + [code for words, code in KNOWN for name in names if any(word in name for word in words)]
    codes += [404 for one in chain if isinstance(one, FileNotFoundError)]
    if any(code in (401, 403) for code in codes):
        return f"{title} did not accept the key or password, or it may not read this", False
    if 404 in codes:
        return f"{title} has no such folder or document", True
    if 429 in codes:
        return f"{title} asks to slow down. It is tried again later", False
    if 495 in codes:
        return f"The certificate of {title} is not valid", False
    if 408 in codes:
        return f"{title} did not answer in time", False
    if any(isinstance(one, (ConnectionError, OSError)) or "Connect" in type(one).__name__ for one in chain):
        return f"{title} cannot be reached ({names[-1]})", False
    return f"{title} could not be read ({names[0]})", False


# --- what the library leaves to others


def _tell_what_is_left_out(note) -> None:
    """It goes on without a folder or page that it cannot list, and at most writes that in its log. What it writes is not looked at."""
    from fsspec.asyn import AsyncFileSystem
    from fsspec.spec import AbstractFileSystem

    for kind, name in ((AbstractFileSystem, "walk"), (AsyncFileSystem, "_walk")):
        plain = getattr(kind, name)
        plain = getattr(plain, "plain", plain)

        def walk(self, *given, plain=plain, **more):
            return plain(self, *given, **{"on_error": note, **more})

        walk.plain = plain
        setattr(kind, name, walk)
    log = logging.getLogger("unstructured_ingest")
    log.error = log.exception = log.critical = note


def _host_key(told: dict) -> str:
    """The key of an SFTP server, by which it is known again. The library checks it only if it is told which one is right."""
    import paramiko

    with socket.create_connection((told["host"], told.get("port", 22)), timeout=20) as line:
        transport = paramiko.Transport(line)
        try:
            transport.get_security_options().key_types = ("ssh-ed25519", "rsa-sha2-512", "rsa-sha2-256")
            transport.start_client(timeout=20)
            key = transport.get_remote_server_key()
        except paramiko.SSHException:
            raise Refused("The server does not answer as an SFTP server should, or only has a key of an old kind") from None
        finally:
            transport.close()
    return base64.b64encode(key.asbytes()).decode()


def _library_is_there(connection) -> None:
    """With a wrong name, the library would quietly take the usual one of the site instead."""
    site = connection.get_client().sites.get_by_url(connection.site).get().execute_query()
    names = [one.name for one in site.drives.get().execute_query()]
    if connection.library not in names:
        raise Refused(f"The site has no document library called {connection.library}. It has: {', '.join(names[:10])}")
