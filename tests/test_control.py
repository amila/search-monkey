"""The control plane's API: who may do what, and what passes to and from agents."""

import json
import re
import time
from pathlib import Path

import httpx
import pytest
import yaml
from control_fakes import URL, Plane
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route
from starlette.testclient import TestClient

from search_monkey.config import PROVIDERS
from search_monkey.control import agents
from search_monkey.control import app as control
from search_monkey.control.gateway import create_gateway, tidy, today
from search_monkey.control.launcher import LaunchError, folder_in
from search_monkey.control.launcher import create_app as create_launcher
from search_monkey.control.settings import ROLES, SetupError, load_settings
from search_monkey.server.access import Access, Audit, Identity
from search_monkey.server.agent_config import load_agent


@pytest.fixture
def plane(tmp_path):
    return Plane(tmp_path)


# --- roles

NEEDS = {  # every route of the API; a new one has to be added here
    ("GET", "/api/me"): "viewer",
    ("POST", "/api/first-run"): "admin",
    ("POST", "/api/this-folder"): "admin",
    ("POST", "/api/update"): "admin",
    ("GET", "/api/agents"): "viewer",
    ("POST", "/api/agents"): "operator",
    ("GET", "/api/agents/{id}"): "viewer",
    ("PUT", "/api/agents/{id}"): "operator",
    ("DELETE", "/api/agents/{id}"): "admin",
    ("PUT", "/api/agents/{id}/access"): "operator",
    ("GET", "/api/known-names"): "operator",
    ("GET", "/api/agents/{id}/versions"): "operator",
    ("GET", "/api/agents/{id}/logs"): "operator",
    ("POST", "/api/agents/{id}/start"): "operator",
    ("POST", "/api/agents/{id}/stop"): "operator",
    ("POST", "/api/agents/{id}/restart"): "operator",
    ("POST", "/api/agents/{id}/kill"): "operator",
    ("GET", "/api/agents/{id}/documents"): "operator",
    ("PUT", "/api/agents/{id}/documents/{source}/{name:path}"): "operator",
    ("DELETE", "/api/agents/{id}/documents/{source}/{name:path}"): "operator",
    ("GET", "/api/folders"): "operator",
    ("GET", "/api/folders/browse"): "admin",
    ("PUT", "/api/folders/{name}"): "admin",
    ("DELETE", "/api/folders/{name}"): "admin",
    ("POST", "/api/agents/{id}/upgrade"): "operator",
    ("POST", "/api/agents/{id}/versions/{version}/restore"): "operator",
    ("GET", "/api/agents/{id}/usage"): "operator",
    ("PUT", "/api/agents/{id}/state/{name}"): "operator",
    ("GET", "/api/agents/{id}/search-model"): "operator",
    ("POST", "/api/agents/{id}/search-model"): "operator",
    ("POST", "/api/upgrade"): "admin",
    ("GET", "/api/webhooks"): "admin",
    ("PUT", "/api/webhooks/{name}"): "admin",
    ("DELETE", "/api/webhooks/{name}"): "admin",
    ("POST", "/api/webhooks/{name}/test"): "admin",
    ("GET", "/api/services"): "operator",
    ("PUT", "/api/services/{name}"): "admin",
    ("DELETE", "/api/services/{name}"): "admin",
    ("GET", "/api/stores"): "operator",
    ("PUT", "/api/stores/{name}"): "admin",
    ("DELETE", "/api/stores/{name}"): "admin",
    ("POST", "/api/stores/{name}/test"): "admin",
    ("POST", "/api/trials"): "admin",
    ("GET", "/api/connectors"): "operator",
    ("POST", "/api/connectors"): "operator",
    ("PUT", "/api/connectors/{name}"): "operator",
    ("DELETE", "/api/connectors/{name}"): "operator",
    ("POST", "/api/connectors/{name}/collect"): "operator",
    ("PUT", "/api/connectors/{name}/access"): "operator",
    ("POST", "/api/connectors/{name}/open"): "admin",
    ("PUT", "/api/connectors/{name}/stopped"): "operator",
    ("POST", "/api/looks"): "operator",
    ("GET", "/api/looks/{look}"): "operator",
    ("PUT", "/api/notices"): "admin",
    ("PUT", "/api/own-model"): "admin",
    ("GET", "/api/providers"): "operator",
    ("PUT", "/api/providers/{name}"): "admin",
    ("DELETE", "/api/providers/{name}"): "admin",
    ("POST", "/api/providers/{name}/test"): "admin",
    ("GET", "/api/providers/{name}/installed"): "admin",
    ("POST", "/api/provider-check"): "admin",
    ("GET", "/api/ollama"): "admin",
    ("POST", "/api/ollama"): "admin",
    ("GET", "/api/add-ons"): "operator",
    ("PUT", "/api/add-ons/{name}"): "admin",
    ("DELETE", "/api/add-ons/{name}"): "admin",
    ("POST", "/api/add-ons/{name}/sign-in"): "admin",
    ("GET", "/api/people"): "admin",
    ("POST", "/api/people"): "admin",
    ("PUT", "/api/people/{person}"): "admin",
    ("DELETE", "/api/people/{person}"): "admin",
    ("POST", "/api/people/{person}/new-password"): "admin",
    ("POST", "/api/people/{person}/forget-two-step"): "admin",
    ("POST", "/api/people/{person}/block"): "admin",
    ("POST", "/api/people/{person}/unblock"): "admin",
    ("POST", "/api/groups"): "admin",
    ("PUT", "/api/groups/{group}"): "admin",
    ("DELETE", "/api/groups/{group}"): "admin",
    ("PUT", "/api/groups/{group}/members"): "admin",
    ("GET", "/api/sign-in-services"): "admin",
    ("GET", "/api/sign-in-services/{name}"): "admin",
    ("PUT", "/api/sign-in-services/{name}"): "admin",
    ("DELETE", "/api/sign-in-services/{name}"): "admin",
    ("POST", "/api/sign-in-services/{name}/test"): "admin",
    ("POST", "/api/sign-in-services/{name}/find"): "admin",
    ("POST", "/api/sign-in-services/{name}/look"): "admin",
    ("POST", "/api/sign-in-services/{name}/turn"): "admin",
    ("POST", "/api/connectors/{name}/address"): "operator",
    ("GET", "/api/drawings"): "operator",
    ("POST", "/api/drawings"): "operator",
    ("GET", "/api/tokens"): "viewer",
    ("POST", "/api/tokens"): "viewer",
    ("DELETE", "/api/tokens/{token}"): "viewer",
    ("GET", "/api/audit"): "admin",
    ("POST", "/api/update/look"): "admin",
}
OPEN = {"/", "/add-ons/{issuer_hash}/signed-in",  # which asks for an administrator itself
         "/agents/{id}/", "/static/control.js", "/static/flow.js", "/static/control.css", "/static/app.js", "/static/notify.js", "/static/menu.js",
        "/static/style.css", "/static/monkey.png", "/static/atkinson.woff2", "/static/bricolage.woff2",
        # The page that shows a cited document, and what draws it. The document itself is asked of the agent.
        "/agents/{id}/view", "/static/view.js", "/static/jszip.min.js", "/static/docx-preview.min.js",
        "/health", "/start/{code}", "/keycloak/{path:path}", "/auth/sign-in", "/auth/callback", "/auth/link", "/.well-known/oauth-protected-resource/agents/{id}/mcp"}


