"""The People page's API, with a Keycloak that is played here: accounts, groups and services to sign in with."""

import copy
import json
import re
import time
from urllib.parse import parse_qsl

import httpx
import pytest
from control_fakes import URL, Plane

from search_monkey.control import set_up_accounts
from search_monkey.control.auth import Person
from search_monkey.control.keycloak import allowed
from search_monkey.control.people import People, temporary_password

KEYCLOAK = "http://keycloak:8080/keycloak"
OURS = {"Origin": URL}


class Realm:
    """As much of Keycloak's administration as is asked for."""

    def __init__(self):
        self.users, self.groups, self.services, self.mappers, self.asked = {}, {}, {}, {}, []
        self.made, self.broken, self.entering = 0, None, set()  # entering: groups with the role of a viewer

    def new_id(self):
        self.made += 1
        return f"id-{self.made}"

    def answer(self, request):
        path = request.url.path.removeprefix("/keycloak")
        if self.broken:
            raise self.broken
        if path.endswith("/token"):
            form = dict(parse_qsl(request.content.decode()))
            assert form == {"grant_type": "client_credentials", "scope": "kc-admin-api"}
            return httpx.Response(200, json={"access_token": "service", "expires_in": 300})
        assert request.headers["authorization"] == "Bearer service"
        path = path.removeprefix("/admin/realms/search-monkey")
        data = json.loads(request.content) if request.content else None
        self.asked.append((request.method, path, data))
        for pattern, work in self.routes():
            if found := re.fullmatch(pattern, f"{request.method} {path}"):
                try:
                    reply = work(*found.groups(), data=data, query=dict(request.url.params))
                except KeyError:
                    return httpx.Response(404, json={"error": "not found"})
                if isinstance(reply, httpx.Response):
                    return reply
                return httpx.Response(204) if reply is None else httpx.Response(200, json=reply)
        raise AssertionError(f"{request.method} {path}")

    def routes(self):
        user, group = r"/users/([^/]+)", r"/groups/([^/]+)"
        roles = f"{user}/role-mappings/realm"
        return [
            ("GET /users", self.list_users), ("POST /users", self.add_user),
            (f"GET {user}", lambda i, **_: self.users[i]),
            (f"PUT {user}", lambda i, data, **_: self.users[i].update(data)),
            (f"DELETE {user}", lambda i, **_: self.users.pop(i) and None),
            (f"POST {user}/logout", lambda i, **_: None),
            (f"PUT {user}/reset-password", lambda i, data, **_: self.users[i].update(password=data)),
            (f"GET {user}/credentials", lambda i, **_: self.users[i]["credentials"]),
            (f"DELETE {user}/credentials/([^/]+)", self.drop_credential),
            (f"GET {roles}", lambda i, **_: [{"name": r} for r in ["default-roles", *self.users[i]["roles"]]]),
            (f"GET {roles}/composite", lambda i, **_: [{"name": r} for r in [
                *self.users[i]["roles"], *(["monkey-viewer"] if self.entering & set(self.users[i]["groups"]) else [])]]),
            (f"POST {roles}", lambda i, data, **_: self.users[i]["roles"].extend(r["name"] for r in data)),
            (f"DELETE {roles}", lambda i, data, **_: [self.users[i]["roles"].remove(r["name"]) for r in data] and None),
            (f"GET {user}/groups", lambda i, **_: [self.group(g) for g in self.users[i]["groups"]]),
            (f"PUT {user}{group}", lambda i, g, **_: self.users[i]["groups"].append(self.group(g)["id"])),
            (f"DELETE {user}{group}", lambda i, g, **_: self.users[i]["groups"].remove(g)),
            ("GET /roles/([^/]+)", lambda name, **_: {"name": name}),
            ("GET /roles/([^/]+)/users", lambda name, **_: [u for u in self.users.values() if name in u["roles"]]),
            ("GET /groups", lambda **_: [self.group(g) for g, (_, inside) in self.groups.items() if not inside]),
            ("POST /groups", self.add_group),
            (f"GET {group}", lambda g, **_: self.group(g)),
            (f"PUT {group}", lambda g, data, **_: self.groups.update({g: (data["name"], self.groups[g][1])})),
            (f"DELETE {group}", self.drop_group),
            (f"GET {group}/children", lambda g, **_: [self.group(c) for c, (_, inside) in self.groups.items() if inside == g]),
            (f"GET {group}/members", lambda g, **_: [u for u in self.users.values() if g in u["groups"]]),
            (f"(POST|DELETE) {group}/role-mappings/realm", self.let_in),
            (f"GET {user}/federated-identity", lambda i, **_: [{"identityProvider": self.users[i]["from"]}] if self.users[i].get("from") else []),
            ("GET /identity-provider/instances/([^/]+)", lambda name, **_: self.services[name]),
            ("GET /identity-provider/instances", lambda **_: list(self.services.values())),
            ("POST /identity-provider/instances", lambda data, **_: self.services.update({data["alias"]: data})),
            ("PUT /identity-provider/instances/([^/]+)", lambda name, data, **_: self.services.update({name: data})),
            ("DELETE /identity-provider/instances/([^/]+)", lambda name, **_: self.services.pop(name) and None),
            ("POST /identity-provider/import-config", lambda data, **_: {
                "issuer": data["fromUrl"].partition("/.well")[0].replace("liar", "other"), "jwksUrl": "https://id.example/keys"}),
            ("GET /identity-provider/instances/([^/]+)/mappers", lambda name, **_: self.mappers.get(name, [])),
            ("POST /identity-provider/instances/([^/]+)/mappers", lambda name, data, **_:
                self.mappers.setdefault(name, []).append(data | {"id": self.new_id()})),
            ("DELETE /identity-provider/instances/([^/]+)/mappers/([^/]+)", lambda name, mapper, **_:
                self.mappers.update({name: [m for m in self.mappers[name] if m["id"] != mapper]})),
        ]

    def list_users(self, query, **_):
        found = [u for u in self.users.values() if query.get("username") in (None, u["username"])]
        if "idpAlias" in query:
            found = [u for u in found if u.get("from") == query["idpAlias"]]
        first = int(query.get("first", 0))
        return found[first:first + int(query.get("max", 100))]

    def add_user(self, data, **_):
        if any(u["username"] == data["username"] for u in self.users.values()):
            return httpx.Response(409, json={"errorMessage": "User exists with same username"})
        made = self.new_id()
        self.users[made] = data | {"id": made, "roles": [], "groups": [],
                                   "credentials": [{"id": "p", "type": "password"}, {"id": "o", "type": "otp"}]}
        return None

    def drop_credential(self, i, credential, **_):
        self.users[i]["credentials"] = [c for c in self.users[i]["credentials"] if c["id"] != credential]

    def group(self, g):
        name, inside = self.groups[g]
        return {"id": g, "name": name, "path": f"{self.group(inside)['path'] if inside else ''}/{name}",
                "subGroupCount": sum(parent == g for _, parent in self.groups.values())}

    def add_group(self, data, inside=None, **_):
        self.groups[made := self.new_id()] = (data["name"], inside)
        return {"id": made}

    def let_in(self, method, g, data, **_):
        assert data == [{"name": "monkey-viewer"}]
        (self.entering.add if method == "POST" else self.entering.discard)(self.group(g)["id"])

    def drop_group(self, g, **_):
        self.groups = {k: v for k, v in self.groups.items() if k != g and v[1] != g}
        for user in self.users.values():
            user["groups"] = [one for one in user["groups"] if one in self.groups]


