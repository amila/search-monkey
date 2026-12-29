"""Flows: how one starts, where its documents come from, what happens to them on the way, and where they are kept.

A flow is {"steps": [...], "lines": [...]}. A step has an id, a kind, its place on the canvas (x, y) and what KINDS_OF_STEP
says. A line goes from one step to another, and says which way out it takes, if the step has two. The control plane checks
a flow with check() before it is saved, and the container follows it. Both use this file, so that they agree on names.
"""

import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import PurePosixPath
from urllib.parse import parse_qs, quote, unquote, urlsplit
from zoneinfo import ZoneInfo

from .convert import CONVERTED
from .names import KINDS, folder_part, part, plain

MAX_STEPS, MAX_SOURCES, MAX_LINKS = 60, 20, 500
STARTS, SOURCES, MIDDLES = ("timed", "appears", "called", "asked"), ("website", "links", "sftp", "bucket", "drive"), ("keep", "sort", "markdown")
WATCHED, LOOK_AGAIN = ("sftp", "bucket", "drive"), 300  # what can be looked at every few minutes, and after how many seconds
EVERY = ("hour", "day", "week", "month")
SAME = ("number", "pattern", "replace", "skip", "stop")  # what to do if a name is taken
USUAL = "{site}/{folder}/{name}"
PARTS = ("year", "month", "day", "site", "folder", "title", "name", "number")
CHANGES = {"upper": str.upper, "lower": str.lower, "short": lambda text: text if len(text) <= 40 else text[:41].rpartition(" ")[0] or text[:40]}
DOCUMENTS = {"pdf": (".pdf",), "word": (".docx",), "slides": (".pptx",), "pages": (".html", ".htm"), "text": (".md", ".markdown", ".txt")}
ONWARD = {"start": ("source",), "source": ("middle", "storage"), "middle": ("middle", "storage"), "storage": ()}
CALLED = {"timed": "On a schedule", "appears": "When a file appears", "called": "When another system calls", "asked": "When I ask", "website": "Website", "links": "List of links", "sftp": "SFTP server", "bucket": "Cloud bucket", "drive": "Cloud drive",
          "keep": "Keep only some", "sort": "Choose a path", "markdown": "Convert to Markdown", "storage": "Storage"}


def role(kind: str) -> str:
    return "start" if kind in STARTS else "source" if kind in SOURCES else "middle" if kind in MIDDLES else "storage"


def ways_out(kind: str) -> tuple[str, ...]:
    return ("fits", "others") if kind == "sort" else () if kind == "storage" else ("",)


def simple(sources: list[dict], start: dict | None = None, store: str = "", **storage) -> dict:
    """The smallest flow for these sources: a start, and one place to keep the documents."""
    steps = [{"id": "start", **({"kind": "timed", **_timed()} if start is None else start), "x": 24, "y": 120}]
    steps += [one | {"id": f"source-{i}", "x": 264, "y": 24 + 124 * i} for i, one in enumerate(sources)]
    steps += [{"id": "storage", "kind": "storage", **_storage(store, **storage), "x": 504, "y": 120}]
    names = [one["id"] for one in steps[1:-1]]
    return {"steps": steps, "lines": [{"from": one, "to": other, "way": ""} for name in names for one, other in (("start", name), (name, "storage"))]}


def stores_of(flow: dict) -> list[str]:
    return sorted({one["store"] for one in flow["steps"] if one["kind"] == "storage"})


def converts(flow: dict) -> bool:
    return any(one["kind"] == "markdown" for one in flow["steps"])


def start_of(flow: dict) -> dict:
    return next(one for one in flow["steps"] if role(one["kind"]) == "start")