def test_every_route_against_every_role(plane, monkeypatch):
    monkeypatch.setattr(control.Updates, "check", lambda self: {})  # which would ask GitHub
    routes = {
        (method, route.path) for route in plane.app.routes for method in route.methods - {"HEAD"}
        if route.path not in OPEN and not route.path.startswith(("/static/logos/", "/static/examples/"))
    }
    others = {("POST", "/auth/sign-out")} | {
        (method, "/agents/{id}/{path:path}") for method in ("GET", "POST", "PUT", "DELETE")}
    assert routes == set(NEEDS) | others
    clients = {role: plane.client(role, ["hr"]) for role in ROLES}
    nobody = plane.client()
    for (method, path), needed in NEEDS.items():
        address = path.replace("{id}", "x-1").replace("{name}", "x").replace("{name:path}", "x").replace("{version}", "1").replace("{token}", "x").replace("{source}", "x").replace("{person}", "x").replace("{group}", "x")
        assert nobody.request(method, address).status_code == 401, (method, path)
        for role, client in clients.items():
            status = client.request(method, address).status_code
            allowed = ROLES.index(role) >= ROLES.index(needed)
            assert (status != 403) == allowed, (method, path, role, status)
    for method, path in others:
        assert nobody.request(method, path.replace("{id}", "x").replace("{path:path}", "mcp")).status_code == 401


def test_viewers_see_only_agents_of_their_groups(plane):
    hr = plane.create(access={"hr": ["documents"]})
    plane.create(name="Secret")
    viewer = plane.client("viewer", ["hr"])
    assert viewer.get("/api/agents").json() == {
        "agents": [{"id": hr, "name": "HR", "description": "", "state": "stopped"}]}
    assert viewer.get(f"/api/agents/{hr}").status_code == 200
    assert plane.client("viewer", ["sales"]).get(f"/api/agents/{hr}").status_code == 404
    assert plane.client("viewer").get("/api/agents").json()["agents"] == []
    assert len(plane.client("operator").get("/api/agents").json()["agents"]) == 2


def test_a_token_for_some_agents(plane):
    one, two = plane.create(), plane.create()
    client = plane.client("operator", agents=[one])
    assert [a["id"] for a in client.get("/api/agents").json()["agents"]] == [one]
    assert client.post(f"/api/agents/{one}/start").status_code == 202
    assert client.post(f"/api/agents/{two}/start").status_code == 404
    assert client.post("/api/agents", json={"name": "x"}).status_code == 403
    client = plane.client("admin", agents=[one])
    assert client.get("/api/me").status_code == client.get(f"/api/agents/{one}/versions").status_code == 200
    for method, path in (("GET", "audit"), ("GET", "tokens"), ("GET", "webhooks"), ("PUT", "webhooks/x"), ("DELETE", "webhooks/x"), ("GET", "providers"),
                         ("PUT", "providers/x"), ("POST", "upgrade"), ("GET", "connectors"), ("GET", "known-names"), ("PUT", "notices"), ("DELETE", "tokens/x")):
        reply = client.request(method, f"/api/{path}", json={})
        assert reply.status_code == 403 and "only for some monkeys" in reply.json()["error"], path
    assert client.get(f"/api/agents/{two}/versions").status_code == 404


