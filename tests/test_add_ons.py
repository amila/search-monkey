"""Add-ons: turning them on, signing in there, what an agent may ask of them, and how it answers from them."""

import json
import re
from dataclasses import replace
from urllib.parse import parse_qsl, urlsplit

import httpx2
import pytest
from control_fakes import URL, Plane
from mcp_types import Tool
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.testclient import TestClient

from test_agent import ScriptedLLM, call, say

from search_monkey import add_ons as in_agent
from search_monkey import agent, store
from search_monkey.control import app as control
from search_monkey.control.add_ons import KNOWN, AddOns, described, merged, simple
from search_monkey.control.gateway import create_gateway
from search_monkey.control.passwords import Passwords

WIKI, KEYED, OPEN = "https://wiki.test/mcp", "https://keyed.test/mcp", "https://open.test/mcp"
ITEMS = {name: {"name": name, "title": name.title(), "kind": "Work", "text": "Look up pages.", "address": address, "need": need,
                "site": f"{name}.test", "tried": False, "logo": ""} | more
         for name, address, need, more in (("notion", WIKI, "account", {}), ("github", KEYED, "key", {"header": "Authorization"}),
                                           ("hugging-face", OPEN, "none", {}))}


class Service:
    """A company's MCP server, with its sign-in, as far as these tests need it."""

    def __init__(self):
        self.tools = [
            {"name": "find", "description": "Finds pages.", "annotations": {"readOnlyHint": True},
             "inputSchema": {"type": "object", "properties": {"words": {"type": "string"}}, "required": ["words"]}},
            {"name": "make", "description": "Makes a page.", "annotations": {"readOnlyHint": False}, "inputSchema": {"type": "object"}},
            {"name": "odd", "description": "Says nothing about itself.", "inputSchema": {"type": "object"}},
        ]
        self.tokens, self.made, self.calls, self.seen, self.refuses, self.down = {"good-key"}, 0, [], [], False, False
        self.app = Starlette(routes=[
            Route("/.well-known/oauth-protected-resource/mcp", lambda request: JSONResponse(
                {"resource": WIKI, "authorization_servers": ["https://wiki.test"]})),
            Route("/.well-known/oauth-authorization-server", lambda request: JSONResponse({
                "issuer": "https://wiki.test", "authorization_endpoint": "https://wiki.test/allow", "token_endpoint": "https://wiki.test/token",
                "registration_endpoint": "https://wiki.test/register", "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"]})),
            Route("/register", self.register, methods=["POST"]),
            Route("/token", self.token, methods=["POST"]),
            Route("/mcp", self.mcp, methods=["POST", "GET", "DELETE"]),
        ])

    async def register(self, request):
        return JSONResponse(await request.json() | {"client_id": "us"}, 201)

    async def token(self, request):
        given = dict(parse_qsl((await request.body()).decode()))
        self.seen.append(given)
        if self.refuses:
            return JSONResponse({"error": "invalid_grant"}, 400)
        self.made += 1
        self.tokens = {f"token-{self.made}"}
        return JSONResponse({"access_token": f"token-{self.made}", "token_type": "Bearer", "expires_in": 3600, "refresh_token": "again"})

    async def mcp(self, request):
        if self.down:
            return Response(status_code=500)
        if request.url.hostname != "open.test" and request.headers.get("authorization", "").removeprefix("Bearer ") not in self.tokens:
            return Response(status_code=401, headers={
                "WWW-Authenticate": 'Bearer resource_metadata="https://wiki.test/.well-known/oauth-protected-resource/mcp"'})
        if request.method != "POST":
            return Response(status_code=405)
        asked = await request.json()
        if "id" not in asked:
            return Response(status_code=202)
        done = {"initialize": self.hello, "tools/list": lambda _: {"tools": self.tools}, "tools/call": self.call}.get(asked["method"])
        if done is None:
            return JSONResponse({"jsonrpc": "2.0", "id": asked["id"], "error": {"code": -32601, "message": "No."}})
        return JSONResponse({"jsonrpc": "2.0", "id": asked["id"], "result": done(asked.get("params") or {})})

    @staticmethod
    def hello(params):
        return {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "x", "version": "1"}}

    def call(self, params):
        self.calls.append((params["name"], params.get("arguments")))
        return {"content": [{"type": "text", "text": "Lunch is at noon. https://wiki.test/lunch"}], "isError": "broken" in str(params)}


@pytest.fixture
def service():
    return Service()


