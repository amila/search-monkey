"""Accounts and groups, and the services that people may sign in with. Keycloak keeps them; this asks it.

Nothing here is kept a second time. Passwords pass through once, when Keycloak is given a temporary one.
"""

import json
import re
import secrets
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

import httpx

from .auth import LOCAL, ROLE_NAMES
from .groups import as_typed, from_keycloak, to_keycloak
from .settings import ADMIN_SCOPE, CLIENT, DIRECTORY_ID, ROLES, ControlSettings

PAGE = 200  # accounts in one reply of Keycloak
MOST = 5000
ALL = 50_000  # where someone who is left out would keep what they should lose
# As Keycloak allows them, but with small letters, and nothing that means something in a list or an address.
USER = re.compile(r"[a-z0-9][a-z0-9._@+-]{0,99}")
ALIAS = re.compile(r"[a-z][a-z0-9-]{0,29}")
SYLLABLES = [a + b for a in "bdfghjkmnprstvz" for b in "aeiou"]
HIDDEN = "**********"  # Keycloak's own way of saying that it keeps the secret it has
ROLE_MAPPER, GROUP_MAPPER, NAME_MAPPER, ATTRIBUTE_MAPPER = (
    "oidc-hardcoded-role-idp-mapper", "oidc-advanced-group-idp-mapper", "oidc-username-idp-mapper", "oidc-user-attribute-idp-mapper")
MICROSOFT_LOGIN = "https://login.microsoftonline.com"


