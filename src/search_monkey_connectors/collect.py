"""Fetches documents from lists of links, from websites and from services such as SharePoint. Runs once, in a container of its own.

    python -m search_monkey_connectors /collect

It reads job/job.json, and writes what it fetched to out/: a numbered file for each document that is new or has
changed, and result.json, which says what each is. The control plane checks that and puts the documents where they
belong; see control/connectors.py of search_monkey. Nothing here knows a monkey or a store. The passwords of the services that
the flow uses, and no others, are in job/passwords.json. The control plane deletes that once progress.json is there.

What comes from a site is never trusted. Only public addresses are asked, also after a redirect: the name is looked
up here, and the connection goes to the very address that was checked.
"""

import hashlib
import json
import mimetypes
import os
import re
import shutil
import sys
import tempfile
import time
from collections import Counter, deque
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import escape
from html.parser import HTMLParser
from itertools import chain
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx

from .convert import source_of, write_json
from .flow import LEFT, Way, named, numbered, simple
from .names import KINDS, folder_part, part, plain
from .reach import Guard, Refused, look_up, own, public
from .services import about, hosts
from .texts import MADE, MOST, heading, made, words_of

NAME = "SearchMonkey"  # to sites, and in their robots.txt
PAGES = ("text/html", "application/xhtml+xml")
MAX_FILE = 200 * 1024**2
MAX_PAGE = 20 * 1024**2
MAX_FILES = 50_000
MAX_SECONDS = 6 * 3600
FILE_SECONDS = 600
KEEP_FREE = 1024**3
PAUSE, LONGEST_PAUSE = 0.5, 10.0  # seconds between two requests to one site
REDIRECTS = 5
LOOK_PAGES, LOOK_SECONDS, LOOK_SHOWN = 12, 40, 8
LOOK_ENTRIES = 500  # of a service, which are only listed
LEAST_TEXT = 40  # letters of a page. One with less shows its text only in a browser, or has none
# Links to these are not documents, so they are not worth a word.
NOT_DOCUMENTS = {".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico", ".css", ".js", ".json", ".xml", ".rss", ".mp3",
                 ".mp4", ".mov", ".avi", ".webm", ".woff", ".woff2", ".ics", ".vcf"}


# --- addresses


def below(address: str) -> str:
    """The folder that a website's address stands for. Only what is in it is collected."""
    path = urlsplit(address).path
    last = path.rpartition("/")[2]
    return path if path.endswith("/") else path.rpartition("/")[0] + "/" if "." in last else path + "/"


def same_site(one: str, other: str) -> bool:
    return urlsplit(one).netloc.removeprefix("www.") == urlsplit(other).netloc.removeprefix("www.")


def suffix_of(address: str) -> str:
    return PurePosixPath(unquote(urlsplit(address).path)).suffix.lower()


# --- names of files


def file_name(address: str, suffix: str, given: str = "") -> str:
    """Where a document goes: the site, the folders of its address and its own name."""
    parts = urlsplit(address)
    *folders, last = [unquote(part) for part in parts.path.split("/") if part] or [""]
    if given and PurePosixPath(last).suffix.lower() != suffix:
        last = given
    stem = PurePosixPath(last)
    base = part(stem.stem if stem.suffix.lower() in (suffix, ".htm", ".php", ".asp", ".aspx", ".jsp") else last) or "index"
    if parts.query and not given:
        base += "-" + hashlib.sha256(parts.query.encode()).hexdigest()[:8]
    folders = [folder_part(one) for one in folders]
    if len(folders) > 7:
        folders = [*folders[:6], part("-".join(folders[6:]))]
    return "/".join([folder_part(parts.netloc.replace(":", "-")), *folders, base + suffix])


def facts_of(address: str, suffix: str, given: str = "", title: str = "", modified: str = "") -> dict:
    """What a name can be made of; see flow.py. The date is that of the document, or today if the site does not say."""
    site, *folders, last = file_name(address, suffix, given).split("/")
    name = last.removesuffix(suffix)
    try:
        day = parsedate_to_datetime(modified)
    except (ValueError, TypeError):
        day = datetime.now(timezone.utc)
    return {"site": site.removeprefix("www."), "folder": "/".join(folders), "name": name, "title": title or name,
            "year": f"{day.year:04d}", "month": f"{day.month:02d}", "day": f"{day.day:02d}"}


def address_in(kind: str, service: str, path: str) -> str:
    """What a document of a service is known by."""
    return f"{kind}://{service}/{quote(path)}"


def suffix_in(path: str) -> str:
    """Empty for a name that only has a dot in it, such as Plan 2.0"""
    suffix = PurePosixPath(path).suffix.lower()
    return suffix if re.fullmatch(r"\.[a-z][a-z0-9]{0,8}", suffix) else ""


