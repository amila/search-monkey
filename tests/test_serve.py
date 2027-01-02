"""The real serve command in its own process, talking to a fake model server."""

import asyncio
import json
import re
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx2
import pytest
from conftest import make_pdf
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from starlette.testclient import TestClient
from test_oidc import issuer, signed  # noqa: F401

from types import SimpleNamespace
from search_monkey import agent as agent_module
from search_monkey import clock, meaning, store, trouble
from search_monkey.config import Settings
from search_monkey.extract import extract
from search_monkey.ingest import ingest
from search_monkey.llm import Reply, ServiceError
from search_monkey.server import app as server_app
from search_monkey.server.access import Access, Audit
from search_monkey.server.agent_config import load_agent
from search_monkey.server.history import History
from search_monkey.server.jobs import NotReady, Questions, QueueFull

LEAVE = "Leave policy. Staff get 23 days of annual leave."


class FakeModel(BaseHTTPRequestHandler):
    """Reads page 1 of document 1, then answers from it. Fails if asked to."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append(body)
        question = body["messages"][1]["content"]
        if "explode" in question:
            self.send_response(400)
            self.end_headers()
            return
        if "You grade an answer" in body["messages"][0]["content"]:
            right = "Expected answer: 23" in question
            message = {"content": json.dumps({"reason": "compared", "correct": right})}
        elif body["messages"][-1]["role"] == "tool":
            message = {"content": "They get 23 days [doc 1, p. 1]."}
        else:
            args = json.dumps({"doc_id": 1, "start": 1, "end": 1})
            call = {"id": "c1", "type": "function", "function": {"name": "read_pages", "arguments": args}}
            message = {"content": None, "tool_calls": [call]}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"choices": [{"message": message}]}).encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def model():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
    server.seen = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


def make_agent(folder, model, extra="", ingest_section="{summaries: false}", sources="[docs]"):
    (folder / "docs").mkdir(parents=True)
    (folder / "docs" / "leave.pdf").write_bytes(make_pdf([[LEAVE]]))
    path = folder / "monkey.yaml"
    path.write_text(
        "description: Knows the leave policy.\nmeta_prompt: Be brief.\n"
        f"datasources: {sources}\n"
        "agent_workspace: out\nllm: {provider: openai, model: fake, base_url: "
        f"'http://127.0.0.1:{model.server_port}/v1'}}\ningest: {ingest_section}\n{extra}"
    )
    # Already ingested, so that the first question need not wait.
    settings = load_agent(path).settings
    conn = store.connect(settings.index_path)
    ingest(conn, settings, extract)
    conn.close()
    return path


@pytest.fixture
def serve(tmp_path):
    running = []

    def start(path):
        # From another directory: nothing may depend on where it is started.
        process = subprocess.Popen(
            [sys.executable, "-m", "search_monkey.cli", "serve", str(path)],
            cwd="/", stderr=subprocess.PIPE, text=True,
        )
        running.append(process)
        info = path.parent / "out" / "server.json"
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and process.poll() is None:
            if info.exists() and (text := info.read_text()):
                url = json.loads(text)["url"]
                context = ssl._create_unverified_context()
                try:
                    urllib.request.urlopen(url + "/health", timeout=2, context=context)
                    return process, url
                except OSError:
                    pass
            time.sleep(0.05)
        process.kill()
        pytest.fail(f"did not start: {process.stderr.read()}")

    yield start
    for process in running:
        process.kill()
        process.wait()


def call(url, data=None, headers=None, context=None):
    body = None if data is None else json.dumps(data).encode()
    request = urllib.request.Request(url, body, headers or {})
    try:
        with urllib.request.urlopen(request, timeout=20, context=context) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


def told_time(zone, offset):
    """What a prompt says of a person's time zone. Windows has no list of them, so there it is the computer's own."""
    return f"({zone}, UTC{offset})" if clock.valid(zone) else clock.NOT_THEIRS


async def use_mcp(url, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    progress = []

    async def on_progress(done, total, message):
        progress.append(message)

    async with httpx2.AsyncClient(headers=headers) as http:
        async with Client(streamable_http_client(url, http_client=http)) as client:
            listed = (await client.list_tools()).tools
            answer = await client.call_tool("ask", {"question": "How much leave?", "time_zone": "Asia/Tokyo"}, progress_callback=on_progress)
            failed = await client.call_tool("ask", {"question": "explode"})
            documents = await client.call_tool("list_documents", {})
    return listed, answer, failed, documents, progress


def test_rest_and_mcp_on_one_port(tmp_path, model, serve):
    path = make_agent(tmp_path, model)
    process, url = serve(path)
    port = int(url.rsplit(":", 1)[1])
    assert url.startswith("http://127.0.0.1:") and port > 8000

    status, answer = call(url + "/api/ask", {"question": "How much leave?"})
    assert status == 200
    assert answer["answer"] == "They get 23 days [leave, p. 1]."
    assert answer["citations"] == [
        {"doc_id": 1, "label": "leave", "page": 1, "verified": True, "place": "p. 1", "address": None,
         "path": "docs/leave.pdf", "link": f"{url}/view?path=docs%2Fleave.pdf&page=1&q={answer['id']}"}
    ]
    assert "Be brief." in model.seen[0]["messages"][0]["content"]

    status, waiting = call(url + "/api/ask?wait=false", {"question": "Again?"})
    assert status == 202
    for _ in range(100):
        status, later = call(f"{url}/api/questions/{waiting['id']}")
        if later["status"] == "done":
            break
        time.sleep(0.05)
    assert later["answer"] == answer["answer"]

    follow = {"question": "And for managers?", "follows": later["id"]}
    model.seen.clear()
    assert call(url + "/api/ask", follow, {"X-Time-Zone": "Asia/Kolkata"})[1]["follows"] == {"id": later["id"], "question": "Again?"}
    assert [m["content"] for m in model.seen[0]["messages"][1:]] == ["Again?", later["answer"], "And for managers?"]
    assert told_time("Asia/Kolkata", "+05:30") in model.seen[0]["messages"][0]["content"]
    for wrong in ("none", 3):
        assert call(url + "/api/ask", follow | {"follows": wrong})[0] == 400

    model.seen.clear()
    listed, reply, failed, documents, progress = asyncio.run(use_mcp(url + "/mcp"))
    assert told_time("Asia/Tokyo", "+09:00") in model.seen[0]["messages"][0]["content"]
    assert f'follows "{reply.structured_content["id"]}"' in reply.content[0].text
    assert "follows" in listed[0].input_schema["properties"] and listed[0].input_schema["required"] == ["question"]
    assert [t.name for t in listed] == ["ask", "list_documents"]
    assert "Knows the leave policy." in listed[0].description
    assert "23 days" in reply.content[0].text and "docs/leave.pdf, p. 1" in reply.content[0].text
    assert f"open: {url}/view?path=docs%2Fleave.pdf&page=1&q=" in reply.content[0].text
    assert reply.structured_content["source"] == "mcp"
    assert failed.is_error and "400" in failed.content[0].text
    assert "leave" in documents.content[0].text
    assert progress

    questions = call(url + "/api/questions")[1]["questions"]
    assert [(q["source"], q["status"]) for q in questions] == [
        ("mcp", "failed"), ("mcp", "done"), ("rest", "done"), ("rest", "done"), ("rest", "done")
    ]
    found = call(url + "/api/questions?q=LEAVE&limit=1&offset=1")[1]
    assert found["total"] == 2 and [q["source"] for q in found["questions"]] == ["rest"]
    assert not (tmp_path / "out/logs/questions.jsonl").exists()  # they are in the history
    assert sys.platform == "win32" or (tmp_path / "monkey.history.db").stat().st_mode & 0o077 == 0  # Windows has no such bits

    assert call(url + "/api/documents")[1]["documents"][0]["path"] == "docs/leave.pdf"
    assert call(url + "/api/agent")[1]["model"] == "fake"
    assert call(url + "/api/questions/none")[0] == 404
    for bad in ({}, {"question": 3}, {"question": " "}, [], {"question": "x" * 5000}, {"question": "x" * 70000}):
        assert call(url + "/api/ask", bad)[0] == 400
    assert call(url + "/api/ask", {"question": "explode"})[0] == 502

    process.terminate()
    ended = process.wait(10)
    if sys.platform != "win32":  # where this ends a program at once, with no time to tidy up
        assert ended == 0
        assert not (tmp_path / "out/server.json").exists()


def test_two_agents_at_once_but_not_one_twice(tmp_path, model, serve):
    first, second = make_agent(tmp_path / "1", model), make_agent(tmp_path / "2", model)
    _, one = serve(first)
    _, two = serve(second)
    assert one != two
    assert call(one + "/health")[0] == call(two + "/health")[0] == 200

    again = subprocess.run(
        [sys.executable, "-m", "search_monkey.cli", "serve", str(first)], capture_output=True, text=True, timeout=20
    )
    assert again.returncode == 2 and "already running" in again.stderr


def test_other_web_sites_are_turned_away(tmp_path, model, serve):
    _, url = serve(make_agent(tmp_path, model))
    for headers in ({"Host": "evil.example"}, {"Origin": "http://evil.example"},
                    {"Origin": "http://localhost:3000"}, {"Origin": "null"}):
        assert call(url + "/api/questions", headers=headers)[0] == 403
        assert call(url + "/mcp", {}, headers=headers)[0] == 403
    assert call(url + "/api/questions", headers={"Origin": url})[0] == 200


def test_token_guards_everything_and_other_hosts_work(tmp_path, model, serve):
    extra = "server: {host: 0.0.0.0, auth_token: letmein}\n"
    _, url = serve(make_agent(tmp_path, model, extra))
    for path in ("/api/questions", "/api/documents", "/api/agent", "/mcp", "/nothing"):
        assert call(url + path)[0] == 401
        assert call(url + path, headers={"Authorization": "Bearer wrong"})[0] == 401
    good = {"Authorization": "Bearer letmein", "Host": "monkey.lan"}
    assert call(url + "/api/questions", headers=good)[0] == 200
    assert "letmein" not in json.dumps(call(url + "/api/agent", headers=good)[1])
    assert "23 days" in asyncio.run(use_mcp(url + "/mcp", "letmein"))[1].content[0].text


def test_one_protocol_only(tmp_path, model, serve):
    _, mcp_only = serve(make_agent(tmp_path / "1", model, "server: {protocols: [mcp]}\n"))
    _, rest_only = serve(make_agent(tmp_path / "2", model, "server: {protocols: [rest]}\n"))
    ask = {"question": "How much leave?"}
    for url, path in ((mcp_only, "/api/ask"), (rest_only, "/mcp")):
        request = urllib.request.Request(url + path, json.dumps(ask).encode())
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=10)
        assert error.value.code == 404
    assert call(rest_only + "/api/ask", ask)[0] == 200


@pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl")
def test_tls(tmp_path, model, serve):
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost",
         "-keyout", tmp_path / "k.pem", "-out", tmp_path / "c.pem"], check=True, capture_output=True,
    )
    path = make_agent(tmp_path, model, "server: {tls: {cert: c.pem, key: k.pem}}\n")
    _, url = serve(path)
    assert url.startswith("https://")
    context = ssl._create_unverified_context()
    assert call(url + "/api/ask", {"question": "How much leave?"}, context=context)[0] == 200


def test_ports():
    with server_app.open_socket("127.0.0.1", None) as first:
        port = first.getsockname()[1]
        assert 8000 < port
        with server_app.open_socket("127.0.0.1", None, start=port) as second:
            assert second.getsockname()[1] > port  # taken, so it went up
        with pytest.raises(server_app.PortBusy, match=str(port)):
            server_app.open_socket("127.0.0.1", port)
    server_app.open_socket("127.0.0.1", port).close()


def test_a_port_taken_on_all_addresses_is_not_shared():
    with socket.socket() as other:
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("0.0.0.0", 0))
        other.listen()
        port = other.getsockname()[1]
        with server_app.open_socket("127.0.0.1", None, start=port) as mine:
            assert mine.getsockname()[1] != port
        with pytest.raises(server_app.PortBusy):
            server_app.open_socket("127.0.0.1", port)


class SlowModel:
    model = "slow"

    def __init__(self):
        self.go = threading.Event()

    def chat(self, messages, tools=None, schema=None):
        self.go.wait(10)
        return Reply("Not found.")


@pytest.fixture
def queue_settings(tmp_path):
    return Settings(tmp_path, tmp_path / "m", str(tmp_path / "index"), log_path=tmp_path / "q.jsonl")


def test_queue_is_bounded_and_needs_documents(queue_settings, tmp_path):
    slow = SlowModel()
    questions = Questions(queue_settings, slow, History(tmp_path / "h.db"), concurrent=1, queue_size=1)
    with pytest.raises(NotReady):
        questions.submit("q", "rest")
    conn = store.connect(queue_settings.index_path)
    store.replace_document(conn, store.Document("a.pdf", "1", "a"), [LEAVE])

    first = questions.submit("one", "rest")
    while first.status == "queued":
        time.sleep(0.01)
    second = questions.submit("two", "mcp")
    with pytest.raises(QueueFull):
        questions.submit("three", "rest")
    assert [q["status"] for q in questions.find()[0]] == ["queued", "running"]
    assert questions.load() == {"running": 1, "waiting": 1}
    slow.go.set()
    assert second.finished.wait(10) and second.status == "done"


def test_questions_run_side_by_side_with_no_queue(queue_settings, tmp_path):
    conn = store.connect(queue_settings.index_path)
    store.replace_document(conn, store.Document("a.pdf", "1", "a"), [LEAVE])
    slow = SlowModel()
    questions = Questions(queue_settings, slow, History(tmp_path / "h.db"), concurrent=3, queue_size=0)

    jobs = [questions.submit(f"q{n}", "rest") for n in range(3)]
    deadline = time.monotonic() + 10
    while [j.status for j in jobs] != ["running"] * 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert [j.status for j in jobs] == ["running"] * 3
    with pytest.raises(QueueFull):
        questions.submit("one too many", "rest")
    slow.go.set()
    assert all(j.finished.wait(10) and j.status == "done" for j in jobs)
    assert questions.submit("room again", "rest").finished.wait(10)
    assert questions.find()[1] == 4 and not questions.busy()
    assert questions.find("q", limit=2)[1] == 3


def test_a_question_keeps_its_view_of_the_index(queue_settings):
    path = queue_settings.index_path
    writer = store.connect(path)
    store.replace_document(writer, store.Document("a.pdf", "1", "a"), ["old text"])
    reader = store.snapshot(path)
    store.delete_document(writer, "a.pdf")
    store.replace_document(writer, store.Document("b.pdf", "2", "b"), ["new text"])  # reuses id 1

    assert store.page_range(reader, 1, 1, 1)[0]["content"] == "old text"
    assert agent_module.tools.list_docs(reader)[0]["path"] == "a.pdf"


def test_prompts_from_the_page(tmp_path, model, serve):
    _, url = serve(make_agent(tmp_path, model, "server: {protocols: [mcp], auth_token: letmein}\n"))
    token = {"Authorization": "Bearer letmein"}
    prompt = {"question": "How much leave?"}
    assert call(url + "/api/questions", prompt)[0] == 401
    assert call(url + "/api/questions", prompt, headers=token | {"Origin": "http://evil.example"})[0] == 403
    assert call(url + "/api/questions", {"question": " "}, headers=token)[0] == 400
    status, job = call(url + "/api/questions", prompt, headers=token)
    assert status == 202 and job["source"] == "web"
    for _ in range(100):
        listed = call(url + "/api/questions", headers=token)[1]["questions"]
        if listed[0]["finished_at"]:
            break
        time.sleep(0.05)
    assert [(q["id"], q["status"]) for q in listed] == [(job["id"], "done")]


CHECKS = """
questions:
  - {question: "How much leave?", expected: 23 days}
  - {question: "How much sick leave?", expected: Ten weeks}
