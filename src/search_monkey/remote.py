"""Documents that are kept elsewhere, such as in an S3 bucket. The control plane fetches them.

A file is here only while it is read. The index then has its text, and what the listing says of
size and version shows whether it has changed, so it is fetched again only if it has.
"""

import hashlib
import json
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import NamedTuple
from urllib.parse import quote, unquote, urlencode

from .config import Settings
from .formats import good_address

FETCHED = "fetched"  # in the workspace
TITLE = ".title"  # beside a fetched file
KEEP = 500 * 1024**2  # bytes of fetched files, so that a run does not fetch most of them twice
LIST_AGAIN = 20  # seconds; one look at the documents asks for the list more than once
TIMEOUT = 300


class Unreachable(OSError):
    """Says nothing about the file itself, so it is tried again."""


class Stat(NamedTuple):
    st_size: int
    st_mtime_ns: int  # made from the version, since only a difference matters


def _open(settings: Settings, path: str):
    request = urllib.request.Request(
        f"{settings.documents_url}/{path}", headers={"Authorization": f"Bearer {settings.gateway_secret}"})
    try:
        return urllib.request.urlopen(request, timeout=TIMEOUT)
    except urllib.error.HTTPError as exc:
        try:
            why = json.loads(exc.read(10_000))["error"]
        except (ValueError, KeyError, TypeError):
            why = f"status {exc.code}"
        raise Unreachable(why) from exc


@dataclass(frozen=True)
class RemoteFile:
    """Has what the ingestion uses of a Path."""

    settings: Settings = field(repr=False)
    source: str
    name: str
    size: int  # -1: not known before it is fetched
    tag: str
    address: str = ""  # the web page it is on, if the control plane says so

    @property
    def stem(self) -> str:
        return PurePosixPath(self.name).stem

    def stat(self) -> Stat:
        return Stat(self.size, int(hashlib.sha256(self.tag.encode()).hexdigest()[:15], 16))

    def fetch(self) -> Path:
        """The file, here for a while."""
        folder = self.settings.data_dir / FETCHED
        folder.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(json.dumps([self.source, self.name, self.tag]).encode()).hexdigest()
        target = folder / f"{key}{PurePosixPath(self.name).suffix.lower()}"
        if target.exists():
            return target
        there = sorted(folder.iterdir(), key=lambda path: path.stat().st_mtime_ns)
        while there and sum(path.stat().st_size for path in there) + self.size > KEEP:
            there.pop(0).unlink()
        # A part of its own, as the page that shows a document may fetch it at the same time as the ingestion.
        part = target.with_suffix(f".{os.getpid()}-{threading.get_ident()}.part")
        titled = target.with_suffix(TITLE)
        try:
            with _open(self.settings, f"{quote(self.source)}/{quote(self.name)}?{urlencode({'tag': self.tag})}") as reply:
                with part.open("wb") as file:
                    shutil.copyfileobj(reply, file, 1024**2)
                size = int(reply.headers.get("content-length") or -1) if self.size < 0 else self.size
                if title := unquote(reply.headers.get("x-title") or ""):
                    titled.write_text(title, encoding="utf-8")
        except Unreachable:
            raise
        except OSError as exc:
            raise Unreachable(f"{type(exc).__name__}: {exc}") from exc
        if part.stat().st_size != size:
            part.unlink()
            raise Unreachable("it did not arrive whole")
        return part.replace(target)


def title_of(path: Path) -> str:
    """What a fetched document is called, if its file has a name that tells people nothing."""
    try:
        return path.with_suffix(TITLE).read_text(encoding="utf-8")
    except OSError:
        return ""


def local(file: "Path | RemoteFile") -> Path:
    return file.fetch() if isinstance(file, RemoteFile) else file


def forget_fetched(settings: Settings) -> None:
    shutil.rmtree(settings.data_dir / FETCHED, ignore_errors=True)


_listed: dict[tuple[str, str], tuple[float, dict[str, RemoteFile]]] = {}


def files(settings: Settings, source: str) -> dict[str, RemoteFile]:
    """All that is there, by name. Raises Unreachable."""
    key = (settings.documents_url, source)
    when, found = _listed.get(key, (float("-inf"), {}))
    if time.monotonic() - when < LIST_AGAIN:
        return found
    try:
        with _open(settings, quote(source)) as reply:
            listed = json.load(reply)["files"]
        found = {
            one["name"]: RemoteFile(settings, source, one["name"], int(one["size"]), str(one["tag"]),
                                    good_address(one.get("address")) or "")
            for one in sorted(listed, key=lambda one: one["name"])
        }
    except Unreachable:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Unreachable(f"{type(exc).__name__}: {exc}") from exc
    _listed[key] = (time.monotonic(), found)
    return found
