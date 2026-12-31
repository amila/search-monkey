"""The groups of a company, with a Keycloak and a Microsoft that are played here."""

import json
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from urllib.parse import parse_qsl

import httpx
import pytest
from test_people import MICROSOFT, Realm, add, plane, realm  # noqa: F401

from search_monkey.control.auth import Person
from search_monkey.control.db import SCHEMA_VERSION, Database
from search_monkey.control.directory import EVERY, KEEP, SOONER, DirectoryError, Microsoft
from search_monkey.control.settings import DIRECTORY_ID

FINANCE, SALES, SECRET_CLUB = (f"bbbbbbbb-0000-0000-0000-00000000000{i}" for i in (1, 2, 3))
ANA, BOB, GUEST = (f"aaaaaaaa-0000-0000-0000-00000000000{i}" for i in (1, 2, 3))
NAMES = {ANA: "Ana@corp.example", BOB: "bob@corp.example", GUEST: "eve_other.example#EXT#@corp.example"}
AT = "/api/sign-in-services/microsoft"
GIVEN = MICROSOFT | {"client_id": "2234abcd-12ab-34cd-56ef-1234567890ab"}


class Graph:
    """As much of Microsoft as is asked for."""

    def __init__(self):
        self.groups = {FINANCE: ["Finance", [ANA, BOB]], SALES: ["Sales", [GUEST]], SECRET_CLUB: ["Secret club", []]}
        self.refuses, self.away, self.asked, self.next = None, False, [], None

    def answer(self, request):
        if self.away:
            raise httpx.ConnectError("away")
        host, path, query = request.url.host, request.url.path, request.url.params
        self.asked.append(path)
        if host == "login.microsoftonline.com":
            form = dict(parse_qsl(request.content.decode()))
            if isinstance(self.refuses, int) or form["client_secret"] != "s3cret":
                return httpx.Response(401, json={"error": "invalid_client", "error_codes": [self.refuses or 7000215]})
            return httpx.Response(200, json={"access_token": "graph"})
        assert host == "graph.microsoft.com" and request.headers["authorization"] == "Bearer graph"
        path = path.removeprefix("/v1.0")
        if self.refuses == path:
            return httpx.Response(403, json={"error": {"message": "secret detail"}})
        if path == "/users":
            return httpx.Response(200, json={"value": []})
        if path == "/groups":
            wanted = query.get("$search", '"displayName:"')[13:-1].lower()
            assert request.headers["consistencylevel"] == "eventual"
            return httpx.Response(200, json={"value": [
                {"id": i, "displayName": name, "groupTypes": [], "visibility": "HiddenMembership" if i == SECRET_CLUB else None}
                for i, (name, _) in self.groups.items() if wanted in name.lower()]})
        if found := re.fullmatch("/users/(.+)/checkMemberGroups", path):
            return httpx.Response(200, json={"value": [i for i in json.loads(request.content)["groupIds"] if found[1] in self.groups[i][1]]})
        group = self.groups.get(path.split("/")[2])
        if group is None:
            return httpx.Response(404, json={})
        if not path.endswith("/transitiveMembers"):
            return httpx.Response(200, json={"displayName": group[0]})
        people = [{"@odata.type": "#microsoft.graph.user", "id": i, "displayName": NAMES[i].split("@")[0], "userPrincipalName": NAMES[i]} for i in group[1]]
        some, more = (people[1:], []) if "skip" in query else (people[:1], people[1:])  # a page for each of two
        inside = [{"@odata.type": "#microsoft.graph.group", "id": SALES, "displayName": "Sales"}]
        return httpx.Response(200, json={"value": some + inside} | (
            {"@odata.nextLink": self.next or f"https://graph.microsoft.com/v1.0{path}?skip=1"} if more else {}))


@pytest.fixture
def graph():
    return Graph()


@pytest.fixture
def company(graph, plane):  # noqa: F811
    """What looks after it, with a clock that tests can move."""
    company = plane.auth.arrived.__self__
    company._clock, company._http = plane.clock, httpx.Client(transport=httpx.MockTransport(graph.answer))
    return company