def drawn_by(flow: dict) -> str:
    """A short text for all that decides where documents go and what they are called. If it is another one, they are
    collected anew."""
    apart = ("x", "y", "same", "second")
    steps = [{key: value for key, value in one.items() if key not in apart} for one in flow["steps"] if role(one["kind"]) in ("middle", "storage")]
    lines = [one for one in flow["lines"] if one["from"] != start_of(flow)["id"]]
    text = json.dumps([sorted(some, key=lambda one: json.dumps(one, sort_keys=True)) for some in (steps, lines)], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def content_of(flow: dict) -> list:
    """What it collects and does with it: all but how it starts, and how it is drawn."""
    return [[{key: value for key, value in one.items() if key not in ("x", "y")} for one in flow["steps"] if one != start_of(flow)],
            sorted(json.dumps(one, sort_keys=True) for one in flow["lines"])]


def due(start: dict, after: float) -> float | None:
    """When it starts next; None: only when someone asks, or another system calls."""
    if start["kind"] in ("asked", "called"):
        return None
    if start["kind"] == "appears":
        return after + LOOK_AGAIN
    every = start["every"]
    if every == "hour" or not start["at"]:
        return after + {"hour": 3600, "day": 86400, "week": 7 * 86400, "month": 30 * 86400}[every]
    now = datetime.fromtimestamp(after, ZoneInfo(start["zone"]))
    hour, minute = map(int, start["at"].split(":"))
    then = now.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0)
    for _ in range(63):
        right = every == "day" or start["day"] == (then.weekday() if every == "week" else then.day)
        if right and then.timestamp() > after:
            break
        then += timedelta(days=1)  # by the clock on the wall, so that it stays at the same time in summer
    return then.timestamp()


# --- checking


def check(given) -> dict:
    """The whole flow, as it is kept. Raises ValueError, in words for people."""
    if not isinstance(given, dict) or set(given) != {"steps", "lines"} or not all(isinstance(one, list) for one in given.values()):
        raise ValueError("A flow has steps and lines")
    if len(given["steps"]) > MAX_STEPS or len(given["lines"]) > 4 * MAX_STEPS:
        raise ValueError(f"A flow can have up to {MAX_STEPS} steps")
    steps = [check_step(one) for one in given["steps"]]
    by_id = {one["id"]: one for one in steps}
    if len(by_id) != len(steps):
        raise ValueError("Two steps have the same id")
    roles = [role(one["kind"]) for one in steps]
    if roles.count("start") != 1:
        raise ValueError("A flow needs one step that says how it starts")
    if not 0 < roles.count("source") <= MAX_SOURCES:
        raise ValueError(f"A flow needs one to {MAX_SOURCES} places to get documents from")
    if any(one["kind"] == "appears" for one in steps) and any(one["kind"] in SOURCES and one["kind"] not in WATCHED for one in steps):
        raise ValueError(f"“{CALLED['appears']}” is for SFTP servers, cloud buckets and cloud drives. For websites and links, choose “{CALLED['timed']}”")
    if "storage" not in roles:
        raise ValueError("A flow needs a place to keep the documents")
    lines, taken = [], set()
    for one in given["lines"]:
        line = _line(one, by_id)
        kind, way = by_id[line["from"]]["kind"], (line["from"], line["way"], line["to"] if role(by_id[line["from"]]["kind"]) == "start" else "")
        if way in taken:
            raise ValueError(f"“{CALLED[kind]}” has more than one line for the same documents")
        taken.add(way)
        lines.append(line)
    _connected(steps, lines)
    return {"steps": steps, "lines": lines}


def check_step(given) -> dict:
    if not isinstance(given, dict) or not isinstance(given.get("kind"), str) or given["kind"] not in CALLED:
        raise ValueError(f"The kind of a step must be one of: {', '.join(CALLED)}")
    kind, name = given["kind"], given.get("id")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9-]{1,40}", name):
        raise ValueError("Each step needs an id of small letters, digits and dashes")
    at = {}
    for side in ("x", "y"):
        at[side] = given.get(side, 0)
        if type(at[side]) not in (int, float) or not 0 <= at[side] <= 20_000:
            raise ValueError("x and y say where a step is on the canvas")
    own = {key: value for key, value in given.items() if key not in ("id", "kind", "x", "y")}
    try:
        return {"id": name, "kind": kind, **SETTINGS[kind](**own), "x": round(at["x"]), "y": round(at["y"])}
    except TypeError:
        raise ValueError(f"“{CALLED[kind]}” is not set up, or has a setting that it does not know") from None


def _line(given, by_id: dict) -> dict:
    if not isinstance(given, dict) or set(given) - {"from", "to", "way"} or not all(isinstance(one, str) for one in given.values()):
        raise ValueError("A line has from, to and, if there are two ways out, way")
    line = {"from": given.get("from", ""), "to": given.get("to", ""), "way": given.get("way", "")}
    if line["from"] not in by_id or line["to"] not in by_id:
        raise ValueError("A line leads to a step that is not there")
    one, other = by_id[line["from"]]["kind"], by_id[line["to"]]["kind"]
    if role(other) not in ONWARD[role(one)]:
        raise ValueError(f"“{CALLED[one]}” cannot lead to “{CALLED[other]}”")
    if line["way"] not in ways_out(one):
        raise ValueError(f"“{CALLED[one]}” has no such way out")
    return line