def test_a_cookie_only_works_from_our_own_pages(plane):
    client = plane.session("operator")
    assert client.get("/api/me").json()["user"] == "operator-1"
    body = {"name": "HR"}
    assert client.post("/api/agents", json=body).status_code == 403
    assert client.post("/api/agents", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/agents", json=body, headers={"Origin": "null"}).status_code == 403
    assert client.post("/api/agents", json=body, headers={"Origin": URL}).status_code == 201
    # A name that someone points at this machine is not our address.
    assert client.get("/api/me", headers={"Host": "evil.example"}).status_code == 403
    # A bad token does not fall back on the cookie.
    assert client.get("/api/me", headers={"Authorization": "Bearer x"}).status_code == 401


# --- agents

@pytest.mark.parametrize("change, problem", [
    ({"name": " "}, "name"),
    ({"datasources": ["../x"]}, "small letters"),
    ({"datasources": ["a", "a"]}, "same name"),
    ({"provider": "none"}, "no provider"),
    ({"memory_mb": 10**6}, "memory_mb"),
    ({"cpus": True}, "cpus"),
    ({"access": {"hr": ["other"]}}, "datasources"),
    ({"access": {"hr": []}}, "datasources"),
    ({"people": {"ana": ["other"]}}, "datasources"),
    ({"people": {" ana": ["documents"]}}, "no usable name"),
    ({"people": []}, "for each person"),
    ({"queue_size": -1}, "queue_size"),
    ({"protocols": ["ftp"]}, "protocols"),
    ({"image": "evil"}, "Unknown"),
    ({"context_tokens": 5}, "context_tokens"),
    ({"folders": {"documents": "none"}}, "no server folder"),
    ({"folders": {"other": "none"}}, "not a datasource"),
])
def test_definitions_that_are_refused(plane, change, problem):
    reply = plane.client("operator").post("/api/agents", json={"name": "HR"} | change)
    assert reply.status_code == 400 and problem in reply.json()["error"]


def test_editing_keeps_versions_and_notices_others(plane):
    agent_id, client = plane.create(), plane.client("operator")
    path = f"/api/agents/{agent_id}"
    assert client.put(path, json={"version": 1, "description": "new"}).json()["version"] == 2
    assert client.put(path, json={"version": 1, "description": "late"}).status_code == 409
    assert client.put(path, json={"description": "blind"}).status_code == 400
    assert client.put(path, json={"version": 2, "cpus": 99}).status_code == 400
    found = client.get(f"{path}/versions").json()["versions"]
    assert [v["definition"]["description"] for v in found] == ["new", ""]


def access_of(plane, agent_id):
    folder = plane.settings.data_dir / "agents" / agent_id / "config"
    config = load_agent(folder)
    rules = Access(config, Audit(folder.parent / "log"))
    return lambda groups: rules.principal(Identity("control", "u", frozenset(groups.split(","))))


def test_the_agent_gets_the_right_roles(plane):
    agent_id = plane.create(datasources=["hr", "law"], access={"HR, all": ["hr"], "managers": ["law"]})
    plane.run(agent_id)
    principal = access_of(plane, agent_id)
    assert principal(agents.group_names(True, ())).manage
    one = principal(agents.group_names(False, ["HR, all"]))
    assert not one.manage and one.datasources == {"hr"}
    # Groups that are named like the role do not get it.
    assert not principal(agents.group_names(False, ["managers"])).manage
    assert principal(agents.group_names(False, ["role:managers", "x,role:managers"])) is None


def test_a_person_sees_what_they_were_given(plane):
    given, _ = plane.create(people={"viewer-1": ["documents"]}), plane.create(access={"viewer-1": ["documents"]})
    assert [a["id"] for a in plane.client("viewer").get("/api/agents").json()["agents"]] == [given]
    assert plane.client("viewer").put(f"/api/agents/{given}/access", json={"version": 1, "people": {}}).status_code == 403


def test_groups_are_kept_without_a_slash(plane):
    agent_id = plane.create()
    client, path = plane.client("operator"), f"/api/agents/{agent_id}/access"
    typed = {"/HR": ["documents"], "Staff//Night shift/": ["documents"]}
    saved = client.put(path, json={"version": 1, "access": typed}).json()
    assert saved["definition"]["access"] == {"HR": ["documents"], "Staff/Night shift": ["documents"]}
    twice = client.put(path, json={"version": 2, "access": {"/HR": ["documents"], "HR": ["documents"]}})
    assert twice.status_code == 400 and "HR is there twice" in twice.json()["error"]
    assert client.put(path, json={"version": 2, "access": {"/": ["documents"]}}).status_code == 400
    # Agents from before know groups with the slash, and have to go on working.
    assert agents.group_names(False, ["HR"]) == "group:%2FHR"


def test_known_names(plane):
    plane.create(access={"law": ["documents"]}, people={"bob": ["documents"]})
    plane.session("viewer", ["hr"])
    found = plane.client("operator", ["staff"]).get("/api/known-names").json()
    assert found == {"groups": ["hr", "law", "staff"], "company": [], "people": ["bob", "operator-1", "viewer-1"]}


def test_people_stay_away_when_settings_come_back(plane):
    agent_id = plane.create(people={"ana": ["documents"], "bob": ["documents"]})
    client = plane.client("operator")
    client.put(f"/api/agents/{agent_id}/access", json={"version": 1, "people": {"bob": ["documents"]}})
    now = client.post(f"/api/agents/{agent_id}/versions/1/restore", json={"version": 2}).json()
    assert now["definition"]["people"] == {"bob": ["documents"]}


def test_access_changes_without_a_restart(plane):
    agent_id = plane.create()
    plane.run(agent_id)
    client = plane.client("operator")
    assert access_of(plane, agent_id)(agents.group_names(False, ["hr"])) is None
    reply = client.put(f"/api/agents/{agent_id}/access", json={"version": 1, "access": {"hr": ["documents"]}})
    assert reply.status_code == 200
    assert access_of(plane, agent_id)(agents.group_names(False, ["hr"])).datasources == {"documents"}
    # Single people, whom no group of the same name can pass for. What is not sent stays.
    reply = client.put(f"/api/agents/{agent_id}/access", json={"version": 2, "people": {"ana, b": ["documents"]}})
    assert reply.json()["definition"]["access"] == {"hr": ["documents"]}
    names = agents.group_names(False, ["x"], ["ana, b"])
    assert access_of(plane, agent_id)(names).datasources == {"documents"}
    assert access_of(plane, agent_id)(agents.group_names(False, ["ana, b", "person:ana, b"], ["bob"])) is None
    assert client.put(f"/api/agents/{agent_id}/access", json={"version": 3, "people": {}}).status_code == 200
    assert access_of(plane, agent_id)(names) is None
    # A datasource that the running agent does not know yet waits for its restart.
    client.put(f"/api/agents/{agent_id}", json={
        "version": 4, "datasources": ["documents", "law"], "access": {"hr": ["documents", "law"], "law": ["law"]}})
    assert access_of(plane, agent_id)(agents.group_names(False, ["hr"])).datasources == {"documents"}
    assert access_of(plane, agent_id)(agents.group_names(False, ["law"])) is None
    assert [d[0] for d in plane.driver.done] == ["start"]


def test_delete(plane):
    agent_id, admin = plane.create(), plane.client("admin")
    plane.run(agent_id)
    folder = plane.settings.data_dir / "agents" / agent_id
    outside = plane.settings.data_dir / "outside"
    outside.mkdir()
    (outside / "keep").write_text("x")
    (folder / "state" / "trap").symlink_to(outside)
    vectors = folder / "state" / "workspace" / "lancedb" / "m1.lance"
    vectors.mkdir(parents=True)
    (vectors / "data").write_text("x")
    assert admin.delete(f"/api/agents/{agent_id}").status_code == 409  # it is running
    plane.supervisor.stop(agent_id)
    plane.supervisor.tick(wait=True)
    plane.supervisor.tick(wait=True)
    assert admin.delete(f"/api/agents/{agent_id}").status_code == 200
    assert not folder.exists() and (outside / "keep").exists()
    assert admin.get(f"/api/agents/{agent_id}").status_code == 404
    assert "delete agent" in [e["action"] for e in admin.get("/api/audit").json()["entries"]]


# --- providers

def test_keys_are_kept_secret(plane):
    admin = plane.client("admin")
    reply = admin.put("/api/providers/gemini", json={"kind": "gemini", "key": "AIza-secret"})
    assert reply.json() == {"name": "gemini", "kind": "gemini", "base_url": "", "has_key": True,
                            "usual_model": "gemini-3.8-flash", "answer_models": ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
                            "embedding_models": ["gemini-embedding-2", "gemini-embedding-001"], "rerank_models": [],
                            "used_by": []}
    stored = plane.db.row("SELECT * FROM providers WHERE name = 'gemini'")
    assert b"AIza" not in stored["key"]
    assert "AIza" not in json.dumps(admin.get("/api/audit").json())
    # A key does not follow to another address by itself.
    moved = admin.put("/api/providers/gemini", json={"base_url": "https://evil.example"})
    assert moved.status_code == 400
    agent_id = plane.create(provider="gemini")
    assert admin.delete("/api/providers/gemini").status_code == 409
    plane.run(agent_id)
    config = plane.settings.data_dir / "agents" / agent_id / "config"
    assert all("AIza" not in file.read_text() for file in config.iterdir())


ANSWERS = {
    "ollama": ("http://ollama.example/api/chat", None, {"message": {"content": "OK"}}),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/models/m:generateContent", "x-goog-api-key", {"candidates": []}),
    "openai": ("https://api.openai.com/v1/chat/completions", "authorization", {"choices": []}),
    "anthropic": ("https://api.anthropic.com/v1/messages", "x-api-key", {"content": []}),
}


@pytest.mark.parametrize("kind", ANSWERS)
def test_trying_a_provider(tmp_path, kind):
    address, header, answer = ANSWERS[kind]
    asked, reply = [], [httpx.Response(200, json=answer)]

    def upstream(request):
        asked.append(request)
        return reply[0]

    plane = Plane(tmp_path, upstream=upstream)
    admin, path = plane.client("admin"), "/api/providers/mine/test"
    admin.put("/api/providers/mine", json={"kind": kind, "key": "top-secret"} | (
        {"base_url": "http://ollama.example"} if kind == "ollama" else {}))
    assert admin.post(path, json={"model": "m"}).json() == {"said": "m answered."}
    assert str(asked[0].url) == address
    assert "top-secret" in asked[0].headers.get(header, "") if header else "top-secret" not in str(asked[0].headers)

    reply[0] = httpx.Response(401, json={"error": {"message": "Bad key top-secret"}})
    refused = admin.post(path, json={"model": "m"})
    assert refused.status_code == 502 and refused.json() == {"error": "It refused: Bad key ***"}
    reply[0] = httpx.Response(200, text="<h1>Welcome</h1>")
    assert "not as a model does" in admin.post(path, json={"model": "m"}).json()["error"]


def test_trying_a_provider_that_is_away_or_wrongly_asked(tmp_path):
    def upstream(request):
        raise httpx.ConnectError("no route to 10.0.0.1")

    plane = Plane(tmp_path, upstream=upstream)
    admin = plane.client("admin")
    away = admin.post("/api/providers/ollama/test")  # its usual model
    assert away.status_code == 502 and away.json()["error"] == "It cannot be reached (ConnectError)."
    admin.put("/api/providers/open", json={"kind": "openai", "key": "k"})
    assert "Name a model" in admin.post("/api/providers/open/test").json()["error"]
    admin.put("/api/providers/gemini", json={"kind": "gemini", "key": "k"})
    for wrong in ({"model": "../x"}, {"model": 5}, {"other": "m"}):
        assert admin.post("/api/providers/gemini/test", json=wrong).status_code == 400
    assert admin.post("/api/providers/none/test").status_code == 404


def test_trying_an_embedding_model(tmp_path):
    asked, answer = [], {"embeddings": [[1.0]], "data": [{"embedding": [1.0]}]}

    def upstream(request):
        asked.append((str(request.url), json.loads(request.content)["model"] if b'"model"' in request.content[:12] else ""))
        return httpx.Response(200, json=answer)

    plane = Plane(tmp_path, upstream=upstream)
    admin = plane.client("admin")
    for kind in ("gemini", "openai", "anthropic"):
        admin.put(f"/api/providers/{kind}", json={"kind": kind, "key": "k"})
    assert admin.post("/api/providers/ollama/test", json={"for": "search"}).json() == {"said": "embeddinggemma answered."}
    admin.post("/api/providers/gemini/test", json={"for": "search", "model": "g"})
    admin.post("/api/providers/openai/test", json={"for": "search", "model": "o"})
    assert [url.split("//")[1].split("/", 1)[1] for url, _ in asked] == [
        "api/embed", "v1beta/models/g:batchEmbedContents", "v1/embeddings"]
    assert asked[0][1] == "embeddinggemma" and asked[2][1] == "o"
    answer.clear()
    assert admin.post("/api/providers/openai/test", json={"for": "search", "model": "o"}).status_code == 502
    for name, wrong in (("anthropic", {"for": "search"}), ("ollama", {"for": "fun"}), ("gemini", {"for": "search", "model": "../x"})):
        assert admin.post(f"/api/providers/{name}/test", json=wrong).status_code == 400


def test_the_embedding_models_people_may_choose(plane):
    admin, path = plane.client("admin"), "/api/providers/ollama"

    def offered(name="ollama"):
        found = admin.get("/api/providers").json()
        return next(p["embedding_models"] for p in found["providers"] if p["name"] == name)

    def stored():
        return plane.db.row("SELECT embedding_models FROM providers WHERE name = 'ollama'")["embedding_models"]

    known = offered()
    assert known[0] == "embeddinggemma" and len(known) > 1
    usual = plane.create(search="meaning")
    other = plane.create(search="meaning", embedding_model="bge-m3")
    assert plane.db.definition(usual, 1)["embedding_model"] == "embeddinggemma"  # by name
    refused = plane.client("operator").post("/api/agents", json={"name": "A", "search": "meaning", "embedding_model": "mine"})
    assert refused.status_code == 400 and "does not offer" in refused.json()["error"]

    # One that is in use stays, and the order does not change what an agent has.
    assert admin.put(path, json={"embedding_models": ["embeddinggemma"]}).status_code == 409
    assert offered() == known
    assert admin.put(path, json={"embedding_models": ["mine", "bge-m3", "embeddinggemma"]}).json()["embedding_models"][0] == "mine"
    assert plane.db.definition(usual, 1)["embedding_model"] == "embeddinggemma"
    assert plane.db.definition(plane.create(search="meaning"), 1)["embedding_model"] == "mine"
    assert plane.client("operator").put(f"/api/agents/{other}", json={"version": 1, "embedding_model": "mine"}).status_code == 200
    assert admin.put(path, json={"embedding_models": ["mine", "embeddinggemma"]}).status_code == 200
    assert admin.put(path, json={"base_url": "http://other.example"}).json()["embedding_models"] == ["mine", "embeddinggemma"]
    for wrong in ("mine", [1], [""], ["a b"], ["a", "a"], ["x" * 201], [f"m{n}" for n in range(51)]):
        assert admin.put(path, json={"embedding_models": wrong}).status_code == 400, wrong

    # The usual list is not kept, so that it grows with later versions. A server may also have none.
    admin.put(path, json={"embedding_models": [*known, "mine"]})
    assert stored()
    admin.put("/api/providers/open", json={"kind": "openai", "key": "k", "embedding_models": []})
    assert offered("open") == []
    assert plane.client("operator").post("/api/agents", json={
        "name": "A", "model": "m", "search": "meaning", "embedding_provider": "open"}).status_code == 400
    admin.put("/api/providers/open", json={"embedding_models": ["text-embedding-3-small", "text-embedding-3-large"]})
    assert plane.db.row("SELECT embedding_models AS m FROM providers WHERE name = 'open'")["m"] == ""
    admin.put("/api/providers/claude", json={"kind": "anthropic", "key": "k", "embedding_models": []})
    assert offered("claude") == []
    assert admin.put("/api/providers/claude", json={"embedding_models": ["m"]}).status_code == 400


def test_the_answering_models_people_may_choose(plane):
    admin, operator, path = plane.client("admin"), plane.client("operator"), "/api/providers/ollama"

    def offered(name="ollama"):
        return next(p for p in admin.get("/api/providers").json()["providers"] if p["name"] == name)["answer_models"]

    def model(agent_id):
        return plane.db.definition(agent_id, plane.db.agent(agent_id)["version"])["model"]

    assert offered() == ["qwen3.5:9b"]
    before = plane.create(model="")
    assert model(before) == "qwen3.5:9b"  # by name
    # One in use stays, and the first is what a new agent gets. The others keep theirs.
    refused = admin.put(path, json={"answer_models": ["qwen3.5:4b"]})
    assert refused.status_code == 409 and "HR answers with qwen3.5:9b" in refused.json()["error"]
    saved = admin.put(path, json={"answer_models": ["qwen3.5:4b", "qwen3.5:9b"]}).json()
    assert (saved["usual_model"], saved["answer_models"]) == ("qwen3.5:4b", ["qwen3.5:4b", "qwen3.5:9b"])
    assert model(plane.create(model=" ")) == "qwen3.5:4b"
    assert operator.put(f"/api/agents/{before}", json={"version": 1, "name": "Other"}).status_code == 200
    assert model(before) == "qwen3.5:9b"
    # A model that an agent brought along is shown, so that the page tells what is used.
    plane.create(model="brought")
    assert offered() == ["qwen3.5:4b", "qwen3.5:9b", "brought"]
    assert admin.put(path, json={"embedding_models": ["bge-m3"]}).json()["answer_models"][-1] == "brought"
    for wrong in ("m", [""], ["a", "a"]):
        assert admin.put(path, json={"answer_models": wrong}).status_code == 400, wrong

    # Only its administrator knows what a server like OpenAI's has.
    admin.put("/api/providers/open", json={"kind": "openai", "key": "k"})
    nameless = operator.post("/api/agents", json={"name": "A", "provider": "open"})
    assert offered("open") == [] and nameless.status_code == 400 and "Name a model" in nameless.json()["error"]
    admin.put("/api/providers/open", json={"answer_models": ["gpt"]})
    assert model(plane.create(provider="open", model="")) == "gpt"
    assert admin.put("/api/providers/cohere", json={"kind": "cohere", "key": "k"}).json()["usual_model"] == PROVIDERS["cohere"][0]


def test_what_is_installed_on_an_ollama(tmp_path):
    asked = []
    reply = [httpx.Response(200, json={"models": [
        {"name": "qwen3.5:4b", "capabilities": ["completion", "vision"]}, {"name": "mine:latest", "capabilities": ["embedding"]},
        {"name": "nomic-embed-text:latest"}, {"name": "gemma4:4b"}]})]

    def upstream(request):
        asked.append(str(request.url))
        if not reply:
            raise httpx.ConnectError("no")
        return reply[0]

    plane = Plane(tmp_path, upstream=upstream)
    admin, path = plane.client("admin"), "/api/providers/ollama/installed"
    assert admin.get(path).json()["models"] == [
        {"name": "gemma4:4b", "for": "answers"}, {"name": "mine", "for": "search"},
        {"name": "nomic-embed-text", "for": "search"}, {"name": "qwen3.5:4b", "for": "answers"}]
    assert asked[0].endswith("/api/tags")
    for strange in (httpx.Response(200, text="<h1>"), httpx.Response(200, json=[]), httpx.Response(200, json={"models": [5]})):
        reply[0] = strange
        assert admin.get(path).status_code == 502
    reply.clear()
    assert "cannot be reached" in admin.get(path).json()["error"]
    admin.put("/api/providers/gemini", json={"kind": "gemini", "key": "k"})
    assert admin.get("/api/providers/gemini/installed").status_code == 400
    assert admin.get("/api/providers/none/installed").status_code == 404


def test_who_uses_which_model(plane):
    admin = plane.client("admin")
    admin.put("/api/providers/gemini", json={"kind": "gemini", "key": "k"})
    usual, own = plane.create(name="Law", model=""), plane.create(name="HR", model="small", vision_model="see")
    hosted = plane.create(name="Tax", provider="gemini", model="", vision_model="see")

    def used(client):
        found = client.get("/api/providers").json()["providers"]
        return {p["name"]: {(u["id"], u["name"], u["model"], u["for"]) for u in p["used_by"]} for p in found}

    assert used(admin) == {
        "ollama": {(usual, "Law", "qwen3.5:9b", "answers"), (own, "HR", "small", "answers"),
                   (own, "HR", "see", "pictures"), (hosted, "Tax", "see", "pictures")},
        "gemini": {(hosted, "Tax", "gemini-3.8-flash", "answers")},
    }


# --- to agents and back

def agent_that_shows(seen):
    async def everything(request):
        seen.append((request.url.path, dict(request.headers), await request.body()))
        return {
            "/api/html": HTMLResponse("<script>alert(1)</script>"),
            "/api/cookie": JSONResponse({}, headers={"Set-Cookie": "monkey=x", "Access-Control-Allow-Origin": "*"}),
            "/api/queued": JSONResponse({}, 202, {"Location": "/api/questions/7"}),
            "/api/away": JSONResponse({}, 202, {"Location": "https://evil.example"}),
        }.get(request.url.path, JSONResponse({"ok": True}))

    return Starlette(routes=[Route("/{path:path}", everything, methods=["GET", "POST", "PUT", "DELETE"])])


def test_what_an_agent_is_told(tmp_path):
    seen = []
    plane = Plane(tmp_path, agent_that_shows(seen))
    agent_id = plane.create(access={"hr": ["documents"]})
    viewer = plane.client("viewer", ["hr"])
    assert viewer.get(f"/agents/{agent_id}/api/agent").status_code == 503  # not started
    secret = plane.run(agent_id)
    forged = {"X-Time-Zone": "Asia/Tokyo", "X-Monkey-User": "admin", "X-Monkey-Groups": "role:managers", "Cookie": "a=b", "X-Other": "1"}
    assert viewer.post(f"/agents/{agent_id}/api/ask?wait=no", json={"question": "?"}, headers=forged).json() == {"ok": True}
    path, headers, body = seen.pop()
    assert path == "/api/ask" and json.loads(body) == {"question": "?"}
    assert headers["authorization"] == f"Bearer {secret}"
    assert (headers["x-monkey-user"], headers["x-monkey-groups"]) == ("viewer-1", "group:%2Fhr,person:viewer-1")
    assert "cookie" not in headers and "x-other" not in headers
    assert headers["x-time-zone"] == "Asia/Tokyo"
    plane.client("operator").get(f"/agents/{agent_id}/mcp")
    assert seen.pop()[1]["x-monkey-groups"] == "role:managers"
    # An agent that this person may not see, and parts of it that are not for passing on.
    assert plane.client("viewer", ["x"]).get(f"/agents/{agent_id}/api/agent").status_code == 404
    for path in ("health", "static/app.js", "mcp/x", "api", "api/../health", "api/%2e%2e/health", "api//x"):
        assert viewer.get(f"/agents/{agent_id}/{path}").status_code == 404, path
    assert not seen


def test_an_agent_cannot_act_as_our_page(tmp_path):
    plane = Plane(tmp_path, agent_that_shows([]))
    agent_id = plane.create()
    plane.run(agent_id)
    client, base = plane.client("operator"), f"/agents/{agent_id}/api"
    assert client.get(f"{base}/html").status_code == 502
    reply = client.get(f"{base}/cookie")
    assert "set-cookie" not in reply.headers and "access-control-allow-origin" not in reply.headers
    assert reply.headers["x-content-type-options"] == "nosniff"
    assert client.get(f"{base}/queued").headers["location"] == f"/agents/{agent_id}/api/questions/7"
    assert "location" not in client.get(f"{base}/away").headers


# --- the gateway

def test_the_gateway_adds_the_key_and_allows_only_the_model(tmp_path):
    asked = []

    def upstream(request):
        asked.append(request)
        return httpx.Response(400, json={"error": "bad key AIza-secret"})

    plane = Plane(tmp_path, upstream=upstream)
    plane.client("admin").put("/api/providers/gemini", json={"kind": "gemini", "key": "AIza-secret"})
    agent_id = plane.create(provider="gemini", vision_model="see")
    secret = plane.run(agent_id)
    gateway = TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http))
    path = "/llm/main/v1beta/models/m:generateContent"
    assert gateway.post(path).status_code == 401
    assert gateway.post(path, headers={"x-goog-api-key": "AIza-secret"}).status_code == 401
    mine = {"x-goog-api-key": secret}
    reply = gateway.post(path, json={"contents": []}, headers=mine | {"X-Other": "1"})
    assert reply.status_code == 400 and "AIza" not in reply.text
    assert str(asked[0].url) == "https://generativelanguage.googleapis.com/v1beta/models/m:generateContent"
    assert asked[0].headers["x-goog-api-key"] == "AIza-secret" and "x-other" not in asked[0].headers
    for bad in ("main/v1beta/models", "main/v1beta/files", "main/v1beta/models/m:generateContent/x", "other/api/chat",
                "main/v1beta/models/..%2f..%2fx:generateContent"):
        assert gateway.post(f"/llm/{bad}", headers=mine).status_code == 403, bad
    # Pictures go to Ollama, without the key of the other provider.
    gateway.post("/llm/vision/api/chat", json={"model": "see"}, headers={"Authorization": f"Bearer {secret}"})
    assert str(asked[1].url) == "http://host.docker.internal:11434/api/chat"
    assert "AIza" not in str(asked[1].headers) and secret not in str(asked[1].headers)
    # The secret goes with a restart.
    plane.supervisor.restart(agent_id)
    plane.supervisor.tick(wait=True)
    assert gateway.post(path, headers=mine).status_code == 401