def readable(suffix: str, group: str) -> bool:
    """XML is only what a service writes itself; in a folder it can be anything."""
    return suffix in KINDS or (suffix in MADE and (suffix != ".xml" or group == "pages"))


def facts_in(service: str, path: str, title: str = "", modified: str = "", by_title: bool = False) -> dict:
    """Like facts_of(), for a document of a service. The name of the service stands where that of the site would."""
    *folders, last = path.split("/")
    name = part(last.removesuffix(PurePosixPath(last).suffix) if suffix_in(last) else last) or "document"
    try:
        day = parsedate_to_datetime(modified)
    except (ValueError, TypeError):
        day = datetime.now(timezone.utc)
    return {"site": folder_part(service), "folder": "/".join(folder_part(one) for one in folders), "name": part(title) or name if by_title else name,
            "title": title or name, "year": f"{day.year:04d}", "month": f"{day.month:02d}", "day": f"{day.day:02d}"}


@dataclass
class Becomes:
    """What agents get of a file of a service."""

    suffix: str
    digest: str
    title: str = ""
    content: str | None = None  # instead of what is in the file

    @property
    def empty(self) -> bool:
        return self.content == ""

    def told(self, url: str, when: str) -> bytes:
        return b"" if self.empty else with_source(self.content, url, when) if self.suffix == ".html" and url else self.content.encode("utf-8", errors="replace")


def becomes(file: Path, suffix: str, url: str) -> Becomes:
    """Raises Refused."""
    size, page = file.stat().st_size, suffix in (".html", ".htm")
    if not size:
        return Becomes(suffix, hashlib.sha256().hexdigest(), content="")
    if size > (MOST if suffix in MADE or page else MAX_FILE):
        raise Refused("It is too large")
    if suffix in MADE:
        try:
            title, text = made(file.read_bytes(), suffix)
        except ValueError:
            raise Refused("It is damaged, or not what its name says") from None
        content = "".join((source_of(url) if url else "", f"# {title}\n\n" if title else "", text, "\n")) if text else ""
    elif page:
        content = decoded(file.read_bytes(), "")
        title, text = heading(content), words_of(content)
        if not text:
            content = ""
        elif title and not re.search(r"<title", content, re.I):
            content = f"<title>{escape(title)}</title>\n{content}"
    else:
        with file.open("rb") as opened:
            return Becomes(suffix, hashlib.file_digest(opened, "sha256").hexdigest())
    return Becomes(MADE.get(suffix, ".html"), hashlib.sha256(f"{title}\n{text}".encode(errors="replace")).hexdigest(), title, content)


# --- web pages


class Page(HTMLParser):
    """The links of a web page, its title and its text."""

    SILENT = ("script", "style", "template", "noscript")

    def __init__(self, text: str, address: str):
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self._base, self._title, self._words, self._silent, self._in_title = address, [], [], 0, False
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        given = dict(attrs)
        if tag in self.SILENT:
            self._silent += 1
        elif tag == "title" and not self._title:  # those of drawings come later
            self._in_title = True
        elif tag == "base" and given.get("href"):
            self._join(given["href"], lambda found: setattr(self, "_base", found))
        elif tag in ("a", "area", "iframe", "frame") and (to := given.get("href") or given.get("src")):
            self._join(to, self.links.append)

    def _join(self, to: str, keep) -> None:
        try:
            keep(plain(urljoin(self._base, to.strip())))
        except (ValueError, UnicodeError):
            pass  # mail, phone numbers and the like

    def handle_endtag(self, tag):
        if tag in self.SILENT:
            self._silent = max(0, self._silent - 1)
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self._title.append(data)
        elif not self._silent:
            self._words.append(data)

    @property
    def title(self) -> str:
        return " ".join("".join(self._title).split())[:200]

    @property
    def text(self) -> str:
        return " ".join(" ".join(self._words).split())


def decoded(content: bytes, content_type: str) -> str:
    """By what the server says, then by what the page says."""
    names = re.findall(r"charset=[\"']?([\w-]+)", content_type, re.I)
    names += [found.decode() for found in re.findall(rb"<meta[^>]+charset=[\"']?([\w-]+)", content[:4096], re.I)]
    for name in ("utf-8-sig" if content.startswith(b"\xef\xbb\xbf") else None, *names, "utf-8"):
        try:
            if name:
                return content.decode(name)
        except (LookupError, UnicodeDecodeError):
            pass
    return content.decode("cp1252", errors="replace")


def with_source(page: str, address: str, when: str) -> bytes:
    """The page, with where it came from in front, which the reader of web pages looks for."""
    address = re.sub("--+", lambda run: "%2D" * len(run[0]), address)
    return (f"<!-- search-monkey-source: {address} -->\n<!-- search-monkey-fetched: {when} -->\n"
            f"{page}").encode("utf-8", errors="replace")


