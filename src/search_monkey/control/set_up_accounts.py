"""Prepares Keycloak for Search Monkey. ./monkey up runs it, each time, with the password of Keycloak's
own administrator as its input.

What depends on this version or on the address is set again each time. What someone may have adjusted
in Keycloak, such as how long a session lasts, is only set when the realm is made. The control plane
itself never gets that password: it manages accounts with rights for this realm alone.
"""

import sys
import time

import httpx

from .auth import ROLE_NAMES
from .settings import ADMIN_SCOPE, AUDIENCE, CLIENT, DIRECTORY_ID, REALM, TOOLS_CLIENT, SetupError, load_settings

WAIT = 300  # its first start makes its database, which takes a while on a small machine
CONSOLE = "http://localhost:8480/keycloak"  # what ./monkey keycloak opens
READY = "monkeyReady"  # on our realm, once all of it is there
REALM_AT_FIRST = {
    "enabled": True, "displayName": "Search Monkey", "loginTheme": "search-monkey", "sslRequired": "external",
    # A name decides who may see what, so nobody chooses or changes their own.
    "registrationAllowed": False, "editUsernameAllowed": False,
    # Without mail, an address proves nothing. So it finds no account, and joins none.
    "loginWithEmailAllowed": False, "duplicateEmailsAllowed": True, "resetPasswordAllowed": False,
    "bruteForceProtected": True, "failureFactor": 10, "passwordPolicy": "length(12) and notUsername",
    # Someone who is blocked elsewhere, such as at Microsoft, keeps a session for no longer than this.
    "ssoSessionIdleTimeout": 2 * 3600, "ssoSessionMaxLifespan": 8 * 3600, "accessTokenLifespan": 300,
}
# For this realm. Keycloak lets nobody give out a right that they do not have themselves.
RIGHTS = ("manage-users", "view-users", "query-users", "query-groups", "view-realm", "manage-identity-providers",
          "view-identity-providers")


def _claims(id_token: bool, audience: str = "") -> list[dict]:
    """What tokens say about someone: their roles and groups, and whom the token is for."""
    into = {"id.token.claim": str(id_token).lower(), "access.token.claim": str(not id_token).lower(),
            "userinfo.token.claim": "false"}
    made = [
        ("roles", "oidc-usermodel-realm-role-mapper", {"claim.name": "roles", "multivalued": "true", "jsonType.label": "String"}),
        ("groups", "oidc-group-membership-mapper", {"claim.name": "groups", "full.path": "true"}),
        *([("audience", "oidc-audience-mapper", {"included.custom.audience": audience})] if audience else []),
    ]
    return [{"name": name, "protocol": "openid-connect", "protocolMapper": kind, "config": config | into}
            for name, kind, config in made]


def clients(public_url: str, secret: str) -> list[dict]:
    common = {"protocol": "openid-connect", "implicitFlowEnabled": False, "directAccessGrantsEnabled": False,
              "standardFlowEnabled": True, "fullScopeAllowed": False, "webOrigins": []}
    return [
        common | {
            "clientId": CLIENT, "name": "Search Monkey", "publicClient": False, "secret": secret,
            "serviceAccountsEnabled": True, "redirectUris": [f"{public_url}/auth/callback"],
            "attributes": {"pkce.code.challenge.method": "S256"}, "protocolMappers": _claims(True),
        },
        common | {
            "clientId": TOOLS_CLIENT, "name": "Search Monkey, from AI tools", "publicClient": True,
            "serviceAccountsEnabled": False, "redirectUris": ["http://localhost:8765/callback"],
            "attributes": {"pkce.code.challenge.method": "S256"}, "protocolMappers": _claims(False, AUDIENCE),
        },
    ]


class Keycloak:
    """Its administration, as its own administrator."""

    def __init__(self, address: str, password: str, http: httpx.Client | None = None):
        self._address, self._password = address, password
        self._http = http or httpx.Client(timeout=60, trust_env=False)
        self._token, self._until = "", 0.0

    def wait(self, seconds: int = WAIT) -> None:
        ends = time.monotonic() + seconds
        while True:
            try:
                if self._http.get(f"{self._address}/realms/master").status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            if time.monotonic() > ends:
                raise SetupError(f"Keycloak does not answer at {self._address}. See what it says: ./monkey logs keycloak")
            time.sleep(2)

    def _sign_in(self) -> str:
        if time.monotonic() > self._until:
            reply = self._http.post(f"{self._address}/realms/master/protocol/openid-connect/token", data={
                "grant_type": "password", "client_id": "admin-cli", "username": "admin", "password": self._password})
            if reply.status_code != 200:
                raise SetupError("Keycloak does not accept the password of its administrator that is kept here. It is the one "
                                 "from Keycloak's first start. Put back the keycloak_admin of that time")
            self._token, self._until = reply.json()["access_token"], time.monotonic() + 30  # they last a minute
        return self._token

    def ask(self, method: str, path: str, data=None, missing: bool = False):
        """What it replies. missing: None if there is no such thing."""
        reply = self._http.request(method, f"{self._address}/admin/realms{path}", json=data,
                                   headers={"Authorization": f"Bearer {self._sign_in()}"})
        if missing and reply.status_code == 404:
            return None
        if reply.status_code >= 400:
            raise SetupError(f"Keycloak refused {method} {path}: {reply.status_code} {reply.text[:300]}")
        return reply.json() if reply.content else {}