@pytest.fixture
def plane(tmp_path, service):
    plane = Plane(tmp_path)
    plane.add_ons = AddOns(Passwords(plane.vault, plane.db, plane.settings.box), plane.db, URL, lambda: httpx2.ASGITransport(service.app), ITEMS)
    plane.app = control.create_app(plane.settings, plane.db, plane.driver, plane.auth, plane.supervisor, plane.http, add_ons=plane.add_ons)
    return plane


def asks(plane, agent_id):
    """A client with the agent's secret, at the port for agents."""
    secret = plane.run(agent_id)
    return TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http, add_ons=plane.add_ons),
                      headers={"Authorization": f"Bearer {secret}"})


def choose(plane, agent_id, *names):
    client = plane.client("operator")
    version = client.get(f"/api/agents/{agent_id}").json()["version"]
    return client.put(f"/api/agents/{agent_id}", json={"version": version, "add_ons": list(names)})


def browser(plane, role="admin"):
    client = plane.session(role)
    client.headers["origin"] = URL
    return client


def signed_in(plane, name="notion"):
    """Goes the whole way that a browser goes."""
    client = browser(plane)
    go = client.post(f"/api/add-ons/{name}/sign-in")
    assert go.status_code == 200, go.text
    asked = dict(parse_qsl(urlsplit(go.json()["go"]).query))
    return client, client.get(f"{urlsplit(asked['redirect_uri']).path}?code=yes&state={asked['state']}", follow_redirects=False)


# --- the list

def test_the_list_says_all_that_is_needed():
    for name, one in KNOWN.items():
        assert re.fullmatch(r"[a-z0-9-]{1,40}", name) and one["address"].startswith("https://"), name
        assert one["need"] in ("none", "key", "account") and one["title"] and one["text"].startswith("Look up ") and one["site"], name
        assert (one["need"] == "key") == ("header" in one and one["key_help"].startswith("https://")), name
    assert len({one["address"] for one in KNOWN.values()}) == len(KNOWN)


# --- turning on

def test_one_that_needs_nothing(plane):
    client = plane.client("admin")
    found = client.put("/api/add-ons/hugging-face", json={})
    assert found.status_code == 200, found.text
    assert {tool["name"]: (tool["changes"], tool["on"]) for tool in found.json()["tools"]} == {
        "find": ("no", True), "make": ("yes", False), "odd": ("unsaid", False)}
    assert "address" not in found.text and "https://open.test" not in client.get("/api/add-ons").text
    assert [one["name"] for one in plane.client("operator").get("/api/add-ons").json()["add_ons"]] == ["hugging-face"]


def test_a_key_is_tried_and_kept_in_the_vault(plane, service):
    client = plane.client("admin")
    assert client.put("/api/add-ons/github", json={}).status_code == 400
    wrong = client.put("/api/add-ons/github", json={"key": "wrong-key"})
    assert wrong.status_code == 502 and "did not accept the key" in wrong.json()["error"] and "wrong-key" not in wrong.text
    assert plane.db.rows("SELECT * FROM add_ons") == [] and not plane.vault.kept
    assert client.put("/api/add-ons/github", json={"key": "good-key"}).status_code == 200
    assert "good-key" in str(plane.vault.kept) and "good-key" not in str(plane.db.rows("SELECT * FROM add_ons"))
    assert "good-key" not in client.get("/api/add-ons").text + client.get("/api/audit").text
    assert client.put("/api/add-ons/github", json={"key": "wrong-key"}).status_code == 502  # the old one stays
    assert client.put("/api/add-ons/github", json={}).status_code == 200
    assert client.delete("/api/add-ons/github").status_code == 200
    assert not plane.vault.kept and client.delete("/api/add-ons/github").status_code == 409


def test_signing_in_there(plane, service):
    client, back = signed_in(plane)
    assert (back.status_code, back.headers["location"]) == (303, "/#addons/notion"), back.text
    assert client.get("/api/add-ons").json()["add_ons"][0]["on"]
    assert "token-1" in str(plane.vault.kept) and "token-1" not in str(plane.db.rows("SELECT * FROM add_ons"))
    assert service.seen[0]["code_verifier"]
    service.tokens.clear()  # it runs out, and is renewed without anyone
    assert client.put("/api/add-ons/notion", json={}).status_code == 200
    assert service.seen[-1]["grant_type"] == "refresh_token" and len(plane.vault.kept) == 1


def test_a_sign_in_that_was_ended_there(plane, service):
    client, _ = signed_in(plane)
    one = plane.create()
    gateway = asks(plane, one)
    choose(plane, one, "notion")
    assert gateway.post("/add-ons/notion/find", json={"words": "x"}).status_code == 200
    service.tokens.clear()
    service.refuses = True
    assert "no longer accepts the sign-in" in gateway.post("/add-ons/notion/find", json={"words": "x"}).json()["error"]
    shown = next(one for one in client.get("/api/add-ons").json()["add_ons"] if one["name"] == "notion")
    assert "sign in again" in shown["problem"] and [who["id"] for who in shown["used_by"]] == [one]


