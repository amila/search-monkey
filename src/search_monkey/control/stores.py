"""Places outside this machine that documents are kept in: S3 buckets, and SMB and NFS shares.

Files in a bucket are fetched for an agent when it reads them, and it keeps only their text. A share
is mounted into the agent's container, read-only, by the launcher. Agents never get a key or password.
Connectors can put documents in a bucket for which an administrator gave a second key, one that may write.
"""

import asyncio
import hashlib
import hmac
import json
import re
import time
import unicodedata
import xml.etree.ElementTree as ElementTree
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

from .launcher import check_share
from .passwords import Passwords

MAX_FILES = 50_000
MAX_LISTING = 20 * 1024 * 1024  # one page of it
MAX_FILE = 200 * 1024 * 1024
NOTHING = hashlib.sha256(b"").hexdigest()

# What each kind needs, and what it may have. Secrets are in the vault and never shown.
FIELDS = {
    "s3": (("endpoint", "bucket"), ("region", "prefix", "key_id", "write_key_id")),
    "smb": (("host", "path"), ("user", "domain")),
    "nfs": (("host", "path"), ("version",)),
}
SECRETS = {"s3": "secret_key", "smb": "password", "nfs": None}
WRITE_SECRET = "write_secret_key"  # of a bucket that connectors may put documents in, with write_key_id
KEEP = object()
BUCKET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{1,62}")


class StoreError(RuntimeError):
    """Its text is for people, and holds no secret."""


def check(kind: str, given: dict) -> dict:
    """The settings of a store, without the secret. Raises ValueError."""
    if not isinstance(kind, str) or kind not in FIELDS:
        raise ValueError(f"kind must be one of {', '.join(FIELDS)}")
    needed, more = FIELDS[kind]
    if unknown := sorted(set(given) - {*needed, *more}):
        raise ValueError(f"Unknown setting for {kind}: {', '.join(unknown)}")
    found = {}
    for name in (*needed, *more):
        value = given.get(name, "")
        if not isinstance(value, str) or len(value) > 1000 or not value.isprintable():
            raise ValueError(f"{name} must be text")
        found[name] = value.strip()
        if name in needed and not found[name]:
            raise ValueError(f"{name} is missing")
    if kind == "s3":
        endpoint = found["endpoint"].rstrip("/")
        parts = urlsplit(endpoint)
        if parts.scheme not in ("http", "https") or not parts.hostname or endpoint != f"{parts.scheme}://{parts.netloc}" \
                or "@" in parts.netloc or not endpoint.isascii() or " " in endpoint:
            raise ValueError("endpoint must be like https://s3.example.com, with nothing after it")
        if not BUCKET.fullmatch(found["bucket"]):
            raise ValueError("That is not the name of a bucket")
        if not re.fullmatch(r"[A-Za-z0-9-]{0,50}", found["region"]):
            raise ValueError("That is not the name of a region")
        prefix = found["prefix"].strip("/")
        if prefix and not _plain(prefix):
            raise ValueError("The folder in the bucket needs a plain name")
        found |= {"endpoint": endpoint, "region": found["region"] or "us-east-1", "prefix": f"{prefix}/" if prefix else ""}
    else:
        if kind == "nfs":
            found["version"] = found["version"] or "4"
        check_share({"kind": kind, **found} | ({"password": ""} if kind == "smb" else {}))
    return found


def names_of(given, what: str) -> list[str]:
    """A list of groups or people, as it is kept. Raises ValueError."""
    if not isinstance(given, list) or len(given) > 200 or not all(
            isinstance(one, str) and 0 < len(one) <= 200 and one.isprintable() for one in given):
        raise ValueError(f"{what} must be a list of up to 200 names")
    return sorted(set(given))


def _secret(what: str, value) -> str | None:
    if value is not None and (not isinstance(value, str) or not 0 < len(value) <= 1000 or not value.isprintable()):
        raise ValueError(f"{what} must be text")
    return value


def _plain(name: str) -> bool:
    """Whether it means the same to everyone on the way: no part that leads up, or is empty."""
    return name.isprintable() and all(part not in ("", ".", "..") for part in name.split("/"))


def where(kind: str, settings: dict) -> str:
    """For people."""
    if kind == "s3":
        return f"{settings['bucket']}/{settings['prefix']} at {urlsplit(settings['endpoint']).netloc}"
    return f"//{settings['host']}/{settings['path']}" if kind == "smb" else f"{settings['host']}:{settings['path']}"


# --- S3