@pytest.fixture
def realm():
    return Realm()


@pytest.fixture
def plane(tmp_path, realm, monkeypatch):
    real = People.__init__
    monkeypatch.setattr(People, "__init__", lambda self, settings: real(
        self, settings, httpx.Client(transport=httpx.MockTransport(realm.answer))))
    plane = Plane(tmp_path, keycloak_url=KEYCLOAK, client_secret="hush")
    plane.admin = plane.session("admin")
    plane.admin.headers.update(OURS)
    return plane


def add(plane, user="ana", role="viewer", groups=(), **more):
    made = plane.admin.post("/api/people", json={"user": user, "role": role, "groups": list(groups)} | more)
    assert made.status_code == 201, made.text
    return made.json()


def test_adding_someone(plane, realm):
    plane.admin.post("/api/groups", json={"name": "HR"})
    made = add(plane, "Ana", "operator", ["HR"], name="Ana Maria Silva")
    kept = realm.users[made["id"]]
    assert kept["credentials"] and (kept["firstName"], kept["lastName"], kept["username"]) == ("Ana Maria", "Silva", "ana")
    sent = next(data for method, path, data in realm.asked if (method, path) == ("POST", "/users"))
    assert sent["credentials"] == [{"type": "password", "value": made["password"], "temporary": True}]
    found = plane.admin.get("/api/people").json()
    assert found["people"] == [{"id": made["id"], "user": "ana", "name": "Ana Maria Silva", "blocked": False,
                                "role": "operator", "groups": ["HR"], "from": None}]
    assert found["groups"][0]["members"] == 1
    assert made["password"] not in str(plane.db.rows("SELECT * FROM audit"))
    assert plane.admin.get("/api/me").json()["accounts"] is True


