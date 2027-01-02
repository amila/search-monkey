"""Those who run agents need access like anyone else, and others hear of it when they take it."""

import pytest
from control_fakes import Plane
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from test_people import KEYCLOAK, add, plane, realm  # noqa: F401 (fixtures)

from search_monkey.control.people import People

FILE = {"path": "documents/a.pdf", "status": "failed", "error": "No text", "page_count": 3, "title": "Dismissals", "summary": "Who goes"}


@pytest.fixture
def shown(tmp_path, monkeypatch):
    """A control plane with accounts, whose agents show who they think is asking."""
    seen = []

    async def agent(request):
        groups = request.headers["x-monkey-groups"]
        seen.append((request.method, request.url.path, str(request.url.query), "role:managers" in groups))
        if request.url.path == "/api/files":
            return JSONResponse({"files": [FILE], "total": 1, "counts": {"failed": 1}, "more": "x"})
        return JSONResponse({"groups": groups})

    monkeypatch.setattr(People, "groups", lambda self: [{"id": "1", "path": "staff"}])
    monkeypatch.setattr(People, "has", lambda self, user: True)
    made = Plane(tmp_path, Starlette(routes=[Route("/{path:path}", agent, methods=["GET", "POST", "PUT"])]), keycloak_url=KEYCLOAK)
    made.seen = seen
    return made


CONTENT = [("GET", "api/questions"), ("POST", "api/questions"), ("POST", "api/ask"), ("POST", "mcp"), ("GET", "api/documents"),
           ("GET", "api/questions/7"), ("GET", "api/checks"), ("GET", "api/checks/runs/1"), ("POST", "api/checks/try"),
           ("GET", "api/chunking"), ("GET", "api/agent"), ("GET", "api/files/x"), ("GET", "api/learned"), ("GET", "api/learned/1"),
           ("POST", "api/learned/search"), ("GET", "api/new")]


@pytest.mark.parametrize("role", ["operator", "admin"])
def test_a_role_does_not_open_documents(shown, role):
    agent = shown.create(datasources=["hr", "law"], access={"staff": ["hr"]}, people={"x": ["law"]})
    shown.run(agent)
    client, base = shown.client(role), f"/agents/{agent}"
    for method, path in CONTENT:
        assert client.request(method, f"{base}/{path}", json={}).status_code == 403, path
    assert not shown.seen
    assert shown.client(role).get(f"/api/agents/{agent}").json()["may_ask"] == []

    # Looking after it goes on, without what the files are about.
    assert client.get(f"{base}/api/ingest").status_code == 200 and client.post(f"{base}/api/ingest").status_code == 200
    found = client.get(f"{base}/api/files?q=dismissals&limit=5").json()
    assert found == {"files": [{name: FILE[name] for name in ("path", "status", "error", "page_count")}],
                     "total": 1, "counts": {"failed": 1}}
    assert shown.seen[-1] == ("GET", "/api/files", "limit=5", True)

    # With some of it, they are like anyone else.
    some = shown.client(role, ["staff"])
    assert some.get(f"{base}/api/questions").json() == {"groups": f"group:%2Fstaff,person:{role}-1"}
    assert "title" not in some.get(f"{base}/api/files").json()["files"][0]
    # With all of it, through a group and by name, they manage it as before.
    version = shown.db.agent(agent)["version"]
    shown.client("operator").put(f"/api/agents/{agent}/access", json={"version": version, "people": {f"{role}-1": ["law"]}})
    assert some.get(f"{base}/api/questions").json() == {"groups": "role:managers"}
    assert some.get(f"{base}/api/files").json()["files"] == [FILE]


def test_a_datasource_that_still_runs_counts(shown):
    agent = shown.create(datasources=["hr", "law"], people={"operator-1": ["hr"]})
    shown.run(agent)
    operator = shown.client("operator")
    assert operator.put(f"/api/agents/{agent}", json={"version": 1, "datasources": ["hr"]}).status_code == 200
    assert operator.get(f"/agents/{agent}/api/questions").json() == {"groups": "person:operator-1"}


def test_a_datasource_that_was_taken_out_counts(shown):
    agent = shown.create(datasources=["hr", "law"], people={"operator-1": ["law"], "ana": ["hr"]})
    path, operator, asks = f"/api/agents/{agent}", shown.client("operator"), f"/agents/{agent}/api/questions"
    assert operator.put(path, json={"version": 1, "datasources": ["law"], "people": {"operator-1": ["law"]}}).status_code == 200
    shown.run(agent)  # with only what they may ask about
    about = operator.get(path).json()
    assert about["may_ask"] == about["definition"]["datasources"] == ["law"] and about["not_yours"] == ["hr"]
    assert operator.get(asks).json() == {"groups": "person:operator-1"}
    operator.put(f"{path}/access", json={"version": 2, "people": {"operator-1": ["law"], "ana": ["law"]}})
    assert operator.get(asks).json() == {"groups": "person:operator-1"}

    # It is open to them once they were given it, which the others hear of, and stays so.
    both = {"operator-1": ["hr", "law"]}
    operator.put(path, json={"version": 3, "datasources": ["hr", "law"], "people": both})
    assert taken(shown)[-1][1:] == (agent, "hr")
    operator.put(path, json={"version": 4, "datasources": ["law"], "people": {"operator-1": ["law"]}})
    shown.run(agent)
    assert operator.get(path).json()["not_yours"] == [] and operator.get(asks).json() == {"groups": "role:managers"}


def test_viewers_are_as_before(shown):
    agent = shown.create(people={"viewer-1": ["documents"]})
    shown.run(agent)
    viewer = shown.client("viewer")
    assert viewer.get(f"/agents/{agent}/api/questions").json() == {"groups": "person:viewer-1"}
    viewer.get(f"/agents/{agent}/api/files")
    assert shown.seen[-1][3] is False  # which the agent refuses