# --- fetching


class Fetcher:
    def __init__(self, transport: httpx.BaseTransport | None = None, look_up=look_up, sleep=time.sleep, clock=time.monotonic):
        # A connection is never used again: it is to an address, and another site may be there too.
        self._http = httpx.Client(
            transport=transport, trust_env=False, follow_redirects=False, timeout=httpx.Timeout(30, connect=10),
            limits=httpx.Limits(max_keepalive_connections=0),
            headers={"user-agent": f"{NAME}/1.0 (collects documents for a knowledge base)", "accept-encoding": "identity"})
        self._look_up, self._sleep, self.clock = look_up, sleep, clock
        self._robots: dict[str, RobotFileParser] = {}
        self._down: dict[str, Refused] = {}  # so that nobody waits for a site that is not there again and again
        self._pauses: dict[str, float] = {}
        self._last: dict[str, float] = {}

    @contextmanager
    def _ask(self, address: str, headers: dict[str, str]):
        parts = urlsplit(address)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        host = parts.hostname
        found = self._look_up(host, port)
        if not found or not all(map(public, found)):
            raise Refused("This address is inside a private network, and connectors reach only public sites")
        wait = self._last.get(host, float("-inf")) + self._pauses.get(host, PAUSE) - self.clock()
        if wait > 0:
            self._sleep(wait)
        ip = next((one for one in found if ":" not in one), found[0])
        there = f"[{ip}]" if ":" in ip else ip
        request = self._http.build_request(
            "GET", urlunsplit((parts.scheme, f"{there}:{port}", parts.path, parts.query, "")),
            headers=headers | {"host": parts.netloc}, extensions={"sni_hostname": host} | {
                "timeout": httpx.Timeout(30, connect=10).as_dict()})
        try:
            response = self._http.send(request, stream=True)
        finally:
            self._last[host] = self.clock()
        try:
            yield response
        finally:
            response.close()

    def _allowed(self, address: str) -> bool:
        parts = urlsplit(address)
        site = f"{parts.scheme}://{parts.netloc}"
        if site not in self._robots:
            if site in self._down:
                raise self._down[site]
            rules = RobotFileParser()
            try:
                rules.parse(self._rules(f"{site}/robots.txt"))
            except (Refused, httpx.HTTPError) as exc:
                self._down[site] = exc if isinstance(exc, Refused) else self._broken(exc)
                raise self._down[site] from None
            self._robots[site] = rules
            if pause := rules.crawl_delay(NAME):
                self._pauses[parts.hostname] = max(PAUSE, min(float(pause), LONGEST_PAUSE))
        return self._robots[site].can_fetch(NAME, address)

    def _rules(self, address: str) -> list[str]:
        """None there means that all is allowed. If the site cannot say, nothing is."""
        for _ in range(REDIRECTS):
            with self._ask(address, {}) as response:
                if response.is_redirect:
                    address = plain(urljoin(address, response.headers.get("location", "")))
                    continue
                if response.status_code >= 500 or response.status_code == 429:
                    raise Refused(f"The site is in trouble: it answered with status {response.status_code}")
                if response.status_code != 200:
                    return []
                found = b""
                for piece in response.iter_bytes():
                    found += piece
                    if len(found) > 500_000:
                        break
                return found.decode("utf-8", errors="replace").lstrip("\ufeff").splitlines()
        return []

    @staticmethod
    def _broken(exc: Exception) -> Refused:
        why = "its certificate is not valid" if "CERTIFICATE" in str(exc).upper() else type(exc).__name__
        return Refused(f"The site cannot be read ({why})")

    @contextmanager
    def open(self, address: str, headers: dict[str, str] | None = None):
        """The answer and the address it came from. Raises Refused."""
        try:
            for _ in range(REDIRECTS + 1):
                if not self._allowed(address):
                    raise Refused("The site asks programs not to read this, in its robots.txt", gone=True)
                with self._ask(address, headers or {}) as response:
                    if response.is_redirect and response.headers.get("location"):
                        address = plain(urljoin(address, response.headers["location"]))
                        continue
                    status = response.status_code
                    if status in (404, 410):
                        raise Refused("The site says that there is no such page or file", gone=True)
                    if status in (401, 403):
                        raise Refused("The site does not let programs read this, or asks for a sign-in")
                    if status not in (200, 304):
                        raise Refused(f"The site answered with status {status}")
                    yield response, address
                    return
            raise Refused("The site keeps sending on to other addresses")
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise self._broken(exc) from None
        except (ValueError, UnicodeError):
            raise Refused("The site sends on to something that is not a web address") from None