def test_search_by_meaning_has_a_provider_of_its_own(tmp_path):
    asked = []

    def upstream(request):
        asked.append(request)
        return httpx.Response(200, json={"embeddings": [{"values": [0.123456789] * 768}]})

    plane = Plane(tmp_path, upstream=upstream)
    admin = plane.client("admin")
    for name in ("gemini", "anthropic"):
        admin.put(f"/api/providers/{name}", json={"kind": name, "key": f"{name}-secret"})
    operator = plane.client("operator")
    for wrong in ({"search": "guess"}, {"search": "meaning", "embedding_provider": "anthropic"},
                  {"search": "meaning", "embedding_provider": "none"}, {"search": "meaning", "chunks": "chapters"}):
        assert operator.post("/api/agents", json={"name": "A", "model": "m"} | wrong).status_code == 400, wrong
    words = plane.create(provider="anthropic")
    agent_id = plane.create(provider="anthropic", search="meaning", embedding_provider="gemini", chunks="pages")
    assert plane.create(search="meaning")  # with Ollama, as usual
    by_words, secret = plane.run(words), plane.run(agent_id)

    # What the two are told. Agents of earlier versions do not know the setting, so words is not mentioned.
    files = {one: yaml.safe_load((tmp_path / "agents" / one / "config/agent.yaml").read_text()) for one in (words, agent_id)}
    assert "search" not in files[words]
    assert files[agent_id]["search"] == {"by": "meaning", "provider": "gemini", "model": "gemini-embedding-2",
                                         "chunks": "pages"}

    gateway = TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http))
    path = "/llm/embedding/v1beta/models/gemini-embedding-2:batchEmbedContents"
    assert gateway.post(path, json={}, headers={"x-goog-api-key": by_words}).status_code == 403
    mine = {"x-goog-api-key": secret}
    body = {"requests": [{"model": "models/gemini-embedding-2", "content": {"parts": [{"text": "x" * 4000}]}}]}
    assert gateway.post(path, json=body, headers=mine).status_code == 200
    assert str(asked[0].url).endswith("/v1beta/models/gemini-embedding-2:batchEmbedContents")
    assert asked[0].headers["x-goog-api-key"] == "gemini-secret"
    # Neither way leads to what the other is for.
    for bad in ("embedding/v1beta/models/m:generateContent", "main/v1beta/models/m:batchEmbedContents", "embedding/v1/messages"):
        assert gateway.post(f"/llm/{bad}", headers=mine).status_code == 403, bad
    # It counts towards the limit of the day, without the vectors.
    assert 1000 <= plane.db.tokens_on(agent_id, today()) < 1100
    operator.put(f"/api/agents/{agent_id}", json={"version": 1, "daily_tokens": 1000})
    assert "used its" in gateway.post(path, json=body, headers=mine).json()["error"]

    shown = {p["name"]: p["used_by"] for p in admin.get("/api/providers").json()["providers"]}
    assert shown["gemini"] == [{"id": agent_id, "name": "HR", "model": "gemini-embedding-2", "for": "search"}]
    assert admin.delete("/api/providers/gemini").status_code == 409