"""


def change(url, data, method="PUT"):
    request = urllib.request.Request(url, json.dumps(data).encode(), method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


def test_checks_and_what_users_are_told(tmp_path, model, serve):
    path = make_agent(tmp_path, model)
    (tmp_path / "monkey.checks.yaml").write_text(CHECKS)
    _, url = serve(path)
    ask = {"question": "How much leave?"}
    assert call(url + "/api/checks")[1]["health"]["status"] == "unknown"
    assert "health" not in call(url + "/api/ask", ask)[1]

    assert call(url + "/api/checks/run", {})[0] == 202
    for _ in range(200):
        state = call(url + "/api/checks")[1]
        if state["runs"] and state["runs"][0]["outcome"] == "finished":
            break
        time.sleep(0.05)
    assert state["health"]["status"] == "poor" and state["health"]["score"] == 50
    run = call(f"{url}/api/checks/runs/{state['runs'][0]['id']}")[1]
    assert [r["correct"] for r in run["results"]] == [True, False]
    assert call(url + "/api/checks/runs/nothing")[0] == 404
    assert call(url + "/api/checks/try", {"model": "fake"})[0] == 400
    assert call(url + "/api/checks/try/stop", {})[0] == 409
    asked = call(f"{url}/api/checks/questions/{run['results'][0]['id']}")[1]
    assert asked["total"] == 1 and asked["results"][0]["run"]["id"] == run["id"]
    assert call(url + "/api/checks/questions/nothing")[0] == 404
    both = call(f"{url}/api/checks/compare?before={run['id']}&after={run['id']}")[1]
    assert both["questions"] and both["setup"]["settings"] == [] and both["worse"] == 0
    assert call(url + "/api/checks/compare")[0] == 404


    answer = call(url + "/api/ask", ask)[1]
    assert answer["health"]["status"] == "poor" and answer["answer"] == "They get 23 days [leave, p. 1]."
    assert call(f"{url}/api/questions/{answer['id']}")[1]["health"]["score"] == 50
    assert call(url + "/api/agent")[1]["health"]["status"] == "poor"
    assert "health" not in call(url + "/api/ask", {"question": "explode"})[1]
    reply = asyncio.run(use_mcp(url + "/mcp"))[1]
    assert "NOTE: This agent's health is poor: 1 of 2" in reply.content[0].text
    assert reply.structured_content["health"]["status"] == "poor"

    asked = [q["question"] for q in call(url + "/api/questions")[1]["questions"]]
    assert "How much sick leave?" not in asked

    one = f"{url}/api/checks/runs/{run['id']}"
    assert change(one, {"name": "first", "note": ""})[0] == 200
    assert call(url + "/api/checks/runs")[1]["runs"][0]["name"] == "first"
    assert change(one, {"name": "first"})[0] == 400
    assert change(url + "/api/checks/runs/nothing", {"name": "", "note": ""})[0] == 404

    status, saved = change(url + "/api/checks", {"version": state["version"], "tell_users": "never"})
    assert status == 200 and saved["tell_users"] == "never" and len(saved["questions"]) == 2
    status, daily = change(url + "/api/checks", {"version": saved["version"], "every": "day", "only_after_changes": True})
    assert status == 200 and daily["every"] == "day" and daily["only_after_changes"] and daily["next_run_at"]
    assert change(url + "/api/checks", {"version": daily["version"], "every": "often"})[0] == 400
    status, saved = change(url + "/api/checks", {"version": daily["version"], "every": "off", "only_after_changes": False})
    assert status == 200 and saved["next_run_at"] is None
    assert "health" not in call(url + "/api/ask", ask)[1]
    assert "health" not in call(url + "/api/agent")[1]
    assert "NOTE" not in asyncio.run(use_mcp(url + "/mcp"))[1].content[0].text
    assert change(url + "/api/checks", {"version": state["version"], "tell_users": "always"})[0] == 409
    for bad in ({"tell_users": "never"}, {"version": saved["version"]}, [],
                {"version": saved["version"], "healthy": 1},
                {"version": saved["version"], "questions": [{"question": "q"}]},
                {"version": saved["version"], "questions": "x" * 1100000}):
        assert change(url + "/api/checks", bad)[0] == 400
    many = [{"question": f"q{n} " + "x" * 1000, "expected": "a"} for n in range(100)]
    assert change(url + "/api/checks", {"version": saved["version"], "questions": many})[0] == 200


def test_checks_can_be_closed_to_changes(tmp_path, model, serve):
    _, url = serve(make_agent(tmp_path, model, "server: {page_edits: false}\n"))
    state = call(url + "/api/checks")[1]
    assert state["editable"] is False
    assert change(url + "/api/checks", {"version": "", "tell_users": "never"})[0] == 403
    assert change(url + "/api/checks/runs/x", {"name": "", "note": ""})[0] == 403
    assert call(url + "/api/checks/try", {"model": "m", "meta_prompt": ""})[0] == 403
    assert call(url + "/api/checks/try/stop", {})[0] == 403
    assert call(url + "/api/checks/run", {})[0] == 409  # no questions
    assert call(url + "/api/improvements")[1]["editable"] is False
    for action in ("", "/stop", "/gaps", "/x"):
        assert call(url + "/api/improvements" + action, {})[0] == 403


def test_improving_over_http(tmp_path, model, serve):
    path = make_agent(tmp_path, model)
    # What was applied before a restart is in force again.
    history = History(load_agent(path).history_path)
    history.set_fact("tuned", {"search": "words", "finding": {"results": 20, "widen": ""},
                               "previous": {"results": 0, "widen": "fill"}, "at": "2026-12-28T00:00:00+00:00"})
    history.close()
    _, url = serve(path)
    at = url + "/api/improvements"
    status, state = call(at)
    assert status == 200 and "20 pages" in state["search"] and state["missing"] == "questions" and state["mode"] == "off"
    status, refused = call(at, {})
    assert status == 409 and "at least 20 test questions" in refused["error"]
    assert change(at, {"mode": "self"})[0] == 409 and change(at, {"mode": "on"})[0] == 400 and change(at, {"mode": "off"})[0] == 202
    assert call(at + "/log")[1] == {"started_at": None, "entries": [], "total": 0}
    one = state["past"][0]
    assert one["can_undo"] and call(f"{at}/{one['id']}")[1]["log"] == [] and call(at + "/none")[0] == 404
    assert call(f"{at}/{one['id']}", {"decision": "other"})[0] == 400 and call(f"{at}/{one['id']}", {"decision": "apply"})[0] == 409
    status, state = call(f"{at}/{one['id']}", {"decision": "undo"})
    assert status == 202 and "20 pages" not in state["search"] and state["past"][0]["status"] == "undone"
    assert "Went back" in call(at + "/log")[1]["entries"][0]["text"] and call(at + "/log?after=1")[1]["entries"] == []
    assert call(f"{at}/{one['id']}", {"decision": "undo"})[0] == 409 and call(at + "/past")[1]["total"] == 1
    assert call(at + "/gaps", {"questions": [1]})[0] == 400 and call(at + "/gaps", {"questions": ["a"]})[0] == 202


def test_a_wrong_checks_file_stops_the_start(tmp_path, model):
    path = make_agent(tmp_path, model)
    (tmp_path / "monkey.checks.yaml").write_text("healthy: lots")
    done = subprocess.run(
        [sys.executable, "-m", "search_monkey.cli", "serve", str(path)], capture_output=True, text=True, timeout=20
    )
    assert done.returncode == 2 and "healthy must be a number" in done.stderr


def test_the_pages_define_nothing_twice():
    """Of two functions with one name the last wins, of two elements with one id the first. Both the agent's page and the control plane's."""
    package = Path(server_app.__file__).parents[1]
    for folder, script in (("server", "app.js"), ("control", "control.js")):
        page = (package / folder / "static" / "index.html").read_text()
        code = (package / folder / "static" / script).read_text()
        names = re.findall(r"^(?:async )?(?:function|const|let) (\w+)", code, re.M)
        assert sorted(names) == sorted(set(names))
        ids = re.findall(r'\sid="([^"]+)"', page)
        assert sorted(ids) == sorted(set(ids))
        assert set(re.findall(r'\$\("([\w-]+)"\)', code)) <= set(ids)


def test_notices_ask_where_there_is_an_answer():
    """Each kind of work that notify.js waits for asks a route that exists, and both pages load it before their own code."""
    package = Path(server_app.__file__).parents[1]
    code = (package / "server/static/notify.js").read_text()
    routes = (package / "server/app.py").read_text() + (package / "control/app.py").read_text()
    urls = re.findall(r"url: \(.*?\) => [`\"](.*?)[`\"],", code)
    assert len(urls) == len(re.findall(r"^      url:", code, re.M)) >= 8
    for url in urls:
        path = re.sub(r"\$\{encodeURIComponent\(id\)\}", "{id}", url.replace("${base}", "").split("?")[0])
        assert f'"{path}"' in routes, path
    kinds = set(re.findall(r"^    (\w+): \{$", code, re.M))
    for folder, script in (("server", "app.js"), ("control", "control.js")):
        page = (package / folder / "static/index.html").read_text()
        assert 0 < page.index("/static/notify.js") < page.index(f"/static/{script}")
        used = re.findall(r'\b(?:notify\.)?(?:expect|mark)\("(\w+)"', (package / folder / "static" / script).read_text())
        assert used and set(used) <= kinds


def test_a_monkey_has_one_menu_and_its_home_sums_up_the_same():
    """Both pages draw menu.js, each page in it exists, and each section below a heading says how it is, in place of a page without."""
    package = Path(server_app.__file__).parents[1]
    menu = (package / "server/static/menu.js").read_text()
    app, control = (package / "server/static/app.js").read_text(), (package / "control/static/control.js").read_text()
    for folder, script in (("server", "app.js"), ("control", "control.js")):
        page = (package / folder / "static/index.html").read_text()
        assert 0 < page.index("/static/menu.js") < page.index(f"/static/{script}")
    items = [(line, re.search(r'name: "(\w+)"', line)[1]) for line in menu.splitlines() if "{ name:" in line]
    assert len(items) == 12
    views = set(re.findall(r'"(\w+)"', re.search(r"^const VIEWS = \[(.*?)\]", app, re.M)[1]))
    tabs = set(re.findall(r"(\w+): \"", re.search(r"^const TABS = \{(.*?)\};", control, re.M)[1]))
    for line, name in items:
        assert name in (views if "own: true" in line else tabs | {"answers"}), name
    below = {name for _, name in items} - {"home", "test", "job"}
    said = re.search(r"^const NOW = \{$(.*?)^\};", control, re.M | re.S)[1]
    assert set(re.findall(r"^  (\w+)[:(]", said, re.M)) == below


def test_each_guided_flow_has_its_parts():
    folder = Path(server_app.__file__).parents[1] / "control/static"
    page, code = (folder / "index.html").read_text(), (folder / "control.js").read_text()
    ids = set(re.findall(r'\sid="([^"]+)"', page))
    flows = re.findall(r'= guided\(\$\("([\w-]+)"\), "(\w+)", \{(.*?)^\}\);', code, re.M | re.S)
    assert len(flows) >= 5
    for form, name, setup in flows:
        assert f'<form id="{form}" novalidate>' in page  # or the browser stops at a field of a step that is not shown
        parts = ["problem", "steps", "moves", "back", "next"] + ["more"] * ("finer:" in setup)
        parts.append("chosen" if "lines" in setup else "doing")  # it sums up, or shows what it found when it tried it
        assert "lines" in setup or "tries:" in setup or "then:" in setup  # or a page of its own at the end says how it went
        assert {f"{name}-{part}" for part in parts} <= ids
        steps = re.search(r"steps: \{(.*?)\},?$", setup, re.M)[1]
        assert set(re.findall(r'\["[^"]+", "([\w-]+)"\]', steps)) <= ids


class Panels(HTMLParser):
    """The panels of a page: their heading, and whether a line says what they are for."""

    def __init__(self):
        super().__init__()
        self.open, self.found = [], []

    def handle_starttag(self, tag, attrs):
        about = dict(attrs)
        classes = (about.get("class") or "").split()
        if tag in ("section", "form"):
            self.open.append({"id": about.get("id"), "heading": False, "what": False, "counts": "panel" in classes and "danger-zone" not in classes})
        elif self.open and tag == "h2":
            self.open[-1]["heading"] = True
        elif self.open and "what" in classes:
            self.open[-1]["what"] = True

    def handle_endtag(self, tag):
        if tag in ("section", "form"):
            self.found.append(self.open.pop())


def test_each_section_says_what_it_is_for():
    package = Path(server_app.__file__).parents[1]
    for folder in ("server", "control"):
        page = Panels()
        page.feed((package / folder / "static" / "index.html").read_text())
        silent = [one["id"] for one in page.found if one["counts"] and one["heading"] and not one["what"]]
        # These say it in words of their own.
        assert set(silent) <= {"password-made", "token-made", "keep"}
        assert len(page.found) > 5


SAM, ANA, PROXY = "s" * 32, "a" * 32, "p" * 32
ROLES = """
roles:
  staff: {datasources: [docs]}
  lawyers: {datasources: [legal]}
  keepers: {datasources: all, manage: true}