def test_only_the_browser_that_began_can_finish_the_sign_in(plane):
    client = browser(plane)
    asked = dict(parse_qsl(urlsplit(client.post("/api/add-ons/notion/sign-in").json()["go"]).query))
    address = f"{urlsplit(asked['redirect_uri']).path}?code=yes&state={asked['state']}"
    assert plane.client().get(address).status_code == 401
    assert plane.client("admin").post("/api/add-ons/notion/sign-in").status_code == 403  # a token has no browser
    assert plane.client("operator").get(address).status_code == 403
    assert plane.client("admin").get(address).status_code == 502  # another administrator, or the same in another browser
    assert client.get(address.replace(asked["state"], "made-up")).status_code == 502
    assert not plane.add_ons.is_on("notion")
    assert client.get(address, follow_redirects=False).status_code == 303


def test_a_sign_in_needs_https_except_on_this_computer(plane):
    plane.add_ons._public_url = "http://thebox:8400"
    client = browser(plane)
    assert client.get("/api/add-ons").json()["can_sign_in"] is False
    assert "https" in client.post("/api/add-ons/notion/sign-in").json()["error"]


def test_what_is_new_waits_for_a_person(plane, service):
    client = plane.client("admin")
    client.put("/api/add-ons/hugging-face", json={})
    assert client.put("/api/add-ons/hugging-face", json={"tools": ["find", "make"]}).status_code == 400  # it changes things
    assert client.put("/api/add-ons/hugging-face", json={"tools": ["odd"]}).status_code == 200
    service.tools.append({"name": "new", "annotations": {"readOnlyHint": True}, "inputSchema": {"type": "object"}})
    service.tools[2]["annotations"] = {"readOnlyHint": False}
    tools = client.put("/api/add-ons/hugging-face", json={}).json()["tools"]
    assert [tool["name"] for tool in tools if tool["on"]] == []


def test_a_service_that_is_down(plane, service):
    service.down = True
    found = plane.client("admin").put("/api/add-ons/hugging-face", json={})
    assert found.status_code == 502 and "Hugging-Face" in found.json()["error"]


# --- what an agent may ask

def test_an_agent_asks_only_what_was_chosen_for_it(plane, service):
    plane.client("admin").put("/api/add-ons/github", json={"key": "good-key"})
    one = plane.create()
    gateway = asks(plane, one)
    assert gateway.get("/add-ons").json() == {"add_ons": []}
    assert gateway.post("/add-ons/github/find", json={"words": "x"}).status_code == 403
    assert choose(plane, one, "github").status_code == 200
    offered = gateway.get("/add-ons")
    assert [tool["name"] for tool in offered.json()["add_ons"][0]["tools"]] == ["find"] and "good-key" not in offered.text
    found = gateway.post("/add-ons/github/find", json={"words": "lunch"})
    assert found.json() == {"text": "Lunch is at noon. https://wiki.test/lunch", "failed": False}
    assert service.calls == [("find", {"words": "lunch"})]
    for tool in ("make", "odd", "nothing"):
        assert gateway.post(f"/add-ons/github/{tool}", json={}).status_code == 403
    assert gateway.post("/add-ons/github/find", content="[1]").status_code == 400
    assert gateway.post("/add-ons/github/find", content=json.dumps({"words": "x" * 40_000})).status_code == 413
    assert gateway.get("/add-ons", headers={"Authorization": "Bearer nobody"}).status_code == 401
    service.tokens = set()
    assert "did not accept the key" in gateway.post("/add-ons/github/find", json={"words": "x"}).json()["error"]
    assert "did not accept" in plane.add_ons.get("github")["problem"]
    plane.client("admin").delete("/api/add-ons/github")
    assert gateway.post("/add-ons/github/find", json={"words": "x"}).status_code == 403
    assert gateway.get("/add-ons").json() == {"add_ons": []}


def test_choosing_needs_no_restart_and_only_what_there_is(plane):
    one = plane.create()
    asks(plane, one)
    assert choose(plane, one, "made-up").status_code == 400
    changed = choose(plane, one, "github")
    assert changed.status_code == 200 and changed.json()["restart_needed"] is False


# --- what is told to a model