def connect(plane, groups=(FINANCE, SALES), **more):  # noqa: F811
    saved = plane.admin.put(AT, json=GIVEN | {"company_groups": list(groups)} | more)
    assert saved.status_code == 200, saved.text
    return saved.json()["directory"]


def comes(realm, user, theirs):  # noqa: F811
    """What Keycloak does when someone signs in there for the first time."""
    realm.add_user({"username": user, "enabled": True, "attributes": {DIRECTORY_ID: [theirs]}, "from": "microsoft"})
    return next(one for one in realm.users.values() if one["username"] == user)


def in_groups(realm, person):  # noqa: F811
    return sorted(realm.groups[g][0] for g in person["groups"])


def test_connecting(plane, realm, graph, company):  # noqa: F811
    found = connect(plane, ends="2099-01-31")
    assert [(g["id"], g["name"], g["path"]) for g in found["groups"]] == [(FINANCE, "Finance", "Finance"), (SALES, "Sales", "Sales")]
    assert [m["user"] for m in found["groups"][0]["members"]] == ["ana@corp.example", "bob@corp.example"]
    assert found["groups"][1]["members"] == [{"user": "", "name": "eve_other.example#EXT#"}]  # we cannot tell how a guest signs in
    assert (found["ends"], found["enter"], found["problem"]) == ("2099-01-31", True, "")
    mapper = next(m for m in realm.mappers["microsoft"] if m["name"] == "directory")
    assert mapper["config"] == {"claim": "oid", "user.attribute": DIRECTORY_ID, "syncMode": "FORCE"}
    assert realm.entering == set(realm.groups)
    kept = str(plane.db.rows("SELECT * FROM directories")) + str(plane.db.rows("SELECT * FROM audit")) + plane.admin.get("/api/sign-in-services").text
    assert "s3cret" not in kept
    # They can be given access before they ever came, and nobody else can.
    names = plane.admin.get("/api/known-names").json()
    assert names == {"groups": ["Finance", "Sales"], "company": ["Finance", "Sales"], "people": ["ana@corp.example", "bob@corp.example"]}
    agent = plane.create()
    given = plane.admin.put(f"/api/agents/{agent}/access", json={"version": 1, "people": {"bob@corp.example": ["documents"]}, "access": {"Finance": ["documents"]}})
    assert given.status_code == 200
    everyone = plane.admin.get("/api/people").json()
    assert everyone["missing"] == {"people": ["operator-1"], "groups": []}
    assert everyone["groups"][0]["company"]["waiting"][0]["user"] == "ana@corp.example"


@pytest.mark.parametrize("code, said", [(90002, "tenant"), (700016, "Application"), (7000215, "Secret ID"), (7000222, "has ended"), (1, "AADSTS1")])
def test_what_is_wrong_with_a_connection(plane, graph, company, code, said):  # noqa: F811
    graph.refuses = code
    reply = plane.admin.post(f"{AT}/test", json=GIVEN)
    assert reply.status_code == 400 and said in reply.json()["error"]


def test_missing_permissions(plane, realm, graph, company):  # noqa: F811
    for path, needs in (("/groups", "GroupMember.Read.All"), ("/users", "User.ReadBasic.All")):
        graph.refuses = path
        said = plane.admin.post(f"{AT}/test", json=GIVEN).json()["error"]
        assert needs in said and "Grant admin consent" in said and "secret detail" not in said
    assert plane.admin.put(AT, json=GIVEN | {"company_groups": [FINANCE]}).status_code == 400
    assert realm.services == {} and realm.groups == {}  # nothing is changed before all of it works


def test_finding_groups(plane, graph, company):  # noqa: F811
    assert plane.admin.post(f"{AT}/test", json=GIVEN).json() == {"good": True}
    found = plane.admin.post(f"{AT}/find", json=GIVEN | {"find": 'fin"'}).json()["groups"]
    assert found == [{"id": FINANCE, "name": "Finance", "about": "Security group"}]
    assert [g["name"] for g in plane.admin.post(f"{AT}/find", json=GIVEN).json()["groups"]] == ["Finance", "Sales"]  # not the hidden one