# --- the work


class Clash(Exception):
    """Two documents have one name, and the flow is to stop then."""


class Collector:
    def __init__(self, job: dict, out: Path, fetcher: Fetcher, open_service=None):
        """open_service(name, folder, room) gives something like a Service of layer.py."""
        self._open = open_service
        self.host_keys: dict[str, str] = {}
        self._way, self._out, self._web = Way(job["flow"]), out, fetcher
        self._known: dict[str, dict] = job.get("known", {})
        # Whose each name is. Names that differ only in capitals are one, as they are on some disks.
        self._names = {(one["store"], one["name"].casefold()): address for address, one in self._known.items()}
        self._source = self._way.sources[0]["id"]
        self._placed, self._number = 0, max((one.get("number", 0) for one in self._known.values()), default=0)
        self.filtered = 0
        self.clashed: dict[str, str] = {}
        self._began, self._told = fetcher.clock(), float("-inf")
        self.files: dict[str, dict] = {}
        self.failed: dict[str, str] = {}
        self.left_out: Counter[str] = Counter()
        self.whole, self.stopped = True, ""

    # --- limits

    def _full(self) -> bool:
        if len(self.files) >= MAX_FILES:
            self.stopped = f"It stopped at {MAX_FILES:,} documents, the most that a connector collects"
        elif self._web.clock() - self._began > MAX_SECONDS:
            self.stopped = f"It stopped after {MAX_SECONDS // 3600} hours, the longest that a connector works at a time"
        elif shutil.disk_usage(self._out).free < KEEP_FREE:
            self.stopped = "It stopped because the server's disk is nearly full"
        if self.stopped:
            self.whole = False
        return bool(self.stopped)

    def _tell(self, now: str) -> None:
        if self._web.clock() - self._told > 2:
            self._told = self._web.clock()
            write_json(self._out / "progress.json", {"done": len(self.files), "total": self._total(), "now": now})

    def _total(self) -> int | None:
        """Only known beforehand if all are links."""
        links = [one for one in self._way.sources if one["kind"] == "links"]
        return sum(len(one["addresses"]) for one in links) if len(links) == len(self._way.sources) else None

    # --- one document

    def _keep(self, address: str, was: str, facts: dict, digest: str, write, ref: dict | None = None, **more) -> None:
        """was: its suffix as it is fetched, which is not that of its name if the flow converts it. ref: how it is fetched
        again, if the flow leaves it where it is."""
        storage, suffix = self._way.end(self._source, facts, was)
        if storage is None:
            self.filtered += 1
            return
        before, store = self._known.get(address), storage["store"]
        number = before["number"] if before and before.get("number") else self._number + 1
        facts = facts | {"number": f"{number:03d}"}
        stays = before and before["store"] == store and before["name"].endswith(suffix)
        name = self._claim(address, before["name"] if stays else named(storage["pattern"], facts, suffix), storage, facts, suffix,
                           more.get("modified", ""))
        if name is None:
            return
        self._number = max(self._number, number)
        when = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        more |= {"number": number, "store": store, "was": was if was != suffix else None}
        if store == LEFT:
            more["ref"] = ref or {"web": True}
        if stays and before["digest"] == digest and before["name"] == name:
            self.files[address] = before | more | {"file": None}
            return
        if store == LEFT:
            self.files[address] = {"name": name, "digest": digest, "size": 0, "fetched": when, **more, "file": None}
            return
        self._placed += 1
        place = f"{self._placed:06d}"
        size = write(self._out / place, when)
        self.files[address] = {"name": name, "digest": digest, "size": size, "fetched": when, **more, "file": place}

    def _claim(self, address: str, name: str, storage: dict, facts: dict, suffix: str, modified: str) -> str | None:
        """The name that the document gets, or None if it is left out since another one has it."""
        same, store = storage["same"], storage["store"]
        holder = self._names.get((store, name.casefold()), address)
        if holder != address:
            if same == "stop":
                raise Clash(f"Two documents would get the name {name}: {holder} and {address}")
            if same == "skip" or (same == "replace" and not self._newer(modified, holder)):
                self.clashed[address] = name
                return None
            if same == "replace":
                self.clashed[holder] = name
                self.drop(holder)
            else:
                if same == "pattern":
                    name = named(storage["second"], facts, suffix)
                first, count = name, 2
                while self._names.get((store, name.casefold()), address) != address:
                    name, count = numbered(first, count), count + 1
        self._names[store, name.casefold()] = address
        return name

    def _newer(self, modified: str, holder: str) -> bool:
        """Than the one that has the name. If a site does not say, it is the one that comes later."""
        try:
            other = (self.files.get(holder) or self._known[holder])["modified"]
            return parsedate_to_datetime(modified) >= parsedate_to_datetime(other)
        except (KeyError, ValueError, TypeError):
            return True

    def drop(self, address: str) -> None:
        if (one := self.files.pop(address, None)) and one["file"]:
            (self._out / one["file"]).unlink(missing_ok=True)

    def _unchanged(self, address: str, before: dict) -> None:
        storage = next((one for one in self._way.storages if one["store"] == before["store"]), None)
        if storage and self._claim(address, before["name"], storage, facts_of(address, PurePosixPath(before["name"]).suffix),
                                   PurePosixPath(before["name"]).suffix, before.get("modified", "")) == before["name"]:
            self.files[address] = before | {"file": None}

    def fetch(self, address: str) -> tuple[str, Page | None]:
        """Keeps what is there. The address it came from, and the page if it is one. Raises Refused."""
        suffix = suffix_of(address)
        if suffix in KINDS - {".html", ".htm"} and self._way.end(self._source, facts_of(address, suffix), suffix)[0] is None:
            self.filtered += 1  # without fetching it, since its address says enough
            return address, None
        before, headers = self._known.get(address), {}
        if before and not (before.get("was") or before["name"]).endswith(".html"):  # of a page, the links are needed too
            headers = {name: before[key] for name, key in (("if-none-match", "etag"), ("if-modified-since", "modified"))
                       if before.get(key)}
        with self._web.open(address, headers) as (response, final):
            if response.status_code == 304:
                if not before:
                    raise Refused("The site answered with status 304")
                self._unchanged(address, before)
                return final, None
            pieces = response.iter_bytes()
            head = next(pieces, b"")
            given = _given_name(response.headers.get("content-disposition", ""))
            suffix, what = kind_of(final, response.headers.get("content-type", ""), head, given)
            if suffix is None:
                self.left_out[what] += 1
                return final, None
            asked = suffix_of(address)
            if suffix == ".html" and asked in KINDS - {".html", ".htm"}:
                raise Refused("The site sent a web page in place of the document. It may ask for a sign-in")
            until = self._web.clock() + FILE_SECONDS

            def whole(most: int):
                got = 0
                for piece in chain([head], pieces):
                    got += len(piece)
                    if got > most:
                        raise Refused(f"It is larger than {most // 1024**2} MB")
                    if self._web.clock() > until:
                        raise Refused("The site sends it too slowly")
                    yield piece

            if suffix == ".html":
                text = decoded(b"".join(whole(MAX_PAGE)), response.headers.get("content-type", ""))
                page = Page(text, final)
                if final in self.files:
                    return final, page
                if len(page.text) < LEAST_TEXT:
                    self.left_out["pages that show their text only in a browser, or have none"] += 1
                    return final, page
                digest = hashlib.sha256(f"{page.title}\n{page.text}".encode(errors="replace")).hexdigest()

                def write_page(path: Path, when: str) -> int:
                    content = with_source(text, final, when)
                    path.write_bytes(content)
                    return len(content)

                self._keep(final, suffix, facts_of(final, suffix, title=page.title), digest, write_page)
                return final, page

            part, hashed = self._out / "part", hashlib.sha256()
            with part.open("wb") as file:
                for piece in whole(MAX_FILE):
                    hashed.update(piece)
                    file.write(piece)
            told = {key: value for name, key in (("etag", "etag"), ("last-modified", "modified"))
                    if (value := response.headers.get(name, "")) and len(value) < 300 and value.isprintable()}
            size = part.stat().st_size
            # By the address that was asked for, or the next run would not know it again.
            self._keep(address, suffix, facts_of(address, suffix, given, modified=told.get("modified", "")), hashed.hexdigest(),
                       lambda path, when: part.rename(path) and size, etag=told.get("etag", ""), modified=told.get("modified", ""))
            part.unlink(missing_ok=True)
            return final, None

    # --- one document of a service

    def _entry(self, service: str, kind: str, entry, opened) -> None:
        """Raises Refused."""
        group, suffix = about(kind)["group"], suffix_in(entry.path)
        address = address_in(kind, service, entry.path)
        if address in self.files:  # some have two documents of one name in one folder
            address += f"#{quote(entry.id)}"
        if suffix and not readable(suffix, group):
            self.left_out[suffix] += 1
            return
        facts = facts_in(service, entry.path, modified=entry.modified)
        # Of a page, the title is not known yet, and it may be what a step looks for.
        if suffix and group == "files" and self._way.end(self._source, facts, MADE.get(suffix, suffix))[0] is None:
            self.filtered += 1
            return
        if entry.size > MAX_FILE:
            raise Refused(f"It is larger than {MAX_FILE // 1024**2} MB")
        before = self._known.get(address)
        if before and entry.mark and before.get("etag") == entry.mark:
            self._unchanged(address, before)
            if entry.url and address in self.files:
                self.files[address] = self.files[address] | {"page": entry.url}
            if before["store"] == LEFT and address in self.files:  # how to fetch it can change although it has not
                self.files[address] = self.files[address] | {"ref": self._ref(service, entry, opened, 0)}
            return
        found = opened.get(entry)
        mark = entry.mark if len(found) == 1 else ""  # what belongs to it may have changed as well
        for i, (path, file) in enumerate(found):
            suffix = suffix_in(path) or (".txt" if group == "pages" else "")
            if not readable(suffix, group):
                self.left_out[suffix or "other files"] += 1
                continue
            self._file(address if i == 0 else f"{address}/{quote(PurePosixPath(path).name)}", service, group, path, suffix, file, mark, entry,
                       self._ref(service, entry, opened, i))

    def _ref(self, service: str, entry, opened, number: int) -> dict | None:
        """number: which of the files that belong to the entry. Nothing is kept of it if no step leaves files where they are."""
        if not any(one["store"] == LEFT for one in self._way.storages):
            return None
        return {"service": service, "written": opened.written(entry), "part": number}

    def _file(self, address: str, service: str, group: str, path: str, suffix: str, file: Path, mark: str, entry, ref: dict | None) -> None:
        size = file.stat().st_size
        found = becomes(file, suffix, entry.url)
        if found.empty:
            self.left_out["pages without text" if size else "empty files"] += 1
            return
        suffix, content = found.suffix, found.content

        def write(place: Path, when: str) -> int:
            if content is None:
                file.rename(place)
                return size
            place.write_bytes(told := found.told(entry.url, when))
            return len(told)

        # What a service writes itself is often called by a number, which tells people nothing.
        facts = facts_in(service, path, found.title, entry.modified, by_title=group == "pages")
        self._keep(address, suffix, facts, found.digest, write, ref, etag=mark, modified=entry.modified,
                   **({"page": entry.url} if entry.url else {}))

    # --- a source

    def service(self, name: str, below: str) -> None:
        """All of a service, or a folder of it. Once its list breaks off, nothing is taken for gone."""
        kind, opened = "", None
        try:
            kind, opened = self._open(name, below, self._out / "room")
            self.host_keys |= {name: opened.host_key} if opened.host_key else {}
            for entry in opened.entries():
                if self._full():
                    return
                self._tell(entry.path)
                try:
                    self._entry(name, kind, entry, opened)
                except Refused as exc:
                    self.failed[address_in(kind, name, entry.path)] = str(exc)
                    self.whole &= exc.gone
        except Refused as exc:
            self.failed[f"{name}/{below}".rstrip("/")] = str(exc)
            self.whole = False
        finally:
            if opened:
                opened.clear()

    def links(self, addresses: list[str]) -> None:
        for address in addresses:
            if self._full():
                return
            self._tell(address)
            if address in self.files:
                continue
            try:
                self.fetch(address)
            except Refused as exc:
                self.failed[address] = str(exc)
                self.whole &= exc.gone

    def website(self, start: str) -> None:
        for address, _, _ in self._walk(start):
            self._tell(address)
            if self._full():
                return

    def _is_document(self, address: str) -> bool:
        """Whether it was collected already and leads nowhere, as a page would."""
        return address in self.files and not self.files[address]["name"].endswith(".html")

    def _walk(self, start: str):
        """Follows the links from one page to the next. Gives each address, its page, and what is still to come."""
        seen, waiting, scope = {start}, deque([start]), None
        while waiting:
            address = waiting.popleft()
            page, final = None, address
            try:
                before = set(self.files)
                if not self._is_document(address):
                    final, page = self.fetch(address)
            except Refused as exc:
                if scope is None or not exc.gone:
                    self.failed[address] = str(exc)
                if scope is None or (not exc.gone and suffix_of(address) not in KINDS - {".html", ".htm"}):
                    self.whole = False  # what it leads to is not seen
            if scope is None:
                scope = final, below(final)  # such as after a redirect from http to https
                seen.add(final)
            elif page and not inside(final, scope):
                if final not in before:
                    self.drop(final)
                page = None
            for found in page.links if page else ():
                if found in seen:
                    continue
                seen.add(found)
                suffix = suffix_of(found)
                if not same_site(found, scope[0]) or suffix in NOT_DOCUMENTS:
                    continue
                if suffix in KINDS - {".html", ".htm"} or inside(found, scope):
                    if len(seen) < 4 * MAX_FILES:
                        waiting.append(found)
                elif suffix in OFFICE:
                    self.left_out[suffix] += 1
            yield address, page, waiting

    def run(self) -> dict:
        clash = ""
        try:
            for source in self._way.sources:
                self._source = source["id"]
                if source["kind"] == "service":
                    self.service(source["service"], source["folder"])
                else:
                    self.links(source["addresses"]) if source["kind"] == "links" else self.website(source["address"])
        except Clash as exc:
            clash = str(exc)
        return {
            "host_keys": self.host_keys, "files": {} if clash else self.files, "clash": clash, "filtered": self.filtered,
            "clashed": dict(list(self.clashed.items())[:200]), "clashes": len(self.clashed), "failed": dict(list(self.failed.items())[:200]), "failures": len(self.failed),
            "left_out": dict(self.left_out.most_common(20)), "whole": self.whole, "stopped": self.stopped}


