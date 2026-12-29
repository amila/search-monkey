"""Places outside this machine that documents are kept in: buckets at S3, Azure and Google, and SMB and NFS shares.

Files in a bucket are fetched for an agent when it reads them, and it keeps only their text. A share
is mounted into the agent's container, read-only, by the launcher. Agents never get a key or password.
Connectors can put documents in a bucket for which an administrator gave a second key, one that may write.
"""

import asyncio
import hashlib
import json
import re
import time
import unicodedata
import xml.etree.ElementTree as ElementTree
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

import httpx

from search_monkey_connectors.bucket import check_key
from search_monkey_connectors.clouds import GOOGLE, READ, TOKEN_SECONDS, TOKENS, WRITE, azure_host, for_azure, google_claim
from search_monkey_connectors.s3 import NOTHING, reason, signed

from .launcher import check_share
from .passwords import Passwords

MAX_FILES = 50_000
MAX_LISTING = 20 * 1024 * 1024  # one page of it
MAX_FILE = 200 * 1024 * 1024

# What each kind needs, and what it may have. Secrets are in the vault and never shown.
FIELDS = {
    "s3": (("endpoint", "bucket"), ("region", "prefix", "key_id", "write_key_id")),
    "azure": (("account", "bucket"), ("prefix", "connectors")),
    "google": (("bucket",), ("prefix", "connectors")),
    "smb": (("host", "path"), ("user", "domain")),
    "nfs": (("host", "path"), ("version",)),
}
SECRETS = {"s3": "secret_key", "azure": "secret_key", "google": "secret_key", "smb": "password", "nfs": None}
WRITE_SECRET = "write_secret_key"  # of a bucket that connectors may put documents in, with write_key_id at S3 and connectors: "yes" elsewhere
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
        found |= {"endpoint": endpoint, "region": found["region"] or "us-east-1"}
    elif kind in BUCKETS:
        if kind == "azure" and not re.fullmatch(r"[a-z0-9]{3,24}", found["account"]):
            raise ValueError("The name of a storage account has 3 to 24 small letters and digits")
        if not re.fullmatch(r"\$?[A-Za-z0-9][A-Za-z0-9._-]{1,221}", found["bucket"]) or ".." in found["bucket"]:
            raise ValueError(f"That is not the name of a {'container' if kind == 'azure' else 'bucket'}")
        if found["connectors"] not in ("", "no", "yes"):
            raise ValueError("connectors must be yes or no")
        found["connectors"] = found["connectors"] or "no"
    if kind in BUCKETS:
        prefix = found["prefix"].strip("/")
        if prefix and not _plain(prefix):
            raise ValueError("The folder in the bucket needs a plain name")
        found["prefix"] = f"{prefix}/" if prefix else ""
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


def _plain(name: str) -> bool:
    """Whether it means the same to everyone on the way: no part that leads up, or is empty."""
    return name.isprintable() and all(part not in ("", ".", "..") for part in name.split("/"))


def where(kind: str, settings: dict) -> str:
    """For people."""
    if kind == "s3":
        return f"{settings['bucket']}/{settings['prefix']} at {urlsplit(settings['endpoint']).netloc}"
    if kind in BUCKETS:
        return f"{settings['bucket']}/{settings['prefix']} at {azure_host(settings['account']) if kind == 'azure' else 'Google Cloud'}"
    return f"//{settings['host']}/{settings['path']}" if kind == "smb" else f"{settings['host']}:{settings['path']}"


# --- buckets