def _connected(steps: list[dict], lines: list[dict]) -> None:
    into, out = {line["to"] for line in lines}, {(line["from"], line["way"]) for line in lines}
    for one in steps:
        if (role(one["kind"]) != "start" and one["id"] not in into) or any((one["id"], way) not in out for way in ways_out(one["kind"])):
            raise ValueError(f"“{CALLED[one['kind']]}” is not connected yet")
    # Without the start, each way out has one line. So a circle is a walk that is longer than there are steps.
    onward = {(line["from"], line["way"]): line["to"] for line in lines}
    for one in steps:
        reached, seen = {one["id"]}, set()
        while reached:
            now = reached.pop()
            for (name, _), to in onward.items():
                if name == now and to not in seen:
                    seen.add(to)
                    reached.add(to)
        if one["id"] in seen:
            raise ValueError("A flow cannot go in a circle")


def _text(value, what: str, most: int) -> str:
    if not isinstance(value, str) or len(value.strip()) > most or not value.isprintable():
        raise ValueError(f"{what} can have up to {most} characters")
    return value.strip()


def _timed(every="week", at="", day=None, zone="UTC") -> dict:
    if every not in EVERY:
        raise ValueError(f"every must be one of: {', '.join(EVERY)}")
    if not isinstance(at, str) or not re.fullmatch(r"(([01]\d|2[0-3]):[0-5]\d)?", at):
        raise ValueError("The time must be like 03:00")
    first, last = (0, 6) if every == "week" else (1, 28)  # from Monday; and a day that each month has
    if every in ("day", "hour"):
        day = None
    elif day is None:
        day = first
    elif type(day) is not int or not first <= day <= last:
        raise ValueError(f"The day must be a number from {first} to {last}")
    return {"every": every, "at": at, "day": day, "zone": check_zone(zone)}


def check_zone(zone) -> str:
    try:
        ZoneInfo(zone)
    except (KeyError, ValueError, TypeError, OSError):
        raise ValueError("That time zone is not known") from None
    return zone


def address(given) -> str:
    if not isinstance(given, str) or not 0 < len(given.strip()) <= 2000:
        raise ValueError("Enter an address, such as https://www.example.com/reports")
    given = given.strip()
    try:
        return plain(given if "://" in given else f"https://{given}")
    except (ValueError, UnicodeError):
        raise ValueError(f"This is not the address of a web page or file: {given[:200]}") from None


def _links(addresses) -> dict:
    found = list(dict.fromkeys(address(one) for one in addresses)) if isinstance(addresses, list) else []
    if not 0 < len(found) <= MAX_LINKS:
        raise ValueError(f"A list of links needs one to {MAX_LINKS} links")
    return {"addresses": found}


def _sftp(address, user, folder="/") -> dict:
    user = _text(user, "The user name", 100)
    if not user:
        raise ValueError("Enter the user name for the SFTP server")
    folder = "/" + _text(folder, "The folder", 1000).strip("/")
    if any(one in (".", "..") for one in folder.split("/")):
        raise ValueError("The folder must be a plain path, such as /reports")
    return {"address": server(address), "user": user, "folder": folder}


SERVICES = {"amazon": "Amazon S3", "azure": "Azure Blob Storage", "google": "Google Cloud Storage", "other": "another storage"}