def test_fields_that_every_model_understands():
    given = {"type": "object", "$defs": {"Kind": {"enum": ["a", "b"], "type": "string"}}, "additionalProperties": False, "required": ["kind", "gone"],
             "properties": {"kind": {"$ref": "#/$defs/Kind"}, "most": {"anyOf": [{"type": "integer"}, {"type": "null"}], "description": "How many", "default": 3},
                            "names": {"type": ["array", "null"], "items": {"type": "string", "format": "x"}}, "any": {}}}
    assert simple(given) == {"type": "object", "required": ["kind"], "properties": {
        "kind": {"type": "string", "enum": ["a", "b"]}, "most": {"type": "integer", "description": "How many"},
        "names": {"type": "array", "items": {"type": "string"}}, "any": {"type": "string"}}}
    loop = {"type": "object", "properties": {"in": {"$ref": "#"}}}
    assert len(json.dumps(simple(loop))) < 1000


def test_a_tool_that_says_two_things_changes_things():
    tool = Tool.model_validate({"name": "x", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True, "destructiveHint": True}})
    assert merged([described(tool)], None)[0]["on"] is False
    assert described(Tool.model_validate({"name": "a b", "inputSchema": {"type": "object"}})) is None


# --- in an answer

OFFERED = [{"name": "notion", "title": "Notion", "tools": [
    {"name": "find.pages", "about": "Finds pages.", "fields": {"type": "object", "properties": {"words": {"type": "string"}}}}]}]
LUNCH = {"text": "Lunch is at noon, see https://notion.test/lunch", "failed": False}


def answered(conn, settings, monkeypatch, *replies, found=LUNCH, offered=OFFERED):
    """The answer, and what the model was sent."""
    asked = []
    monkeypatch.setattr(in_agent, "_ask", lambda settings, path="", data=None, timeout=0: asked.append((path, data)) or found)
    store.replace_document(conn, store.Document("policy.pdf", "1", "Policy"), ["Rate is $45."])
    llm = ScriptedLLM(*replies)
    answer = agent.ask(conn, llm, "When is lunch?", settings, add_ons=in_agent.AddOns(settings, offered))
    return answer, llm, asked


def test_an_answer_says_which_add_on_it_is_from(conn, settings, monkeypatch):
    answer, llm, asked = answered(conn, settings, monkeypatch, call("notion__find_pages", words="lunch"),
                                  say("At noon [add-on: notion]. See https://notion.test/lunch and https://evil.test/x."))
    assert asked == [("/notion/find.pages", {"words": "lunch"})]
    assert answer.text == "At noon [Notion]. See https://notion.test/lunch and (address left out)."
    assert (answer.add_ons, answer.flags, answer.citations) == (["Notion"], [], [])
    assert agent.steps(answer.tool_calls, {})[0]["add_on"] == "Notion"
    system = llm.requests[0]["messages"][0]["content"]
    assert agent.ONLY_WITH_ADD_ONS in system and agent.ONLY not in system and "which are called add-ons: Notion" in system
    assert [tool["name"] for tool in llm.requests[0]["tools"]][-1] == "notion__find_pages"


def test_without_add_ons_the_model_hears_nothing_of_them(conn, settings, monkeypatch):
    _, llm, _ = answered(conn, settings, monkeypatch, call("read_pages", doc_id=1, start=1, end=1), say("$45 [doc 1, p. 1]."), offered=[])
    assert "add-on" not in llm.requests[0]["messages"][0]["content"] and len(llm.requests[0]["tools"]) == 3
    assert agent.ONLY in agent.SYSTEM_PROMPT


def test_an_add_on_that_gave_nothing_cannot_be_cited(conn, settings, monkeypatch):
    answer, llm, _ = answered(conn, settings, monkeypatch, call("notion__find_pages", words="lunch"), say("At noon [add-on: Notion]."),
                              say("At noon [add-on: Notion]."), found={"text": "Broken.", "failed": True})
    assert "Error: Notion says: Broken." in llm.requests[1]["messages"][-1]["content"]
    assert "gave you nothing to cite: Notion" in llm.requests[2]["messages"][-1]["content"]
    assert answer.text == "At noon [Notion] (unverified)." and answer.add_ons == [] and "Citation check failed" in answer.flags[0]


def test_tools_leave_room_for_pages(settings):
    many = [{"name": "big", "title": "Big", "tools": [{"name": f"t{i}", "about": "x" * 500, "fields": {"type": "object", "properties": {}}} for i in range(100)]}]
    found = in_agent.AddOns(replace(settings, num_ctx=8192), many)
    assert 0 < len(json.dumps(found.specs)) < 8192 * 2.5 / 5


def test_a_control_plane_without_add_ons(settings):
    assert in_agent.load(settings).specs == []
    assert in_agent.load(replace(settings, add_ons_url="http://127.0.0.1:9/add-ons")).specs == []