def test_searches_with_cohere(tmp_path):
    asked = []

    def upstream(request):
        asked.append(request)
        return httpx.Response(200, json={"embeddings": {"float": [[0.1] * 1024]}, "meta": {"billed_units": {"input_tokens": 7}}})

    plane = Plane(tmp_path, upstream=upstream)
    admin = plane.client("admin")
    saved = admin.put("/api/providers/cohere", json={"kind": "cohere", "key": "cohere-secret"}).json()
    assert saved["embedding_models"] == ["embed-v5.0-fast", "embed-v5.0-pro", "embed-v4.0"]
    assert admin.post("/api/providers/cohere/test", json={"for": "search"}).json() == {"said": "embed-v5.0-fast answered."}
    assert str(asked[0].url) == "https://api.cohere.com/v2/embed"

    agent_id = plane.create(search="meaning", embedding_provider="cohere")
    mine = {"Authorization": f"Bearer {plane.run(agent_id)}"}
    gateway = TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http))
    assert gateway.post("/llm/embedding/v2/embed", json={"model": "embed-v5.0-fast", "texts": ["x" * 4000]}, headers=mine).status_code == 200
    assert asked[1].headers["authorization"] == "Bearer cohere-secret"
    assert plane.db.tokens_on(agent_id, today()) == 7  # as Cohere counts them
    for bad in ("embedding/v2/rerank", "embedding/v2/chat", "main/v2/embed", "rerank/v2/embed"):
        assert gateway.post(f"/llm/{bad}", json={}, headers=mine).status_code == 403, bad