class AccountsError(Exception):
    """Told to the administrator."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Account:
    id: str
    user: str
    name: str
    blocked: bool
    directory_id: str = ""  # who they are in their company's directory, which stays when their name changes


def temporary_password() -> str:
    """Easy to read out, and with 74 bits not to be guessed before it is changed."""
    return "-".join("".join(secrets.choice(SYLLABLES) for _ in range(3)) for _ in range(4))


def _text(data: dict, name: str, most: int = 200, needed: bool = True) -> str:
    value = data.get(name, "")
    if not isinstance(value, str) or len(value) > most or not value.isprintable() or needed and not value.strip():
        raise ValueError(f"{name} must be text of up to {most} characters")
    return value.strip()


def _https(url: str, name: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment or parts.username:
        raise ValueError(f"{name} must be an https address")
    return url.rstrip("/")


def _role(data: dict) -> str | None:
    role = data.get("role")
    if role is not None and role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}, or null for none")
    return role


class People:
    """Any thread may use it."""

    def __init__(self, settings: ControlSettings, http: httpx.Client | None = None, clock=time.monotonic):
        self._settings, self._clock = settings, clock
        self._http = http or httpx.Client(timeout=30, trust_env=False)
        self._lock = threading.Lock()
        self._token, self._until = "", 0.0
        base, _, realm = settings.realm_url.partition("/realms/")
        self._admin = f"{base}/admin/realms/{realm}"

    # --- asking Keycloak

    def _bearer(self) -> str:
        with self._lock:
            if self._clock() >= self._until:
                reply = self._http.post(
                    f"{self._settings.realm_url}/protocol/openid-connect/token",
                    data={"grant_type": "client_credentials", "scope": ADMIN_SCOPE}, auth=(CLIENT, self._settings.client_secret))
                if reply.status_code != 200:
                    raise AccountsError("Keycloak does not know this control plane. Run ./monkey up again, which sets it up.")
                given = reply.json()
                self._token, self._until = given["access_token"], self._clock() + given["expires_in"] - 30
            return self._token

    def _ask(self, method: str, path: str, data=None, **query):
        try:
            reply = self._http.request(method, f"{self._admin}{path}", json=data, params=query or None,
                                       headers={"Authorization": f"Bearer {self._bearer()}"})
        except httpx.HTTPError as exc:
            raise AccountsError("Keycloak does not answer. It may still be starting.", 503) from exc
        if reply.status_code == 404:
            raise AccountsError("That is not there any more. Open the page again.", 404)
        if reply.status_code >= 400:
            try:
                about = reply.json()
                why = about.get("errorMessage") or about.get("error_description") or about.get("error") or ""
            except (ValueError, AttributeError):
                why = ""
            raise AccountsError(f"Keycloak refused this: {why or reply.status_code}", 409 if reply.status_code == 409 else 400)
        return reply.json() if reply.content else None

    def _all(self, path: str, most: int = MOST, **query) -> list[dict]:
        found: list[dict] = []
        while len(found) < most:
            some = self._ask("GET", path, first=len(found), max=PAGE, **query)
            found += some
            if len(some) < PAGE:
                break
        return found

    # --- groups

    def groups(self) -> list[dict]:
        """Each with its path, those inside others too."""
        def walk(some: list[dict]) -> list[dict]:
            out = []
            for group in some:
                out.append({"id": group["id"], "path": from_keycloak(group["path"])})
                if group.get("subGroupCount") or group.get("subGroups"):
                    out += walk(self._all(f"/groups/{group['id']}/children"))
            return out

        return sorted(walk(self._all("/groups")), key=lambda group: group["path"].lower())

    def _group(self, group_id: str) -> dict:
        return self._ask("GET", f"/groups/{quote(group_id, safe='')}")

    def add_group(self, name) -> str:
        name = self._group_name(name)
        self._ask("POST", "/groups", {"name": name})
        return name

    def _group_name(self, name) -> str:
        name = _text({"name": as_typed(name) if isinstance(name, str) else name}, "name", 100)
        if "/" in name or "," in name:
            raise ValueError("A group's name cannot have / or , in it")
        return name

    def rename_group(self, group_id: str, name) -> tuple[str, str]:
        """Its path before and now."""
        name, group = self._group_name(name), self._group(group_id)
        self._ask("PUT", f"/groups/{group['id']}", {"name": name})
        before = from_keycloak(group["path"])
        inside, slash, _ = before.rpartition("/")
        return before, f"{inside}{slash}{name}"

    def remove_group(self, group_id: str) -> str:
        group = self._group(group_id)
        self._ask("DELETE", f"/groups/{group['id']}")
        return from_keycloak(group["path"])

    def change_members(self, group_id: str, add: list[str], remove: list[str]) -> str:
        """The group's path. Only who is named changes, so that two administrators do not undo each other's work."""
        group = self._group(group_id)
        for person_id in remove:  # first, so that if this breaks off, someone has too little and not too much
            self._ask("DELETE", f"/users/{person_id}/groups/{group['id']}")
        for person_id in add:
            self._ask("PUT", f"/users/{person_id}/groups/{group['id']}")
        return from_keycloak(group["path"])

    def members(self, group_id: str) -> set[str]:
        return {user["id"] for user in self._all(f"/groups/{group_id}/members", ALL, briefRepresentation="true")}

    def group_ids(self, person_id: str) -> set[str]:
        return {group["id"] for group in self._all(f"/users/{person_id}/groups")}

    def lets_in(self, group_id: str, enter: bool) -> None:
        """Whether being in this group is enough to come in, as a viewer. Whoever leaves it can then no longer."""
        self._ask("POST" if enter else "DELETE", f"/groups/{group_id}/role-mappings/realm", [self._ask("GET", "/roles/monkey-viewer")])

    # --- people

    def everyone(self, entering: set[str]) -> dict:
        """Everyone, with what they may do. A question for each role, group and service, not for each person.

        entering: the groups, by their id, whose people come in as viewers without a role of their own."""
        accounts = self._all("/users", briefRepresentation="true")
        groups = self.groups()
        role_of: dict[str, str] = {}
        for name, role in ROLE_NAMES.items():  # from the least, so that the highest stays
            role_of |= {user["id"]: role for user in self._all(f"/roles/{name}/users")}
        in_groups: dict[str, list[str]] = {}
        for group in groups:
            members = self._all(f"/groups/{group['id']}/members", briefRepresentation="true")
            group["members"] = len(members)
            for user in members:
                in_groups.setdefault(user["id"], []).append(group["path"])
                if group["id"] in entering:
                    role_of.setdefault(user["id"], "viewer")
        comes_from = {
            user["id"]: service["label"] for service in self.services()
            for user in self._all("/users", briefRepresentation="true", idpAlias=service["name"])
        }
        return {
            "people": [
                {"id": a.id, "user": a.user, "name": a.name, "blocked": a.blocked, "role": role_of.get(a.id),
                 "groups": in_groups.get(a.id, []), "from": comes_from.get(a.id)}
                for a in sorted(map(self._account, accounts), key=lambda a: a.user)
            ],
            "groups": groups,
        }

    def names(self) -> list[str]:
        return [user["username"] for user in self._all("/users", briefRepresentation="true")]

    def has(self, user: str) -> bool:
        return any(found["username"] == user for found in self._ask("GET", "/users", username=user, exact="true"))

    @staticmethod
    def _account(user: dict) -> Account:
        name = " ".join(filter(None, (user.get("firstName"), user.get("lastName"))))
        return Account(user["id"], user["username"], name, not user.get("enabled", True),
                       next(iter((user.get("attributes") or {}).get(DIRECTORY_ID, ())), ""))

    def from_service(self, name: str) -> list[Account]:
        """Everyone who signs in with it."""
        return [self._account(user) for user in self._all("/users", ALL, briefRepresentation="false", idpAlias=name)]

    def came_from(self, user: str) -> tuple[Account, str | None]:
        """Someone, and the service that they sign in with, if any."""
        found = next(iter(self._ask("GET", "/users", username=user, exact="true", briefRepresentation="false")), None)
        if found is None:
            raise AccountsError("That is not there any more. Open the page again.", 404)
        return self._account(found), self.service_of(found["id"])

    def service_of(self, person_id: str) -> str | None:
        return next((one["identityProvider"] for one in self._ask("GET", f"/users/{person_id}/federated-identity")), None)

    def sign_out(self, person_id: str) -> None:
        self._ask("POST", f"/users/{person_id}/logout")

    def person(self, person_id: str) -> Account:
        found = self._ask("GET", f"/users/{quote(person_id, safe='')}")
        if found.get("serviceAccountClientId"):
            raise AccountsError("That is a program's account, not a person's.", 404)
        return self._account(found)

    def as_now(self, user: str) -> tuple[bool, str | None, list[str]] | None:
        """Whether someone is blocked, and their role and groups. None if there is no such account. Raises AccountsError."""
        try:
            account, _ = self.came_from(user)
            return account.blocked, *self.standing(account.id)
        except AccountsError as exc:
            if exc.status == 404:
                return None
            raise

    def standing(self, person_id: str) -> tuple[str | None, list[str]]:
        """Someone's role and groups, as they are now."""
        roles = [ROLE_NAMES[r["name"]] for r in self._ask("GET", f"/users/{person_id}/role-mappings/realm/composite")
                 if r["name"] in ROLE_NAMES]
        groups = [from_keycloak(group["path"]) for group in self._all(f"/users/{person_id}/groups")]
        return max(roles, key=ROLES.index, default=None), sorted(groups)

    def add(self, data: dict, decided: set[str]) -> tuple[Account, str]:
        """The account and its temporary password, which is nowhere else. decided: see change()."""
        if unknown := set(data) - {"user", "name", "role", "groups"}:
            raise ValueError(f"Not known: {', '.join(sorted(unknown))}")
        user = _text(data, "user", 100).lower()
        if not USER.fullmatch(user):
            raise ValueError("A user name has letters, digits and . _ @ + - in it, and begins with a letter or digit")
        if user == LOCAL or user.startswith("service-account-"):
            raise ValueError(f"The name {user} is taken by Search Monkey itself")
        role, groups, password = _role(data), self._wanted_groups(data), temporary_password()
        if decided & {group["id"] for group in groups}:
            raise ValueError("Who is in a group of your company is changed there, and not here.")
        first, _, last = _text(data, "name", needed=False).rpartition(" ")
        try:
            self._ask("POST", "/users", {
                "username": user, "enabled": True, "firstName": first or last, "lastName": last if first else "",
                "credentials": [{"type": "password", "value": password, "temporary": True}],
            })
        except AccountsError as exc:
            raise AccountsError(f"There is someone called {user} already.", 409) if exc.status == 409 else exc from None
        account = self._account(self._ask("GET", "/users", username=user, exact="true")[0])
        try:
            self._give(account.id, role, groups)
        except Exception:
            self._ask("DELETE", f"/users/{account.id}")  # rather than one with half of what was asked for
            raise
        return account, password

    def _wanted_groups(self, data: dict) -> list[dict]:
        """One for each that was named, in the same order."""
        wanted = data.get("groups", [])
        if not isinstance(wanted, list) or not all(isinstance(path, str) for path in wanted):
            raise ValueError("groups must be a list of groups, such as HR")
        there = {group["path"]: group for group in self.groups()} if wanted else {}
        wanted = [path if path in there else as_typed(path) for path in wanted]
        if missing := [path for path in wanted if path not in there]:
            raise ValueError(f"There is no group {', '.join(missing)}")
        return [there[path] for path in wanted]

    def change(self, person_id: str, data: dict, entering: set[str], decided: set[str]) -> tuple[str | None, list[str]]:
        """Their new role and groups. entering: see everyone(). decided: the groups that only a company puts people into."""
        if set(data) != {"role", "groups"}:
            raise ValueError("Send role and groups.")
        role, groups, account = _role(data), self._wanted_groups(data), self.person(person_id)
        wanted = {group["id"] for group in groups}
        if (wanted ^ self.group_ids(account.id)) & decided:
            raise ValueError("Who is in a group of your company is changed there, and not here.")
        if wanted & entering and role in (None, "viewer"):
            if role is None:
                raise ValueError("Everyone in their company groups may come in. To keep them out, block them.")
            role = None  # they have it from the group. One of their own would stay when they leave that group
        self._give(account.id, role, groups)
        return self.standing(person_id)

    def _give(self, person_id: str, role: str | None, groups: list[dict]) -> None:
        roles = f"/users/{person_id}/role-mappings/realm"
        have = [r for r in self._ask("GET", roles) if r["name"] in ROLE_NAMES]
        # What goes, goes first: if this breaks off, someone has too little and not too much.
        if extra := [r for r in have if ROLE_NAMES[r["name"]] != role]:
            self._ask("DELETE", roles, extra)
        before = {group["id"] for group in self._all(f"/users/{person_id}/groups")}
        wanted = {group["id"] for group in groups}
        for group_id in before - wanted:
            self._ask("DELETE", f"/users/{person_id}/groups/{group_id}")
        for group_id in wanted - before:
            self._ask("PUT", f"/users/{person_id}/groups/{group_id}")
        if role and not any(ROLE_NAMES[r["name"]] == role for r in have):
            self._ask("POST", roles, [self._ask("GET", f"/roles/monkey-{role}")])

    def new_password(self, person_id: str) -> tuple[Account, str]:
        account, password = self.person(person_id), temporary_password()
        self._ask("PUT", f"/users/{account.id}/reset-password", {"type": "password", "value": password, "temporary": True})
        self._ask("POST", f"/users/{account.id}/logout")
        return account, password

    def forget_two_step(self, person_id: str) -> Account:
        """For someone who lost their phone. Their password alone lets them in until they set it up again."""
        account = self.person(person_id)
        for credential in self._ask("GET", f"/users/{account.id}/credentials"):
            if credential["type"] != "password":
                self._ask("DELETE", f"/users/{account.id}/credentials/{credential['id']}")
        return account

    def block(self, person_id: str, blocked: bool) -> Account:
        account = self.person(person_id)
        self._ask("PUT", f"/users/{account.id}", {"enabled": not blocked})
        if blocked:
            self._ask("POST", f"/users/{account.id}/logout")
        return account

    def remove(self, person_id: str) -> Account:
        account = self.person(person_id)
        self._ask("DELETE", f"/users/{account.id}")
        return account

    # --- signing in with other services

    def return_address(self, name: str) -> str:
        """What the other service has to know."""
        return f"{self._settings.issuer}/broker/{name}/endpoint"

    def services(self) -> list[dict]:
        out = []
        for found in self._all("/identity-provider/instances"):
            config = found.get("config", {})
            kind = "google" if found["providerId"] == "google" else "microsoft" if config.get("monkeyTenant") else "openid"
            out.append({
                "name": found["alias"], "label": found.get("displayName") or found["alias"], "kind": kind,
                "client_id": config.get("clientId", ""), "tenant": config.get("monkeyTenant", ""),
                "domain": config.get("hostedDomain", ""), "issuer": config.get("issuer", ""), "is_on": found.get("enabled", True),
                "return_address": self.return_address(found["alias"]),
            })
        return out

    def service(self, name: str) -> dict:
        """One, with what it gives to those who come from it."""
        found = next((service for service in self.services() if service["name"] == name), None)
        if found is None:
            raise AccountsError("There is no such service.", 404)
        role, groups = None, []
        for mapper in self._ask("GET", f"/identity-provider/instances/{name}/mappers"):
            config = mapper.get("config", {})
            if mapper["identityProviderMapper"] == ROLE_MAPPER:
                role = ROLE_NAMES.get(config.get("role"))
            elif mapper["identityProviderMapper"] == GROUP_MAPPER:
                claims = json.loads(config.get("claims") or "[]")
                if claims:
                    groups.append({"theirs": claims[0]["value"], "ours": from_keycloak(config.get("group", ""))})
        return found | {"role": role, "groups": groups}

    def set_service(self, name: str, data: dict) -> dict:
        known = {"kind", "label", "client_id", "client_secret", "tenant", "domain", "issuer", "role", "groups"}
        if unknown := set(data) - known:
            raise ValueError(f"Not known: {', '.join(sorted(unknown))}")
        if not ALIAS.fullmatch(name):
            raise ValueError("Use small letters, digits and dashes in the name, such as microsoft")
        kind, role = data.get("kind"), _role(data)
        if role not in (None, "viewer"):
            raise ValueError("Whoever comes from another service can begin as a viewer, or without a role")
        there = next((service for service in self.services() if service["name"] == name), None)
        if there and there["kind"] != kind:
            raise ValueError("Remove the service first, to make it one of another kind")
        secret = _text(data, "client_secret", 2000, needed=there is None) or HIDDEN
        config = {"clientId": _text(data, "client_id", 500), "clientSecret": secret, "syncMode": "IMPORT",
                  "clientAuthMethod": "client_secret_post", "pkceEnabled": "true", "pkceMethod": "S256"}
        if kind == "google":
            domain = _text(data, "domain", needed=False).lower()
            if role and not domain:
                raise ValueError("Without a domain, anyone with a Google account could come in. Give a domain, or no role")
            config |= {"hostedDomain": domain, "defaultScope": "openid profile email"}
            template = "${CLAIM.email}"
        elif kind == "microsoft":
            tenant = _text(data, "tenant", 100).lower()
            if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", tenant):
                raise ValueError("The tenant is the ID of your organisation at Microsoft, like 1234abcd-12ab-34cd-56ef-1234567890ab")
            at = f"{MICROSOFT_LOGIN}/{tenant}"
            config |= {
                "monkeyTenant": tenant, "issuer": f"{at}/v2.0", "authorizationUrl": f"{at}/oauth2/v2.0/authorize",
                "tokenUrl": f"{at}/oauth2/v2.0/token", "jwksUrl": f"{at}/discovery/v2.0/keys", "useJwksUrl": "true",
                "validateSignature": "true", "defaultScope": "openid profile email", "disableUserInfo": "true",
            }
            template = "${CLAIM.preferred_username}"
        elif kind == "openid":
            issuer = _https(_text(data, "issuer", 500), "The issuer")
            found = self._ask("POST", "/identity-provider/import-config", {
                "providerId": "oidc", "fromUrl": f"{issuer}/.well-known/openid-configuration"})
            if found.get("issuer", "").rstrip("/") != issuer:
                raise ValueError("The service gives another issuer than this address")
            if not found.get("jwksUrl"):
                raise ValueError("The service does not say with which keys it signs, so it cannot be trusted")
            config = found | config | {"validateSignature": "true", "useJwksUrl": "true", "defaultScope": "openid profile email"}
            # Its people may choose any name there. So theirs cannot be one of ours.
            template = f"{name}.${{CLAIM.preferred_username}}"
        else:
            raise ValueError("kind must be microsoft, google or openid")

        groups = data.get("groups", [])
        if not isinstance(groups, list) or len(groups) > 200 or not all(isinstance(g, dict) for g in groups):
            raise ValueError("groups must be a list, each with theirs and ours")
        if groups and kind == "google":
            raise ValueError("Google does not say which groups someone is in")
        pairs = [(_text(g, "theirs"), _text(g, "ours")) for g in groups]
        ours = self._wanted_groups({"groups": [ours for _, ours in pairs]})
        pairs = [(theirs, group["path"]) for (theirs, _), group in zip(pairs, ours)]

        about = {
            "alias": name, "providerId": "google" if kind == "google" else "oidc", "enabled": there["is_on"] if there else True,
            "displayName": _text(data, "label", 100, needed=False) or name.capitalize(),
            # An address that matches is no proof that it is the same person.
            "trustEmail": False, "storeToken": False, "linkOnly": False, "config": config,
        }
        if there:
            self._ask("PUT", f"/identity-provider/instances/{name}", about)
        else:
            self._ask("POST", "/identity-provider/instances", about)
        self._set_mappers(name, template, role, pairs, kind == "microsoft")
        return self.service(name)

    def _set_mappers(self, name: str, template: str, role: str | None, groups: list[tuple[str, str]],
                     has_directory: bool) -> None:
        at = f"/identity-provider/instances/{name}/mappers"
        for mapper in self._ask("GET", at):
            self._ask("DELETE", f"{at}/{mapper['id']}")
        mappers = [("name", NAME_MAPPER, {"template": template, "target": "LOCAL", "syncMode": "IMPORT"})]
        if has_directory:  # directory.py knows people by it. At each sign-in, for those who were here before it was asked for
            mappers.append(("directory", ATTRIBUTE_MAPPER, {"claim": "oid", "user.attribute": DIRECTORY_ID, "syncMode": "FORCE"}))
        if role:  # once, so that taking the role from someone lasts
            mappers.append(("role", ROLE_MAPPER, {"role": f"monkey-{role}", "syncMode": "IMPORT"}))
        for number, (theirs, ours) in enumerate(groups):  # at each sign-in, so that leaving a group there counts here
            mappers.append((f"group-{number}", GROUP_MAPPER, {
                "claims": json.dumps([{"key": "groups", "value": theirs}]), "are.claim.values.regex": "false",
                "group": to_keycloak(ours), "syncMode": "FORCE"}))
        for title, kind, config in mappers:
            self._ask("POST", at, {"name": title, "identityProviderAlias": name, "identityProviderMapper": kind, "config": config})

    def turn_service(self, name: str, on: bool) -> None:
        """Off, nobody can sign in with it. All else stays for when it is on again."""
        self.service(name)
        at = f"/identity-provider/instances/{name}"
        self._ask("PUT", at, self._ask("GET", at) | {"enabled": on})

    def remove_service(self, name: str) -> None:
        if not ALIAS.fullmatch(name):
            raise AccountsError("There is no such service.", 404)
        self._ask("DELETE", f"/identity-provider/instances/{name}")