def test_without_accounts_there_is_nobody_to_keep_out(tmp_path):
    alone = Plane(tmp_path)
    agent = alone.create()
    alone.run(agent)
    assert alone.client("admin").get(f"/agents/{agent}/api/questions").status_code != 403
    assert alone.client("admin").get(f"/api/agents/{agent}").json()["may_ask"] == ["documents"]
    alone.client("admin").put(f"/api/agents/{agent}/access", json={"version": 1, "people": {"admin-1": ["documents"]}})
    assert "notices" not in alone.client("admin").get("/api/me").json()
    assert not alone.db.rows("SELECT * FROM audit WHERE action = 'give themselves access'")


def taken(plane):  # noqa: F811
    return [(one["actor"], one["agent"], one["detail"]) for one in plane.db.rows(
        "SELECT * FROM audit WHERE action = 'give themselves access' ORDER BY id")]


def test_giving_yourself_access_is_told(shown):
    admin = shown.session("admin")
    admin.headers["Origin"] = shown.settings.public_url
    admin.put("/api/webhooks/team", json={"url": "https://chat.example/x"})
    agent = shown.create(datasources=["hr", "law"])
    path, operator = f"/api/agents/{agent}", shown.client("operator", ["staff"])
    who = shown.db.row("SELECT actor FROM audit WHERE action = 'create agent'")["actor"]

    operator.put(f"{path}/access", json={"version": 1, "people": {"ana": ["hr"]}})  # for someone else
    assert taken(shown) == []
    operator.put(f"{path}/access", json={"version": 2, "people": {"operator-1": ["hr"]}})
    operator.put(path, json={"version": 3, "access": {"staff": ["hr", "law"]}})  # through a group, and by another route
    operator.put(f"{path}/access", json={"version": 4, "people": {}})  # nothing new
    assert taken(shown) == [(who, agent, "hr"), (who, agent, "law")]
    assert shown.told() == ["access_taken"] * 2
    assert "gave themselves access to HR: law." in shown.posted[1][1]["text"]

    # Another folder in the place of one they may ask about.
    shown.db.write("INSERT INTO folders VALUES ('secret', 'x')")
    operator.put(path, json={"version": 5, "folders": {"law": "secret"}})
    shown.create(name="New", people={"operator-1": ["documents"]})  # with nothing in it yet
    assert len(taken(shown)) == 3
    # A new agent on a folder, on the other hand, may open what others put there.
    operator.post("/api/agents", json={"name": "Two", "model": "m", "folders": {"documents": "secret"}, "access": {"staff": ["documents"]}})
    assert len(taken(shown)) == 4

    # Each administrator sees it until they say so, but not what they did themselves.
    notices = admin.get("/api/me").json()["notices"]
    assert [(one["name"], one["detail"]) for one in notices] == [("Two", "documents"), ("HR", "law"), ("HR", "law"), ("HR", "hr")]
    assert "notices" not in operator.get("/api/me").json()
    assert admin.put("/api/notices", json={"upto": notices[1]["id"]}).json()["notices"] == notices[:1]
    for wrong in ({}, {"upto": "1"}, {"upto": True}, {"upto": -1}, {"upto": 1, "x": 1}):
        assert admin.put("/api/notices", json=wrong).status_code == 400
    admin.put("/api/notices", json={"upto": 2**61})  # not those still to come
    assert admin.get("/api/me").json()["notices"] == []
    admin.put(f"{path}/access", json={"version": 6, "people": {"admin-1": ["hr"]}})
    assert taken(shown)[-1] == ("admin-1", agent, "hr") and admin.get("/api/me").json()["notices"] == []
    operator.put(f"{path}/access", json={"version": 7, "access": {}})
    operator.put(f"{path}/access", json={"version": 8, "access": {"staff": ["hr"]}})
    assert len(admin.get("/api/me").json()["notices"]) == 1


def test_the_limit_on_alerts_does_not_hide_it(shown):
    shown.client("admin").put("/api/webhooks/team", json={"url": "https://chat.example/x"})
    agent = shown.create()
    for _ in range(20):
        shown.alerts.tell(agent, "HR", "failing", "stopped working")
    shown.client("operator").put(f"/api/agents/{agent}/access", json={"version": 1, "people": {"operator-1": ["documents"]}})
    assert shown.told()[-1] == "access_taken"


def test_a_reset_password_and_a_renamed_group_are_told(plane, realm):  # noqa: F811
    plane.admin.put("/api/webhooks/team", json={"url": "https://chat.example/x"})
    person, me = add(plane), add(plane, "admin-1", "admin")
    plane.admin.post(f"/api/people/{me['id']}/new-password")
    assert plane.told() == []  # their own
    plane.admin.post(f"/api/people/{person['id']}/new-password")
    plane.admin.post(f"/api/people/{person['id']}/forget-two-step")
    assert plane.told() == ["sign_in_reset"] * 2
    # A group gets the name of one that has access, but is not there.
    agent = plane.create_long_ago(access={"Gone": ["documents"]})
    plane.db.write("UPDATE sessions SET groups = '[\"Mine\"]' WHERE user = 'admin-1'")
    plane.admin.post("/api/groups", json={"name": "Mine"})
    group = next(one for one in plane.admin.get("/api/people").json()["groups"] if one["path"] == "Mine")
    assert plane.admin.put(f"/api/groups/{group['id']}", json={"name": "Gone"}).status_code == 200
    assert taken(plane) == [("admin-1", agent, "documents")]
