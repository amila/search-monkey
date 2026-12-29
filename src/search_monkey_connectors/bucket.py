"""Lists and fetches the files of a bucket at Amazon, Azure or Google, or of any storage that speaks S3.

Four services, and each needs only two kinds of request. So this asks them itself, and connects only to addresses that it checked;
see reach.py. The key is one that may only read.
"""

import base64
import hashlib
import hmac
import json
import re
import time
import xml.etree.ElementTree as ElementTree
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import httpx

from .flow import bucket_host
from .reach import Refused, look_up, near, public
from .s3 import NOTHING, reason, signed

MAX_LISTING = 20 * 1024**2  # one page of it
GIVE_UP = 5  # connections that fail in a row
AZURE_VERSION = "2023-11-03"
TOKENS = "https://oauth2.googleapis.com/token"
TOKEN_SECONDS = 3000  # they last an hour


class File(NamedTuple):
    path: str
    size: int
    modified: int  # seconds since 1970
    tag: str  # of this version of it


class Bucket:
    """The bucket of a step. All of it raises Refused, in words for people."""

    host_key = ""  # an SFTP server has one. Here the certificate says who it is

    def __init__(self, step: dict, secret: str = "", allowed: bool = False, look_up=look_up, transport=None, clock=time.time):
        """secret: as check_key() left it, empty if the bucket is open to everyone. allowed: it may be in a private network."""
        self._step, self._secret, self._allowed, self._look_up, self._clock = step, secret, allowed, look_up, clock
        self._http = httpx.Client(transport=transport, trust_env=False, follow_redirects=False, timeout=httpx.Timeout(60, connect=10),
                                  headers={"accept-encoding": "identity"})
        self._region, self._token, self._until, self._broken = "us-east-1", "", 0.0, 0
        self.failed: dict[str, str] = {}

    def __enter__(self) -> "Bucket":
        return self

    def __exit__(self, *_) -> None:
        self._http.close()

    @property
    def alive(self) -> bool:
        return self._broken < GIVE_UP

    # --- files

    def files(self, folder: str) -> Iterator[File]:
        """All below this folder, a part of the names in the bucket."""
        prefix, after, seen = f"{folder}/" if folder else "", "", set()
        listed = {"azure": self._azure_page, "google": self._google_page}.get(self._step["service"], self._s3_page)
        while True:
            found, after = listed(prefix, after)
            for file in found:
                name = file.path.removeprefix(prefix)
                parts = name.split("/")
                if file.path.startswith(prefix) and name.isprintable() and not any(one in ("", "..") or one.startswith((".", "~$")) for one in parts):
                    yield file
            if not after:
                return
            if after in seen:
                raise Refused("The storage sent only a part of its list")
            seen.add(after)

    def fetch(self, file: File, to: Path, most: int, seconds: float) -> tuple[str, int]:
        """Its SHA-256 and size."""
        hashed, got, until = hashlib.sha256(), 0, time.monotonic() + seconds
        name = quote(file.path, safe="")
        path, query, more = {
            "azure": (f"/{self._step['bucket']}/{file.path}", {}, {"if-match": f'"{file.tag}"'}),
            "google": (f"/storage/v1/b/{self._step['bucket']}/o/{name}", {"alt": "media", "ifGenerationMatch": file.tag}, {}),
        }.get(self._step["service"], (f"/{self._step['bucket']}/{file.path}", {}, {"if-match": file.tag} if file.tag else {}))
        with self._ask(path, query, more) as response, to.open("wb") as target:
            for piece in response.iter_bytes():
                got += len(piece)
                if got > most:
                    raise Refused(f"It is larger than {most // 1024**2} MB")
                if time.monotonic() > until:
                    raise Refused("The storage sends it too slowly")
                hashed.update(piece)
                target.write(piece)
        return hashed.hexdigest(), got

    # --- lists

    def _s3_page(self, prefix: str, after: str) -> tuple[list[File], str]:
        page = self._xml(f"/{self._step['bucket']}", {"list-type": "2", "max-keys": "1000", "prefix": prefix} | (
            {"continuation-token": after} if after else {}), "ListBucketResult")
        found = [File(one.findtext("Key") or "", _number(one.findtext("Size")), _when(one.findtext("LastModified")), one.findtext("ETag") or "")
                 for one in page.iter("Contents")]
        return found, page.findtext("NextContinuationToken") or "" if page.findtext("IsTruncated") == "true" else ""

    def _azure_page(self, prefix: str, after: str) -> tuple[list[File], str]:
        page = self._xml(f"/{self._step['bucket']}", {"restype": "container", "comp": "list", "prefix": prefix} | (
            {"marker": after} if after else {}), "EnumerationResults")
        found = [File(one.findtext("Name") or "", _number(one.findtext("Properties/Content-Length")), _when(one.findtext("Properties/Last-Modified")),
                      (one.findtext("Properties/Etag") or "").strip('"'))
                 for one in page.iter("Blob") if (one.findtext("Properties/ResourceType") or "file") == "file"]
        return found, page.findtext("NextMarker") or ""

    def _google_page(self, prefix: str, after: str) -> tuple[list[File], str]:
        with self._ask(f"/storage/v1/b/{self._step['bucket']}/o", {"prefix": prefix, "fields": "items(name,size,updated,generation),nextPageToken"} | (
                {"pageToken": after} if after else {})) as response:
            try:
                page = json.loads(self._all_of(response))
                return ([File(one["name"], _number(one.get("size")), _when(one.get("updated")), str(one["generation"])) for one in page.get("items", [])],
                        str(page.get("nextPageToken") or ""))
            except (ValueError, KeyError, TypeError, AttributeError):
                raise Refused("The storage sent a list that cannot be read") from None

    def _xml(self, path: str, query: dict[str, str], root: str) -> ElementTree.Element:
        with self._ask(path, query) as response:
            text = self._all_of(response)
        try:
            page = ElementTree.fromstring(text)
        except ElementTree.ParseError:
            page = ElementTree.Element("")
        for one in page.iter():
            one.tag = one.tag.partition("}")[2] or one.tag
        if page.tag != root:
            raise Refused("The storage sent something else than a list. Look at the address again")
        return page

    @staticmethod
    def _all_of(response: httpx.Response, most: int = MAX_LISTING) -> bytes:
        found = b""
        for piece in response.iter_bytes():
            found += piece
            if len(found) > most:
                raise Refused("The storage sent too much")
        return found

    # --- requests

    @contextmanager
    def _ask(self, path: str, query: dict[str, str], more: dict[str, str] | None = None):
        for again in (True, False):
            address, headers = self._signed(path, query, more or {})
            with self._send("GET", address, headers) as response:
                if response.status_code == 200:
                    yield response
                    return
                body = self._all_of(response, 100_000)
                region = self._other_region(response, body)
                if not (again and region):
                    raise self._refusal(response.status_code, body)
                self._region = region

    @contextmanager
    def _send(self, method: str, address: str, headers: dict[str, str], content: bytes | None = None):
        parts = urlsplit(address)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        found = self._look_up(parts.hostname, port)
        if not found or not all(public(ip) or (self._allowed and near(ip)) for ip in found):
            raise Refused(f"{parts.hostname} is inside a private network. An administrator can allow it on the page Connectors")
        ip = next((one for one in found if ":" not in one), found[0])  # to the very address that was checked
        there = f"[{ip}]" if ":" in ip else ip
        try:
            request = self._http.build_request(
                method, f"{parts.scheme}://{there}:{port}{address.removeprefix(f'{parts.scheme}://{parts.netloc}')}",
                headers={"host": parts.netloc} | headers, content=content, extensions={"sni_hostname": parts.hostname} | {
                    "timeout": httpx.Timeout(60, connect=10).as_dict()})
            response = self._http.send(request, stream=True)
            try:
                yield response
                self._broken = 0
            finally:
                response.close()
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            self._broken += 1
            why = "its certificate is not valid" if "CERTIFICATE" in str(exc).upper() else type(exc).__name__
            raise Refused(f"The storage cannot be reached ({why})") from None

    def _signed(self, path: str, query: dict[str, str], more: dict[str, str]) -> tuple[str, dict[str, str]]:
        service = self._step["service"]
        if service == "azure":
            return self._for_azure(path, query, more)
        if service == "google":
            line = f"?{urlencode(query, quote_via=quote)}"
            return f"https://{bucket_host(self._step)}{path}{line}", more | ({"authorization": f"Bearer {self._google_token()}"} if self._secret else {})
        endpoint = self._step["address"] or f"https://s3.{self._region}.amazonaws.com"
        if not self._step["key_id"]:  # open to everyone
            line = urlencode(sorted(query.items()), quote_via=quote)
            return f"{endpoint}{quote(path, safe='/-_.~')}" + (f"?{line}" if line else ""), more
        return signed("GET", endpoint, path, query, self._region, self._step["key_id"], self._secret, self._clock(), more, NOTHING)

    def _for_azure(self, path: str, query: dict[str, str], more: dict[str, str]) -> tuple[str, dict[str, str]]:
        account, path = self._step["address"], quote(path, safe="/-_.~")
        headers = {"x-ms-date": formatdate(self._clock(), usegmt=True), "x-ms-version": AZURE_VERSION}
        token = self._secret if "sig=" in self._secret else ""
        if self._secret and not token:  # https://learn.microsoft.com/rest/api/storageservices/authorize-with-shared-key
            lines = ["GET", *[""] * 7, more.get("if-match", ""), "", "", "", *(f"{name}:{headers[name]}" for name in sorted(headers)),
                     f"/{account}{path}", *(f"{name}:{value}" for name, value in sorted(query.items()))]
            signature = hmac.new(base64.b64decode(self._secret), "\n".join(lines).encode(), hashlib.sha256).digest()
            headers["authorization"] = f"SharedKey {account}:{base64.b64encode(signature).decode()}"
        line = "&".join(filter(None, (urlencode(query, quote_via=quote), token)))
        return f"https://{bucket_host(self._step)}{path}" + (f"?{line}" if line else ""), headers | more

    def _google_token(self) -> str:
        if self._clock() < self._until:
            return self._token
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        known, now = json.loads(self._secret), int(self._clock())
        claim = {"iss": known["client_email"], "scope": "https://www.googleapis.com/auth/devstorage.read_only", "aud": TOKENS,
                 "iat": now, "exp": now + 3600}
        text = b".".join(_url64(json.dumps(one).encode()) for one in ({"alg": "RS256", "typ": "JWT"}, claim))
        key = serialization.load_pem_private_key(known["private_key"].encode(), None)
        asked = text + b"." + _url64(key.sign(text, padding.PKCS1v15(), hashes.SHA256()))
        content = urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": asked.decode()}).encode()
        with self._send("POST", TOKENS, {"content-type": "application/x-www-form-urlencoded"}, content) as response:
            try:
                self._token = str(json.loads(self._all_of(response, 100_000))["access_token"])
            except (ValueError, KeyError, TypeError):
                raise Refused("Google does not accept this key file. It may have been deleted there") from None
        self._until = now + TOKEN_SECONDS
        return self._token

    def _other_region(self, response: httpx.Response, body: bytes) -> str:
        """Where the bucket is, if it is not where it was asked for. Amazon says so, and most others too."""
        if self._step["service"] not in ("amazon", "other") or response.status_code not in (301, 307, 400, 403):
            return ""
        found = response.headers.get("x-amz-bucket-region", "") or next(iter(re.findall(rb"<Region>([a-z0-9-]{1,50})</Region>", body)), b"").decode()
        return found if found != self._region and re.fullmatch(r"[a-z0-9-]{1,50}", found) else ""

    def _refusal(self, status: int, body: bytes) -> Refused:
        service, opened = self._step["service"], not self._secret
        if status == 404:
            return Refused(f"There is no such file, or no {'container' if service == 'azure' else 'bucket'} of the name {self._step['bucket']}", gone=True)
        if status == 412:
            return Refused("It has changed meanwhile. The next time takes it")
        if service in ("azure", "google") and status in (400, 401, 403, 409):
            return Refused("The storage refused: " + ("it is not open to everyone, so a key is needed" if opened else
                                                      "the key is wrong or has expired, or may not list and read these files"))
        why = reason(status, body)
        if opened and status in (401, 403):
            why = "it is not open to everyone, so a key is needed"
        return Refused(f"The storage refused: {why}")


