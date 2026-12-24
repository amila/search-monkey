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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx2
import pytest
from conftest import make_pdf
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from search_monkey import agent as agent_module
from search_monkey import store
from search_monkey.config import Settings
from search_monkey.extract import extract
from search_monkey.ingest import ingest
from search_monkey.llm import Reply
from search_monkey.server import app as server_app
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


def make_agent(folder, model, extra="", ingest_section="{summaries: false}"):
    (folder / "docs").mkdir(parents=True)
    (folder / "docs" / "leave.pdf").write_bytes(make_pdf([[LEAVE]]))
    path = folder / "monkey.yaml"
    path.write_text(
        "description: Knows the leave policy.\nmeta_prompt: Be brief.\ndatasources: [docs]\n"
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


async def use_mcp(url, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    progress = []

    async def on_progress(done, total, message):
        progress.append(message)

    async with httpx2.AsyncClient(headers=headers) as http:
        async with Client(streamable_http_client(url, http_client=http)) as client:
            listed = (await client.list_tools()).tools
            answer = await client.call_tool("ask", {"question": "How much leave?"}, progress_callback=on_progress)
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
        {"doc_id": 1, "label": "leave", "page": 1, "verified": True, "path": "docs/leave.pdf"}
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

    listed, reply, failed, documents, progress = asyncio.run(use_mcp(url + "/mcp"))
    assert [t.name for t in listed] == ["ask", "list_documents"]
    assert "Knows the leave policy." in listed[0].description
    assert "23 days" in reply.content[0].text and "docs/leave.pdf, p. 1" in reply.content[0].text
    assert reply.structured_content["source"] == "mcp"
    assert failed.is_error and "400" in failed.content[0].text
    assert "leave" in documents.content[0].text
    assert progress

    questions = call(url + "/api/questions")[1]["questions"]
    assert [(q["source"], q["status"]) for q in questions] == [
        ("mcp", "failed"), ("mcp", "done"), ("rest", "done"), ("rest", "done")
    ]
    found = call(url + "/api/questions?q=LEAVE&limit=1&offset=1")[1]
    assert found["total"] == 2 and [q["source"] for q in found["questions"]] == ["rest"]
    assert not (tmp_path / "out/logs/questions.jsonl").exists()  # they are in the history
    assert (tmp_path / "monkey.history.db").stat().st_mode & 0o077 == 0

    assert call(url + "/api/documents")[1]["documents"][0]["path"] == "docs/leave.pdf"
    assert call(url + "/api/agent")[1]["model"] == "fake"
    assert call(url + "/api/questions/none")[0] == 404
    for bad in ({}, {"question": 3}, {"question": " "}, [], {"question": "x" * 5000}, {"question": "x" * 70000}):
        assert call(url + "/api/ask", bad)[0] == 400
    assert call(url + "/api/ask", {"question": "explode"})[0] == 502

    process.terminate()
    assert process.wait(10) == 0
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


def test_a_wrong_checks_file_stops_the_start(tmp_path, model):
    path = make_agent(tmp_path, model)
    (tmp_path / "monkey.checks.yaml").write_text("healthy: lots")
    done = subprocess.run(
        [sys.executable, "-m", "search_monkey.cli", "serve", str(path)], capture_output=True, text=True, timeout=20
    )
    assert done.returncode == 2 and "healthy must be a number" in done.stderr


def test_the_page_defines_nothing_twice():
    """In a script, a second function of the same name silently replaces the first."""
    page = (Path(server_app.__file__).parent / "static" / "app.js").read_text()
    names = re.findall(r"^(?:async )?(?:function|const|let) (\w+)", page, re.M)
    assert sorted(names) == sorted(set(names))