def test_a_second_model_that_re_sorts(tmp_path):
    asked, answer = [], {"results": [{"index": 0, "relevance_score": 0.9}]}

    def upstream(request):
        asked.append(request)
        return httpx.Response(200, json=answer)

    plane = Plane(tmp_path, upstream=upstream)
    admin, operator = plane.client("admin"), plane.client("operator")
    admin.put("/api/providers/cohere", json={"kind": "cohere", "key": "cohere-secret"})
    own = {"kind": "openai", "base_url": "http://gpu.lan/v1", "rerank_models": ["bge"]}
    assert admin.put("/api/providers/open", json=own | {"base_url": ""}).status_code == 400  # OpenAI has none
    assert admin.put("/api/providers/open", json=own).json()["rerank_models"] == ["bge"]
    assert admin.put("/api/providers/open", json={"base_url": ""}).status_code == 400
    assert admin.put("/api/providers/ollama", json={"rerank_models": ["bge"]}).status_code == 400
    for wrong in ({"rerank_provider": "ollama"}, {"rerank_provider": "none"}, {"rerank_model": "x", "rerank_provider": "cohere"},
                  {"embedding_provider": "cohere", "embedding_model": "rerank-v5.0-fast"}):
        assert operator.post("/api/agents", json={"name": "A", "search": "meaning"} | wrong).status_code == 400, wrong

    # The buttons that test.
    assert admin.post("/api/providers/cohere/test", json={"for": "rerank"}).json() == {"said": "rerank-v5.0-fast answered."}
    assert admin.post("/api/providers/open/test", json={"for": "rerank"}).status_code == 200
    assert [str(one.url) for one in asked] == ["https://api.cohere.com/v2/rerank", "http://gpu.lan/v1/rerank"]
    assert admin.post("/api/providers/ollama/test", json={"for": "rerank", "model": "m"}).status_code == 400
    answer.clear()
    answer["message"] = "invalid api token cohere-secret"
    refused = admin.post("/api/providers/cohere/test", json={"for": "rerank"}).json()["error"]
    assert "invalid api token ***" in refused

    # What the agents are told, and may call.
    plain, words = plane.create(search="meaning"), plane.create(rerank_provider="cohere")
    sorting = plane.create(search="meaning", rerank_provider="cohere")
    other = plane.create(search="meaning", rerank_provider="open")
    secrets = {one: plane.run(one) for one in (plain, words, sorting, other)}
    told = {one: yaml.safe_load((tmp_path / "agents" / one / "config/agent.yaml").read_text()).get("search", {}) for one in secrets}
    assert "rerank" not in told[plain]
    assert told[words] == {"by": "words", "rerank": {"provider": "cohere", "model": "rerank-v5.0-fast", "base_url": ""}}
    assert told[sorting]["rerank"] == {"provider": "cohere", "model": "rerank-v5.0-fast", "base_url": ""}
    assert told[other]["rerank"]["base_url"] == "http://gpu.lan/v1"
    gateway = TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http))

    def call(agent, path, body=None):
        return gateway.post(f"/llm/{path}", json=body or {}, headers={"Authorization": f"Bearer {secrets[agent]}"})

    asked.clear()
    assert call(sorting, "rerank/v2/rerank", {"model": "rerank-v5.0-fast", "documents": ["x" * 4000]}).status_code == 200
    assert asked[0].headers["authorization"] == "Bearer cohere-secret"
    assert 1000 <= plane.db.tokens_on(sorting, today()) < 1100
    assert call(other, "rerank/rerank", {"model": "bge"}).status_code == 200
    for agent, path in ((plain, "rerank/v2/rerank"), (words, "embedding/v2/embed"), (sorting, "rerank/v2/chat"),
                        (sorting, "main/v2/rerank"), (other, "main/rerank")):
        assert call(agent, path).status_code == 403, path

    # What is in use stays.
    shown = {p["name"]: p["used_by"] for p in admin.get("/api/providers").json()["providers"]}
    assert sorted(one["id"] for one in shown["cohere"]) == sorted([words, sorting])
    assert admin.delete("/api/providers/cohere").status_code == 409
    assert admin.put("/api/providers/cohere", json={"rerank_models": ["rerank-v3.5"]}).status_code == 409


def test_heartbeats(plane):
    agent_id = plane.create()
    mine = {"Authorization": f"Bearer {plane.run(agent_id)}"}
    gateway = TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http))
    assert gateway.post("/heartbeat", json={}).status_code == 401
    assert gateway.post("/heartbeat", content=b"[]", headers=mine).status_code == 400
    assert gateway.post("/heartbeat", content=b"x" * 70000, headers=mine).status_code == 400
    assert gateway.post("/heartbeat", json={"version": "1"}, headers=mine).status_code == 200
    shown = plane.client("operator").get(f"/api/agents/{agent_id}").json()
    assert shown["state"] == "running" and shown["report"]["version"] == "1"


