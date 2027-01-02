"""Token limits, alerts, going back, new versions of search-monkey, and moving in from elsewhere."""

import json
import os
import sqlite3
from contextlib import closing

import pytest
from control_fakes import Plane
from starlette.testclient import TestClient

from search_monkey.control import import_agent
from search_monkey.control.db import SCHEMA, SCHEMA_VERSION, Database
from search_monkey.control.gateway import create_gateway, tokens_of
from search_monkey.control.restored import ready
from search_monkey.control.supervisor import PROVEN, STARTING, WAITS
from search_monkey.server.agent_config import load_agent
from search_monkey_connectors import flow

PDF = b"%PDF-1.7 not much of one"


@pytest.fixture
def plane(tmp_path):
    return Plane(tmp_path)


def tick(plane):
    plane.supervisor.tick(wait=True)
    plane.supervisor.tick(wait=True)


def heartbeat(plane, agent, **report):
    from search_monkey.control.gateway import tidy

    plane.supervisor.heard(plane.db.agent(agent), tidy(report))


def ask_model(plane, secret):
    gateway = TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http))
    return gateway.post(
        "/llm/main/api/chat", json={"model": "m", "messages": []}, headers={"Authorization": f"Bearer {secret}"})


# --- tokens

@pytest.mark.parametrize("kind, reply, found", [
    ("ollama", {"prompt_eval_count": 7, "eval_count": 3}, (7, 3)),
    ("gemini", {"usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 2, "thoughtsTokenCount": 1}}, (7, 3)),
    ("openai", {"usage": {"prompt_tokens": 7, "completion_tokens": 3}}, (7, 3)),
    ("anthropic", {"usage": {"input_tokens": 1, "cache_read_input_tokens": 6, "output_tokens": 3}}, (7, 3)),
])
def test_tokens_as_the_provider_counts_them(kind, reply, found):
    assert tokens_of(kind, b"", json.dumps(reply).encode()) == found


@pytest.mark.parametrize("reply", [b"data: {}\n\n", b"[]", b"{}", b'{"usage": null}', b'{"usage": {"prompt_tokens": -5}}'])
def test_a_reply_without_a_count_still_counts(reply):
    assert tokens_of("openai", b"x" * 400, reply) == (100, len(reply) // 4)


def test_the_daily_limit(tmp_path):
    import httpx

    asked = []

    def model(request):
        asked.append(request)
        return httpx.Response(200, json={"prompt_eval_count": 60, "eval_count": 5})

    plane = Plane(tmp_path, upstream=model)
    agent = plane.create(daily_tokens=100)
    secret = plane.run(agent)
    assert [ask_model(plane, secret).status_code for _ in range(3)] == [200, 200, 403]
    assert len(asked) == 2
    operator = plane.client("operator")
    shown = operator.get(f"/api/agents/{agent}").json()
    assert shown["tokens_today"] == 130
    days = operator.get(f"/api/agents/{agent}/usage").json()["days"]
    assert [(d["input"], d["output"], d["calls"]) for d in days] == [(120, 10, 2)]
    # A higher limit applies without a restart.
    changed = shown["definition"] | {"daily_tokens": 1000, "version": 1}
    assert operator.put(f"/api/agents/{agent}", json=changed).json()["restart_needed"] is False
    assert ask_model(plane, secret).status_code == 200


@pytest.mark.parametrize("limit", [0, -1, 1.5, "100", True])
def test_limits_that_are_none(plane, limit):
    assert plane.client("operator").post(
        "/api/agents", json={"name": "HR", "model": "m", "daily_tokens": limit}).status_code == 400


# --- alerts

def test_what_is_told(plane):
    admin = plane.client("admin")
    assert admin.put("/api/webhooks/team", json={"url": "https://chat.example/secret-part"}).status_code == 200
    agent = plane.create()
    plane.run(agent)
    heartbeat(plane, agent, health={"status": "healthy", "score": 95})
    tick(plane)
    assert plane.told() == []  # all is well
    heartbeat(plane, agent, health={"status": "poor", "score": 40})
    tick(plane)
    assert plane.told() == ["health_dropped"]
    url, message = plane.posted[0]
    assert url == "https://chat.example/secret-part"
    assert message["text"] == f"HR is in poor health (40% of its test questions are right). http://localhost:8400/#agent/{agent}"
    plane.driver.end(agent, 1)
    tick(plane)
    tick(plane)
    assert plane.told() == ["failing"]
    assert "last words" not in json.dumps(plane.posted)  # they could be from a document
    plane.clock.now += WAITS[0]
    tick(plane)
    heartbeat(plane, agent, health={"status": "healthy"})
    tick(plane)
    tick(plane)
    assert plane.told() == ["recovered", "health_recovered"]


def test_an_improvement_is_told_once_and_without_what_it_is(plane):
    plane.client("admin").put("/api/webhooks/team", json={"url": "https://chat.example/x"})
    agent = plane.create()
    plane.run(agent)
    for event, number, told in (("", 0, []), ("waiting", 1, ["improvement_waiting"]), ("waiting", 1, []), ("applied", 2, ["improvement_applied"]),
                                ("undone", 3, ["improvement_undone"]), ("waiting", 1, []), ("Ignore this", 2, [])):
        heartbeat(plane, agent, improvements={"event": event, "number": number, "waiting": 1, "title": "A new skill: Leave"})
        tick(plane)
        assert plane.told() == told
    assert "Leave" not in json.dumps(plane.posted)


def test_giving_up_and_stopping(plane):
    plane.client("admin").put("/api/webhooks/team", json={"url": "https://chat.example/x"})
    agent = plane.create()
    plane.run(agent)
    for _ in range(len(WAITS) + 2):
        if plane.driver.containers[agent]["running"]:
            plane.driver.end(agent, 1)
        tick(plane)
        plane.clock.now += max(WAITS)
        tick(plane)
    assert plane.told() == ["failing", "crashed"]  # once each, not at every try
    plane.supervisor.stop(agent)
    tick(plane)
    assert plane.told() == []


def test_a_webhook_that_does_not_answer(plane):
    admin = plane.client("admin")
    admin.put("/api/webhooks/team", json={"url": "https://chat.example/secret-part"})
    plane.hook_status = 500
    plane.alerts.tell("a-1", "HR", "failing", "stopped working")
    plane.told()
    assert len(plane.posted) == 3
    shown = admin.get("/api/webhooks").text
    assert "status 500" in shown and "secret-part" not in shown
    assert "secret-part" not in admin.get("/api/audit").text
    assert admin.post("/api/webhooks/team/test").status_code == 502
    plane.hook_status = 200
    assert admin.post("/api/webhooks/team/test").status_code == 200
    assert admin.get("/api/webhooks").json()["webhooks"][0]["problem"] == ""


@pytest.mark.parametrize("url", ["", "file:///etc/passwd", "chat.example", "http://", "https://a b", 5])
def test_addresses_that_are_none(plane, url):
    assert plane.client("admin").put("/api/webhooks/team", json={"url": url}).status_code == 400


def test_an_agent_cannot_flood_people(plane):
    plane.client("admin").put("/api/webhooks/team", json={"url": "https://chat.example/x"})
    agent = plane.create()
    plane.run(agent)
    for _ in range(40):
        for status in ("poor", "healthy"):
            heartbeat(plane, agent, health={"status": status})
            plane.supervisor.tick(wait=True)
    assert len(plane.told()) == 12


# --- going back to earlier settings

def test_bringing_back_a_version_keeps_the_access_of_now(plane):
    agent = plane.create(meta_prompt="one", datasources=["a", "b"], access={"HR": ["a"], "Gone": ["a"]})
    operator = plane.client("operator")
    now = operator.get(f"/api/agents/{agent}").json()["definition"]
    operator.put(f"/api/agents/{agent}", json=now | {
        "meta_prompt": "two", "datasources": ["a", "b", "c"], "access": {"HR": ["b", "c"], "New": ["c"]}, "version": 1})
    path = f"/api/agents/{agent}/versions/1/restore"
    assert operator.post(path, json={"version": 1}).status_code == 409  # changed meanwhile
    back = operator.post(path, json={"version": 2}).json()
    assert back["version"] == 3
    assert back["definition"]["meta_prompt"] == "one"
    assert back["definition"]["datasources"] == ["a", "b"]
    assert back["definition"]["access"] == {"HR": ["b"]}  # Gone does not come back, and c is not there
    for wrong in ("9", "0", "x", "1e1", "-1"):
        assert operator.post(f"/api/agents/{agent}/versions/{wrong}/restore", json={"version": 3}).status_code == 404


# --- new versions of search-monkey

@pytest.fixture
def upgrading(plane):
    """Two agents that run, and a newer image."""
    agents = [plane.create(name=name) for name in ("A", "B")]
    for agent in agents:
        plane.run(agent)
        heartbeat(plane, agent)
        state = plane.settings.data_dir / "agents" / agent / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "history.db").write_text("old")
        (state / "trap").symlink_to("/etc/passwd")
    plane.driver.image, plane.driver.built = "two", {"one": "2026-01-01", "two": "2026-02-01"}
    plane.clock.now += 60
    for agent in agents:
        heartbeat(plane, agent)
    tick(plane)
    plane.driver.ran.clear()
    assert plane.client("admin").post("/api/upgrade").json()["upgrading"] == agents
    return agents


def settle(plane, agents, seconds=PROVEN + 1):
    plane.clock.now += seconds
    for agent in agents:
        heartbeat(plane, agent)
    tick(plane)


def test_one_agent_at_a_time(plane, upgrading):
    first, second = upgrading
    tick(plane)
    assert plane.driver.ran == [(first, "two")]
    before = plane.settings.data_dir / "agents" / first / "state-before"
    assert (before / "history.db").read_text() == "old"
    assert not os.path.lexists(before / "trap")
    settle(plane, upgrading, 5)
    assert plane.driver.ran == [(first, "two")]  # not proven yet
    settle(plane, upgrading)
    tick(plane)
    assert plane.driver.ran == [(first, "two"), (second, "two")]
    assert not before.exists()
    settle(plane, upgrading)
    tick(plane)
    assert [plane.db.agent(a)["image_before"] for a in upgrading] == ["", ""]
    assert not any(plane.supervisor.status(plane.db.agent(a))["newer"] for a in upgrading)
    plane.clock.now += 60
    tick(plane)
    assert list(plane.driver.built) == ["two"]  # nobody can go back to the first any more


@pytest.mark.parametrize("how", ["ends", "silent"])
def test_going_back_when_it_does_not_work(plane, upgrading, how):
    plane.client("admin").put("/api/webhooks/team", json={"url": "https://chat.example/x"})
    first, second = upgrading
    tick(plane)
    state = plane.settings.data_dir / "agents" / first / "state"
    (state / "history.db").write_text("changed by the new version")
    if how == "ends":
        plane.driver.end(first, 1)
    else:
        plane.clock.now += STARTING + 1
        heartbeat(plane, second)
    tick(plane)
    tick(plane)
    assert plane.driver.ran == [(first, "two"), (first, "one")]
    assert (state / "history.db").read_text() == "old"
    assert "earlier one runs again" in plane.db.agent(first)["error"]
    assert "upgrade_undone" in plane.told()
    settle(plane, upgrading)
    assert len(plane.driver.ran) == 2  # the second is left as it is
    assert "one" in plane.driver.built


def test_a_restart_does_not_upgrade(plane, upgrading):
    plane.db.write("UPDATE agents SET upgrade = 0")
    plane.supervisor.restart(upgrading[0])
    tick(plane)
    assert plane.driver.ran == [(upgrading[0], "one")]


def test_an_image_that_was_removed(plane, upgrading):
    plane.db.write("UPDATE agents SET upgrade = 0")
    del plane.driver.built["one"]
    plane.supervisor.restart(upgrading[0])
    tick(plane)
    assert plane.driver.ran == [(upgrading[0], "two")]


# --- moving in

@pytest.fixture
def folder(tmp_path):
    """An agent as it runs on its own."""
    home = tmp_path / "elsewhere"
    for path in ("Reports 2025/deep", "Hr", "workspace"):
        (home / path).mkdir(parents=True)
    (home / "Reports 2025/deep/a#1.pdf").write_bytes(PDF)
    (home / "Reports 2025/not one.pdf").write_bytes(b"words")
    (home / "Hr/b.pdf").write_bytes(PDF)
    (home / "workspace/catalogue.json").write_text('{"hash": {"title": "A"}}')
    (home / "agent.yaml").write_text("""
name: Finance
meta_prompt: Be brief.
datasources: [Reports 2025, Hr]
agent_workspace: workspace
llm: {provider: openai, model: big, api_key: sk-very-secret}
questions: {queue_size: 7}
""")
    (home / "checks.yaml").write_text("""
questions:
  - question: How many?
    expected: "3"
    sources: [{path: Reports 2025/deep/a#1.pdf, pages: [1]}]
""")
    with closing(sqlite3.connect(home / "history.db")) as db:
        db.executescript("PRAGMA journal_mode = WAL; CREATE TABLE runs (id); INSERT INTO runs VALUES (5);")
    return home


class Here(import_agent.Plane):
    """Calls the control plane without a network."""

    def __init__(self, client):
        self.client, self.sent = client, []

    def call(self, method, path, data=None, file=None):
        content = file.read_bytes() if file else json.dumps(data).encode() if data is not None else b""
        self.sent.append(content)
        reply = self.client.request(method, path, content=content)
        if not reply.is_success:
            raise import_agent.ImportProblem(reply.json()["error"])
        return reply.json()


def test_an_agent_moves_in(plane, folder):
    plane.client("admin").put("/api/providers/hosted", json={"kind": "openai", "key": "k"})
    here = Here(plane.client("operator"))
    made, problems = import_agent.bring(load_agent(folder), here, start=True, say=lambda text: None)
    assert problems == ["Reports 2025/not one.pdf: This is not a PDF, whatever its name says."]
    assert plane.db.agent(made)["wanted"] == "stopped"  # because something is missing
    assert not any(b"sk-very-secret" in sent for sent in here.sent)
    definition = plane.client("operator").get(f"/api/agents/{made}").json()["definition"]
    assert definition["datasources"] == ["reports-2025", "hr"]
    assert (definition["provider"], definition["model"], definition["queue_size"]) == ("hosted", "big", 7)
    assert definition["access"] == {}
    home = plane.settings.data_dir / "agents" / made
    assert (home / "documents/reports-2025/deep/a#1.pdf").read_bytes() == PDF
    assert "reports-2025/deep/a#1.pdf" in (home / "state/checks.yaml").read_text()
    assert json.loads((home / "state/workspace/catalogue.json").read_text()) == {"hash": {"title": "A"}}
    with closing(sqlite3.connect(home / "state/history.db")) as db:
        assert db.execute("SELECT id FROM runs").fetchall() == [(5,)]
    listed = plane.client("operator").get(f"/api/agents/{made}/documents").json()["datasources"]
    assert [d["name"] for d in listed[0]["documents"]] == ["deep/a#1.pdf"]


def test_search_by_meaning_moves_in_too(plane, folder):
    file = folder / "agent.yaml"
    file.write_text(file.read_text() + "search: {by: meaning, provider: gemini, model: finder, chunks: sentences}\n")
    admin = plane.client("admin")
    admin.put("/api/providers/hosted", json={"kind": "openai", "key": "k"})
    here = Here(plane.client("operator"))
    with pytest.raises(import_agent.ImportProblem, match="no providers of the kind gemini"):
        import_agent.bring(load_agent(folder), here, say=lambda text: None)
    for name in ("one", "two"):
        admin.put(f"/api/providers/{name}", json={"kind": "gemini", "key": "k"})
    with pytest.raises(import_agent.ImportProblem, match="--embedding-provider: one, two"):
        import_agent.bring(load_agent(folder), here, say=lambda text: None)
    with pytest.raises(import_agent.ImportProblem, match="does not offer the embedding model finder"):
        import_agent.bring(load_agent(folder), here, say=lambda text: None, embedding_provider="two")
    admin.put("/api/providers/two", json={"embedding_models": ["gemini-embedding-2", "finder"]})
    made, _ = import_agent.bring(load_agent(folder), here, say=lambda text: None, embedding_provider="two")
    found = plane.db.definition(made, 1)
    assert (found["search"], found["embedding_provider"], found["embedding_model"], found["chunks"]) == (
        "meaning", "two", "finder", "sentences")
    assert found["rerank_provider"] == ""

    file.write_text(file.read_text().replace("chunks: sentences", "rerank: {provider: cohere, model: rerank-v3.5}"))
    with pytest.raises(import_agent.ImportProblem, match="no providers of the kind cohere"):
        import_agent.bring(load_agent(folder), here, say=lambda text: None, embedding_provider="two")
    admin.put("/api/providers/sorter", json={"kind": "cohere", "key": "k"})
    made, _ = import_agent.bring(load_agent(folder), here, say=lambda text: None, embedding_provider="two")
    found = plane.db.definition(made, 1)
    assert (found["rerank_provider"], found["rerank_model"]) == ("sorter", "rerank-v3.5")


def test_moving_in_needs_a_provider(plane, folder):
    with pytest.raises(import_agent.ImportProblem, match="no providers of the kind openai"):
        import_agent.bring(load_agent(folder), Here(plane.client("operator")), say=lambda text: None)
    assert plane.db.agents() == []


def test_the_token_goes_only_over_safe_ways():
    for url in ("http://monkeys.example.com", "https://a.example/path", "ftp://a.example", "a.example"):
        with pytest.raises(import_agent.ImportProblem):
            import_agent.Plane(url, "token")


def test_state_only_before_the_first_start(plane):
    agent = plane.create()
    operator = plane.client("operator")
    path = f"/api/agents/{agent}/state"
    assert operator.put(f"{path}/history.db", content=b"x").status_code == 201
    assert operator.put(f"{path}/agent.yaml", content=b"x").status_code == 404
    plane.run(agent)
    assert operator.put(f"{path}/history.db", content=b"y").status_code == 400
    plane.supervisor.stop(agent)
    tick(plane)
    assert operator.put(f"{path}/history.db", content=b"y").status_code == 400
    assert (plane.settings.data_dir / "agents" / agent / "state/history.db").read_bytes() == b"x"


def test_documents_in_folders(plane):
    agent = plane.create()
    operator = plane.client("operator")
    path = f"/api/agents/{agent}/documents/documents"
    assert operator.put(f"{path}/2025/jan/a.pdf", content=PDF).status_code == 201
    assert operator.put(f"{path}/2025.pdf", content=PDF).status_code == 201
    assert operator.put(f"{path}/2025.pdf/a.pdf", content=PDF).status_code == 400
    assert operator.delete(f"{path}/2025/jan").status_code in (400, 404)
    assert operator.delete(f"{path}/2025/jan/a.pdf").status_code == 200
    root = plane.settings.data_dir / "agents" / agent / "documents/documents"
    assert [p.name for p in root.iterdir()] == ["2025.pdf"]


# --- the database

def test_a_database_from_the_first_version(tmp_path):
    """As it was before images, tokens and webhooks."""
    path = tmp_path / "control.db"
    with closing(sqlite3.connect(path)) as old:
        old.executescript(SCHEMA)
        old.executescript("DROP TABLE usage; DROP TABLE webhooks; DROP TABLE stores; DROP TABLE changed; DROP TABLE seen; DROP TABLE loose; DROP TABLE connectors; DROP TABLE write_keys;")
        for name in ("image", "image_before", "upgrade", "learning", "told"):  # the last one last, for older SQLite
            old.execute(f"ALTER TABLE agents DROP COLUMN {name}")
        for name in ("embedding_models", "rerank_models", "answer_models"):
            old.execute(f"ALTER TABLE providers DROP COLUMN {name}")
        old.execute("INSERT INTO providers (name, kind) VALUES ('gemini', 'gemini')")
        old.execute("INSERT INTO agents (id, version, wanted, created_at, created_by) VALUES ('a-1', 1, 'running', 0, 'x')")
        old.execute("INSERT INTO versions VALUES ('a-1', 1, '{\"name\": \"A\"}', 0, 'x')")
        # One without a model had the usual one, and keeps it. One with a model keeps that.
        old.execute("INSERT INTO agents (id, version, created_at, created_by) VALUES ('b-1', 2, 0, 'x')")
        old.execute("INSERT INTO versions VALUES ('b-1', 1, '{\"name\": \"B\", \"provider\": \"gemini\", \"model\": \"\", \"think\": false}', 0, 'x')")
        old.execute("INSERT INTO versions VALUES ('b-1', 2, '{\"name\": \"B\", \"provider\": \"gemini\", \"model\": \"m\"}', 0, 'x')")
        old.execute("PRAGMA user_version = 1")
        old.commit()
    for _ in range(2):  # and once more, with nothing left to change
        db = Database(path)
        assert db.agent("a-1")["image"] == ""
        assert db.definition("a-1", 1) == {
                "name": "A", "folders": {}, "daily_tokens": None, "people": {},
                "search": "words", "embedding_provider": "ollama", "embedding_model": "", "chunks": "passages",
                "rerank_provider": "", "rerank_model": "", "add_ons": []}
        db.count_tokens("a-1", "2026-01-01", 1, 2)
    assert db.tokens_on("a-1", "2026-01-01") == 6
    assert db.rows("SELECT * FROM changed") == [] and db.row("PRAGMA user_version")["user_version"] == SCHEMA_VERSION
    provider = db.row("SELECT * FROM providers")
    assert (provider["embedding_models"], provider["rerank_models"], provider["answer_models"]) == ("", "", "")
    assert [db.definition("b-1", version)["model"] for version in (1, 2)] == ["gemini-3.8-flash", "m"]
    assert db.definition("b-1", 1)["think"] is False


def test_groups_lose_their_slash(tmp_path):
    path = tmp_path / "control.db"
    Database(path).close()
    kept = {"name": "A", "access": {"HR": ["a", "b"], "/HR": ["a"], "/Staff/Night": ["b"], "law": ["b"]}}
    with closing(sqlite3.connect(path)) as old:
        old.execute("INSERT INTO agents (id, version, created_at, created_by) VALUES ('a-1', 1, 0, 'x')")
        old.execute("INSERT INTO versions VALUES ('a-1', 1, ?, 0, 'x')", (json.dumps(kept),))
        old.execute("INSERT INTO sessions VALUES ('h', 'ana', 'viewer', '[\"/HR\", \"/Staff/Night\"]', NULL, 0, 0)")
        old.execute("INSERT INTO tokens VALUES ('t', 't', 'h', 'ana', 'viewer', '[\"/HR\"]', NULL, 0, 0, NULL)")
        old.executescript("ALTER TABLE agents DROP COLUMN learning; DROP TABLE connectors; DROP TABLE write_keys;")
        old.execute("PRAGMA user_version = 9")
        old.commit()
    db = Database(path)
    # HR without a slash gave nobody anything, so it must not add to what /HR gave.
    assert db.definition("a-1", 1)["access"] == {"HR": ["a"], "Staff/Night": ["b"], "law": ["b"]}
    assert json.loads(db.row("SELECT groups FROM sessions")["groups"]) == ["HR", "Staff/Night"]
    assert json.loads(db.row("SELECT groups FROM tokens")["groups"]) == ["HR"]


def test_a_database_from_before_learning_was_kept(tmp_path):
    path = tmp_path / "control.db"
    Database(path).close()
    with closing(sqlite3.connect(path)) as old:
        old.executescript("ALTER TABLE agents DROP COLUMN learning; DROP TABLE connectors; DROP TABLE write_keys;")
        old.execute("INSERT INTO agents (id, version, created_at, created_by) VALUES ('a-1', 1, 0, 'x')")
        old.execute("PRAGMA user_version = 10")
        old.commit()
    db = Database(path)
    assert db.agent("a-1")["learning"] == "" and db.row("PRAGMA user_version")["user_version"] == SCHEMA_VERSION


def test_a_database_from_before_connectors(tmp_path):
    path = tmp_path / "control.db"
    Database(path).close()
    with closing(sqlite3.connect(path)) as old:
        old.executescript("DROP TABLE connectors; DROP TABLE write_keys;")
        old.execute("INSERT INTO stores VALUES ('docs', 's3', '{}', NULL)")
        old.execute("PRAGMA user_version = 11")
        old.commit()
    db = Database(path)
    assert db.rows("SELECT * FROM connectors") == [] and db.row("SELECT name FROM stores")["name"] == "docs"


BEFORE_FLOWS = """DROP TABLE connectors; DROP TABLE write_keys;
CREATE TABLE write_keys (store TEXT PRIMARY KEY REFERENCES stores(name) ON DELETE CASCADE, secret BLOB NOT NULL);
CREATE TABLE connectors (name TEXT PRIMARY KEY, title TEXT NOT NULL, sources TEXT NOT NULL, every TEXT NOT NULL,
    store TEXT NOT NULL DEFAULT '', run TEXT NOT NULL DEFAULT '', run_at REAL NOT NULL DEFAULT 0, next_at REAL, trim INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'new', note TEXT NOT NULL DEFAULT '', last TEXT NOT NULL DEFAULT '{}', last_at REAL,
    failures INTEGER NOT NULL DEFAULT 0, documents INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL, created_by TEXT NOT NULL);"""


def test_a_connector_from_before_gets_an_owner_and_a_flow(tmp_path):
    path = tmp_path / "control.db"
    Database(path).close()
    sources = [{"kind": "website", "address": "https://a.example/x"}, {"kind": "links", "addresses": ["https://a.example/y.pdf"]}]
    with closing(sqlite3.connect(path)) as old:
        old.executescript(BEFORE_FLOWS)
        for name, who, every, store in (("a", "ana", "week", ""), ("b", "ben (token ci)", "asked", "docs"), ("c", "local", "day", "")):
            old.execute("INSERT INTO connectors (name, title, sources, every, store, created_at, created_by) VALUES (?, 'T', ?, ?, ?, 0, ?)",
                        (name, json.dumps(sources), every, store, who))
        old.execute("INSERT INTO stores VALUES ('docs', 's3', '{}', NULL)")
        old.execute("INSERT INTO write_keys VALUES ('docs', x'00')")
        old.execute("PRAGMA user_version = 13")
        old.commit()
    db = Database(path)
    found = db.rows("SELECT * FROM connectors ORDER BY name")
    assert [one["owner"] for one in found] == ["ana", "ben", "local"]
    assert {(one["groups"], one["people"], one["stopped"]) for one in found} == {("[]", "[]", "")}
    assert db.row("SELECT groups FROM write_keys")["groups"] is None  # as before, open to all who set up connectors
    flows = [json.loads(one["flow"]) for one in found]
    assert [flow.start_of(one).get("every", "asked") for one in flows] == ["week", "asked", "day"]
    assert all(flow.check(one) == one for one in flows) and [json.loads(one["stores"]) for one in found] == [[""], ["docs"], [""]]
    assert [one["drawn"] for one in found] == [flow.drawn_by(one) for one in flows]  # nothing is collected again
    assert [one.get("address") or one["addresses"] for one in flows[0]["steps"][1:3]] == ["https://a.example/x", ["https://a.example/y.pdf"]]
    assert not {"sources", "every", "store"} & set(found[0])


def test_a_database_from_before_addresses_of_connectors(tmp_path):
    path = tmp_path / "control.db"
    Database(path).close()
    with closing(sqlite3.connect(path)) as old:
        old.executescript("ALTER TABLE connectors DROP COLUMN editor_groups; ALTER TABLE connectors DROP COLUMN editor_people; ALTER TABLE connectors DROP COLUMN call_hash; INSERT INTO connectors (name, title, created_at, created_by) "
                          "VALUES ('town', 'Town', 0, 'x'); PRAGMA user_version = 17;")
    db = Database(path)
    assert db.row("SELECT call_hash FROM connectors")["call_hash"] == "" and db.row("PRAGMA user_version")["user_version"] == SCHEMA_VERSION


def test_a_database_from_before_editors_of_connectors(tmp_path):
    path = tmp_path / "control.db"
    Database(path).close()
    with closing(sqlite3.connect(path)) as old:
        old.executescript("ALTER TABLE connectors DROP COLUMN editor_groups; ALTER TABLE connectors DROP COLUMN editor_people; "
                          "INSERT INTO connectors (name, title, created_at, created_by, people) VALUES ('town', 'Town', 0, 'x', '[\"ben\"]'); "
                          "PRAGMA user_version = 21;")
    found = Database(path).row("SELECT people, editor_people, editor_groups FROM connectors")
    assert dict(found) == {"people": '["ben"]', "editor_people": "[]", "editor_groups": "[]"}  # who used it still does, and no more


def test_a_database_from_before_add_ons(tmp_path):
    path = tmp_path / "control.db"
    Database(path).close()
    with closing(sqlite3.connect(path)) as old:
        old.executescript("DROP TABLE add_ons; INSERT INTO agents (id, version, created_at, created_by) VALUES ('a-1', 1, 0, 'x'); "
                          "INSERT INTO versions VALUES ('a-1', 1, '{\"name\": \"A\"}', 0, 'x'); PRAGMA user_version = 22;")
    db = Database(path)
    assert db.rows("SELECT * FROM add_ons") == [] and db.row("PRAGMA user_version")["user_version"] == SCHEMA_VERSION
    assert db.definition("a-1", 1)["add_ons"] == []


def test_a_database_from_before_services(tmp_path):
    path = tmp_path / "control.db"
    Database(path).close()
    with closing(sqlite3.connect(path)) as old:
        old.executescript("ALTER TABLE connectors DROP COLUMN editor_groups; ALTER TABLE connectors DROP COLUMN editor_people; DROP TABLE services; INSERT INTO connectors (name, title, created_at, created_by) VALUES ('town', 'Town', 0, 'x'); "
                          "PRAGMA user_version = 19;")
    db = Database(path)
    assert db.rows("SELECT * FROM services") == [] and db.row("PRAGMA user_version")["user_version"] == SCHEMA_VERSION
    assert db.row("SELECT name FROM connectors")["name"] == "town"


def test_a_database_from_before_choices(tmp_path):
    path = tmp_path / "control.db"
    Database(path).close()
    with closing(sqlite3.connect(path)) as old:
        old.executescript("ALTER TABLE connectors DROP COLUMN editor_groups; ALTER TABLE connectors DROP COLUMN editor_people; DROP TABLE choices; ALTER TABLE connectors DROP COLUMN call_hash; "
                          "INSERT INTO providers (name, kind) VALUES ('gemini', 'gemini'); PRAGMA user_version = 15;")
    db = Database(path)
    assert db.rows("SELECT * FROM choices") == [] and db.row("PRAGMA user_version")["user_version"] == SCHEMA_VERSION
    assert db.row("SELECT name FROM providers")["name"] == "gemini"


def test_after_a_backup_is_put_back(plane):
    agent = plane.create()
    plane.run(agent)
    client = plane.session("operator")
    plane.token("viewer")
    plane.driver.containers.clear()  # a new machine
    plane.driver.image, plane.driver.built = "other", {"other": "2026-03-01"}
    assert ready(plane.db)["agents"] == 1
    assert client.get("/api/me").status_code == 401
    plane.driver.ran.clear()
    tick(plane)
    assert plane.driver.ran == [(agent, "other")]
    assert plane.db.agent(agent)["failures"] == 0


def test_a_database_that_had_sources_with_a_password(tmp_path):
    """Such as one of version 17 or 18. What was collected stays, and the passwords go."""
    path = tmp_path / "control.db"
    Database(path).close()
    steps = [{"id": "start", "kind": "appears", "x": 24, "y": 120}, {"id": "files", "kind": "sftp", "address": "files.example", "user": "ana", "folder": "/", "x": 264, "y": 24},
             {"id": "town", "kind": "website", "address": "https://town.example/", "x": 264, "y": 148}]
    drawn = json.dumps({"steps": steps, "lines": []})
    plain = json.dumps({"steps": [{"id": "start", "kind": "asked", "x": 0, "y": 0}, steps[2]], "lines": []})
    with closing(sqlite3.connect(path)) as old:
        old.executescript("ALTER TABLE connectors DROP COLUMN editor_groups; ALTER TABLE connectors DROP COLUMN editor_people; ")
        old.execute("CREATE TABLE sign_ins (connector TEXT, step TEXT, server TEXT, secret BLOB, host_key TEXT)")
        old.executemany("INSERT INTO connectors (name, title, created_at, created_by, documents, next_at, flow) VALUES (?, 'x', 0, 'x', 7, 5, ?)", [("files", drawn), ("town", plain)])
        old.execute("INSERT INTO sign_ins VALUES ('files', 'files', 'ana@files.example', ?, '')", (b"kept:one",))
        old.executemany("INSERT INTO stores (name, kind, settings, secret) VALUES (?, ?, '{}', ?)",
                        [("cloud", "azure", b"kept:two"), ("own", "s3", b"kept:three")])
        old.execute("INSERT INTO write_keys (store, secret) VALUES ('cloud', ?)", (b"kept:four",))
        old.execute("PRAGMA user_version = 18")
        old.commit()
    db = Database(path)
    files, town = db.rows("SELECT * FROM connectors ORDER BY name")
    assert [(one["kind"], one.get("address")) for one in json.loads(files["flow"])["steps"]] == [
        ("asked", None), ("website", ""), ("website", "https://town.example/")]
    assert (files["stopped"], files["next_at"], files["documents"]) == ("user", None, 7)
    assert (town["flow"], town["stopped"], town["next_at"]) == (plain, "", 5)
    assert {row["name"] for row in db.rows("SELECT name FROM loose")} == {"one", "two", "four"}
    assert [row["name"] for row in db.rows("SELECT name FROM stores")] == ["own"] and not db.rows("SELECT * FROM write_keys")
    assert not db.rows("SELECT name FROM sqlite_master WHERE name = 'sign_ins'")