server: {public_url: "https://agent.example"}
"""
ACCESS = """
providers:
  local: {type: tokens, users: {sam: {token_env: SAM_KEY}, ana: {token_env: ANA_KEY}}}
  proxy: {type: header, secret_env: PROXY_KEY, user: X-User, groups: X-Groups}
bindings:
  - {role: lawyers, provider: local, users: [sam]}
  - {role: keepers, provider: local, users: [ana]}
  - {role: staff, provider: proxy, groups: [Everyone]}
"""


def make_shared_agent(folder, model):
    """Document 1 is docs/leave.pdf, which sam may not use."""
    (folder / "legal").mkdir(parents=True)
    (folder / "legal" / "lease.pdf").write_bytes(make_pdf([["The lease ends in May."]]))
    path = make_agent(folder, model, ROLES, sources="[docs, legal]")
    (folder / "monkey.access.yaml").write_text(ACCESS)
    (folder / ".env").write_text(f"SAM_KEY={SAM}\nANA_KEY={ANA}\nPROXY_KEY={PROXY}\n")
    conn = store.connect(load_agent(path).settings.index_path)
    assert [d["path"] for d in store.list_documents(conn)] == ["docs/leave.pdf", "legal/lease.pdf"]
    conn.close()
    return path


def bearer(token, **more):
    return {"Authorization": f"Bearer {token}"} | more


def test_each_person_gets_only_their_datasources(tmp_path, model, serve):
    _, url = serve(make_shared_agent(tmp_path, model))
    kim = bearer(PROXY, **{"X-User": "kim", "X-Groups": "Everyone"})
    ask = {"question": "How much leave?"}
    assert call(url + "/api/ask", ask)[0] == call(url + "/api/ask", ask, bearer("x" * 32))[0] == 401
    assert call(url + "/api/ask", ask, {"X-User": "kim", "X-Groups": "Everyone"})[0] == 401
    status, reply = call(url + "/api/agent", headers=bearer(PROXY, **{"X-User": "lee"}))
    assert status == 403 and "no role" in reply["error"]

    # The model asks for document 1 and claims to have read it, for both of them.
    status, mine = call(url + "/api/ask", ask, bearer(SAM))
    assert status == 200 and "unverified" in mine["answer"] and mine["citations"][0]["path"] is None
    sent = json.dumps(model.seen)
    assert "No document with id 1" in sent and "lease" in sent
    assert "Staff get 23" not in sent and "leave.pdf" not in sent and "docs/" not in sent
    assert call(url + "/api/ask", ask, kim)[1]["answer"] == "They get 23 days [leave, p. 1]."
    assert "Staff get 23" in json.dumps(model.seen)

    about = call(url + "/api/agent", headers=bearer(SAM))[1]
    assert about["datasources"] == [{"name": "legal"}] and about["user"] == "sam" and not about["manage"]
    paths = [d["path"] for d in call(url + "/api/documents", headers=bearer(SAM))[1]["documents"]]
    assert paths == ["legal/lease.pdf"]
    assert call(f"{url}/api/questions/{mine['id']}", headers=kim)[0] == 404
    assert call(f"{url}/api/questions/{mine['id']}", headers=bearer(SAM))[0] == 200
    assert [q["asked_by"] for q in call(url + "/api/questions", headers=kim)[1]["questions"]] == ["proxy:kim"]
    assert call(url + "/api/questions", headers=bearer(ANA))[1]["total"] == 2

    _, answer, _, documents, _ = asyncio.run(use_mcp(url + "/mcp", SAM))
    assert "unverified" in answer.content[0].text and "leave.pdf" not in answer.content[0].text
    assert "lease" in documents.content[0].text and "leave" not in documents.content[0].text
    assert "leave" in asyncio.run(use_mcp(url + "/mcp", ANA))[3].content[0].text

    # Through a proxy, browsers use its address and not the agent's own.
    for headers in ({"Host": "agent.example"}, {"Origin": "https://agent.example"}):
        assert call(url + "/api/agent", headers=kim | headers)[0] == 200
    for headers in ({"Host": "evil.example"}, {"Origin": "https://evil.example"}):
        assert call(url + "/api/agent", headers=kim | headers)[0] == 403

    (tmp_path / "monkey.access.yaml").write_text(ACCESS.replace("users: [sam]", "users: [ana]"))
    assert call(url + "/api/ask", ask, bearer(SAM))[0] == 403  # without a restart
    log = (tmp_path / "out/logs/access.jsonl").read_text()
    assert '"why": "no role", "user": "local:sam"' in log and "How much" not in log
    assert not any(secret in log for secret in (SAM, ANA, PROXY, "x" * 32))


def test_every_route_is_for_managers_unless_it_says_otherwise(tmp_path, model, serve):
    path = make_shared_agent(tmp_path, model)
    app = server_app.create_app(load_agent(path), None, None, None, None, None, None)._app
    routes = {(r.path, method) for r in app.routes for method in r.methods or () if r.path.startswith("/api")}
    open_to_all = {("/api/agent", "GET"), ("/api/documents", "GET"), ("/api/questions", "GET"),
                   ("/api/questions", "POST"), ("/api/questions/{id}", "GET"), ("/api/ask", "POST"),
                   ("/api/questions/{id}/feedback", "POST"), ("/api/questions/{id}/skill", "POST"),
                   ("/api/learned", "GET"), ("/api/learned/{id}", "GET"), ("/api/learned/search", "POST"),
                   ("/api/view", "GET"),
                   ("/api/recipes", "GET"), ("/api/recipes/{id}/runs", "POST"), ("/api/recipe-runs/{id}", "GET")}
    closed = {route for route in routes if route[1] != "HEAD"} - open_to_all
    assert len(closed) == 52 and open_to_all <= routes

    _, url = serve(path)
    for place, method in closed:
        for token, denied in ((SAM, True), (ANA, False)):
            request = urllib.request.Request(
                url + place.replace("{id}", "x"), None if method == "GET" else b"{}", bearer(token), method=method)
            try:
                status = urllib.request.urlopen(request, timeout=20).status
            except urllib.error.HTTPError as exc:
                status = exc.code
            assert (status == 403) is denied, (place, method, token[0], status)


def test_a_check_reads_only_what_the_person_may(tmp_path, model):
    path = make_shared_agent(tmp_path, model)
    config = load_agent(path)
    conn = store.connect(config.settings.index_path)
    ingest(conn, config.settings, extract)
    conn.close()

    told = []

    class Model:
        def chat(self, messages, tools=None, schema=None):
            told.append(messages[0]["content"])
            item = {"text": "End in May", "quote": "ends in May", "page": 1}
            found = {"items": [item]} if "items" in schema["properties"] else {
                "verdict": "meets", "why": "it does", "quote": "ends in May", "page": 1}
            return Reply(json.dumps(found), [], 1, 1)

    app = server_app.create_app(config, SimpleNamespace(llm=Model(), zone_of=lambda principal, given: given), None, None, None, None, None,
                                Access(config, Audit(tmp_path / "access.jsonl")))
    client = TestClient(app, base_url="https://agent.example")

    def check(token, contract):
        run = client.post("/api/recipes/check-a-contract/runs", headers=bearer(token) | {"X-Time-Zone": "Asia/Tokyo"},
                          json={"contract": contract, "rules": "legal/lease.pdf"}).json()
        while run["status"] == "running":
            run = client.get(f"/api/recipe-runs/{run['id']}", headers=bearer(token)).json()
        return run

    body = {"contract": "docs/leave.pdf", "rules": "legal/lease.pdf"}
    refused = client.post("/api/recipes/check-a-contract/runs", headers=bearer(SAM), json=body)
    assert refused.status_code == 400 and "no such document" in refused.json()["error"]
    done = check(SAM, "legal/lease.pdf")
    assert [(one["verdict"], one["proven"]) for one in done["results"]] == [("meets", True)]
    assert told and all(told_time("Asia/Tokyo", "+09:00") in one for one in told)
    assert client.get(f"/api/recipe-runs/{done['id']}", headers=bearer(ANA)).status_code == 404


def test_roles_without_an_access_file_stop_the_start(tmp_path, model):
    path = make_shared_agent(tmp_path, model)
    (tmp_path / "monkey.access.yaml").unlink()
    done = subprocess.run(
        [sys.executable, "-m", "search_monkey.cli", "serve", str(path)], capture_output=True, text=True, timeout=20
    )
    assert done.returncode == 2 and "monkey.access.yaml: There is no such file" in done.stderr


def test_signed_tokens_over_rest_and_mcp(tmp_path, model, serve, issuer):
    path = make_shared_agent(tmp_path, model)
    (tmp_path / "monkey.access.yaml").write_text(ACCESS.replace("bindings:", f"""\
  sso: {{type: oidc, issuer: '{issuer.url}', audience: monkey, groups: groups}}
