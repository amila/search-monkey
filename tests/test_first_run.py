"""The first start of the app: where the model runs, and getting it."""

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet

from search_monkey.control import app as control
from search_monkey.control import first_run
from search_monkey.control.app import add_ollama
from search_monkey.control.db import Database
from search_monkey.control.passwords import SealedFile
from search_monkey.control.settings import ControlSettings

from control_fakes import Plane


class Ollama(BaseHTTPRequestHandler):
    """Enough of Ollama to fetch a model from. hold keeps a download going until it is set."""

    models: set = set()
    hold: threading.Event
    fails = False

    def log_message(self, *args):
        pass

    def _send(self, data):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        self._send({"models": [{"name": name} for name in self.models]} if self.path == "/api/tags" else {"version": "0"})

    def do_POST(self):
        model = json.loads(self.rfile.read(int(self.headers["content-length"])))["model"]
        self.send_response(200)
        self.end_headers()

        def say(**what):
            self.wfile.write(json.dumps(what).encode() + b"\n")
            self.wfile.flush()

        if self.fails:
            return say(error="no space left")
        say(status="pulling", digest="a", total=100, completed=40)
        while not self.hold.wait(0.05):
            say(status="pulling", digest="a", total=100, completed=40)
        say(status="pulling", digest="a", total=100, completed=100)
        self.models.add(model)
        say(status="success")


@pytest.fixture
def ollama():
    Ollama.models, Ollama.hold, Ollama.fails = set(), threading.Event(), False
    server = ThreadingHTTPServer(("127.0.0.1", 0), Ollama)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    Ollama.hold.set()
    server.shutdown()


@pytest.fixture
def start(tmp_path, ollama, monkeypatch):
    monkeypatch.setattr(first_run, "memory_gb", lambda: 8)
    box = Fernet(Fernet.generate_key())
    settings = ControlSettings(public_url="http://127.0.0.1:1", data_dir=tmp_path, db_path=tmp_path / "control.db", box=box,
                               vault=SealedFile(tmp_path / "passwords.json", box), ollama_url=ollama, desktop=True)
    db = Database(settings.db_path)
    add_ollama(settings, db)
    made = []

    def another():
        made.append(first_run.FirstRun(settings, db))
        return made[-1], db

    yield another
    for one in made:
        one.end()


def until(run, state):
    ends = time.monotonic() + 10
    while run.state()["download"]["state"] != state:
        assert time.monotonic() < ends, run.state()
        time.sleep(0.02)


def test_memory_decides_the_model():
    assert first_run.suggested(4) is None
    assert first_run.suggested(8)[0] == "qwen3.5:4b"
    assert first_run.suggested(32)[0] == "qwen3.5:9b"


def test_the_model_is_fetched_with_progress_and_can_be_paused(start):
    run, db = start()
    assert run.state()["where"] is None
    run.here()
    until(run, "getting")
    ends = time.monotonic() + 10
    while not run.download["total"]:
        assert time.monotonic() < ends
        time.sleep(0.02)
    assert (run.download["done"], run.download["total"]) == (40, 100)
    run.pause()
    assert run.state()["download"]["state"] == "paused"
    Ollama.hold.set()
    run.here()
    until(run, "done")
    assert db.row("SELECT answer_models FROM providers WHERE name = 'ollama'")["answer_models"] == '["qwen3.5:4b"]'


def test_the_next_start_goes_on_and_needs_no_internet_for_a_model_that_is_there(start):
    run, _ = start()
    Ollama.hold.set()
    run.here()
    until(run, "done")
    Ollama.fails = True  # as without a network
    again, _ = start()
    again.begin()
    until(again, "done")


def test_a_failed_download_says_so_in_plain_words(start):
    run, _ = start()
    Ollama.fails = True
    run.here()
    until(run, "failed")
    assert "free space" in run.state()["download"]["said"]


def test_too_little_memory_and_an_online_service_without_a_key_are_refused(start, monkeypatch):
    monkeypatch.setattr(first_run, "memory_gb", lambda: 4)
    run, db = start()
    with pytest.raises(ValueError, match="too little"):
        run.here()
    with pytest.raises(ValueError, match="key"):
        run.online("ollama")
    db.write("INSERT INTO providers (name, kind, base_url, key) VALUES ('gemini', 'gemini', '', 'kept')")
    run.online("gemini")
    assert (run.state()["where"], run.state()["provider"]) == ("online", "gemini")