@pytest.mark.parametrize("change", [
    {"company_groups": ["x"]}, {"company_groups": "x"}, {"enter": 1}, {"ends": "soon"}, {"role": "viewer"}, {"client_id": "app"},
    {"groups": [{"theirs": "x", "ours": "HR"}]}, {"company_groups": ["cccccccc-0000-0000-0000-000000000009"]}, {"client_secret": ""}, {"kind": "google"},
])
def test_what_is_refused(plane, realm, graph, company, change):  # noqa: F811
    assert plane.admin.put(AT, json=GIVEN | {"company_groups": [FINANCE]} | change).status_code == 400
    assert realm.services == {}


def test_the_kept_secret_is_only_for_the_same_connection(plane, graph, company):  # noqa: F811
    connect(plane)
    assert plane.admin.post(f"{AT}/test", json=GIVEN | {"client_secret": ""}).status_code == 200
    other = plane.admin.post(f"{AT}/test", json=GIVEN | {"client_secret": "", "tenant": SALES})
    assert other.status_code == 400 and "again" in other.json()["error"]
    assert plane.admin.put(AT, json=GIVEN).status_code == 400  # it would forget the groups
    connect(plane, client_secret="")


def test_a_name_that_is_taken_gives_nothing_away(plane, realm, graph, company):  # noqa: F811
    plane.admin.post("/api/groups", json={"name": "finance"})
    assert connect(plane)["groups"][0]["path"] == "Finance (Microsoft)"


def test_groups_that_were_connected_by_hand_stay(plane, realm, graph, company):  # noqa: F811
    plane.admin.post("/api/groups", json={"name": "Money"})
    plane.admin.put(AT, json=GIVEN | {"groups": [{"theirs": FINANCE.upper(), "ours": "Money"}]})
    assert [g["path"] for g in connect(plane)["groups"]] == ["Money", "Sales"] and len(realm.groups) == 2
    assert not [m for m in realm.mappers["microsoft"] if m["name"].startswith("group")]


def test_who_leaves_and_who_joins(plane, realm, graph, company):  # noqa: F811
    connect(plane)
    ana, bob = comes(realm, "ana@corp.example", ANA), comes(realm, "bob@corp.example", BOB)
    plane.clock.now += EVERY
    company.round()
    assert in_groups(realm, ana) == in_groups(realm, bob) == ["Finance"]
    token = plane.auth.new_token(Person("ana@corp.example", "viewer", frozenset({"Finance"})), "t", "viewer", None)[0]
    graph.groups[FINANCE][1].remove(ANA)
    graph.groups[SALES][1].append(BOB)
    company.round()  # too early
    assert in_groups(realm, ana) == ["Finance"]
    plane.clock.now += EVERY
    company.round()
    assert (in_groups(realm, ana), in_groups(realm, bob)) == ([], ["Finance", "Sales"])
    assert plane.auth.token(token) is None  # with no group left, nothing lets them in


def test_only_people_from_there_are_moved(plane, realm, graph, company):  # noqa: F811
    connect(plane)
    old = comes(realm, "old@corp.example", "")  # has not come back since groups are read, so nobody knows who they are there
    by_hand = realm.users[add(plane)["id"]]
    group = next(iter(realm.groups))
    old["groups"], by_hand["groups"] = [group], [group]
    company.look("microsoft")
    assert old["groups"] == by_hand["groups"] == [group]


def test_a_group_that_is_gone_there(plane, realm, graph, company):  # noqa: F811
    connect(plane)
    ana = comes(realm, "ana@corp.example", ANA)
    company.look("microsoft")
    del graph.groups[FINANCE]
    assert "Finance is not there any more" in company.look("microsoft")
    assert ana["groups"] == []


def test_microsoft_is_away(plane, realm, graph, company):  # noqa: F811
    connect(plane)
    plane.db.write("INSERT INTO webhooks (name, host, url) VALUES ('ops', 'x.example', ?)", plane.connectors._stores._passwords.keep("https://x.example/"))
    ana = comes(realm, "ana@corp.example", ANA)
    company.look("microsoft")
    graph.away = True
    company.look("microsoft")
    assert plane.told() == [] and company.problem == ""  # one miss is not worth a word
    plane.clock.now += SOONER
    company.round()
    assert plane.told() == ["directory_failing"] and "cannot be read" in plane.admin.get("/api/me").json()["problem"]
    assert in_groups(realm, ana) == ["Finance"]
    late = comes(realm, "bob@corp.example", BOB)
    assert company.arrived("bob@corp.example") and in_groups(realm, late) == ["Finance"]  # by what was last known
    plane.clock.now += KEEP
    company.round()
    assert ana["groups"] == [] and plane.told() == []
    graph.away = False
    plane.clock.now += SOONER
    company.round()
    assert in_groups(realm, ana) == ["Finance"] and plane.told() == ["directory_recovered"] and company.problem == ""


