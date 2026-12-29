"""Asks one service on the internet for its files: what buckets and cloud drives have in common.

It connects only to addresses that it checked itself; see reach.py. All of it raises Refused, in words for people.
"""

import hashlib
import json
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

import httpx

from .clouds import TOKEN_SECONDS, TOKENS, google_claim
from .reach import Refused, look_up, near, public

MAX_LISTING = 20 * 1024**2  # one page of it
GIVE_UP = 5  # connections that fail in a row
FORM = {"content-type": "application/x-www-form-urlencoded"}


class File(NamedTuple):
    path: str
    size: int
    modified: int  # seconds since 1970
    tag: str  # of this version of it
    address: str = ""  # if it is not that of the step and the path
    id: str = ""


class Asker:
    host_key = ""  # an SFTP server has one. Here the certificate says who it is

    def __init__(self, what: str, allowed: bool = False, look_up=look_up, transport=None, clock=time.time):
        """what: the service, at the beginning of a sentence. allowed: it may be in a private network."""
        self._what, self._allowed, self._look_up, self._clock = what, allowed, look_up, clock
        self._http = httpx.Client(transport=transport, trust_env=False, follow_redirects=False, timeout=httpx.Timeout(60, connect=10),
                                  headers={"accept-encoding": "identity"})
        self._token, self._until, self._broken = "", 0.0, 0
        self.failed: dict[str, str] = {}

    def __enter__(self):
        return self

    def __exit__(self, *_) -> None:
        self._http.close()

    @property
    def alive(self) -> bool:
        return self._broken < GIVE_UP

    @contextmanager
    def send(self, method: str, address: str, headers: dict[str, str], content: bytes | None = None):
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
            raise Refused(f"{self._what} cannot be reached ({why})") from None

    def all_of(self, response: httpx.Response, most: int = MAX_LISTING) -> bytes:
        found = b""
        for piece in response.iter_bytes():
            found += piece
            if len(found) > most:
                raise Refused(f"{self._what} sent too much")
        return found

    def save(self, response: httpx.Response, to: Path, most: int, seconds: float) -> tuple[str, int]:
        """Its SHA-256 and size."""
        hashed, got, until = hashlib.sha256(), 0, time.monotonic() + seconds
        with to.open("wb") as target:
            for piece in response.iter_bytes():
                got += len(piece)
                if got > most:
                    raise Refused(f"It is larger than {most // 1024**2} MB")
                if time.monotonic() > until:
                    raise Refused(f"{self._what} sends it too slowly")
                hashed.update(piece)
                target.write(piece)
        return hashed.hexdigest(), got

    def token(self, address: str, content: bytes, refused) -> str:
        """The one that this address gives for a form. It is kept while it is good. refused: makes the reason of what it says instead."""
        if self._clock() >= self._until:
            with self.send("POST", address, FORM, content) as response:
                said = self.all_of(response, 100_000)
            try:
                self._token = str(json.loads(said)["access_token"])
            except (ValueError, KeyError, TypeError):
                raise Refused(refused(said)) from None
            self._until = self._clock() + TOKEN_SECONDS
        return self._token

    def google_token(self, secret: str, scope: str) -> str:
        if self._clock() < self._until:  # without signing anew
            return self._token
        return self.token(TOKENS, google_claim(secret, scope, self._clock()), lambda _: "Google does not accept this key file. It may have been deleted there")


def number(text) -> int:
    try:
        return max(0, int(text))
    except (ValueError, TypeError):
        raise Refused("It sent a list that cannot be read") from None


def when(text) -> int:
    try:
        found = datetime.fromisoformat(text.replace("Z", "+00:00")) if "T" in text[8:12] else parsedate_to_datetime(text)
        return int((found if found.tzinfo else found.replace(tzinfo=timezone.utc)).timestamp())
    except (ValueError, TypeError, AttributeError):
        return 0