def signed(method: str, endpoint: str, path: str, query: dict[str, str], region: str, key_id: str, secret: str,
           now: float, extra: dict[str, str] | None = None, content: str = NOTHING) -> tuple[str, dict[str, str]]:
    """The whole address, and the headers with AWS's signature, version 4. path is as people write it. content: the
    SHA-256 of what is sent."""
    host = urlsplit(endpoint).netloc
    path = quote(path, safe="/-_.~")
    line = "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(query.items()))
    when = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    headers = {"host": host, "x-amz-content-sha256": content, "x-amz-date": when} | (extra or {})
    names = ";".join(sorted(headers))
    listed = "".join(f"{name}:{headers[name].strip()}\n" for name in sorted(headers))
    canonical = f"{method}\n{path}\n{line}\n{listed}\n{names}\n{content}"
    scope = f"{when[:8]}/{region}/s3/aws4_request"
    text = f"AWS4-HMAC-SHA256\n{when}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
    key = f"AWS4{secret}".encode()
    for part in (when[:8], region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, text.encode(), hashlib.sha256).hexdigest()
    if key_id:  # without one, the bucket must be open to everyone
        headers["authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={key_id}/{scope},SignedHeaders={names},Signature={signature}")
    return f"{endpoint}{path}" + (f"?{line}" if line else ""), headers


REASONS = {
    "AccessDenied": "the key or its secret is wrong, or it may not read this bucket",
    "InvalidAccessKeyId": "the storage does not know this key ID",
    "SignatureDoesNotMatch": "the secret key is wrong",
    "NoSuchBucket": "there is no such bucket",
    "NoSuchKey": "the file is gone",
    "PreconditionFailed": "the file has changed meanwhile",
    "AuthorizationHeaderMalformed": "the region is probably wrong",
    "RequestTimeTooSkewed": "the clocks of this server and the storage differ too much",
}


def _reason(status: int, body: bytes) -> str:
    try:
        code = ElementTree.fromstring(body).findtext("Code") or ""
    except ElementTree.ParseError:
        code = ""
    if status in (301, 307, 308):
        return "the bucket is at another address or in another region"
    if code in REASONS:
        return REASONS[code]
    if status == 412:
        return REASONS["PreconditionFailed"]
    return f"it answered with status {status}" + (f" ({code})" if re.fullmatch(r"\w{1,60}", code) else "")