def set_up(keycloak: Keycloak, public_url: str, secret: str) -> None:
    """May break off anywhere, and be run again. What an administrator may have changed is set once only."""
    at = f"/{REALM}"
    realm = keycloak.ask("GET", at, missing=True)
    if realm is None:
        keycloak.ask("POST", "", {"realm": REALM} | REALM_AT_FIRST)
    for name in ROLE_NAMES:
        if keycloak.ask("GET", f"{at}/roles/{name}", missing=True) is None:
            keycloak.ask("POST", f"{at}/roles", {"name": name})
    for client in clients(public_url, secret):
        found = keycloak.ask("GET", f"{at}/clients?clientId={client['clientId']}")
        if found:
            # Its claims stay: Keycloak does not take them along here.
            keycloak.ask("PUT", f"{at}/clients/{found[0]['id']}", {k: v for k, v in client.items() if k != "protocolMappers"})
        else:
            keycloak.ask("POST", f"{at}/clients", client)

    # Tokens carry our roles, and nothing else that someone may be in Keycloak.
    roles = [role for role in keycloak.ask("GET", f"{at}/roles") if role["name"] in ROLE_NAMES]
    for name in (CLIENT, TOOLS_CLIENT):
        ours = keycloak.ask("GET", f"{at}/clients?clientId={name}")[0]["id"]
        keycloak.ask("POST", f"{at}/clients/{ours}/scope-mappings/realm", roles)
    ours = keycloak.ask("GET", f"{at}/clients?clientId={CLIENT}")[0]["id"]
    account = keycloak.ask("GET", f"{at}/clients/{ours}/service-account-user")["id"]
    management = keycloak.ask("GET", f"{at}/clients?clientId=realm-management")[0]["id"]
    rights = [right for right in keycloak.ask("GET", f"{at}/clients/{management}/roles") if right["name"] in RIGHTS]
    keycloak.ask("POST", f"{at}/users/{account}/role-mappings/clients/{management}", rights)
    keycloak.ask("POST", f"{at}/clients/{ours}/scope-mappings/clients/{management}", rights)
    # Only when asked for, so that what signs people in cannot also manage accounts.
    scope = next(scope for scope in keycloak.ask("GET", f"{at}/client-scopes") if scope["name"] == ADMIN_SCOPE)
    keycloak.ask("PUT", f"{at}/clients/{ours}/optional-client-scopes/{scope['id']}")

    ready = (realm or {}).get("attributes", {}).get(READY) == "1"
    profile = keycloak.ask("GET", f"{at}/users/profile")
    new = all(attribute["name"] != DIRECTORY_ID for attribute in profile["attributes"])
    if new:  # what it does not know, it does not keep. Nobody may set their own, since it decides about groups
        profile["attributes"].append({"name": DIRECTORY_ID, "displayName": "ID in the company's directory", "multivalued": False,
                                      "permissions": {"view": ["admin"], "edit": ["admin"]}})
    if not ready:
        # A name and an address are welcome, but nobody is stopped at the door for them.
        for attribute in profile["attributes"]:
            if attribute["name"] != "username":
                attribute.pop("required", None)
    if new or not ready:
        keycloak.ask("PUT", f"{at}/users/profile", profile)
    if not ready:
        # Someone who comes from another service takes the name that it gives, and is not asked for one.
        for step in keycloak.ask("GET", f"{at}/authentication/flows/first%20broker%20login/executions"):
            if step.get("providerId") == "idp-review-profile" and step.get("authenticationConfig"):
                config = keycloak.ask("GET", f"{at}/authentication/config/{step['authenticationConfig']}")
                config["config"]["update.profile.on.first.login"] = "off"
                keycloak.ask("PUT", f"{at}/authentication/config/{config['id']}", config)
        attributes = keycloak.ask("GET", at).get("attributes", {})
        keycloak.ask("PUT", at, {"attributes": attributes | {READY: "1"}})

    # Its own administration is not at our address, so its sign-in must not lead there.
    master = keycloak.ask("GET", "/master")
    if master.get("attributes", {}).get("frontendUrl") != CONSOLE:
        keycloak.ask("PUT", "/master", {"attributes": master.get("attributes", {}) | {"frontendUrl": CONSOLE}})


def main() -> int:
    try:
        settings = load_settings()
        if not settings.keycloak_url:
            raise SetupError("KEYCLOAK_URL is not set, so there are no accounts to set up")
        keycloak = Keycloak(settings.keycloak_url, sys.stdin.readline().strip())
        keycloak.wait()
        set_up(keycloak, settings.public_url, settings.client_secret)
    except (SetupError, httpx.HTTPError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