class Bucket:
    """One that speaks S3. The others are below, and differ in how they are asked and what they answer."""

    def __init__(self, http: httpx.AsyncClient, settings: dict, secret: str, clock=time.time, leave_out: tuple[str, ...] = (), tokens: dict | None = None):
        """leave_out: how the names begin of files that are as good as not there. tokens: that Google gave, to use them again."""
        self._http, self._settings, self._secret, self._clock = http, settings, secret or "", clock
        self._leave_out, self._tokens = leave_out, {} if tokens is None else tokens

    # --- what is different at each service

    async def _signed(self, method: str, path: str, query: dict[str, str], more: dict[str, str], digest: str = NOTHING, size: int = 0) -> tuple[str, dict[str, str]]:
        s = self._settings
        # The bucket in the path, not in the host's name, is what every kind of storage understands.
        url, headers = signed(method, s["endpoint"], path, query, s["region"], s["key_id"], self._secret, self._clock(), more, digest)
        return url, headers

    async def _page(self, after: str) -> tuple[list[tuple[str, str, str]], str]:
        """Names, sizes and tags, and where the next page begins."""
        query = {"list-type": "2", "max-keys": "1000", "prefix": self._settings["prefix"]} | ({"continuation-token": after} if after else {})
        page = await self._xml(f"/{self._settings['bucket']}", query, "ListBucketResult", "Is this address an S3 one?")
        found = [(one.findtext("Key") or "", one.findtext("Size") or "", one.findtext("ETag") or "") for one in page.iter("Contents")]
        if page.findtext("IsTruncated") != "true":
            return found, ""
        if not (then := page.findtext("NextContinuationToken")):
            raise StoreError("The storage sent only a part of its list")
        return found, then

    def _one(self, key: str, tag: str) -> tuple[str, dict[str, str], dict[str, str]]:
        """Path, query and headers for a file, in the version with this tag."""
        return f"/{self._settings['bucket']}/{key}", {}, {"if-match": tag} if tag else {}

    def _new(self, key: str) -> tuple[str, str, dict[str, str], dict[str, str]]:
        """The same to send one, with the method in front."""
        return "PUT", *self._one(key, "")

    def _old(self, key: str) -> tuple[str, str, dict[str, str], dict[str, str]]:
        """The same to remove one."""
        return "DELETE", *self._one(key, "")

    def _why(self, status: int, body: bytes) -> str:
        return reason(status, body)

    # --- what all have in common

    @asynccontextmanager
    async def _get(self, path: str, query: dict[str, str], more: dict[str, str]) -> AsyncIterator[httpx.Response]:
        url, headers = await self._signed("GET", path, query, more)
        request = self._http.build_request(
            "GET", url, headers=headers | {"accept-encoding": "identity"}, timeout=httpx.Timeout(60, connect=10))
        try:
            response = await self._http.send(request, stream=True, follow_redirects=False)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise StoreError(f"The storage cannot be reached ({type(exc).__name__})") from exc
        try:
            if response.status_code != 200:
                raise StoreError(f"The storage refused: {self._why(response.status_code, await _read(response, 100_000))}")
            yield response
        finally:
            await response.aclose()

    async def _xml(self, path: str, query: dict[str, str], root: str, hint: str) -> ElementTree.Element:
        async with self._get(path, query, {}) as response:
            try:
                page = ElementTree.fromstring(await _read(response, MAX_LISTING))
            except ElementTree.ParseError as exc:
                raise StoreError(f"The storage sent a list that cannot be read. {hint}") from exc
        for one in page.iter():
            one.tag = one.tag.partition("}")[2] or one.tag
        if page.tag != root:
            raise StoreError(f"The storage sent something else than a list. {hint}")
        return page

    async def list(self) -> list[dict]:
        """name, size and tag of all files, but those that are hidden or could mean different things."""
        prefix, found, after = self._settings["prefix"], [], ""
        while True:
            page, then = await self._page(after)
            for key, size, tag in page:
                name = key.removeprefix(prefix)
                if not key.startswith(prefix) or name.startswith(self._leave_out) or not _plain(name) or any(p.startswith((".", "~$")) for p in name.split("/")):
                    continue
                try:
                    found.append({"name": name, "size": int(size), "tag": tag})
                except ValueError:
                    raise StoreError("The storage sent a list that cannot be read") from None
            if len(found) > MAX_FILES:
                raise StoreError(f"There are more than {MAX_FILES:,} files. Choose a folder in the bucket")
            if not then:
                return found
            if then == after:
                raise StoreError("The storage sent only a part of its list")
            after = then

    @asynccontextmanager
    async def file(self, name: str, tag: str) -> AsyncIterator[httpx.Response]:
        """One file, in the version with this tag."""
        if name.startswith(self._leave_out) or not _plain(name) or not tag.isascii() or not tag.isprintable():
            raise StoreError("There is no such file")
        async with self._get(*self._one(self._settings["prefix"] + name, tag)) as response:
            yield response

    # --- for connectors, with the key that may write

    async def put(self, name: str, path: Path, size: int, digest: str) -> None:
        """digest: its SHA-256."""
        async def pieces():
            with path.open("rb") as file:
                while piece := await asyncio.to_thread(file.read, 1024**2):
                    yield piece

        await self._change(name, self._new, digest, size, pieces())

    async def remove(self, name: str) -> None:
        await self._change(name, self._old)

    async def _change(self, name: str, how, digest: str = NOTHING, size: int = 0, content=None) -> None:
        if not _plain(name):
            raise StoreError("That is not the name of a file")
        method, path, query, more = how(self._settings["prefix"] + name)
        url, headers = await self._signed(method, path, query, more, digest, size)
        if content is not None:
            headers["content-length"] = str(size)
        try:
            response = await self._http.request(method, url, headers=headers, content=content,
                                                timeout=httpx.Timeout(120, connect=10), follow_redirects=False)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise StoreError(f"The storage cannot be reached ({type(exc).__name__})") from exc
        if not response.is_success and not (method == "DELETE" and response.status_code == 404):
            why = self._why(response.status_code, response.content[:100_000])
            raise StoreError(f"The storage refused: {why.replace('read this bucket', 'write to this bucket')}")