OFFICE = {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".rtf", ".zip", ".epub"} - KINDS


def inside(address: str, scope: tuple[str, str]) -> bool:
    path = urlsplit(address).path
    return same_site(address, scope[0]) and (path.startswith(scope[1]) or path == scope[1].rstrip("/") or address == scope[0])


def _given_name(header: str) -> str:
    """The name of a download, as the server gives it."""
    if found := re.search(r"filename\*\s*=\s*UTF-8''([^;]+)", header, re.I):
        return unquote(found[1])
    found = re.search(r'filename\s*=\s*"?([^";]+)', header, re.I)
    return found[1].strip() if found else ""


def kind_of(address: str, content_type: str, head: bytes, given: str = "") -> tuple[str | None, str]:
    """The suffix to keep it with, or None and what it is instead."""
    media = content_type.partition(";")[0].strip().lower()
    if head.lstrip()[:5] == b"%PDF-":
        return ".pdf", ""
    if media in PAGES or (not media and re.match(rb"\s*<(!doctype html|html)", head, re.I)):
        return ".html", ""
    suffixes = [suffix_of(address), PurePosixPath(given).suffix.lower(), mimetypes.guess_extension(media) or ""]
    for suffix in suffixes:
        if suffix in KINDS - {".pdf", ".html", ".htm"}:
            return suffix, ""
    return None, next(filter(None, suffixes), "") or media[:60] or "other files"