class Bucket:
    def __init__(self, http: httpx.AsyncClient, settings: dict, secret: str, clock=time.time, leave_out: tuple[str, ...] = ()):
        """leave_out: how the names begin of files that are as good as not there."""
        self._http, self._settings, self._secret, self._clock = http, settings, secret, clock
        self._leave_out = leave_out

    @asynccontextmanager
    async def _get(self, key: str, query: dict[str, str], extra: dict[str, str] | None = None) -> AsyncIterator[httpx.Response]:
        s = self._settings
        # The bucket in the path, not in the host's name, is what every kind of storage understands.
        url, headers = signed("GET", s["endpoint"], f"/{s['bucket']}" + (f"/{key}" if key else ""), query, s["region"],
                              s["key_id"], self._secret, self._clock(), extra)
        request = self._http.build_request(
            "GET", url, headers=headers | {"accept-encoding": "identity"}, timeout=httpx.Timeout(60, connect=10))
        try:
            response = await self._http.send(request, stream=True, follow_redirects=False)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise StoreError(f"The storage cannot be reached ({type(exc).__name__})") from exc
        try:
            if response.status_code != 200:
                raise StoreError(f"The storage refused: {_reason(response.status_code, await _read(response, 100_000))}")
            yield response
        finally:
            await response.aclose()

    async def list(self) -> list[dict]:
        """name, size and tag of all files, but those that are hidden or could mean different things."""
        prefix, found, after = self._settings["prefix"], [], ""
        while True:
            query = {"list-type": "2", "max-keys": "1000", "prefix": prefix}
            if after:
                query["continuation-token"] = after
            async with self._get("", query) as response:
                try:
                    page = ElementTree.fromstring(await _read(response, MAX_LISTING))
                except ElementTree.ParseError as exc:
                    raise StoreError("The storage sent a list that cannot be read. Is this address an S3 one?") from exc
            space = page.tag.partition("}")[0] + "}" if page.tag.startswith("{") else ""
            if page.tag != f"{space}ListBucketResult":
                raise StoreError("The storage sent something else than a list. Is this address an S3 one?")
            for entry in page.iter(f"{space}Contents"):
                key = entry.findtext(f"{space}Key") or ""
                name = key.removeprefix(prefix)
                if not key.startswith(prefix) or name.startswith(self._leave_out) or not _plain(name) or any(p.startswith((".", "~$")) for p in name.split("/")):
                    continue
                try:
                    size = int(entry.findtext(f"{space}Size") or "")
                except ValueError:
                    raise StoreError("The storage sent a list that cannot be read") from None
                found.append({"name": name, "size": size, "tag": entry.findtext(f"{space}ETag") or ""})
            if len(found) > MAX_FILES:
                raise StoreError(f"There are more than {MAX_FILES:,} files. Choose a folder in the bucket")
            before, after = after, page.findtext(f"{space}NextContinuationToken") or ""
            if page.findtext(f"{space}IsTruncated") != "true":
                return found
            if not after or after == before:
                raise StoreError("The storage sent only a part of its list")

    @asynccontextmanager
    async def file(self, name: str, tag: str) -> AsyncIterator[httpx.Response]:
        """One file, in the version with this tag."""
        if name.startswith(self._leave_out) or not _plain(name) or not tag.isascii() or not tag.isprintable():
            raise StoreError("There is no such file")
        async with self._get(self._settings["prefix"] + name, {}, {"if-match": tag} if tag else None) as response:
            yield response


    # --- for connectors, with the key that may write

    async def put(self, name: str, path: Path, size: int, digest: str) -> None:
        """digest: its SHA-256."""
        async def pieces():
            with path.open("rb") as file:
                while piece := await asyncio.to_thread(file.read, 1024**2):
                    yield piece

        await self._change("PUT", name, digest, {"content-length": str(size)}, pieces())

    async def remove(self, name: str) -> None:
        await self._change("DELETE", name, NOTHING, {}, None)

    async def _change(self, method: str, name: str, digest: str, more: dict[str, str], content) -> None:
        if not _plain(name):
            raise StoreError("That is not the name of a file")
        s = self._settings
        url, headers = signed(method, s["endpoint"], f"/{s['bucket']}/{s['prefix']}{name}", {}, s["region"], s["key_id"],
                              self._secret, self._clock(), content=digest)
        try:
            response = await self._http.request(method, url, headers=headers | more, content=content,
                                                timeout=httpx.Timeout(120, connect=10), follow_redirects=False)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise StoreError(f"The storage cannot be reached ({type(exc).__name__})") from exc
        if response.status_code not in (200, 204) and not (method == "DELETE" and response.status_code == 404):
            why = _reason(response.status_code, response.content[:100_000])
            raise StoreError(f"The storage refused: {why.replace('read this bucket', 'write to this bucket')}")


async def _read(response: httpx.Response, most: int) -> bytes:
    found = b""
    try:
        async for piece in response.aiter_raw():
            found += piece
            if len(found) > most:
                raise StoreError("The storage sent too much")
    except httpx.HTTPError as exc:
        raise StoreError(f"The storage broke off ({type(exc).__name__})") from exc
    return found


# --- in the database