def _url64(content: bytes) -> bytes:
    return base64.urlsafe_b64encode(content).rstrip(b"=")


def _number(text) -> int:
    try:
        return max(0, int(text))
    except (ValueError, TypeError):
        raise Refused("The storage sent a list that cannot be read") from None


def _when(text) -> int:
    try:
        found = datetime.fromisoformat(text.replace("Z", "+00:00")) if "T" in text[8:12] else parsedate_to_datetime(text)
        return int((found if found.tzinfo else found.replace(tzinfo=timezone.utc)).timestamp())
    except (ValueError, TypeError, AttributeError):
        return 0


def check_key(service: str, given) -> str:
    """The key of a bucket as it is kept, without what is not needed. Raises ValueError, without any of it."""
    if not isinstance(given, str) or not 0 < len(given.strip()) <= 20_000:
        raise ValueError("Enter the key")
    given = given.strip()
    if service == "google":
        try:
            found = json.loads(given)
            kept = {name: found[name] for name in ("client_email", "private_key")}
            from cryptography.hazmat.primitives.serialization import load_pem_private_key
            load_pem_private_key(kept["private_key"].encode(), None).public_key().key_size  # noqa: B018, only RSA has one that fits
            if found.get("type") != "service_account" or not isinstance(kept["client_email"], str):
                raise ValueError
        except Exception:
            raise ValueError("This is not the key file of a service account. It ends in .json, and Google Cloud gives it once, when the key is made") from None
        return json.dumps(kept)
    if not given.isprintable() or not given.isascii() or " " in given:
        raise ValueError("The key has characters that cannot be right. Copy it again")
    if service == "azure":
        if "sig=" in given:  # what Azure hands out is often the whole address
            given = given.rpartition("?")[2].lstrip("?")
            if not {"sv", "sig"} <= {name for name, _ in parse_qsl(given)} or "#" in given:
                raise ValueError("This is not a whole SAS token. It begins with sv= or sp= and has a part sig=")
            return given
        try:
            if len(base64.b64decode(given, validate=True)) < 32:
                raise ValueError
        except ValueError:
            raise ValueError("This is neither an access key nor a SAS token of Azure") from None
    return given