# --- one document again, of those that were left where they are


def fetch_one(fetcher: Fetcher, address: str, when: str, target: Path) -> str:
    """As a run would have saved it, at this time. Its title, if it is a page. Raises Refused."""
    with fetcher.open(address) as (response, final):
        pieces = response.iter_bytes()
        head = next(pieces, b"")
        suffix, _ = kind_of(final, response.headers.get("content-type", ""), head,
                            _given_name(response.headers.get("content-disposition", "")))
        if suffix is None or (suffix == ".html" and suffix_of(address) in KINDS - {".html", ".htm"}):
            raise Refused("The site no longer gives this document")
        most, got, until = MAX_PAGE if suffix == ".html" else MAX_FILE, 0, fetcher.clock() + FILE_SECONDS
        with target.open("wb") as file:
            for piece in chain([head], pieces):
                got += len(piece)
                if got > most:
                    raise Refused(f"It is larger than {most // 1024**2} MB")
                if fetcher.clock() > until:
                    raise Refused("The site sends it too slowly")
                file.write(piece)
        if suffix != ".html":
            return ""
        text = decoded(target.read_bytes(), response.headers.get("content-type", ""))
        target.write_bytes(with_source(text, final, when))
        return Page(text, final).title


# --- a first look


def look(job: dict, out: Path, fetcher: Fetcher, open_service=None) -> dict:
    """What a run would find, from the first pages of it, and what it would be called. Nothing of it is kept."""
    way, more, began = Way(job["flow"]), False, fetcher.clock()
    sources = [one for one in way.sources if job.get("source") in (None, one["id"])]
    # It only looks, so what the steps on the way leave out is still there to be counted.
    collector = Collector({"flow": simple([{k: v for k, v in one.items() if k not in ("id", "x", "y")} for one in sources])}, out, fetcher)
    found: dict[str, dict] = {}
    names: Counter[tuple[str, str]] = Counter()
    source = sources[0]

    def add(address: str, page: Page | None = None) -> None:
        if address in found:
            return
        kept = collector.files.get(address)
        suffix = PurePosixPath(kept["name"]).suffix if kept else suffix_of(address)
        kind = suffix if suffix in KINDS - {".htm"} else ".html"
        title = page.title if page else ""
        name = title or unquote(urlsplit(address).path.rstrip("/").rpartition("/")[2]) or address
        note(address, name, kind, facts_of(address, kind, title=title, modified=(kept or {}).get("modified", "")))

    def note(address: str, name: str, kind: str, facts: dict) -> None:
        end, suffix = way.end(source["id"], facts, kind)
        saved = named(end["pattern"], facts | {"number": f"{len(found) + 1:03d}"}, suffix) if end else ""
        if end:
            names[end["store"], saved.casefold()] += 1
        found[address] = {"name": name[:200], "kind": kind, "saved": saved, "store": end["store"] if end else None}

    def tired() -> bool:
        return fetcher.clock() - began > LOOK_SECONDS

    def listed(name: str, below: str) -> bool:
        """What a service has, of which nothing is fetched. Whether there is more."""
        try:
            kind, opened = open_service(name, below, out / "room")
            collector.host_keys |= {name: opened.host_key} if opened.host_key else {}
            group = about(kind)["group"]
            for number, entry in enumerate(opened.entries()):
                if number >= LOOK_ENTRIES or tired():
                    return True
                suffix = suffix_in(entry.path)
                if suffix and not readable(suffix, group):
                    collector.left_out[suffix] += 1
                    continue
                suffix = MADE.get(suffix, suffix) or (".txt" if group == "pages" else ".docx")
                note(f"{address_in(kind, name, entry.path)}#{number}", entry.path, suffix, facts_in(name, entry.path, modified=entry.modified))
        except Refused as exc:
            collector.failed[f"{name}/{below}".rstrip("/")] = str(exc)
        return False

    for source in sources:
        if source["kind"] == "service":
            more |= listed(source["service"], source["folder"])
            continue
        if source["kind"] == "links":
            for i, address in enumerate(source["addresses"]):
                if i >= LOOK_PAGES or tired():
                    add(address)
                    continue
                try:
                    before = len(collector.files)
                    final, page = collector.fetch(address)
                    if len(collector.files) > before:
                        add(final if page else address, page)
                except Refused as exc:
                    collector.failed[address] = str(exc)
            continue
        pages, waiting = 0, ()
        for address, page, waiting in collector._walk(source["address"]):
            pages += 1
            if page:
                add(address, page)
            elif address in collector.files:
                add(address)
            # Documents are only counted. A page is opened, for what it leads to.
            for one in [one for one in waiting if suffix_of(one) in KINDS - {".html", ".htm"}]:
                add(one)
                waiting.remove(one)
            if pages >= LOOK_PAGES or tired():
                break
        for address in waiting:
            add(address)
        more |= bool(waiting)
    stored = [one for one in found.values() if one["store"] is not None]
    return {
        "host_keys": collector.host_keys, "count": len(found), "more": more, "kinds": dict(Counter(one["kind"] for one in found.values())),
        "first": [*stored, *(one for one in found.values() if one["store"] is None)][:LOOK_SHOWN],
        "stores": dict(Counter(one["store"] for one in stored)), "filtered": len(found) - len(stored),
        "clashes": sum(count - 1 for count in names.values()),
        "failed": dict(list(collector.failed.items())[:20]), "failures": len(collector.failed),
        "left_out": dict(collector.left_out.most_common(20))}