@pytest.mark.parametrize("change", [
    {"user": ""}, {"user": "a b"}, {"user": "a/b"}, {"user": "local"}, {"user": "service-account-x"}, {"user": 1},
    {"role": "root"}, {"groups": ["None"]}, {"groups": "HR"}, {"name": "a\nb"}, {"enabled": True},
])
def test_people_who_cannot_be_added(plane, realm, change):
    reply = plane.admin.post("/api/people", json={"user": "ana", "role": "viewer", "groups": []} | change)
    assert reply.status_code == 400 and realm.users == {}


def test_a_name_is_there_once(plane):
    add(plane)
    again = plane.admin.post("/api/people", json={"user": "ANA", "role": "viewer", "groups": []})
    assert again.status_code == 409 and "already" in again.json()["error"]


def test_nobody_is_left_half_added(plane, realm, monkeypatch):
    def fail(*args):
        raise RuntimeError("the network went")

    monkeypatch.setattr(People, "_give", fail)
    with pytest.raises(RuntimeError):
        plane.admin.post("/api/people", json={"user": "ana", "role": "viewer", "groups": []})
    assert realm.users == {}


def test_only_administrators_in_a_browser(plane):
    assert plane.client("admin").get("/api/people").status_code == 403  # a token
    assert plane.session("operator").get("/api/people").status_code == 403
    plane.admin.headers.pop("Origin")
    assert plane.admin.post("/api/people", json={"user": "ana"}).status_code == 403  # another site's page


def test_without_accounts(tmp_path):
    plane = Plane(tmp_path)
    admin = plane.session("admin")
    reply = admin.get("/api/people")
    assert reply.status_code == 404 and "--accounts" in reply.json()["error"]
    assert admin.get("/api/me").json()["accounts"] is False
    assert plane.client().get("/keycloak/realms/search-monkey/account/").status_code == 404


def test_a_change_counts_at_once(plane, realm):
    person = add(plane, "operator-1", "operator")
    session = plane.session("operator", ["HR"])
    script = plane.client("operator", ["HR"])
    plane.db.write("UPDATE sessions SET refresh = ? WHERE user = 'operator-1'", plane.settings.box.encrypt(b"r"))
    reply = plane.admin.put(f"/api/people/{person['id']}", json={"role": "viewer", "groups": []})
    assert reply.json() == {"user": "operator-1", "role": "viewer", "groups": []}
    assert realm.users[person["id"]]["roles"] == ["monkey-viewer"]
    mine = script.get("/api/me").json()
    assert (mine["role"], mine["groups"]) == ("viewer", [])
    assert plane.db.row("SELECT checked_at FROM sessions WHERE user = 'operator-1'")["checked_at"] == 0
    # Without a role, nothing is left.
    plane.admin.put(f"/api/people/{person['id']}", json={"role": None, "groups": []})
    assert script.get("/api/me").status_code == 401 and session.get("/api/me").status_code == 401


def test_what_goes_goes_first(plane, realm):
    plane.admin.post("/api/groups", json={"name": "HR"})
    plane.admin.post("/api/groups", json={"name": "Law"})
    person = add(plane, role="admin", groups=["HR"])
    realm.asked.clear()
    plane.admin.put(f"/api/people/{person['id']}", json={"role": "viewer", "groups": ["Law"]})
    done = [method for method, _, _ in realm.asked if method != "GET"]
    assert done == ["DELETE", "DELETE", "PUT", "POST"]


def test_blocking(plane, realm):
    person = add(plane, "viewer-1")
    script, session = plane.client("viewer"), plane.session("viewer")
    reply = plane.admin.post(f"/api/people/{person['id']}/block")
    assert reply.json() == {"user": "viewer-1", "tokens_revoked": 1}
    assert script.get("/api/me").status_code == 401 and session.get("/api/me").status_code == 401
    assert realm.users[person["id"]]["enabled"] is False
    assert ("POST", f"/users/{person['id']}/logout", None) in realm.asked
    assert plane.db.row("SELECT at FROM changed WHERE user = 'viewer-1'")["at"] == plane.clock()
    assert plane.admin.post(f"/api/people/{person['id']}/unblock").status_code == 200
    assert realm.users[person["id"]]["enabled"] is True