def test_a_report_is_shown_only_in_its_usual_shape():
    good = {
        "version": "1", "health": {"status": "poor", "score": 20, "correct": 1, "total": 5, "checked_at": "t"},
        "questions": {"running": 1, "waiting": 0},
        "improvements": {"waiting": 2, "number": 3, "event": "applied"},
        "ingest": {"status": "converting", "current": "a.pdf", "position": 1, "total": 2, "error": None,
                   "missing": ["x"], "unsupported": "", "files": {"ingested": 1, "duplicate": 0, "failed": 0}},
    }
    assert tidy(good) == good | {"ingest": good["ingest"] | {"error": "", "meaning_error": ""}}
    empty = tidy({})
    for odd in ([], "x", 7, None, {"a": []}, True):
        assert tidy({name: odd for name in good if name != "version"}) == empty
        parts = {name: {key: odd for key in part} for name, part in good.items() if name != "version"}
        assert json.dumps(tidy(parts)).count("[") <= 1


def test_the_page_of_an_agent_is_our_own(tmp_path):
    seen = []
    plane = Plane(tmp_path, agent_that_shows(seen))
    agent_id = plane.create()
    plane.run(agent_id)
    client = plane.client()
    page = client.get(f"/agents/{agent_id}/")
    assert "/static/app.js" in page.text and "default-src 'none'" in page.headers["content-security-policy"]
    assert client.get(f"/agents/{agent_id}").headers["location"] == f"{URL}/agents/{agent_id}/"
    assert client.get("/static/app.js").status_code == 200 and not seen


# --- documents

PDF = b"%PDF-1.7 not much of one"


def test_documents(tmp_path):
    seen = []
    plane = Plane(tmp_path, agent_that_shows(seen))
    agent_id, client = plane.create(), plane.client("operator")
    path = f"/api/agents/{agent_id}/documents"
    assert client.put(f"{path}/documents/leave.pdf", content=PDF).status_code == 201
    assert not seen  # it is not running
    secret = plane.run(agent_id)
    assert client.put(f"{path}/documents/leave.pdf", content=PDF).status_code == 409
    assert client.put(f"{path}/documents/leave.pdf?replace=true", content=PDF + b"!").status_code == 201
    where, headers, _ = seen.pop()
    assert where == "/api/ingest" and headers["authorization"] == f"Bearer {secret}"
    [source] = client.get(path).json()["datasources"]
    [file] = source["documents"]
    assert (source["name"], file["name"], file["size"]) == ("documents", "leave.pdf", len(PDF) + 1)
    folder = tmp_path / "agents" / agent_id
    assert [f.name for f in (folder / "documents" / "documents").iterdir()] == ["leave.pdf"]
    assert client.delete(f"{path}/documents/leave.pdf").status_code == 200
    assert client.delete(f"{path}/documents/leave.pdf").status_code == 404
    assert list((folder / "incoming").iterdir()) == []
    actions = [e["action"] for e in plane.db.rows("SELECT action FROM audit")]
    assert actions.count("upload document") == 2 and "delete document" in actions


@pytest.mark.parametrize("name, body, status", [
    ("a.exe", PDF, 400), (".a.pdf", PDF, 400), ("~$a.pdf", PDF, 400), ("a%0Ab.pdf", PDF, 404),
    ("a%5Cb.pdf", PDF, 400), ("a%00.pdf", PDF, 400), ("x" * 201 + ".pdf", PDF, 400), ("a.pdf", b"MZ", 400),
    ("a.pdf", b"", 400), ("..%2Fagent.yaml.pdf", PDF, 400), ("..%2F..%2Fconfig%2Fa.pdf", PDF, 400),
    ("a%2F..%2F..%2Fb.pdf", PDF, 400), ("%2Fetc%2Fa.pdf", PDF, 400), ("a%2F%2Fb.pdf", PDF, 400),
    ("a%2F" * 10 + "b.pdf", PDF, 400), (".git%2Fa.pdf", PDF, 400),
])
def test_uploads_that_are_refused(plane, name, body, status):
    agent_id, client = plane.create(), plane.client("operator")
    base = f"/api/agents/{agent_id}/documents/documents"
    assert client.put(f"{base}/{name}", content=body).status_code == status
    assert client.delete(f"{base}/{name}").status_code in (400, 404)
    assert not [f for f in plane.settings.data_dir.rglob("*") if f.is_file()]


def test_where_uploads_may_go(plane, monkeypatch):
    plane.client("admin").put("/api/folders/hr", json={"path": "hr"})
    agent_id = plane.create(datasources=["documents", "shared"], folders={"shared": "hr"})
    client, base = plane.client("operator"), f"/api/agents/{agent_id}/documents"
    assert client.put(f"{base}/shared/a.pdf", content=PDF).status_code == 409
    assert client.put(f"{base}/other/a.pdf", content=PDF).status_code == 404
    monkeypatch.setattr(control, "MAX_DOCUMENT", 10)
    assert client.put(f"{base}/documents/a.pdf", content=PDF).status_code == 413
    monkeypatch.undo()
    monkeypatch.setattr(agents, "KEEP_FREE", 2**62)
    assert client.put(f"{base}/documents/a.pdf", content=PDF).status_code == 507
    assert client.get(base).json() == {"datasources": [
        {"name": "documents", "folder": None, "documents": []}, {"name": "shared", "folder": "hr", "documents": []}]}


# --- folders of the server

def test_server_folders(plane):
    admin = plane.client("admin")
    assert admin.get("/api/folders/browse").json() == {"folders": ["hr", "law"]}
    assert admin.put("/api/folders/hr", json={"path": "../etc"}).status_code == 400
    assert admin.put("/api/folders/hr", json={"path": "hr"}).json() == {"name": "hr", "path": "hr"}
    agent_id = plane.create(folders={"documents": "hr"})
    plane.run(agent_id)
    assert plane.driver.done[-1][0] == "start" and plane.driver.done[-1][-1] == {"documents": "hr"}
    assert admin.delete("/api/folders/hr").status_code == 409
    client = plane.client("operator")
    assert client.put(f"/api/agents/{agent_id}", json={"version": 1, "folders": {}}).status_code == 200
    assert admin.delete("/api/folders/hr").status_code == 200
    assert client.get("/api/folders").json() == {"folders": []}