def test_ollama_that_is_added_later_runs_again_with_the_app(start):
    run, db = start()
    db.write("INSERT INTO providers (name, kind, base_url, key) VALUES ('gemini', 'gemini', '', 'kept')")
    run.online("gemini")
    Ollama.hold.set()
    run.fetch("qwen3.5:4b")
    until(run, "done")
    assert (run.state()["where"], run.state()["runs"]) == ("online", True)  # new monkeys still get what was chosen
    again, _ = start()
    again.begin()
    until(again, "done")


def test_another_model_takes_the_place_of_the_one_on_its_way(start):
    run, _ = start()
    run.fetch("qwen3.5:9b")
    until(run, "getting")
    Ollama.hold.set()
    run.fetch("qwen3.5:4b")
    until(run, "done")
    assert "qwen3.5:4b" in Ollama.models and run.state()["chosen"] == "qwen3.5:4b"


# --- what the guide for the first launch goes by


def setup(plane, role="admin"):
    return plane.client(role).get("/api/me").json()["setup"]


def test_a_new_server_has_no_ai_until_one_answers(tmp_path):
    """It lists an Ollama from the start, also where none runs."""
    plane = Plane(tmp_path, upstream=lambda request: httpx.Response(200, json={"message": {"content": "yes"}, "done": True}))
    assert setup(plane) == {"ai": False, "monkeys": False, "providers": 0, "provider": None}
    assert setup(plane, "viewer") == {"ai": False, "monkeys": False}  # no more than they need
    admin = plane.client("admin")
    assert admin.post("/api/providers/ollama/test", json={"model": "qwen3.5:9b", "for": "answers"}).status_code == 200
    assert setup(plane) == {"ai": True, "monkeys": False, "providers": 1, "provider": "ollama"}
    plane.create()
    assert setup(plane, "viewer") == {"ai": True, "monkeys": True}


def test_an_ollama_that_does_not_answer_is_no_ai(tmp_path):
    plane = Plane(tmp_path, upstream=lambda request: httpx.Response(500, json={"error": "no"}))
    assert plane.client("admin").post("/api/providers/ollama/test", json={"model": "m"}).status_code == 502
    assert not setup(plane)["ai"]


def test_a_company_that_was_added_is_an_ai(tmp_path):
    plane = Plane(tmp_path)
    assert plane.client("admin").put("/api/providers/cohere", json={"kind": "cohere", "key": "k"}).status_code == 200
    assert setup(plane) == {"ai": True, "monkeys": False, "providers": 1, "provider": "cohere"}


def test_a_monkey_from_before_shows_that_its_ollama_was_set_up(tmp_path):
    plane = Plane(tmp_path)
    plane.create()
    assert setup(plane) == {"ai": True, "monkeys": True, "providers": 1, "provider": "ollama"}


def test_the_app_counts_a_model_on_its_way(tmp_path, monkeypatch):
    monkeypatch.setattr(first_run, "memory_gb", lambda: 8)
    monkeypatch.setattr(first_run.FirstRun, "_start", lambda self, model: self.download.update(state="getting"))
    plane = Plane(tmp_path, first_run=first_run.FirstRun, desktop=True, ollama_url="http://127.0.0.1:11434")
    assert not setup(plane)["ai"]
    admin = plane.client("admin")
    assert admin.post("/api/first-run", json={"where": "here"}).status_code == 200
    assert setup(plane) == {"ai": True, "monkeys": False, "providers": 1, "provider": "ollama"}
    admin.put("/api/providers/cohere", json={"kind": "cohere", "key": "k"})
    admin.post("/api/first-run", json={"where": "online", "provider": "cohere"})
    assert setup(plane)["provider"] == "cohere"


def test_the_example_documents_are_there_for_the_page():
    """Their names are in control.js, and the questions it suggests have their answers in them."""
    static = Path(control.__file__).parent / "static"
    named = re.findall(r'"([\w-]+\.md)"', re.search(r"^const EXAMPLES = \[(.*?)\]", (static / "control.js").read_text(), re.M)[1])
    assert named and sorted(named) == sorted(file.name for file in (static / "examples").iterdir())
    assert all(f"/static/examples/{name}" in control.PAGES for name in named)
    text = " ".join((static / "examples" / name).read_text() for name in named)
    assert "25 days of paid leave" in text and "140 dollars a night" in text


def test_whoever_makes_the_first_monkey_can_ask_it(tmp_path):
    """With accounts nobody may ask without access, so the guide gives it to them."""
    plane = Plane(tmp_path, keycloak_url="http://keycloak:8080/keycloak")
    made = plane.client("admin").post("/api/agents", json={"name": "HR", "model": "m", "datasources": ["documents"], "people": {"admin-1": ["documents"]}})
    assert made.status_code == 201 and made.json()["may_ask"] == ["documents"]
