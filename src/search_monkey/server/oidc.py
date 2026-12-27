"""Checks tokens signed by an OpenID Connect provider, such as Okta, Entra or Keycloak.

A token counts only if this issuer signed it, for this agent, and it has not expired. The keys
to check that with are public. They are fetched from the issuer at the first token and kept.
"""

import json
import threading
import time
import urllib.request
from collections.abc import Callable
from urllib.parse import urlsplit

import jwt

from .agent_config import LOOPBACK

# Only kinds where the issuer alone can sign. With a shared-key kind (HS256), the public key
# could be passed off as the secret.
ALGORITHMS = frozenset(
    ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA")
)
LEEWAY = 60  # seconds that two clocks may differ
FETCH_AGAIN = 3600  # so that a key the issuer has withdrawn does not stay
KEEP_WITHOUT_ISSUER = 24 * 3600  # how long old keys do while the issuer cannot be reached
WAIT = 30  # between fetches, however many tokens name a key that is not there
TIMEOUT = 5
MAX_REPLY = 1024 * 1024


class SignInFailed(Exception):
    """The token is this issuer's, or says so, but does not count. Says why, to its sender."""

    status = 401


class IssuerUnreachable(SignInFailed):
    status = 503


def is_safe(url: str) -> bool:
    """HTTPS, or this machine. Otherwise anyone on the way could swap the keys."""
    try:
        parts = urlsplit(url)
        return bool(parts.hostname) and (
            parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOOPBACK)
        )
    except ValueError:
        return False


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # which makes it an error: the keys come from where the issuer says


def fetch(url: str, trusted: bool = False) -> dict:
    """trusted: the address is on our own private network, where nobody is on the way."""
    if not trusted and not is_safe(url):
        raise ValueError(f"{url} is not an https address")
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.build_opener(_NoRedirects).open(request, timeout=TIMEOUT) as response:
        body = response.read(MAX_REPLY + 1)
    data = json.loads(body) if len(body) <= MAX_REPLY else None
    if not isinstance(data, dict):
        raise ValueError(f"{url} did not give a JSON object of a normal size")
    return data


class Verifier:
    """Any thread may call it. It may wait for the network."""

    def __init__(
        self, issuer: str, audience: list[str], jwks_url: str = "",
        clock: Callable[[], float] = time.monotonic, trusted: bool = False,
    ):
        self.issuer, self._audience, self._jwks_url, self._clock = issuer, audience, jwks_url, clock
        self._trusted = trusted  # see fetch
        self._keys: dict[str | None, jwt.PyJWK] = {}
        self._fetched: float | None = None  # when the keys were
        self._tried: float | None = None
        self._lock = threading.Lock()

    def claims(self, token: str) -> dict | None:
        """What a good token says, or None if it is not from this issuer. Raises SignInFailed."""
        try:
            # Not to be believed yet. It only spares the issuer from tokens that are not its own.
            unproven = jwt.decode_complete(token, options={"verify_signature": False})
        except (jwt.PyJWTError, ValueError):
            return None
        if unproven["payload"].get("iss") != self.issuer:
            return None
        key = self._key(unproven["header"].get("kid"))
        try:
            return jwt.decode(
                token, key, algorithms=[key.algorithm_name], audience=self._audience, issuer=self.issuer,
                leeway=LEEWAY, options={"require": ["exp", "iss", "aud"], "enforce_minimum_key_length": True},
            )
        except jwt.ExpiredSignatureError:
            raise SignInFailed("The token has expired. Sign in again.") from None
        except (jwt.InvalidAudienceError, jwt.MissingRequiredClaimError) as exc:
            raise SignInFailed(f"The token is not for this agent: {exc}.") from None
        except (jwt.PyJWTError, ValueError):
            raise SignInFailed("The token is not valid.") from None

    def _key(self, kid) -> jwt.PyJWK:
        if kid is not None and not isinstance(kid, str):
            raise SignInFailed("The token is not valid.")
        with self._lock:
            now = self._clock()
            old = self._fetched is None or now - self._fetched >= FETCH_AGAIN
            rested = self._tried is None or now - self._tried >= WAIT
            if (old or self._find(kid) is None) and rested:
                self._tried = now
                try:
                    self._keys, self._fetched = self._fetch_keys(), now
                except (OSError, ValueError):  # ValueError: not what was expected
                    pass
            if self._fetched is None or now - self._fetched >= KEEP_WITHOUT_ISSUER:
                raise IssuerUnreachable(f"The keys of {self.issuer} cannot be fetched. Try again later.")
            found = self._find(kid)
        if found is None:
            raise SignInFailed("The token is signed with a key that its issuer does not list.")
        return found

    def _find(self, kid: str | None) -> jwt.PyJWK | None:
        if kid is None:  # allowed if there is no doubt which is meant
            return next(iter(self._keys.values())) if len(self._keys) == 1 else None
        return self._keys.get(kid)

    def _fetch_keys(self) -> dict[str | None, jwt.PyJWK]:
        url = self._jwks_url
        if not url:
            about = fetch(self.issuer.rstrip("/") + "/.well-known/openid-configuration")
            if about.get("issuer") != self.issuer:
                raise ValueError("another issuer answered")
            url = str(about.get("jwks_uri"))
        listed = fetch(url, self._trusted).get("keys")
        keys = {}
        for given in listed if isinstance(listed, list) else ():
            if not isinstance(given, dict) or given.get("use", "sig") != "sig":
                continue
            try:
                key = jwt.PyJWK(given)
            except (jwt.PyJWTError, ValueError, TypeError):
                continue  # a kind that is not known here
            if key.algorithm_name in ALGORITHMS:
                keys[given.get("kid")] = key
        if not keys:
            raise ValueError("no usable keys")
        return keys