def test_folders_cannot_lead_outside(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "root-2"
    (root / "hr" / "old").mkdir(parents=True)
    outside.mkdir()
    (root / "file").write_text("x")
    (root / "out").symlink_to(outside)
    (root / "up").symlink_to("..")
    (root / "hr" / "within").symlink_to("old")
    (root / "loop").symlink_to("loop")
    assert folder_in(root, "hr/within") == (root / "hr" / "old").resolve()
    assert folder_in(root, "") == root.resolve()
    for path in ("out", "up", "..", "../root-2", "hr/../../root-2", str(outside), "/etc", "file", "none", "loop",
                 "hr\0x", "x" * 5000):
        with pytest.raises(LaunchError):
            folder_in(root, path)


# --- the launcher's own checks

IMAGE = "sha256:" + "a" * 64


@pytest.mark.parametrize("path, body", [
    ("/agents/a-1/start", {"launch": "0" * 16, "memory_mb": 10**6, "cpus": 1, "folders": {}, "image": IMAGE, "shares": {}}),
    ("/agents/a-1/start", {"launch": "0" * 16, "memory_mb": 1024, "cpus": 100, "folders": {}, "image": IMAGE, "shares": {}}),
    ("/agents/a-1/start", {"launch": "x; rm", "memory_mb": 1024, "cpus": 1, "folders": {}, "image": IMAGE, "shares": {}}),
    ("/agents/a-1/start", {"launch": "0" * 16, "memory_mb": 1024, "cpus": 1, "folders": {"../x": "hr"}, "image": IMAGE, "shares": {}}),
    ("/agents/a-1/start", {"launch": "0" * 16, "memory_mb": 1024, "cpus": 1, "folders": {"x": ["hr"]}, "image": IMAGE, "shares": {}}),
    ("/agents/a-1/start", {"launch": "0" * 16, "memory_mb": 1024, "cpus": 1, "folders": {}, "image": "alpine", "shares": {}}),
    ("/agents/a-1/start", {"launch": "0" * 16, "memory_mb": 1024, "cpus": 1, "folders": {}, "image": IMAGE, "shares": {"x": {"kind": "local", "host": "h", "path": "/"}}}),
    ("/shares/try", {"kind": "local", "host": "h", "path": "/"}),
    ("/agents/a-1/start", {"launch": "0" * 16, "memory_mb": 1024, "cpus": 1, "folders": {}, "image": IMAGE, "shares": {"x": {"kind": "nfs", "host": "h,device=/", "path": "/x", "version": "4"}}}),
    ("/shares/try", {"kind": "nfs", "host": "h,device=/", "path": "/x", "version": "4"}),
    ("/agents/a-1/start", {"launch": "0" * 16, "memory_mb": 1024, "cpus": 1, "folders": {}, "image": IMAGE, "shares": {"x": {"kind": "nfs", "host": "h", "path": "/x,bind", "version": "4"}}}),
    ("/shares/try", {"kind": "nfs", "host": "h", "path": "/x,bind", "version": "4"}),
    ("/agents/a-1/start", {"launch": "0" * 16, "memory_mb": 1024, "cpus": 1, "folders": {}, "image": IMAGE, "shares": {"x": {"kind": "nfs", "host": "h", "path": "/x/../..", "version": "4"}}}),
    ("/shares/try", {"kind": "nfs", "host": "h", "path": "/x/../..", "version": "4"}),
    ("/agents/a-1/start", {"launch": "0" * 16, "memory_mb": 1024, "cpus": 1, "folders": {}, "image": IMAGE, "shares": {"x": {"kind": "nfs", "host": "h", "path": "/x", "version": "4", "o": "bind"}}}),
    ("/shares/try", {"kind": "nfs", "host": "h", "path": "/x", "version": "4", "o": "bind"}),
    ("/agents/a-1/start", {"launch": "0" * 16, "memory_mb": 1024, "cpus": 1, "folders": {}, "image": IMAGE, "shares": {"x": {"kind": "smb", "host": "h", "path": "x", "user": "u", "domain": "", "password": "p,uid=0"}}}),
    ("/shares/try", {"kind": "smb", "host": "h", "path": "x", "user": "u", "domain": "", "password": "p,uid=0"}),
    ("/agents/a-1/start", {"launch": "0" * 16, "memory_mb": 1024, "cpus": 1, "folders": {}, "image": IMAGE, "shares": {"x": {"kind": "nfs", "host": "h", "path": "/x", "version": "4,sec=none"}}}),
    ("/shares/try", {"kind": "nfs", "host": "h", "path": "/x", "version": "4,sec=none"}),
    ("/agents/a-1/start", {}),
    ("/agents/..%2fetc/stop", None),
    ("/agents/A_B/kill", None),
    ("/agents/a-1/exec", None),
])
def test_the_launcher_refuses(plane, path, body):
    reply = TestClient(create_launcher(plane.driver)).post(path, json=body)
    assert reply.status_code in (400, 404)
    assert plane.driver.done == []


def test_set_up(tmp_path):
    from cryptography.fernet import Fernet

    key, secret = tmp_path / "key", tmp_path / "secret"
    key.write_bytes(Fernet.generate_key())
    secret.write_text("s\n")
    good = {"VAULT_URL": "http://vault:8200", "VAULT_PASSWORD_FILE": str(secret),
            "PUBLIC_URL": "https://m.example.com/", "MASTER_KEY_FILE": str(key),
            "KEYCLOAK_CLIENT_SECRET_FILE": str(secret), "KEYCLOAK_URL": "http://keycloak:8080/keycloak"}
    found = load_settings(good)
    assert found.secure and found.client_secret == "s" and found.public_url == "https://m.example.com"
    assert "client_secret" not in repr(found) and "vault" not in repr(found)
    assert found.issuer == "https://m.example.com/keycloak/realms/search-monkey"
    assert load_settings(good | {"KEYCLOAK_URL": ""}).issuer == ""
    assert found.agent_subnets is None and str(load_settings(good | {"AGENT_SUBNETS": "10.5.0.0/16"}).agent_subnets) == "10.5.0.0/16"
    for change in ({"AGENT_SUBNETS": "10.5.0.1/16"}, {"PUBLIC_URL": "http://m.example.com"}, {"PUBLIC_URL": "https://m.example.com/x"},
                   {"MASTER_KEY_FILE": ""}, {"OIDC_ISSUER": "https://id.example.com"},
                   {"KEYCLOAK_CLIENT_SECRET_FILE": ""}, {"MASTER_KEY_FILE": str(tmp_path / "none")},
                   {"KEYCLOAK_URL": "keycloak:8080"}, {"VAULT_URL": ""}, {"VAULT_PASSWORD_FILE": ""}):
        with pytest.raises(SetupError):
            load_settings(good | change)


def test_the_page_is_not_for_agents(plane):
    import ipaddress

    app = control.only_people(plane.app, ipaddress.ip_network("10.222.0.0/16"))
    assert [TestClient(app, base_url=URL, client=(address, 1)).get("/health").status_code for address in ("172.18.0.2", "10.222.3.4", "127.0.0.1")] == [200, 403, 200]
    assert control.only_people(plane.app, None) is plane.app


def test_one_agent_cannot_use_up_the_gateway(tmp_path, monkeypatch):
    import asyncio

    from search_monkey.control import gateway as module

    monkeypatch.setattr(module, "MAX_CALLS", 2)

    async def slow(request):
        await asyncio.sleep(0.3)
        return httpx.Response(200, json={})

    plane = Plane(tmp_path, upstream=slow)
    secret = plane.run(plane.create())
    app = create_gateway(plane.settings, plane.db, plane.supervisor, plane.http)

    async def many():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://control") as client:
            def ask():
                return client.post("/llm/main/api/chat", json={"model": "m"}, headers={"Authorization": f"Bearer {secret}"})
            first = [r.status_code for r in await asyncio.gather(*(ask() for _ in range(3)))]
            return sorted(first), (await ask()).status_code

    assert asyncio.run(many()) == ([200, 200, 429], 200)


def test_the_menu_shows_a_page_to_those_who_may_open_it():
    static = Path(control.__file__).parent / "static"
    menu = (static / "index.html").read_text().partition('<nav id="nav"')[2].partition("</nav>")[0]
    needs = dict(re.findall(r'"?([\w-]+)"?: "(\w+)"', re.search(r"const NEEDS = \{(.*?)\};", (static / "control.js").read_text(), re.S)[1]))
    links = [(re.search(r'data-view="([\w-]+)"', link)[1], re.search(r'data-role="(\w+)"', link)) for link in re.findall(r"<a [^>]*>", menu)]
    assert len(links) == 12
    for page, role in links:
        assert (role and role[1]) == needs.get(page), page


def test_a_missing_search_model_can_be_downloaded(tmp_path):
    there = ["qwen3:8b"]

    def ollama(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": name} for name in there]})
        there.append(json.loads(request.content)["model"] + ":latest")
        lines = [{"digest": "a", "total": 10, "completed": 4}, {"status": "success"}]
        return httpx.Response(200, text="".join(json.dumps(line) + "\n" for line in lines))

    plane = Plane(tmp_path, upstream=ollama)
    agent_id = plane.create(search="meaning")
    path = f"/api/agents/{agent_id}/search-model"
    with plane.client("operator") as client:  # kept open, so that the download can go on
        before = client.get(path).json()
        assert before["missing"] and before["model"] == "embeddinggemma" and before["download"] is None
        assert client.post(path).status_code == 202
        for _ in range(100):
            after = client.get(path).json()
            if after["download"]["state"] != "running":
                break
            time.sleep(0.05)
        assert after["download"]["state"] == "done" and not after["missing"]
        other = plane.create(name="Words")
        assert client.get(f"/api/agents/{other}/search-model").status_code == 404