def test_the_secret_ends(plane, graph, company):  # noqa: F811
    plane.db.write("INSERT INTO webhooks (name, host, url) VALUES ('ops', 'x.example', ?)", plane.connectors._stores._passwords.keep("https://x.example/"))
    connect(plane, ends=str(date.fromtimestamp(plane.clock()) + timedelta(days=20)))
    assert plane.told() == ["directory_secret_ends"] and "ends on" in company.problem
    company.look("microsoft")
    assert plane.told() == []
    connect(plane, ends="2099-01-01")
    assert company.problem == ""


def test_signing_in(plane, realm, graph, company):  # noqa: F811
    connect(plane)
    ana = comes(realm, "ana@corp.example", ANA)
    assert company.arrived("ana@corp.example") is True and in_groups(realm, ana) == ["Finance"]
    assert company.arrived("ana@corp.example") is False  # nothing new
    # Someone with the same name but another ID there is someone else.
    other = comes(realm, "bob@corp.example", GUEST)
    company.arrived("bob@corp.example")
    assert in_groups(realm, other) == ["Sales"]
    add(plane)
    assert company.arrived("ana") is False and company.arrived("nobody") is False
    realm.broken = httpx.ConnectError("away")
    assert company.arrived("ana@corp.example") is False


def test_who_came_meanwhile_is_left_as_they_are(plane, realm, graph, company):  # noqa: F811
    connect(plane)
    ana = comes(realm, "ana@corp.example", ANA)
    real = Microsoft.members

    def slowly(self, group):
        found = real(self, group)
        if group == SALES:
            plane.clock.now += 5
            graph.groups[SALES][1].append(ANA)
            company.arrived("ana@corp.example")
        return found

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Microsoft, "members", slowly)
        company.look("microsoft")
    assert in_groups(realm, ana) == ["Finance", "Sales"]


def test_the_company_decides(plane, realm, graph, company):  # noqa: F811
    connect(plane)
    ana, dan = comes(realm, "ana@corp.example", ANA), add(plane, "dan")["id"]
    company.look("microsoft")
    finance = ana["groups"][0]
    members = f"/api/groups/{finance}/members"
    assert plane.admin.put(members, json={"add": [dan]}).status_code == 400
    assert plane.admin.put(members, json={"remove": [ana["id"]]}).status_code == 400
    realm.users[dan]["groups"].append(finance)
    assert plane.admin.put(members, json={"remove": [dan]}).status_code == 200  # who was in it by hand can go
    assert plane.admin.delete(f"/api/groups/{finance}").status_code == 400 and finance in realm.groups
    assert plane.admin.post("/api/people", json={"user": "eva", "role": "viewer", "groups": ["Finance"]}).status_code == 400

    def change(role, *groups):
        return plane.admin.put(f"/api/people/{ana['id']}", json={"role": role, "groups": list(groups)})

    assert "block" in change(None, "Finance").json()["error"]
    assert change("viewer").status_code == change("viewer", "Finance", "Sales").status_code == 400
    assert change("viewer", "Finance").json()["role"] == "viewer" and ana["roles"] == []  # from the group, and goes with it
    assert change("operator", "Finance").json()["role"] == "operator"
    shown = {p["user"]: p["role"] for p in plane.admin.get("/api/people").json()["people"]}
    assert shown == {"ana@corp.example": "operator", "dan": "viewer"}


