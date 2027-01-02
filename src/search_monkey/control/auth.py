"""Who may use the control plane: people signed in with Keycloak, programs with an access token
from it, API tokens, and links that whoever runs the control plane makes on its machine.

A browser only ever holds a random session cookie. What Keycloak gave stays here, encrypted.
"""

import base64
import hashlib
import hmac
import json
import secrets
import sys
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
from cryptography.fernet import InvalidToken

from ..server import oidc
from .db import Database
from .groups import from_keycloak
from .settings import AUDIENCE, CLIENT, ROLES, ControlSettings
from .supervisor import hash_of

SESSION = 8 * 3600
CHECK_EVERY = 300  # how soon a blocked account loses its session
ASK_AGAIN = 30  # the same for someone who had no account
SIGN_IN_TIME = 600
LINK_TIME = 600
LOCAL = "local"  # who a link signs in
TOKEN_PREFIX = "smk_"
TOKEN_DAYS, MAX_TOKEN_DAYS = 90, 365
MAX_TOKENS = 100  # for each person
ROLE_NAMES = {f"monkey-{role}": role for role in ROLES}  # as Keycloak has them


class SignInError(Exception):
    """Told to the person who tried."""


class NoRole(SignInError):
    def __init__(self, user: str):
        super().__init__(f"You are signed in as {user}, but have no role here. Ask an administrator for one.")
        self.user = user


@dataclass(frozen=True)
class Person:
    user: str
    role: str
    groups: frozenset[str] = frozenset()
    agents: frozenset[str] | None = None  # None: all that the role allows
    token: str = ""  # the token's name, if it is not a person at a browser

    def at_least(self, role: str) -> bool:
        return ROLES.index(self.role) >= ROLES.index(role)

    def may_see(self, agent_id: str, definition: dict) -> bool:
        if self.agents is not None and agent_id not in self.agents:
            return False
        return (
            self.at_least("operator") or self.user in definition["people"]
            or not self.groups.isdisjoint(definition["access"])
        )

    @property
    def name(self) -> str:
        return f"{self.user} (token {self.token})" if self.token else self.user


