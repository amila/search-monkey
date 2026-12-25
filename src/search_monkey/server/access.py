"""Who is asking, and which datasources they may use.

Three layers that know nothing of each other's insides:
- a provider proves who someone is, and gives an Identity: a user and their groups;
- the bindings turn users and groups of a provider into the agent's roles;
- the roles, in the agent file, say what may be used.

What comes out is a Principal. Nothing after this file sees providers or their groups.
"""

import asyncio
import hashlib
import hmac
import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from starlette.authentication import AuthCredentials, AuthenticationBackend, BaseUser
from starlette.requests import HTTPConnection

from ..config import read_env_file
from .agent_config import AgentConfig, ConfigError
from .oidc import SignInFailed, Verifier, is_safe

MIN_SECRET_CHARS = 32
REFUSALS_A_MINUTE = 60  # logged, so that a flood of them cannot fill the disk


@dataclass(frozen=True)
class Identity(BaseUser):
    """Someone a provider vouches for. A name means nothing without its provider."""

    provider: str
    user: str
    groups: frozenset[str] = frozenset()

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def display_name(self) -> str:
        return self.user


@dataclass(frozen=True)
class Principal:
    """What someone may do. Without roles in the agent file, everyone may do everything."""

    identity: Identity | None = None
    roles: tuple[str, ...] = ()
    datasources: frozenset[str] | None = None  # None: no limit
    manage: bool = False

    @property
    def id(self) -> str | None:
        return f"{self.identity.provider}:{self.identity.user}" if self.identity else None

    def may_see(self, owner: str | None, datasources: frozenset[str] | None) -> bool:
        """Whether a question asked by owner, answered from these datasources, may be shown."""
        if self.manage:
            return True
        return (
            owner is not None and owner == self.id
            and datasources is not None and datasources <= self.datasources
        )


UNRESTRICTED = Principal(manage=True)


# --- providers


def _keys(value, name: str, allowed: tuple[str, ...]) -> dict:
    if not isinstance(value, dict):
        raise ConfigError(f"{name} must be a list of 'key: value' lines")
    if unknown := sorted(str(key) for key in set(value) - set(allowed)):
        raise ConfigError(f"Unknown key under {name}: {', '.join(unknown)}")
    return value