class Stores:
    def __init__(self, passwords: Passwords, db, http: httpx.AsyncClient):
        self._passwords, self._db, self._http = passwords, db, http

    def names(self) -> list[str]:
        return [row["name"] for row in self._db.rows("SELECT name FROM stores ORDER BY name")]

    def all(self) -> list[dict]:
        """Without secrets."""
        return [self._shown(row) for row in self._db.rows("SELECT * FROM stores ORDER BY name")]

    def _shown(self, row: dict) -> dict:
        settings = json.loads(row["settings"])
        return {"name": row["name"], "kind": row["kind"], "where": where(row["kind"], settings),
                "settings": settings, "has_secret": row["secret"] is not None,
                "for_connectors": bool(settings.get("write_key_id")), "connector_groups": self.groups(row["name"])}

    def groups(self, name: str) -> list[str] | None:
        key = self._db.row("SELECT groups FROM write_keys WHERE store = ?", name)
        return json.loads(key["groups"]) if key and key["groups"] else None

    def set_groups(self, name: str, groups: list[str] | None) -> None:
        """Those that may set up connectors for it; None: everyone who may set up connectors."""
        self._db.write("UPDATE write_keys SET groups = ? WHERE store = ?", None if groups is None else json.dumps(groups), name)

    def get(self, name: str) -> dict | None:
        """With its secret, so not for showing. Raises VaultError."""
        row, held, write_held = self._row(name)
        return row and {
            "name": name, "kind": row["kind"], "settings": json.loads(row["settings"]),
            "secret": self._passwords.open(held),
            "write_secret": self._passwords.open(write_held),
        }

    def _row(self, name: str) -> tuple[dict | None, bytes | None, bytes | None]:
        """And what is held of its secret, and of the one for connectors."""
        row = self._db.row("SELECT * FROM stores WHERE name = ?", name)
        key = self._db.row("SELECT secret FROM write_keys WHERE store = ?", name)
        return row, row and row["secret"], key and key["secret"]

    def not_saved(self, given: dict) -> dict:
        """One to try before it is added: its kind, settings and secret. Raises ValueError."""
        given = dict(given)
        kind = given.pop("kind", None)
        field = SECRETS.get(kind) if isinstance(kind, str) else None
        secret = _secret(field, given.pop(field, None)) if field else None
        store = {"kind": kind, "settings": check(kind, given), "secret": secret or ""}
        if kind != "s3":
            check_share(share_of(store))
        return store

    def bucket_of(self, store: dict) -> Bucket:
        return Bucket(self._http, store["settings"], store["secret"])

    def set(self, name: str, given: dict) -> dict:
        """Raises ValueError. Without a secret in it, the present one stays, unless it would go elsewhere."""
        given = dict(given)
        kind = given.pop("kind", None)
        field = SECRETS.get(kind) if isinstance(kind, str) else None
        secret = given.pop(field, None) if field else None
        write_secret = given.pop(WRITE_SECRET, None) if kind == "s3" else None
        groups = given.pop("connector_groups", KEEP) if kind == "s3" else KEEP
        if groups is KEEP:
            groups = self.groups(name)
        elif groups is not None:
            groups = names_of(groups, "connector_groups")
        settings = check(kind, given)
        for what, value in ((field, secret), (WRITE_SECRET, write_secret)):
            _secret(what, value)
        before, held, write_held = self._row(name)
        old, old_write = held, write_held
        was = json.loads(before["settings"]) if before else {}
        if before and before["kind"] != kind:
            raise ValueError("Its kind cannot be changed. Delete it, or choose another name.")
        if kind == "smb":
            check_share({"kind": kind, **settings, "password": secret or ""})
        if secret is None and held:
            place = "endpoint" if kind == "s3" else "host"
            if was[place] != settings[place]:
                raise ValueError(f"The {place} is another one, so enter the {field.replace('_', ' ')} again.")
        writes = settings.get("write_key_id")
        if not writes:
            if write_secret:
                raise ValueError("write_key_id is missing")
            write_held = None
        elif write_secret is None and not (
                write_held and all(was.get(one) == settings[one] for one in ("endpoint", "write_key_id"))):
            raise ValueError("Enter the secret of the key for connectors too.")
        if secret is not None:
            held = self._passwords.keep(secret)
        if write_secret is not None:
            write_held = self._passwords.keep(write_secret)
        self._db.write(
            "INSERT INTO stores (name, kind, settings, secret) VALUES (?, ?, ?, ?) ON CONFLICT (name) DO UPDATE SET "
            "settings = excluded.settings, secret = excluded.secret",
            name, kind, json.dumps(settings), held)
        self._db.write("DELETE FROM write_keys WHERE store = ?", name)
        if write_held:
            self._db.write("INSERT INTO write_keys (store, secret) VALUES (?, ?)", name, write_held)
            self.set_groups(name, groups)
        for before_it, now in ((old, held), (old_write, write_held)):
            if before_it != now:
                self._passwords.forget(before_it)
        return self._shown(self._db.row("SELECT * FROM stores WHERE name = ?", name))

    def delete(self, name: str) -> None:
        _, *held = self._row(name)
        self._db.write("DELETE FROM stores WHERE name = ?", name)
        for one in held:
            self._passwords.forget(one)

    def bucket(self, name: str, folder: str = "", leave_out: tuple[str, ...] = ()) -> Bucket | None:
        """folder: only this one in it, such as a connector's."""
        found = self.get(name)
        if not found or found["kind"] != "s3":
            return None
        settings = found["settings"]
        return Bucket(self._http, settings | {"prefix": f"{settings['prefix']}{folder}"}, found["secret"], leave_out=leave_out)

    def for_writing(self, name: str, folder: str, http: httpx.AsyncClient) -> Bucket:
        """One that connectors may put documents in. Raises StoreError."""
        found = self.get(name)
        if not found or found["kind"] != "s3" or not found["write_secret"]:
            raise StoreError(f"Connectors may no longer put documents in {name}")
        settings = found["settings"]
        return Bucket(http, settings | {"prefix": f"{settings['prefix']}{folder}", "key_id": settings["write_key_id"]},
                      found["write_secret"])


def share_of(store: dict) -> dict:
    """What the launcher needs to mount it."""
    share = {"kind": store["kind"], **store["settings"]}
    return share | {"password": store["secret"]} if store["kind"] == "smb" else share