class Auth:
    def __init__(self, settings: ControlSettings, db: Database, clock=time.time,
                 http: httpx.Client | None = None):
        self._settings, self._db, self._clock = settings, db, clock
        self._http = http or httpx.Client(timeout=10, follow_redirects=False)
        keys = f"{settings.realm_url}/protocol/openid-connect/certs"
        self._verifier, self._programs = (
            oidc.Verifier(settings.issuer, [audience], keys, trusted=True) if settings.issuer else None
            for audience in (CLIENT, AUDIENCE)
        )
        # Opening the app on one's own computer is what signs in, so a page that stays open goes on working.
        self.arrived = lambda user: False  # told who signs in; whether that changed their groups, see directory.py
        self.as_now = None  # asks Keycloak about someone, see people.py
        self._looked: dict[str, tuple[float, bool]] = {}  # until when that counts, and whether there was an account
        self.lasts = 365 * 86400 if settings.desktop else SESSION
        self._again = "Open Search Monkey again" if settings.desktop else "Make a new one: ./monkey sign-in"
        self.cookie = "__Host-monkey" if settings.secure else "monkey"
        self.sign_in_cookie = f"{self.cookie}-sign-in"

    # --- Keycloak

    def _token_request(self, what: str = "token", **form) -> httpx.Response:
        return self._http.post(
            f"{self._settings.realm_url}/protocol/openid-connect/{what}", data=form,
            auth=(CLIENT, self._settings.client_secret),
        )

    @property
    def _callback(self) -> str:
        return f"{self._settings.public_url}/auth/callback"

    def begin(self) -> tuple[str, str]:
        """Where to send the browser, and what its short-lived cookie holds."""
        if not self._settings.issuer:
            if self._settings.desktop:
                raise SignInError("Open Search Monkey again on this computer. That signs you in.")
            raise SignInError("There are no accounts here. Whoever runs Search Monkey can make a link to sign in once: ./monkey sign-in")
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
        query = urlencode({
            "response_type": "code", "client_id": CLIENT,
            "redirect_uri": self._callback, "scope": "openid profile",
            "state": state, "nonce": nonce,
            "code_challenge": challenge.decode(), "code_challenge_method": "S256",
        })
        held = self._settings.box.encrypt(json.dumps([state, nonce, verifier]).encode()).decode()
        return f"{self._settings.issuer}/protocol/openid-connect/auth?{query}", held

    def finish(self, held: str, state: str, code: str) -> str:
        """The new session's cookie, for someone who comes back from Keycloak."""
        try:
            expected, nonce, verifier = json.loads(
                self._settings.box.decrypt(held.encode(), ttl=SIGN_IN_TIME)
            )
        except (InvalidToken, ValueError):
            raise SignInError("The sign-in took too long, or began in another browser. Try again.") from None
        if not hmac.compare_digest(expected.encode(), state.encode()):
            raise SignInError("The sign-in does not match the one that began here. Try again.")
        try:
            response = self._token_request(
                grant_type="authorization_code", code=code, redirect_uri=self._callback,
                code_verifier=verifier,
            )
            given = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise SignInError("The sign-in service cannot be reached. Try again later.") from exc
        if response.status_code != 200 or not isinstance(given, dict):
            problem = given.get("error", "") if isinstance(given, dict) else ""
            if problem in ("invalid_client", "unauthorized_client"):
                raise SignInError("The sign-in service does not accept this control plane's client secret.")
            raise SignInError("The sign-in service did not accept the sign-in. Try again.")
        user = self._user(self._claims(given, nonce))
        # Someone's company says which groups they are in. If that is new, Keycloak has to say again who they are.
        person = self._person((self._renewed(given) if self.arrived(user) else None) or given)
        cookie, now = secrets.token_urlsafe(32), self._clock()
        self._db.write("DELETE FROM sessions WHERE expires_at < ?", now)
        self._db.write(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)", hash_of(cookie), person.user, person.role,
            json.dumps(sorted(person.groups)), self._sealed(given.get("refresh_token")), now, now + SESSION,
        )
        self._db.log(person.name, "sign in")
        return cookie

    def _sealed(self, text) -> bytes | None:
        return self._settings.box.encrypt(text.encode()) if isinstance(text, str) and text else None

    def _renewed(self, given: dict) -> dict | None:
        try:
            response = self._token_request(grant_type="refresh_token", refresh_token=given.get("refresh_token", ""))
            fresh = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        return fresh if response.status_code == 200 and isinstance(fresh, dict) else None

    def _claims(self, given: dict, nonce: str | None = None) -> dict:
        token = given.get("id_token")
        try:
            claims = self._verifier.claims(token) if isinstance(token, str) else None
        except oidc.SignInFailed as exc:
            raise SignInError(str(exc)) from None
        if claims is None:
            raise SignInError("The sign-in service did not say who you are.")
        if nonce is not None and claims.get("nonce") != nonce:
            raise SignInError("The sign-in does not match the one that began here. Try again.")
        return claims

    def _person(self, given: dict) -> Person:
        claims = self._claims(given)
        try:
            return self._described(claims)
        except NoRole as exc:
            self._db.log(exc.user, "sign in refused", detail="no role")
            raise

    @staticmethod
    def _user(claims: dict) -> str:
        user = claims.get("preferred_username")
        if not isinstance(user, str) or not user.strip() or not user.isprintable() or len(user) > 200:
            raise SignInError("The sign-in service gave no usable name.")
        return user.strip()

    def _described(self, claims: dict) -> Person:
        user = self._user(claims)

        def words(name: str) -> list[str]:
            value = claims.get(name)
            return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []

        mine = [ROLE_NAMES[name] for name in words("roles") if name in ROLE_NAMES]
        if not mine:
            raise NoRole(user)
        groups = frozenset(filter(None, map(from_keycloak, words("groups"))))
        return Person(user, max(mine, key=ROLES.index), groups)

    def access_token(self, given: str) -> Person | None:
        """Who a program acts for, by a token that Keycloak signed for this API. It counts until it
        expires, in minutes, so nothing about it is kept. Raises SignInError and oidc.SignInFailed."""
        claims = self._programs.claims(given) if self._programs else None
        if claims is None:
            return None
        person = self._described(claims)
        if self._db.row("SELECT 1 AS found FROM changed WHERE user = ? AND at >= ?", person.user, claims.get("iat") or 0):
            raise oidc.SignInFailed("What you may do has changed. Sign in again.")
        program = claims.get("azp") or claims.get("client_id")
        if not isinstance(program, str) or not program.isprintable() or not 0 < len(program) <= 100:
            program = "of the sign-in service"
        # What only an administrator may do needs a browser, or a token that was made for it.
        role = min(person.role, "operator", key=ROLES.index)
        return Person(person.user, role, person.groups, token=program)

    # --- links, for the first administrator, and for lock-outs

    def new_link(self) -> str:
        """An address that signs in one browser, once, as an administrator."""
        code, now = secrets.token_urlsafe(32), self._clock()
        self._db.write("DELETE FROM links WHERE expires_at <= ?", now)
        self._db.write("INSERT INTO links VALUES (?, ?)", hash_of(code), now + LINK_TIME)
        return f"{self._settings.public_url}/auth/link?code={code}"

    def follow_link(self, code: str) -> str:
        """The new session's cookie. Deleting the link is what uses it, so that it cannot work twice."""
        now = self._clock()
        if not self._db.write("DELETE FROM links WHERE hash = ? AND expires_at > ?", hash_of(code), now):
            raise SignInError(f"This link was used already, or is too old. {self._again}")
        cookie, ends = secrets.token_urlsafe(32), now + self.lasts
        # Checked when it ends, so never: Keycloak does not know this person.
        self._db.write("INSERT INTO sessions VALUES (?, ?, 'admin', '[]', NULL, ?, ?)", hash_of(cookie), LOCAL, ends, ends)
        self._db.log(LOCAL, "sign in", detail="with a link")
        return cookie

    # --- sessions

    def session(self, cookie: str) -> Person | None:
        key, now = hash_of(cookie), self._clock()
        row = self._db.row("SELECT * FROM sessions WHERE hash = ? AND expires_at > ?", key, now)
        if row is None:
            return None
        if now - row["checked_at"] >= CHECK_EVERY and not self._still_good(row, now):
            self._db.write("DELETE FROM sessions WHERE hash = ?", key)
            return None
        row = self._db.row("SELECT * FROM sessions WHERE hash = ?", key)
        return Person(row["user"], row["role"], frozenset(json.loads(row["groups"]))) if row else None

    def _still_good(self, row: dict, now: float) -> bool:
        """Asks Keycloak again, and takes over the person's present role and groups."""
        # Claimed first, so that of several requests at once only one asks: a refresh token
        # may work only once.
        if not self._db.write(
            "UPDATE sessions SET checked_at = ? WHERE hash = ? AND checked_at = ?",
            now, row["hash"], row["checked_at"],
        ):
            return True
        if not row["refresh"]:
            return False
        try:
            token = self._settings.box.decrypt(row["refresh"]).decode()
            response = self._token_request(grant_type="refresh_token", refresh_token=token)
            if response.status_code >= 500 or response.status_code == 429:
                return True  # its trouble, not the person's; the session still ends in time
            given = response.json()
            if response.status_code != 200 or not isinstance(given, dict):
                return False
            person = self._person(given)
        except httpx.HTTPError:
            return True
        except (InvalidToken, ValueError, SignInError):
            return False
        if person.user != row["user"]:
            return False
        self._db.write(
            "UPDATE sessions SET role = ?, groups = ?, refresh = coalesce(?, refresh) WHERE hash = ?",
            person.role, json.dumps(sorted(person.groups)), self._sealed(given.get("refresh_token")), row["hash"],
        )
        return True

    def end(self, cookie: str) -> None:
        """Here and at Keycloak, so that the next one at this browser has to say who they are."""
        row = self._db.row("SELECT refresh FROM sessions WHERE hash = ?", hash_of(cookie))
        self._db.write("DELETE FROM sessions WHERE hash = ?", hash_of(cookie))
        if row and row["refresh"] and self._settings.issuer:
            try:
                self._token_request("logout", refresh_token=self._settings.box.decrypt(row["refresh"]).decode())
            except (httpx.HTTPError, InvalidToken):
                pass  # theirs then ends by itself, and here it is over

    # --- after a change on the People page

    def _changed(self, user: str) -> None:
        """Access tokens from before no longer count. They would otherwise go on for minutes."""
        now = self._clock()
        self._db.write("DELETE FROM changed WHERE at < ?", now - SESSION)
        self._db.write("INSERT INTO changed VALUES (?, ?) ON CONFLICT (user) DO UPDATE SET at = excluded.at", user, now)

    def person_changed(self, user: str, role: str | None, groups) -> None:
        """Their sessions ask Keycloak again at the next request, and their API tokens can do no more than they can."""
        if role is None:
            self.person_gone(user)
            return
        self._changed(user)
        self._db.write("UPDATE sessions SET checked_at = 0 WHERE user = ? AND refresh IS NOT NULL", user)
        for row in self._db.rows("SELECT id, role FROM tokens WHERE owner = ?", user):
            self._db.write("UPDATE tokens SET role = ?, groups = ? WHERE id = ?",
                           min(row["role"], role, key=ROLES.index), json.dumps(sorted(groups)), row["id"])

    def person_gone(self, user: str) -> int:
        """Blocked or removed: nothing of theirs works from now on. Gives how many API tokens went."""
        self._changed(user)
        self._db.write("DELETE FROM sessions WHERE user = ?", user)
        return self._db.write("DELETE FROM tokens WHERE owner = ?", user)

    def groups_changed(self, new_name) -> None:
        """new_name gives a group's name now, or None if it is gone."""
        def now(groups: str) -> str:
            return json.dumps(sorted({name for group in json.loads(groups) if (name := new_name(group))}))

        for row in self._db.rows("SELECT hash, groups FROM sessions"):
            self._db.write("UPDATE sessions SET groups = ? WHERE hash = ?", now(row["groups"]), row["hash"])
        for row in self._db.rows("SELECT id, groups FROM tokens"):
            self._db.write("UPDATE tokens SET groups = ? WHERE id = ?", now(row["groups"]), row["id"])

    # --- API tokens

    def new_token(self, owner: Person, name: str, role: str, agents: list[str] | None,
                  days: int = TOKEN_DAYS) -> tuple[str, dict]:
        """The token, shown only this once. It can do no more than its owner."""
        if owner.token:
            raise ValueError("A token cannot make tokens; sign in with a browser")
        if not isinstance(name, str) or not name.strip().isprintable() or not 0 < len(name.strip()) <= 100:
            raise ValueError("The token needs a name of up to 100 characters")
        if role not in ROLES or not owner.at_least(role):
            raise ValueError(f"role must be one that you have: {', '.join(r for r in ROLES if owner.at_least(r))}")
        if type(days) is not int or not 1 <= days <= MAX_TOKEN_DAYS:
            raise ValueError(f"days must be a whole number from 1 to {MAX_TOKEN_DAYS}")
        if agents is not None and (not isinstance(agents, list) or not agents
                                   or not all(isinstance(a, str) and self._db.agent(a) for a in agents)):
            raise ValueError("agents must list agents that exist, or be left out for all")
        now = self._clock()
        count = self._db.row("SELECT count(*) AS n FROM tokens WHERE owner = ? AND expires_at > ?", owner.user, now)
        if count["n"] >= MAX_TOKENS:
            raise ValueError(f"You have {MAX_TOKENS} tokens already; revoke some first")
        token, token_id = TOKEN_PREFIX + secrets.token_urlsafe(32), secrets.token_hex(6)
        self._db.write(
            "INSERT INTO tokens VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)", token_id, name.strip(), hash_of(token),
            owner.user, role, json.dumps(sorted(owner.groups)),
            None if agents is None else json.dumps(sorted(set(agents))), now, now + days * 86400,
        )
        self._looked[owner.user] = now + CHECK_EVERY, True  # they are signed in, which is checked as often
        return token, self.tokens(token_id=token_id)[0]

    def tokens(self, owner: str | None = None, token_id: str | None = None) -> list[dict]:
        rows = self._db.rows(
            "SELECT id, name, owner, role, agents, created_at, expires_at, used_at FROM tokens "
            "WHERE owner = coalesce(?, owner) AND id = coalesce(?, id) ORDER BY created_at", owner, token_id,
        )
        return [row | {"agents": json.loads(row["agents"]) if row["agents"] else None} for row in rows]

    def _owner_is_there(self, user: str, now: float) -> bool:
        """Asks Keycloak every few minutes, as for a session: an account can be changed there too. A token of someone who was
        blocked, or has no role any more, is revoked. Without an account it only does not count, since accounts may be added again."""
        if self.as_now is None or user == LOCAL:
            return True
        until, was_there = self._looked.get(user, (0, True))
        if now < until:
            return was_there
        self._looked[user] = now + CHECK_EVERY, was_there  # first, so that of several requests at once only one asks
        try:
            found = self.as_now(user)
        except Exception as exc:  # Keycloak's trouble, not theirs
            print(f"  tokens: {type(exc).__name__} while asking about {user}", file=sys.stderr, flush=True)
            return was_there
        self._looked[user] = now + (CHECK_EVERY if found else ASK_AGAIN), found is not None
        if found is None:
            return False
        blocked, role, groups = found
        if blocked or role is None:
            self.person_gone(user)
            self._db.log(user, "revoke tokens", detail="the account is blocked" if blocked else "the account has no role")
            return False
        if any(ROLES.index(row["role"]) > ROLES.index(role) or json.loads(row["groups"]) != sorted(groups)
               for row in self._db.rows("SELECT role, groups FROM tokens WHERE owner = ?", user)):
            self.person_changed(user, role, groups)
        return True

    def token(self, given: str) -> Person | None:
        if not given.startswith(TOKEN_PREFIX):
            return None
        now = self._clock()
        row = self._db.row("SELECT * FROM tokens WHERE hash = ? AND expires_at > ?", hash_of(given), now)
        if row is None or not self._owner_is_there(row["owner"], now):
            return None
        row = self._db.row("SELECT * FROM tokens WHERE id = ?", row["id"])  # with what they may do now
        if row is None:
            return None
        if not row["used_at"] or now - row["used_at"] > 60:
            self._db.write("UPDATE tokens SET used_at = ? WHERE id = ?", now, row["id"])
        agents = frozenset(json.loads(row["agents"])) if row["agents"] else None
        return Person(row["owner"], row["role"], frozenset(json.loads(row["groups"])), agents, row["name"])