def test_tokens_follow_the_account_in_keycloak(plane, realm):
    """Also when it is changed there, and not on our page."""
    person = add(plane, "operator-1", "operator")
    there, script = realm.users[person["id"]], plane.client("operator", ["old"])

    def later(seconds=301):
        plane.clock.now += seconds
        return script.get("/api/me")

    assert script.get("/api/me").json()["groups"] == ["old"]  # not yet
    assert later().json()["groups"] == []
    there["roles"] = ["monkey-viewer"]
    assert later().json()["role"] == "viewer"
    asked = len(realm.asked)
    assert script.get("/api/me").status_code == 200 and len(realm.asked) == asked

    realm.broken = httpx.ConnectError("away")
    assert later().status_code == 200
    realm.broken = None
    del realm.users[person["id"]]  # may be added again, as when Keycloak is set up anew
    assert later().status_code == 401 and script.get("/api/me").status_code == 401
    realm.broken = httpx.ConnectError("away")
    assert later().status_code == 401
    realm.broken = None
    realm.users[person["id"]] = there
    assert later().status_code == 200
    there["enabled"] = False
    assert later().status_code == 401
    there["enabled"] = True
    assert later().status_code == 401 and plane.auth.tokens("operator-1") == []


@pytest.mark.parametrize("roles", [[], ["something-else"]])
def test_tokens_end_with_the_role(plane, realm, roles):
    person, script = add(plane, "viewer-1"), plane.client("viewer")
    realm.users[person["id"]]["roles"] = roles
    plane.clock.now += 301
    assert script.get("/api/me").status_code == 401 and plane.auth.tokens("viewer-1") == []
    assert plane.db.row("SELECT detail FROM audit WHERE action = 'revoke tokens'")["detail"] == "the account has no role"


def test_removing_takes_the_access_along(plane, realm):
    person = add(plane)
    agent = plane.create_long_ago(people={"ana": ["documents"], "bob": ["documents"]}, access={"ana": ["documents"]})
    assert plane.admin.delete(f"/api/people/{person['id']}").status_code == 200
    kept = plane.db.definition(agent, plane.db.agent(agent)["version"])
    assert (list(kept["people"]), list(kept["access"])) == (["bob"], ["ana"])
    assert realm.users == {}


def test_not_to_yourself(plane, realm):
    me = add(plane, "admin-1", "admin")
    at = f"/api/people/{me['id']}"
    for reply in (plane.admin.put(at, json={"role": "viewer", "groups": []}), plane.admin.post(f"{at}/block"), plane.admin.delete(at)):
        assert reply.status_code == 400 and "yourself" in reply.json()["error"]
    assert realm.users[me["id"]]["roles"] == ["monkey-admin"]


def test_the_account_of_a_program_is_left_alone(plane, realm):
    realm.users["s"] = {"id": "s", "username": "service-account-search-monkey", "serviceAccountClientId": "search-monkey"}
    assert plane.admin.delete("/api/people/s").status_code == 404
    assert "s" in realm.users


def test_passwords_and_two_steps(plane, realm):
    person = add(plane)
    at = f"/api/people/{person['id']}"
    given = plane.admin.post(f"{at}/new-password").json()["password"]
    assert given != person["password"]
    assert realm.users[person["id"]]["password"] == {"type": "password", "value": given, "temporary": True}
    assert ("POST", f"/users/{person['id']}/logout", None) in realm.asked
    plane.admin.post(f"{at}/forget-two-step")
    assert [c["type"] for c in realm.users[person["id"]]["credentials"]] == ["password"]
    assert len({temporary_password() for _ in range(100)}) == 100


def test_groups_keep_their_access_when_they_are_renamed(plane, realm):
    plane.admin.post("/api/groups", json={"name": "HR"})
    group = plane.admin.get("/api/people").json()["groups"][0]
    realm.add_group({"name": "Payroll"}, inside=group["id"])
    agent = plane.create_long_ago(access={"HR": ["documents"], "HR/Payroll": ["documents"], "HRX": ["documents"]})
    script = plane.client("viewer", ["HR/Payroll"])
    assert plane.admin.put(f"/api/groups/{group['id']}", json={"name": "People"}).json() == {"path": "People"}

    def access():
        return sorted(plane.db.definition(agent, plane.db.agent(agent)["version"])["access"])

    assert access() == ["HRX", "People", "People/Payroll"]
    assert script.get("/api/me").json()["groups"] == ["People/Payroll"]
    assert plane.admin.delete(f"/api/groups/{group['id']}").status_code == 200
    assert access() == ["HRX"] and script.get("/api/me").json()["groups"] == []
    for wrong in ("a/b", "", "a,b", None):
        assert plane.admin.post("/api/groups", json={"name": wrong}).status_code == 400