bindings:
  - {{role: staff, provider: sso, groups: [HR]}}"""))
    _, url = serve(path)
    ask, token = {"question": "How much leave?"}, signed(issuer, groups=["HR"])
    assert call(url + "/api/ask", ask, bearer(token))[1]["answer"] == "They get 23 days [leave, p. 1]."
    assert "23 days [leave" in asyncio.run(use_mcp(url + "/mcp", token))[1].content[0].text
    paths = [d["path"] for d in call(url + "/api/documents", headers=bearer(token))[1]["documents"]]
    assert paths == ["docs/leave.pdf"]
    old, unknown = signed(issuer, groups=["HR"], exp=1), signed(issuer, groups=["keepers"])
    status, reply = call(url + "/api/ask", ask, bearer(old))
    assert status == 401 and "expired" in reply["error"]
    assert call(url + "/api/ask", ask, bearer(unknown))[0] == 403
    log = (tmp_path / "out/logs/access.jsonl").read_text()
    assert "expired" in log and "sso:u1" in log and not any(t in log for t in (token, old, unknown))


def test_what_was_learned_is_shown_only_within_ones_datasources(tmp_path, model, monkeypatch):
    class Embedder:
        asked = []

        def embed(self, texts, query=False):
            self.asked += texts
            return [[1.0, float("lease" in text), float("leave" in text)] for text in texts]

    monkeypatch.setattr(meaning, "build_embedder", lambda settings: Embedder())
    path = make_shared_agent(tmp_path, model)
    words = load_agent(path)
    path.write_text(path.read_text() + "search: {by: meaning, provider: ollama, model: fake}\n")
    config = load_agent(path)
    conn = store.connect(config.settings.index_path)
    ingest(conn, config.settings, extract)
    meaning.prepare(conn, config.settings, Embedder())
    conn.close()
    log = tmp_path / "access.jsonl"

    def client_of(config):
        app = server_app.create_app(config, None, None, None, None, None, None, Access(config, Audit(log)))
        return TestClient(app, base_url="https://agent.example")

    client = client_of(config)
    mine, all_of_it = ({"headers": bearer(token)} for token in (SAM, ANA))
    assert client.get("/api/learned").status_code == 401

    found = client.get("/api/learned", **mine).json()
    assert [doc["path"] for doc in found["documents"]] == ["legal/lease.pdf"] and found["pieces"] == 1
    everything = {doc["path"]: doc["doc_id"] for doc in client.get("/api/learned", **all_of_it).json()["documents"]}
    theirs, his = everything["docs/leave.pdf"], everything["legal/lease.pdf"]
    assert client.get(f"/api/learned/{theirs}", **mine).status_code == client.get("/api/learned/x", **mine).status_code == 404
    assert "Staff get 23" in client.get(f"/api/learned/{theirs}", **all_of_it).text
    assert client.get(f"/api/learned/{his}", **mine).json()["pieces"][0]["text"] == "The lease ends in May."

    reply = client.post("/api/learned/search", json={"query": " leave "}, **mine)
    assert [piece["path"] for piece in reply.json()["pieces"]] == ["legal/lease.pdf"] and "23" not in reply.text
    best = client.post("/api/learned/search", json={"query": "leave"}, **all_of_it).json()["pieces"][0]
    assert (best["path"], best["place"]) == ("docs/leave.pdf", "p. 1") and "Staff get 23" in best["text"]
    asked = len(Embedder.asked)
    for wrong in ({}, {"query": " "}, {"query": 1}, {"query": "x" * 4001}):
        assert client.post("/api/learned/search", json=wrong, **mine).status_code == 400
    assert len(Embedder.asked) == asked
    assert "/api/learned/search" in log.read_text() and "leave" not in log.read_text()
    reply = client_of(words).get("/api/learned", **mine)
    assert reply.status_code == 404 and "searches by words" in reply.json()["error"]


def test_questions_to_try_come_from_the_test_questions(model, serve, tmp_path):
    path = make_agent(tmp_path, model)
    (tmp_path / "monkey.checks.yaml").write_text(
        "every: off\nquestions:\n"
        "- {question: How long is leave, expected: '23'}\n"
        "- {question: Asked by somebody, expected: x, origin: user}\n"
        "- {question: Not in there, not_in_documents: true}\n"
    )
    _, url = serve(path)
    assert call(url + "/api/agent")[1]["examples"] == ["How long is leave"]


def test_a_question_keeps_what_went_wrong(queue_settings, tmp_path):
    class Refused:
        model = "m"

        def chat(self, messages, tools=None, schema=None):
            trouble.tell("Gemini is busy", "error 503: overloaded", wait=5)
            raise ServiceError("key", "Gemini", "error 400: API key not valid")

    conn = store.connect(queue_settings.index_path)
    store.replace_document(conn, store.Document("a.pdf", "1", "a"), [LEAVE])
    questions = Questions(queue_settings, Refused(), History(tmp_path / "h.db"))
    job = questions.submit("one", "web")
    assert job.finished.wait(10)
    kept = questions.get(job.id)
    assert kept["status"] == "failed" and kept["problem"]["title"] == "Gemini did not accept the key" and kept["problem"]["fix"]
    assert [(step["name"], step["said"], step["wait"]) for step in kept["tool_calls"]] == [("trouble", "Gemini is busy", 5)]