def _bucket(bucket, service="amazon", address="", key_id="", folder="", open=False) -> dict:
    """address: the storage account at Azure, or where another service answers. open: to everyone, so without a key."""
    if service not in SERVICES:
        raise ValueError(f"service must be one of: {', '.join(SERVICES)}")
    if type(open) is not bool:
        raise ValueError("open must be true or false")
    what = "container" if service == "azure" else "bucket"
    bucket = _text(bucket, f"The name of the {what}", 200)
    if not re.fullmatch(r"\$?[A-Za-z0-9][A-Za-z0-9._-]{1,221}", bucket) or ".." in bucket:
        raise ValueError(f"This is not the name of a {what}: {bucket}" if bucket else f"Enter the name of the {what}")
    address = _text(address, "The address", 500).rstrip("/")
    if service == "azure" and not re.fullmatch(r"[a-z0-9]{3,24}", address):
        raise ValueError("Enter the name of the storage account, of 3 to 24 small letters and digits")
    if service == "other":
        try:
            parts = urlsplit(plain(address if "://" in address else f"https://{address}"))
        except (ValueError, UnicodeError):
            raise ValueError("Enter the address of the storage, such as https://s3.example.com") from None
        if parts.path != "/" or parts.query:
            raise ValueError("The address of the storage must be like https://s3.example.com, with nothing after it")
        address = f"{parts.scheme}://{parts.netloc}"
    key_id = "" if open or service in ("azure", "google") else _text(key_id, "The access key ID", 200)
    if service in ("amazon", "other") and not open and (not key_id or not re.fullmatch(r"[!-~]+", key_id)):
        raise ValueError("Enter the access key ID")
    folder = _text(folder, "The folder", 1000).strip("/")
    if folder and any(one in ("", ".", "..") for one in folder.split("/")):
        raise ValueError("The folder must be a plain path, such as reports/2026")
    return {"service": service, "address": address if service in ("azure", "other") else "", "bucket": bucket, "key_id": key_id,
            "folder": folder, "open": open}


def bucket_host(step: dict) -> str:
    """Where a bucket answers. Amazon has one for each region."""
    return {"amazon": "s3.amazonaws.com", "azure": f"{step['address']}.blob.core.windows.net", "google": "storage.googleapis.com"}.get(
        step["service"]) or urlsplit(step["address"]).netloc


DRIVES = {"google": "Google Drive", "microsoft": "OneDrive or SharePoint"}
GUID = r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"


def _drive(address, service="google", user="", tenant="") -> dict:
    """address: the link to a folder. user: the e-mail address of Google's service account, or the ID of the app at Microsoft. tenant: the
    organisation at Microsoft."""
    if service not in DRIVES:
        raise ValueError(f"service must be one of: {', '.join(DRIVES)}")
    address, user = drive_folder(service, _text(address, "The link", 4000)), _text(user, "The account", 200).lower()
    tenant = _text(tenant, "The tenant ID", 200).lower() if service == "microsoft" else ""
    if service == "google" and not re.fullmatch(r"[^@\s]+@[a-z0-9.-]+", user):
        raise ValueError("Choose the key file of the service account")
    if service == "microsoft" and not (re.fullmatch(GUID, tenant) or re.fullmatch(r"([a-z0-9-]+\.)+[a-z]{2,}", tenant)):
        raise ValueError("Enter the tenant ID. Microsoft Entra shows it as Directory (tenant) ID")
    if service == "microsoft" and not re.fullmatch(GUID, user):
        raise ValueError("Enter the application ID. Microsoft Entra shows it as Application (client) ID")
    return {"service": service, "address": address, "user": user, "tenant": tenant}


def drive_folder(service: str, link: str) -> str:
    """One way to write the link to a folder, whichever of them the browser or the button Share gave."""
    try:
        parts = urlsplit(link if "://" in link else f"https://{link}")
        host, query = (parts.hostname or "").lower(), parse_qs(parts.query)
    except ValueError:
        raise ValueError("This is not a link to a folder") from None
    if service == "google":
        found = re.search(r"/folders/([\w-]{10,200})(?=$|/)", parts.path) if host == "drive.google.com" else None
        if not found:
            raise ValueError("This is not the link of a folder in Google Drive. Open the folder there, and copy the address, which has /folders/ in it")
        return f"https://drive.google.com/drive/folders/{found[1]}"
    if host == "onedrive.live.com" or host.endswith("1drv.ms"):
        raise ValueError("This is a private OneDrive. Only those of an organisation can be used, whose links have sharepoint.com in them")
    if not re.fullmatch(r"[a-z0-9-]+\.sharepoint\.com", host):
        raise ValueError("This is not a link to OneDrive or SharePoint. Open the folder there, and copy the address, which has sharepoint.com in it")
    path = unquote(parts.path)
    if inside := query.get("id") or query.get("RootFolder"):
        path = inside[0]
    elif found := re.fullmatch(r"/:[a-z]:/r(/.*)", path):  # the button Share gives this one if it is only for those who may see the folder anyway
        path = found[1]
    elif re.match(r"/:[a-z]:/", path):
        return f"https://{host}{quote(path.rstrip('/'), safe='/:-_.~')}"
    elif path.rstrip("/") == "/my":
        raise ValueError("This link does not say whose OneDrive it is. Open a folder in it, and copy the address again")
    path = re.sub(r"/(Forms/[^/]*\.aspx|_layouts/.*|SitePages(/.*)?|[^/]*\.aspx)$", "", path, flags=re.IGNORECASE).rstrip("/")
    if not path.isprintable() or (path and any(one in ("", ".", "..") for one in path.removeprefix("/").split("/"))) or (path and path[0] != "/"):
        raise ValueError("This is not a link to a folder")
    return f"https://{host}{quote(path, safe='/-_.~')}"