def test_names_without_an_account(plane):
    add(plane)
    plane.create_long_ago(access={"Old": ["documents"]}, people={"ana": ["documents"], "zoe": ["documents"]})
    plane.auth.new_token(Person("eve", "viewer"), "t", "viewer", None)
    plane.auth.new_token(Person("local", "admin"), "t", "viewer", None)
    missing = plane.admin.get("/api/people").json()["missing"]
    assert missing["groups"] == ["Old"] and {"eve", "zoe"} <= set(missing["people"])
    assert not {"ana", "local"} & set(missing["people"])


def test_names_to_choose_from(plane, realm):
    add(plane)
    plane.admin.post("/api/groups", json={"name": "HR"})
    plane.create_long_ago(access={"Old": ["documents"]}, people={"zoe": ["documents"]})
    plane.session("viewer", ["Elsewhere"])  # was here, but nobody keeps an account or group of that name
    assert plane.admin.get("/api/known-names").json() == {"groups": ["HR"], "company": [], "people": ["ana"]}
    realm.broken = httpx.ConnectError("away")
    assert plane.admin.get("/api/known-names").status_code == 503
    away = plane.admin.get("/api/people")
    assert away.status_code == 503 and "does not answer" in away.json()["error"]


def test_access_is_only_given_to_names_from_the_list(plane, realm):
    add(plane)
    plane.admin.post("/api/groups", json={"name": "HR"})
    agent = plane.create_long_ago(access={"Old": ["documents"]}, people={"zoe": ["documents"]})
    documents, at = ["documents"], f"/api/agents/{agent}"
    for path in (at, f"{at}/access"):
        for change, said in (({"access": {"Law": documents}}, "no group Law"), ({"people": {"bob": documents}}, "user name bob")):
            reply = plane.admin.put(path, json={"version": 1} | change)
            assert reply.status_code == 400 and said in reply.json()["error"]
    assert plane.admin.post("/api/agents", json={"name": "X", "model": "m", "access": {"Law": documents}}).status_code == 400
    assert plane.db.agent(agent)["version"] == 1 and len(plane.db.agents()) == 1
    # Who has access already may stay while others are added, but does not come back once gone.
    given = {"access": {"Old": documents, "HR": documents}, "people": {"zoe": documents, "ana": documents}}
    assert plane.admin.put(f"{at}/access", json={"version": 1} | given).status_code == 200
    assert plane.admin.put(f"{at}/access", json={"version": 2, "people": {}}).status_code == 200
    assert plane.admin.put(f"{at}/access", json={"version": 3, "people": {"zoe": documents}}).status_code == 400
    # Whoever came with a link has no account.
    assert plane.admin.put(f"{at}/access", json={"version": 3, "people": {"admin-1": documents}}).status_code == 200


def test_putting_people_into_a_group(plane, realm):
    ana, bob, me = add(plane, "viewer-1"), add(plane, "bob"), add(plane, "admin-1", "admin")
    plane.admin.post("/api/groups", json={"name": "HR"})
    group = plane.admin.get("/api/people").json()["groups"][0]["id"]
    script, at = plane.client("viewer"), f"/api/groups/{group}/members"
    reply = plane.admin.put(at, json={"add": [ana["id"], bob["id"]]})
    assert reply.json() == {"path": "HR", "changed": ["bob", "viewer-1"]}
    assert script.get("/api/me").json()["groups"] == ["HR"]  # at once
    assert plane.admin.put(at, json={"remove": [ana["id"]]}).status_code == 200
    assert script.get("/api/me").json()["groups"] == [] and realm.users[bob["id"]]["groups"] == [group]
    assert plane.db.row("SELECT detail FROM audit WHERE action = 'change person' ORDER BY id")["detail"] == "viewer-1: viewer, HR"
    yourself = plane.admin.put(at, json={"add": [ana["id"], me["id"]]})
    assert yourself.status_code == 400 and "yourself" in yourself.json()["error"]
    for wrong in ({"add": "x"}, {"add": [1]}, {"people": []}, {"add": [ana["id"]], "remove": [ana["id"]]}):
        assert plane.admin.put(at, json=wrong).status_code == 400
    assert plane.admin.put(at, json={"add": ["nobody"]}).status_code == 404
    assert plane.admin.put("/api/groups/none/members", json={"add": [ana["id"]]}).status_code == 404
    assert realm.users[ana["id"]]["groups"] == [] and realm.users[me["id"]]["groups"] == []