def opener(services: dict[str, dict], guard: Guard):
    """Opens the services of a job, each of which has a kind, what was entered for it, the key of its server, and whether that may
    be in the company's own network."""
    def open_service(name: str, below: str, room: Path):
        from .layer import Service  # only here, since it takes a while and most jobs do without

        one = services.get(name)
        if one is None:
            raise Refused("This service is no longer set up")
        if one.get("near"):
            guard.allowed |= own(hosts(one["kind"], one["given"]))
        return one["kind"], Service(one["kind"], one["given"], room, below, one.get("host_key", ""), guard)

    return open_service


def main() -> None:
    root = Path(sys.argv[1])
    job, out = json.loads((root / "job" / "job.json").read_text(encoding="utf-8")), root / "out"
    open_service = None
    if services := job.get("services"):
        passwords = json.loads((root / "job" / "passwords.json").read_text(encoding="utf-8"))
        write_json(out / "progress.json", {"done": 0, "total": None, "now": ""})  # they are read, so they can go
        for name, one in services.items():
            one["given"] |= passwords.get(name, {})
        open_service = opener(services, Guard())
        # No library can write more than a document may have, and /tmp is small.
        if sys.platform != "win32":  # which has no such limit; what is downloaded is still counted
            import resource

            resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE + 1024**2,) * 2)
        os.environ["TMPDIR"] = tempfile.tempdir = str(out / "tmp")
        (out / "tmp").mkdir(exist_ok=True)
    if job.get("hand"):
        from .hand import WEB, Hand

        if job["hand"] == WEB:
            return Hand(root, WEB, None, fetcher=Fetcher()).run()

        return Hand(root, job["hand"], open_service).run()
    result = look(job, out, Fetcher(), open_service) if job.get("look") else Collector(job, out, Fetcher(), open_service).run()
    write_json(out / "result.json", result)