def drive_site(address: str) -> tuple[str, str]:
    """Of a folder at Microsoft: the path of its site, empty for the first one of the organisation, and what comes after it."""
    path = urlsplit(address).path
    if path.startswith("/:"):
        return path, ""
    found = re.match(r"/(sites|teams|personal)/[^/]+", path, re.IGNORECASE)
    return (found[0], path[found.end():]) if found else ("", path)


def signs_in(step: dict) -> str:
    """Whom the password or key of a step is for; empty if it needs none. A saved one goes nowhere else."""
    if step["kind"] == "sftp":
        return f"{step['user']}@{step['address']}"
    if step["kind"] == "drive":  # an account may see the folders of many people, so whoever changes the folder needs its key again
        parts = urlsplit(step["address"])
        return f"{step['user']}@{parts.netloc}{parts.path if step['service'] == 'google' else drive_site(step['address'])[0]}"
    if step["kind"] != "bucket" or step["open"]:
        return ""
    return f"{step['key_id']}@{bucket_host(step)}" if step["key_id"] else bucket_host(step)


def where(step: dict) -> str:
    """The address of a server, bucket or drive, with which those of its documents begin."""
    if step["kind"] == "drive":
        return step["address"]
    if step["kind"] == "sftp":
        return f"sftp://{step['address']}"
    begins = {"amazon": "s3:/", "google": "gs:/", "other": step["address"]}.get(step["service"]) or f"https://{bucket_host(step)}"
    return f"{begins}/{step['bucket']}"


def host_of(step: dict) -> str:
    """The server that an administrator has to allow if it is in a private network; empty for all that is always public."""
    address = step["address"] if step["kind"] == "sftp" else urlsplit(step["address"]).netloc if step["kind"] == "bucket" and step["service"] == "other" else ""
    return (urlsplit(f"//{address}").hostname or "") if address else ""


def server(given) -> str:
    """One way to write the address of an SFTP server: its name, and its port if that is not the usual one."""
    text = re.sub(r"^(sftp|https?)://", "", given.strip().lower()).rstrip("/") if isinstance(given, str) else ""
    try:
        parts = urlsplit(f"//{text}")
        host, port = (parts.hostname or "").rstrip("."), parts.port
        host = host if host.isascii() else host.encode("idna").decode()
    except (ValueError, UnicodeError):
        host, port, parts = "", None, None
    if not re.fullmatch(r"[a-z0-9]([a-z0-9._-]{0,250}[a-z0-9])?", host) or parts.path or "@" in parts.netloc or port == 0:
        raise ValueError(f"This is not the address of a server: {text[:200]}. It is like sftp.example.com" if text
                         else "Enter the address of the server, such as sftp.example.com")
    return host if port in (None, 22) else f"{host}:{port}"


def _some(kinds=(), words="") -> dict:
    if not isinstance(kinds, (list, tuple)) or not all(isinstance(one, str) and one in DOCUMENTS for one in kinds):
        raise ValueError(f"The kinds of document are: {', '.join(DOCUMENTS)}")
    words = _text(words, "The words", 500)
    if not kinds and not _words(words):
        raise ValueError("Say which documents fit: choose kinds, or enter words")
    return {"kinds": [one for one in DOCUMENTS if one in kinds], "words": words}


def _storage(store="", pattern=USUAL, same="number", second="") -> dict:
    if not isinstance(store, str) or len(store) > 100:
        raise ValueError("store must be the name of a document store, or empty for this server")
    if same not in SAME:
        raise ValueError(f"same must be one of: {', '.join(SAME)}")
    second = check_pattern(second) if same == "pattern" else ""
    return {"store": store, "pattern": check_pattern(pattern), "same": same, "second": second}