NOT_ALLOWED = "the key is wrong or has expired, or it may not read this bucket"


class AzureBucket(Bucket):
    async def _signed(self, method, path, query, more, digest=NOTHING, size=0):
        return for_azure(method, self._settings["account"], self._secret, path, query, more, self._clock(), size)

    async def _page(self, after):
        query = {"restype": "container", "comp": "list", "prefix": self._settings["prefix"]} | ({"marker": after} if after else {})
        page = await self._xml(f"/{self._settings['bucket']}", query, "EnumerationResults", "Look at the storage account again.")
        return [(one.findtext("Name") or "", one.findtext("Properties/Content-Length") or "", (one.findtext("Properties/Etag") or "").strip('"'))
                for one in page.iter("Blob") if (one.findtext("Properties/ResourceType") or "file") == "file"], page.findtext("NextMarker") or ""

    def _one(self, key, tag):
        return f"/{self._settings['bucket']}/{key}", {}, {"if-match": f'"{tag}"'} if tag else {}

    def _new(self, key):
        return "PUT", f"/{self._settings['bucket']}/{key}", {}, {"x-ms-blob-type": "BlockBlob"}

    def _why(self, status, body):
        if status in (400, 401, 403, 409) or (status == 404 and not self._secret):  # Azure says 404 or 409 if no one may read it without a key
            return NOT_ALLOWED
        return "there is no such container, or the file is gone" if status == 404 else reason(status, body)


class GoogleBucket(Bucket):
    scope = READ

    async def _signed(self, method, path, query, more, digest=NOTHING, size=0):
        line = f"?{urlencode(query, quote_via=quote)}" if query else ""
        return f"{GOOGLE}{path}{line}", more | ({"authorization": f"Bearer {await self._token()}"} if self._secret else {})

    async def _token(self) -> str:
        whose = hashlib.sha256(f"{self.scope} {self._secret}".encode()).hexdigest()
        token, until = self._tokens.get(whose, ("", 0))
        if self._clock() < until:
            return token
        try:
            response = await self._http.post(TOKENS, content=google_claim(self._secret, self.scope, self._clock()), follow_redirects=False,
                                             headers={"content-type": "application/x-www-form-urlencoded"}, timeout=httpx.Timeout(60, connect=10))
        except httpx.HTTPError as exc:
            raise StoreError(f"Google cannot be reached ({type(exc).__name__})") from exc
        try:
            token = str(json.loads(response.content)["access_token"])
        except (ValueError, KeyError, TypeError):
            raise StoreError("Google does not accept this key file. It may have been deleted there") from None
        self._tokens[whose] = token, self._clock() + TOKEN_SECONDS
        return token

    async def _page(self, after):
        query = {"prefix": self._settings["prefix"], "fields": "items(name,size,generation),nextPageToken"} | ({"pageToken": after} if after else {})
        async with self._get(f"/storage/v1/b/{self._settings['bucket']}/o", query, {}) as response:
            try:
                page = json.loads(await _read(response, MAX_LISTING))
                return [(one["name"], one["size"], str(one["generation"])) for one in page.get("items", [])], str(page.get("nextPageToken") or "")
            except (ValueError, KeyError, TypeError, AttributeError):
                raise StoreError("The storage sent a list that cannot be read") from None

    def _one(self, key, tag):
        return f"/storage/v1/b/{self._settings['bucket']}/o/{quote(key, safe='')}", {"alt": "media"} | ({"ifGenerationMatch": tag} if tag else {}), {}

    def _new(self, key):
        return "POST", f"/upload/storage/v1/b/{self._settings['bucket']}/o", {"uploadType": "media", "name": key}, {"content-type": "application/octet-stream"}

    def _old(self, key):
        return "DELETE", self._one(key, "")[0], {}, {}

    def _why(self, status, body):
        if status in (400, 401, 403):
            return NOT_ALLOWED
        return "there is no such bucket, or the file is gone" if status == 404 else reason(status, body)