def _word(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{name} must be text (put it in quotes if it looks like a number)")
    return value.strip()


def _words(value, name: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{name} must be a list of at least one name")
    return tuple(_word(item, f"Each of {name}") for item in value)


def _secret(variable, name: str, env: dict[str, str]) -> bytes:
    variable = _word(variable, name)
    value = env.get(variable, "").strip()
    if not value:
        raise ConfigError(f"{variable} ({name}) is not set")
    if not value.isascii() or len(value) < MIN_SECRET_CHARS:
        raise ConfigError(
            f"{variable} ({name}) must be at least {MIN_SECRET_CHARS} plain ASCII characters; "
            "to make one, run: openssl rand -hex 32"
        )
    return value.encode()


def _bearer(conn: HTTPConnection) -> bytes:
    kind, _, given = conn.headers.get("authorization", "").partition(" ")
    return given.strip().encode() if kind.lower() == "bearer" else b""


class Provider(AuthenticationBackend):
    """One way to prove who someone is. It checks its settings when made, or raises ConfigError."""

    has_groups = True

    def __init__(self, name: str, settings: dict, env: dict[str, str]):
        self.name = name

    def secrets(self) -> list[bytes]:
        """So that no two are the same, across providers too."""
        return []

    def knows(self, user: str) -> bool:
        """False only if this user can never sign in, which a binding should not name."""
        return True


class Tokens(Provider):
    """A token for each user, listed in the access file."""

    has_groups = False

    def __init__(self, name: str, settings: dict, env: dict[str, str]):
        super().__init__(name, settings, env)
        settings = _keys(settings, f"providers.{name}", ("type", "users"))
        users = settings.get("users")
        if not isinstance(users, dict) or not users:
            raise ConfigError(f"providers.{name}.users must have at least one user")
        self._users: dict[str, bytes] = {}
        for user, given in users.items():
            user = _word(user, f"Each user of providers.{name}")
            where = f"providers.{name}.users.{user}"
            self._users[user] = _secret(
                _keys(given, where, ("token_env",)).get("token_env"), f"{where}.token_env", env
            )

    def secrets(self) -> list[bytes]:
        return list(self._users.values())

    def knows(self, user: str) -> bool:
        return user in self._users

    async def authenticate(self, conn: HTTPConnection):
        given = _bearer(conn)
        found = None
        for user, token in self._users.items():  # all of them, so that the time says nothing
            if hmac.compare_digest(given, token):
                found = user
        return (AuthCredentials(), Identity(self.name, found)) if found else None


class SignedInElsewhere(Provider):
    """A proxy or app that has signed the user in, and says who it is in headers.

    The headers count only beside its secret: anyone can send headers.
    """

    def __init__(self, name: str, settings: dict, env: dict[str, str]):
        super().__init__(name, settings, env)
        where = f"providers.{name}"
        settings = _keys(settings, where, ("type", "secret_env", "user", "groups"))
        self._secret = _secret(settings.get("secret_env"), f"{where}.secret_env", env)
        self._user = _word(settings.get("user"), f"{where}.user")
        self.has_groups = settings.get("groups") is not None
        self._groups = _word(settings["groups"], f"{where}.groups") if self.has_groups else ""

    def secrets(self) -> list[bytes]:
        return [self._secret]

    async def authenticate(self, conn: HTTPConnection):
        if not hmac.compare_digest(_bearer(conn), self._secret):
            return None
        user = self._header(conn, self._user)
        groups = self._header(conn, self._groups) if self.has_groups else ""
        if not user or groups is None:
            return None
        names = frozenset(name.strip() for name in groups.split(",") if name.strip())
        return AuthCredentials(), Identity(self.name, user, names)

    @staticmethod
    def _header(conn: HTTPConnection, name: str) -> str | None:
        """None if it is there twice: one may be the user's own, passed on by the proxy."""
        values = conn.headers.getlist(name)
        if len(values) > 1:
            return None
        text = values[0].strip() if values else ""
        try:
            return text.encode("latin-1").decode("utf-8")  # as proxies send names
        except UnicodeDecodeError:
            return text


class SignedToken(Provider):
    """A token that an OpenID Connect issuer signed, which says who the user is and their groups."""

    def __init__(self, name: str, settings: dict, env: dict[str, str]):
        super().__init__(name, settings, env)
        where = f"providers.{name}"
        settings = _keys(settings, where, ("type", "issuer", "audience", "user", "groups", "jwks_url"))
        # Not tidied: the issuer has to be exactly what its tokens say.
        issuer = _word(settings.get("issuer"), f"{where}.issuer")
        jwks_url = _word(settings["jwks_url"], f"{where}.jwks_url") if settings.get("jwks_url") else ""
        for url in filter(None, (issuer, jwks_url)):
            if not is_safe(url):
                raise ConfigError(f"{where}: {url} must be an https address")
        audience = settings.get("audience")
        if not isinstance(audience, list):
            # Without one, a token that the user gave any other app would do here too.
            audience = [_word(audience, f"{where}.audience")]
        self._user = _word(settings.get("user", "sub"), f"{where}.user")
        self.has_groups = settings.get("groups") is not None
        self._groups = _word(settings["groups"], f"{where}.groups") if self.has_groups else ""
        self._verifier = Verifier(issuer, list(_words(audience, f"{where}.audience")), jwks_url)

    async def authenticate(self, conn: HTTPConnection):
        given = _bearer(conn)
        if given.count(b".") != 2:
            return None
        claims = await asyncio.to_thread(self._verifier.claims, given.decode("latin-1"))
        if claims is None:
            return None
        user = _claim(claims, self._user)
        if not isinstance(user, str) or not user.strip():
            raise SignInFailed(f"The token does not say who you are: it has no {self._user}.")
        if self._user == "email" and claims.get("email_verified", True) not in (True, "true"):
            raise SignInFailed("The email address in the token is not verified.")
        groups = _claim(claims, self._groups) if self.has_groups else None
        if isinstance(groups, str):
            groups = [groups]
        names = frozenset(g for g in groups if isinstance(g, str)) if isinstance(groups, list) else frozenset()
        return AuthCredentials(), Identity(self.name, user, names)


def _claim(claims: dict, name: str):
    """A claim by its name, or by a path such as realm_access.roles."""
    if name in claims:  # first, as some names are web addresses, with dots
        return claims[name]
    value = claims
    for part in name.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


# A new way to sign in is a class like those above, and a line here.
PROVIDERS: dict[str, type[Provider]] = {
    "tokens": Tokens, "header": SignedInElsewhere, "oidc": SignedToken,
}


# --- the access file


@dataclass(frozen=True)
class Binding:
    role: str
    provider: str
    users: frozenset[str] = frozenset()
    groups: frozenset[str] = frozenset()

    def fits(self, identity: Identity) -> bool:
        return identity.provider == self.provider and (
            identity.user in self.users or not self.groups.isdisjoint(identity.groups)
        )


@dataclass(frozen=True)
class Rules:
    providers: tuple[Provider, ...]
    bindings: tuple[Binding, ...]


def _provider(name, settings, env: dict[str, str]) -> Provider:
    name = _word(name, "Each provider's name")
    if ":" in name:
        raise ConfigError(f"The provider name {name!r} must not have a ':'")
    if not isinstance(settings, dict):
        raise ConfigError(f"providers.{name} must be a list of 'key: value' lines")
    kind = settings.get("type")
    if not isinstance(kind, str) or kind not in PROVIDERS:
        raise ConfigError(f"providers.{name}.type must be one of: {', '.join(PROVIDERS)}")
    return PROVIDERS[kind](name, settings, env)


def _binding(raw, number: int, roles, providers: dict[str, Provider]) -> Binding:
    where = f"bindings, number {number}"
    raw = _keys(raw, where, ("role", "provider", "users", "groups"))
    role = _word(raw.get("role"), f"role ({where})")
    if role not in roles:
        raise ConfigError(f"{where}: the agent file has no role {role!r}")
    name = _word(raw.get("provider"), f"provider ({where})")
    if name not in providers:
        raise ConfigError(f"{where}: there is no provider {name!r}")
    provider = providers[name]
    if raw.get("users") is None and raw.get("groups") is None:
        raise ConfigError(f"{where} needs users, groups or both")
    users = groups = ()
    if raw.get("users") is not None:
        users = _words(raw["users"], f"users ({where})")
        if unknown := [user for user in users if not provider.knows(user)]:
            raise ConfigError(f"{where}: {name} has no user {', '.join(unknown)}")
    if raw.get("groups") is not None:
        if not provider.has_groups:
            raise ConfigError(f"{where}: {name} gives no groups; list users")
        groups = _words(raw["groups"], f"groups ({where})")
    return Binding(role, name, frozenset(users), frozenset(groups))


def parse(data, roles, env: dict[str, str]) -> Rules:
    data = _keys(data, "The file", ("providers", "bindings"))
    raw = data.get("providers")
    if not isinstance(raw, dict) or not raw:
        raise ConfigError("providers must have at least one provider")
    providers = {}
    for name, settings in raw.items():
        provider = _provider(name, settings, env)
        providers[provider.name] = provider
    secrets = [secret for provider in providers.values() for secret in provider.secrets()]
    if len(set(secrets)) != len(secrets):
        raise ConfigError("Two users or providers have the same token or secret")
    bindings = data.get("bindings") or []
    if not isinstance(bindings, list):
        raise ConfigError("bindings must be a list")
    return Rules(
        tuple(providers.values()),
        tuple(_binding(item, n, roles, providers) for n, item in enumerate(bindings, start=1)),
    )


class Audit:
    """Who used what, one JSON object on a line. Never a token, nor what was asked."""

    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()
        self._minute, self._refused = 0, 0

    def write(self, action: str, principal: Principal | None = None, **more) -> None:
        record = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "action": action}
        if principal is not None:
            record |= {
                "user": principal.id,
                "roles": list(principal.roles),
                "datasources": None if principal.datasources is None else sorted(principal.datasources),
            }
        line = json.dumps(record | more, ensure_ascii=False) + "\n"
        with self._lock:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                self._path.touch(mode=0o600)
                with self._path.open("a", encoding="utf-8") as log:
                    log.write(line)
            except OSError as exc:  # such as a full disk, which must not stop the agent
                print(f"  could not write {self._path}: {exc}", file=sys.stderr, flush=True)

    def refused(self, why: str, **more) -> None:
        with self._lock:
            minute = int(time.monotonic() // 60)
            if minute != self._minute:
                self._minute, self._refused = minute, 0
            self._refused += 1
            count = self._refused
        if count <= REFUSALS_A_MINUTE:
            if count == REFUSALS_A_MINUTE:
                more["note"] = "Further refusals in this minute are not logged."
            self.write("refused", why=why, **more)


class Access:
    """The roles, and the access file, read again whenever it or the .env changes."""

    def __init__(self, config: AgentConfig, audit: Audit):
        """Raises ConfigError if the file is missing or cannot be used."""
        self.path, self.audit = config.access_path, audit
        self.error: str | None = None  # why the present file is not in use
        self._roles = config.roles
        self._env_path = config.path.with_name(".env")
        self._everything = frozenset(name for name, _ in config.settings.sources)
        self._lock = threading.Lock()
        self._version = ""
        self._rules = Rules((), ())
        try:
            self._version, self._rules = self._load("")
        except ConfigError as exc:
            raise ConfigError(f"{self.path}: {exc}") from None

    def _load(self, version: str) -> tuple[str, Rules]:
        """The rules as they stand, which are the same ones if the version is."""
        import yaml

        try:
            text = self.path.read_bytes()
            keys = self._env_path.read_bytes() if self._env_path.is_file() else b""
        except FileNotFoundError:
            raise ConfigError("There is no such file, and an agent with roles needs it") from None
        except OSError as exc:
            raise ConfigError(f"It cannot be read: {exc.strerror}") from exc
        found = hashlib.sha256(text + b"\x00" + keys).hexdigest()
        if found == version:
            return version, self._rules
        try:
            data = yaml.safe_load(text.decode("utf-8"))
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            raise ConfigError(f"Not valid YAML{f' at line {mark.line + 1}' if mark else ''}") from None
        except ValueError:
            raise ConfigError("Not a text file in UTF-8") from None
        try:
            env = read_env_file(self._env_path) | dict(os.environ)
        except (OSError, ValueError):
            raise ConfigError(f"{self._env_path} cannot be read") from None
        return found, parse(data, self._roles, env)

    def rules(self) -> Rules:
        """A file that cannot be used, or is gone, leaves the last good rules in force."""
        with self._lock:
            before, error = self._version, None
            try:
                self._version, self._rules = self._load(self._version)
            except ConfigError as exc:
                error = f"{self.path}: {exc}. The last good version stays in force."
            if error and error != self.error:
                self.audit.write("access file not usable", error=error)
            elif self._version != before or (self.error and not error):
                self.audit.write("access file loaded")
            self.error = error
            return self._rules

    def warnings(self) -> list[str]:
        """Settings that are allowed but probably not meant."""
        bound = {binding.role for binding in self._rules.bindings}
        usable = set().union(*(self._sources(role) for role in self._roles))
        return [
            *(f"nobody has the role {name}: {self.path.name} does not bind it"
              for name in self._roles if name not in bound),
            *(f"no role can use the datasource {name}" for name in sorted(self._everything - usable)),
        ]

    def _sources(self, role: str) -> frozenset[str]:
        datasources = self._roles[role].datasources
        return self._everything if datasources is None else datasources

    async def identify(self, conn: HTTPConnection) -> Identity | None:
        """None if nobody knows them. Raises SignInFailed if a provider can say what is wrong."""
        problem = None
        for provider in self.rules().providers:
            try:
                if found := await provider.authenticate(conn):
                    return found[1]
            except SignInFailed as exc:
                problem = exc
        if problem:
            raise problem
        return None

    def principal(self, identity: Identity) -> Principal | None:
        """What this person may do now, or None if no role is theirs."""
        bindings = self.rules().bindings
        roles = tuple(dict.fromkeys(b.role for b in bindings if b.fits(identity)))
        if not roles:
            return None
        return Principal(
            identity, roles, frozenset().union(*(self._sources(role) for role in roles)),
            any(self._roles[role].manage for role in roles),
        )