SETTINGS = {"timed": _timed, "appears": lambda: {}, "called": lambda: {}, "asked": lambda: {}, "website": lambda address: {"address": _address(address)}, "links": _links, "sftp": _sftp, "bucket": _bucket, "drive": _drive,
            "keep": _some, "sort": _some, "markdown": lambda: {}, "storage": _storage}
_address = address  # which the setting of a website hides


# --- names


def check_pattern(given) -> str:
    pattern = _text(given, "The pattern of the names", 200).strip("/")
    if not pattern:
        raise ValueError("Say how files are named, such as {year}/{title}")
    rest = re.sub(r"\{([^{}]*)\}", lambda found: "" if _known(found[1]) else found[0], pattern)
    if wrong := re.search(r"\{[^{}]*\}|[{}]", rest):
        raise ValueError(f"{wrong[0]} is not a part of a name. There are: {', '.join(f'{{{one}}}' for one in PARTS)}")
    if "{" not in pattern:
        raise ValueError("The pattern needs at least one part, such as {title}, or all files would have one name")
    return pattern


def _known(inside: str) -> bool:
    name, *changes = [one.strip() for one in inside.split("|")]
    return name in PARTS and all(one in CHANGES for one in changes)


def named(pattern: str, facts: dict, suffix: str) -> str:
    """What a document is called. A part that is not known goes, with the dash that joined it to the others."""
    def fill(found) -> str:
        name, *changes = [one.strip() for one in found[1].split("|")]
        text = str(facts.get(name, ""))
        for one in changes:
            text = CHANGES[one](text)
        return (text if name == "folder" else text.replace("/", "-")).strip() or "\0"

    text = re.sub(r"\{([^{}]*)\}", fill, pattern)
    text = re.sub(r"[ _-]+\0|\0[ _-]*", "", text)
    *folders, last = text.split("/")
    folders = [folder_part(one) for one in folders if one.strip()]
    if len(folders) > 8:
        folders = [*folders[:7], part("-".join(folders[7:]))]
    return "/".join([*folders, (part(last) or "index") + suffix])


def numbered(name: str, number: int) -> str:
    path = PurePosixPath(name)
    return str(path.with_name(f"{path.stem}-{number}{path.suffix}"))


# --- the way of a document


def _words(text: str) -> list[str]:
    return [found for one in re.split(r"[,;\n]", text) if (found := _plain(one).strip())]


def _plain(text: str) -> str:
    """Words with one space between them. Names of files join them in other ways."""
    return " ".join(re.sub(r"[\W_]+", " ", text.casefold()).split())


def fits(step: dict, facts: dict, suffix: str) -> bool:
    """Its kind is one of those, and its name, title or folder has one of the words, or one that begins with it."""
    if step["kinds"] and not any(suffix in DOCUMENTS[one] for one in step["kinds"]):
        return False
    text = f" {_plain(' '.join(str(facts.get(one, '')) for one in ('folder', 'name', 'title')))}"
    words = _words(step["words"])
    return not words or any(f" {one}" in text for one in words)


class Way:
    """Follows the lines of a flow that was checked."""

    def __init__(self, flow: dict):
        self._steps = {one["id"]: one for one in flow["steps"]}
        self._onward = {(line["from"], line.get("way", "")): line["to"] for line in flow["lines"]
                        if role(self._steps[line["from"]]["kind"]) != "start"}
        self.sources = [one for one in flow["steps"] if role(one["kind"]) == "source"]
        self.storages = [one for one in flow["steps"] if one["kind"] == "storage"]

    def end(self, source: str, facts: dict, suffix: str) -> tuple[dict | None, str]:
        """Where a document of this source is kept, or None if a step on the way leaves it out; and its suffix by then, which is
        another one if it is converted."""
        step = self._steps[self._onward[source, ""]]
        while step["kind"] != "storage":
            if step["kind"] == "markdown":
                suffix, way = ".md" if suffix in CONVERTED else suffix, ""
            elif fits(step, facts, suffix):
                way = "" if step["kind"] == "keep" else "fits"
            elif step["kind"] == "keep":
                return None, suffix
            else:
                way = "others"
            step = self._steps[self._onward[step["id"], way]]
        return step, suffix


assert set(KINDS) == {suffix for some in DOCUMENTS.values() for suffix in some}