BUCKETS = {"s3": Bucket, "azure": AzureBucket, "google": GoogleBucket}


def same_bucket(one: dict, other: dict) -> bool:
    """Whether two stores are the same bucket, perhaps with another folder in it."""
    return one["kind"] == other["kind"] and all(one["settings"].get(name) == other["settings"].get(name) for name in ("endpoint", "account", "bucket"))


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
        self._tokens: dict[str, tuple[str, float]] = {}

    def names(self) -> list[str]:
        return [row["name"] for row in self._db.rows("SELECT name FROM stores ORDER BY name")]

    def all(self) -> list[dict]:
        """Without secrets."""
        return [self._shown(row) for row in self._db.rows("SELECT * FROM stores ORDER BY name")]

    def _shown(self, row: dict) -> dict:
        settings = json.loads(row["settings"])
        return {"name": row["name"], "kind": row["kind"], "where": where(row["kind"], settings),
                "settings": settings, "has_secret": row["secret"] is not None,
                "for_connectors": _writes(settings), "connector_groups": self.groups(row["name"])}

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

    def set(self, name: str, given: dict) -> dict:
        """Raises ValueError. Without a secret in it, the present one stays, unless it would go elsewhere."""
        given = dict(given)
        kind = given.pop("kind", None)
        field = SECRETS.get(kind) if isinstance(kind, str) else None
        secret = given.pop(field, None) if field else None
        write_secret = given.pop(WRITE_SECRET, None) if field and kind in BUCKETS else None
        groups = given.pop("connector_groups", KEEP) if field and kind in BUCKETS else KEEP
        if groups is KEEP:
            groups = self.groups(name)
        elif groups is not None:
            groups = names_of(groups, "connector_groups")
        settings, clouds = check(kind, given), kind in ("azure", "google")
        if clouds:
            secret, write_secret = (one if one is None else check_key(kind, one) for one in (secret, write_secret))
        for what, value in ((field, secret), (WRITE_SECRET, write_secret)):
            if value is not None and not clouds and (not isinstance(value, str) or not 0 < len(value) <= 1000 or not value.isprintable()):
                raise ValueError(f"{what} must be text")
        before, held, write_held = self._row(name)
        old, old_write = held, write_held
        was = json.loads(before["settings"]) if before else {}
        if before and before["kind"] != kind:
            raise ValueError("Its kind cannot be changed. Delete it, or choose another name.")
        if kind == "smb":
            check_share({"kind": kind, **settings, "password": secret or ""})
        if secret is None and held:
            place = {"s3": "endpoint", "azure": "account", "google": ""}.get(kind, "host")
            if place and was[place] != settings[place]:
                raise ValueError(f"The {'storage account' if place == 'account' else place} is another one, so enter the {field.replace('_', ' ')} again.")
        if not _writes(settings):
            if write_secret:
                raise ValueError("write_key_id is missing" if kind == "s3" else "Send connectors as yes, or no key for them")
            write_held = None
        elif write_secret is None and not (
                write_held and all(was.get(one) == settings.get(one) for one in ("endpoint", "account", "write_key_id"))):
            raise ValueError("Enter the secret of the key for connectors too." if kind == "s3" else "Enter the key for connectors too.")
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
        if not found or found["kind"] not in BUCKETS:
            return None
        settings = found["settings"]
        return BUCKETS[found["kind"]](self._http, settings | {"prefix": f"{settings['prefix']}{folder}"}, found["secret"], leave_out=leave_out, tokens=self._tokens)

    def for_writing(self, name: str, folder: str, http: httpx.AsyncClient) -> Bucket:
        """One that connectors may put documents in. Raises StoreError."""
        found = self.get(name)
        if not found or found["kind"] not in BUCKETS or not found["write_secret"]:
            raise StoreError(f"Connectors may no longer put documents in {name}")
        settings = found["settings"]
        bucket = BUCKETS[found["kind"]](http, settings | {"prefix": f"{settings['prefix']}{folder}", "key_id": settings.get("write_key_id", "")},
                                        found["write_secret"], tokens=self._tokens)
        bucket.scope = WRITE
        return bucket


def _writes(settings: dict) -> bool:
    """Whether connectors may put documents in it."""
    return bool(settings.get("write_key_id")) or settings.get("connectors") == "yes"


def share_of(store: dict) -> dict:
    """What the launcher needs to mount it."""
    share = {"kind": store["kind"], **store["settings"]}
    return share | {"password": store["secret"]} if store["kind"] == "smb" else share