def test_letting_in_by_hand(plane, realm, graph, company):  # noqa: F811
    connect(plane)
    ana = comes(realm, "ana@corp.example", ANA)
    company.look("microsoft")
    token = plane.auth.new_token(Person("ana@corp.example", "viewer"), "t", "viewer", None)[0]
    connect(plane, enter=False)
    assert realm.entering == set() and in_groups(realm, ana) == ["Finance"]
    assert plane.auth.token(token) is None  # at once
    assert plane.admin.get("/api/people").json()["people"][0]["role"] is None


def test_taking_a_group_off_the_list(plane, realm, graph, company):  # noqa: F811
    connect(plane)
    ana = comes(realm, "ana@corp.example", ANA)
    company.look("microsoft")
    token = plane.auth.new_token(Person("ana@corp.example", "viewer", frozenset({"Finance"})), "t", "viewer", None)[0]
    agent = plane.create(access={"Finance": ["documents"], "Sales": ["documents"]})
    assert [g["path"] for g in connect(plane, [SALES])["groups"]] == ["Sales"]
    kept = plane.db.definition(agent, plane.db.agent(agent)["version"])
    assert list(kept["access"]) == ["Sales"]
    assert ana["groups"] == [] and plane.auth.token(token) is None


def test_turning_it_off_and_on(plane, realm, graph, company):  # noqa: F811
    connect(plane)
    ana = comes(realm, "ana@corp.example", ANA)
    company.look("microsoft")
    token = plane.auth.new_token(Person("ana@corp.example", "viewer"), "t", "viewer", None)[0]
    for wrong in ({}, {"on": 1}, {"on": True, "x": 1}):
        assert plane.admin.post(f"{AT}/turn", json=wrong).status_code == 400
    off = plane.admin.post(f"{AT}/turn", json={"on": False}).json()
    assert off["is_on"] is False and realm.services["microsoft"]["enabled"] is False
    assert plane.auth.token(token) is None and ("POST", f"/users/{ana['id']}/logout", None) in realm.asked
    assert connect(plane)["groups"] and realm.services["microsoft"]["enabled"] is False  # a change does not turn it on
    assert plane.admin.post(f"{AT}/turn", json={"on": True}).json()["is_on"] is True
    assert in_groups(realm, ana) == ["Finance"]
    plane.admin.post(f"{AT}/turn", json={"on": False})
    graph.asked.clear()
    plane.clock.now += EVERY
    company.round()
    assert company.arrived("ana@corp.example") is False and graph.asked == []


def test_nobody_locks_themselves_out(plane, realm, graph, company):  # noqa: F811
    connect(plane)
    comes(realm, "admin-1", ANA)
    assert plane.admin.post(f"{AT}/turn", json={"on": False}).status_code == 400
    assert plane.admin.delete(AT).status_code == 400 and "microsoft" in realm.services


def test_removing_it(plane, realm, graph, company):  # noqa: F811
    connect(plane)
    ana = comes(realm, "ana@corp.example", ANA)
    company.look("microsoft")
    assert plane.admin.delete(AT).status_code == 200
    assert realm.services == {} and ana["groups"] == [] and realm.entering == set() and len(realm.groups) == 2
    assert plane.db.rows("SELECT * FROM directories") == plane.db.rows("SELECT * FROM directory_groups") == []


def test_the_token_goes_nowhere_else(graph):
    graph.next = "https://graph.microsoft.com.evil.example/v1.0/groups"
    microsoft = Microsoft(ANA, BOB, "s3cret", httpx.Client(transport=httpx.MockTransport(graph.answer)))
    with pytest.raises(DirectoryError, match="another address"):
        microsoft.members(FINANCE)


def test_a_database_from_before_directories(tmp_path):
    path = tmp_path / "control.db"
    Database(path).close()
    with closing(sqlite3.connect(path)) as old:
        old.executescript("ALTER TABLE connectors DROP COLUMN editor_groups; ALTER TABLE connectors DROP COLUMN editor_people; DROP TABLE directory_groups; DROP TABLE directories; INSERT INTO services (name, kind, settings) VALUES ('s', 'k', '{}'); PRAGMA user_version = 20;")
    db = Database(path)
    assert db.rows("SELECT * FROM directories") == [] and db.row("PRAGMA user_version")["user_version"] == SCHEMA_VERSION
    assert db.row("SELECT name FROM services")["name"] == "s"