# --- services to sign in with

MICROSOFT = {"kind": "microsoft", "tenant": "1234ABCD-12ab-34cd-56ef-1234567890ab", "client_id": "c", "client_secret": "s3cret"}


def test_microsoft(plane, realm):
    plane.admin.post("/api/groups", json={"name": "HR"})
    saved = plane.admin.put("/api/sign-in-services/microsoft", json=MICROSOFT | {
        "role": "viewer", "groups": [{"theirs": "0f0f", "ours": "HR"}]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["return_address"] == f"{URL}/keycloak/realms/search-monkey/broker/microsoft/endpoint"
    assert (saved.json()["role"], saved.json()["groups"]) == ("viewer", [{"theirs": "0f0f", "ours": "HR"}])
    kept = realm.services["microsoft"]
    assert kept["config"]["issuer"] == "https://login.microsoftonline.com/1234abcd-12ab-34cd-56ef-1234567890ab/v2.0"
    assert kept["config"]["validateSignature"] == "true" and kept["trustEmail"] is False
    assert "s3cret" not in saved.text + plane.admin.get("/api/sign-in-services").text + str(plane.db.rows("SELECT * FROM audit"))
    # Without the secret, the one that is there stays.
    plane.admin.put("/api/sign-in-services/microsoft", json=MICROSOFT | {"client_secret": ""})
    assert realm.services["microsoft"]["config"]["clientSecret"] == "**********"
    assert [m["name"] for m in realm.mappers["microsoft"]] == ["name", "directory"]
    assert plane.admin.delete("/api/sign-in-services/microsoft").status_code == 200 and realm.services == {}


def test_names_from_elsewhere_cannot_be_ours(plane, realm):
    company = {"kind": "openid", "issuer": "https://id.example/realms/x", "client_id": "c", "client_secret": "s"}
    assert plane.admin.put("/api/sign-in-services/company", json=company).status_code == 200
    template = next(m["config"]["template"] for m in realm.mappers["company"] if m["name"] == "name")
    assert template == "company.${CLAIM.preferred_username}"


@pytest.mark.parametrize("name, data, said", [
    ("microsoft", MICROSOFT | {"tenant": "common"}, "tenant"),  # would let in every organisation
    ("microsoft", MICROSOFT | {"client_secret": ""}, "client_secret"),
    ("microsoft", MICROSOFT | {"role": "admin"}, "begin as a viewer"),
    ("microsoft", MICROSOFT | {"groups": [{"theirs": "x", "ours": "None"}]}, "no group"),
    ("Micro/soft", MICROSOFT, None),
    ("google", {"kind": "google", "client_id": "c", "client_secret": "s", "role": "viewer"}, "Without a domain"),
    ("company", {"kind": "openid", "client_id": "c", "client_secret": "s", "issuer": "http://id.example"}, "https"),
    ("company", {"kind": "openid", "client_id": "c", "client_secret": "s", "issuer": "https://liar.example"}, "another issuer"),
    ("company", {"kind": "saml", "client_id": "c", "client_secret": "s"}, "kind"),
])
def test_services_that_are_refused(plane, realm, name, data, said):
    reply = plane.admin.put(f"/api/sign-in-services/{name}", json=data)
    assert reply.status_code in (400, 404) and realm.services == {}
    assert said is None or said in reply.json()["error"]


# --- Keycloak's pages, at our address

@pytest.mark.parametrize("path", [
    "", "admin", "admin/realms/search-monkey/users", "realms/master", "realms/master/protocol/openid-connect/token",
    "realms", "realms/other/account", "realms/search-monkey/clients-registrations/default", "metrics", "health",
    "realms/search-monkey/../master", "resources/../admin/", "realms//search-monkey", "realms/search-monkey/..",
    "realms/search-monkey\\..\\master/x", "js/keycloak.js",
])
def test_paths_that_nobody_needs(path):
    assert allowed(path) is None


def test_paths_are_passed_on():
    assert allowed("realms/search-monkey/protocol/openid-connect/auth") == "realms/search-monkey/protocol/openid-connect/auth"
    assert allowed("realms/search-monkey/account/") == "realms/search-monkey/account/"
    assert allowed("resources/a/b?c#d") == "resources/a/b%3Fc%23d"


def test_passing_on(tmp_path):
    seen = []

    def keycloak(request):
        seen.append(request)
        return httpx.Response(302, headers=[("location", "/x"), ("set-cookie", "AUTH=1; Path=/keycloak; Secure; SameSite=None"),
                                            ("set-cookie", "KC=2; secure"), ("server", "kc")],
                              stream=httpx.ByteStream(b""))

    plane = Plane(tmp_path, upstream=keycloak, keycloak_url=KEYCLOAK, client_secret="hush")
    client = plane.client()
    client.cookies.set("monkey", "ours")
    client.cookies.set("AUTH", "theirs")
    reply = client.post("/keycloak/realms/search-monkey/login-actions/authenticate?a=b%20c", content=b"password=p", headers={
        "X-Forwarded-For": "6.6.6.6", "X-Forwarded-Host": "evil.example", "Forwarded": "host=evil.example",
        "Content-Type": "application/x-www-form-urlencoded"})
    assert reply.status_code == 302 and "server" not in reply.headers
    asked = seen[0]
    assert str(asked.url) == f"{KEYCLOAK}/realms/search-monkey/login-actions/authenticate?a=b%20c"
    assert asked.content == b"password=p" and asked.headers["cookie"] == "AUTH=theirs"
    assert asked.headers["x-forwarded-host"] == URL.partition("://")[2] and "forwarded" not in asked.headers
    assert "6.6.6.6" not in str(asked.headers) and "evil" not in str(asked.headers)
    assert len(reply.headers.get_list("set-cookie")) == 2
    assert all("Secure" in c or "secure" in c for c in reply.headers.get_list("set-cookie")) == URL.startswith("https")
    assert client.get("/keycloak/admin/").status_code == 404 and len(seen) == 1
    too_much = client.post("/keycloak/realms/search-monkey/x", content=b"x" * (1024 * 1024 + 1))
    assert too_much.status_code == 413


def test_cookies_for_localhost():
    from search_monkey.control.keycloak import _for_localhost

    assert _for_localhost(b"A=Secure;Path=/x;Secure;HttpOnly;SameSite=None") == b"A=Secure;Path=/x;HttpOnly;SameSite=Lax"


# --- preparing Keycloak

class Fresh:
    """A Keycloak from its first start, for set_up(). Breaks off after some requests, if told."""

    def __init__(self):
        self.realms, self.clients, self.roles, self.done, self.left = {"master": {}}, {}, set(), [], None
        self.profile = {"attributes": [{"name": "username", "required": {}}, {"name": "email", "required": {"roles": ["user"]}}]}

    def ask(self, method, path, data=None, missing=False):
        if self.left is not None:
            self.left -= 1
            if self.left < 0:
                raise httpx.ConnectError("gone")
        self.done.append((method, path, data))
        at = path.removeprefix("/search-monkey")
        if path == "/master":
            return self.realms["master"].update(data) if method == "PUT" else self.realms["master"]
        if path == "":
            self.realms["search-monkey"] = dict(data)
        elif at == "":
            return self.realms["search-monkey"].update(data) if method == "PUT" else self.realms.get("search-monkey")
        elif at.startswith("/roles/"):
            return {} if at[7:] in self.roles else None
        elif at == "/roles":
            return self.roles.add(data["name"]) if method == "POST" else [{"name": name} for name in [*self.roles, "offline_access"]]
        elif at.startswith("/clients?clientId="):
            name = at.partition("=")[2]
            return [{"id": name}] if name in self.clients or name == "realm-management" else []
        elif at == "/clients":
            self.clients[data["clientId"]] = data
        elif method == "PUT" and at.count("/") == 2 and at.startswith("/clients/"):
            self.clients[at[9:]] |= data
        elif at.endswith("/service-account-user"):
            return {"id": "account"}
        elif at.endswith("realm-management/roles"):
            return [{"name": name} for name in ("manage-users", "manage-realm", "realm-admin", "impersonation")]
        elif at == "/client-scopes":
            return [{"id": "s", "name": "kc-admin-api"}]
        elif at == "/users/profile" and method == "GET":
            return copy.deepcopy(self.profile)
        elif at == "/users/profile":
            self.profile = data
        elif at.endswith("/executions"):
            return [{"providerId": "idp-review-profile", "authenticationConfig": "c"}]
        elif at == "/authentication/config/c" and method == "GET":
            return {"id": "c", "config": {}}
        return None


def test_preparing_keycloak():
    keycloak = Fresh()
    set_up_accounts.set_up(keycloak, "https://m.example.com", "hush")
    ours, tools = keycloak.clients["search-monkey"], keycloak.clients["search-monkey-tools"]
    assert ours["redirectUris"] == ["https://m.example.com/auth/callback"] and tools["publicClient"]
    assert not any(c["fullScopeAllowed"] or c["directAccessGrantsEnabled"] or c["implicitFlowEnabled"] for c in (ours, tools))
    realm = keycloak.realms["search-monkey"]
    assert not realm["registrationAllowed"] and not realm["editUsernameAllowed"] and realm["bruteForceProtected"]
    given = [data for _, path, data in keycloak.done if path.endswith("/account/role-mappings/clients/realm-management")]
    assert given == [[{"name": "manage-users"}]]  # nothing that reaches the realm itself
    profile = next(data for method, path, data in keycloak.done if method == "PUT" and path.endswith("/users/profile"))
    assert [a["name"] for a in profile["attributes"] if "required" in a] == ["username"]
    ours_alone = next(a for a in profile["attributes"] if a["name"] == "monkeyDirectoryId")
    assert ours_alone["permissions"] == {"view": ["admin"], "edit": ["admin"]}  # it decides about groups
    # Again, at another address: what an administrator may have changed is left alone.
    realm["passwordPolicy"] = "length(20)"
    keycloak.done.clear()
    set_up_accounts.set_up(keycloak, "https://n.example.com", "hush")
    assert ours["redirectUris"] == ["https://n.example.com/auth/callback"]
    assert realm["passwordPolicy"] == "length(20)"
    assert not any(method == "PUT" and path.endswith("/users/profile") for method, path, _ in keycloak.done)


def test_preparing_may_break_off_anywhere():
    whole = Fresh()
    set_up_accounts.set_up(whole, URL, "hush")
    for after in range(len(whole.done)):
        keycloak = Fresh()
        keycloak.left = after
        with pytest.raises(httpx.ConnectError):
            set_up_accounts.set_up(keycloak, URL, "hush")
        keycloak.left = None
        set_up_accounts.set_up(keycloak, URL, "hush")
        assert keycloak.realms == whole.realms and keycloak.clients == whole.clients
        assert any(method == "PUT" and path.endswith("/users/profile") for method, path, _ in keycloak.done)


def test_waiting_for_keycloak_ends(monkeypatch):
    clock = iter(range(0, 10_000, 100))
    monkeypatch.setattr(time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(time, "sleep", lambda seconds: None)

    def away(request):
        raise httpx.ConnectError("no")

    keycloak = set_up_accounts.Keycloak(KEYCLOAK, "p", httpx.Client(transport=httpx.MockTransport(away)))
    with pytest.raises(set_up_accounts.SetupError):
        keycloak.wait()


@pytest.mark.parametrize("typed", ["/HR", "//HR", "HR/", " / HR "])
def test_nobody_has_to_know_about_keycloaks_slash(plane, realm, typed):
    assert plane.admin.post("/api/groups", json={"name": typed}).json() == {"path": "HR"}
    made = plane.admin.get("/api/people").json()["groups"][0]
    assert made["path"] == "HR" and [name for name, _ in realm.groups.values()] == ["HR"]
    person = add(plane, groups=[typed])
    assert realm.users[person["id"]]["groups"] == [made["id"]]
    assert plane.admin.put(f"/api/groups/{made['id']}", json={"name": "/People"}).json() == {"path": "People"}
    saved = plane.admin.put("/api/sign-in-services/microsoft", json=MICROSOFT | {
        "groups": [{"theirs": "0f0f", "ours": "/People"}]}).json()
    assert saved["groups"] == [{"theirs": "0f0f", "ours": "People"}]
    assert [m["config"]["group"] for m in realm.mappers["microsoft"] if "group" in m["config"]] == ["/People"]


def test_a_slash_alone_is_no_group(plane):
    for name in ("/", "//", " / "):
        assert plane.admin.post("/api/groups", json={"name": name}).status_code == 400


def test_a_group_that_keycloak_was_given_with_a_slash_is_not_the_one_without(plane, realm):
    plane.admin.post("/api/groups", json={"name": "HR"})
    realm.add_group({"name": "/HR"})
    odd = next(i for i, (name, _) in realm.groups.items() if name == "/HR")
    person = add(plane, groups=["/HR"])
    assert realm.users[person["id"]]["groups"] == [odd]
    assert plane.admin.get("/api/known-names").json()["groups"] == ["HR"]
