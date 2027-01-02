"""Search Monkey on one's own computer: search-monkey app, and agents without containers."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
from control_fakes import Plane
from cryptography.fernet import Fernet

from search_monkey.control import desktop
from search_monkey.control.launcher import LaunchError
from search_monkey.control.passwords import SealedFile, VaultError
from search_monkey.control.processes import ProcessDriver
from search_monkey.control.settings import SetupError
from search_monkey_connectors.flow import simple

APP = """
import sys
from pathlib import Path
from search_monkey.control import desktop
if sys.platform == "win32":  # where a test cannot send Ctrl-C to one program, so closing its input stops it
    from search_monkey.control.processes import end_with_stdin
    end_with_stdin()
def show(link):
    new = Path(sys.argv[2] + ".new")
    new.write_text(link)
    new.rename(sys.argv[2])
    return True
sys.exit(desktop.run(Path(sys.argv[1]), show))
"""


def until(what, seconds=30):
    ends = time.monotonic() + seconds
    while time.monotonic() < ends:
        if found := what():
            return found
        time.sleep(0.1)
    raise AssertionError("it took too long")


class App:
    """The program itself, in a folder with a space in its name, as on a Mac."""

    def __init__(self, tmp_path):
        self.folder, self.link = tmp_path / "Search Monkey", tmp_path / "link"
        self.process, self.http = None, None

    def open(self):
        self.link.unlink(missing_ok=True)
        environment = os.environ | {"ANTHROPIC_API_KEY": "not for agents"}
        process = subprocess.Popen([sys.executable, "-c", APP, self.folder, self.link], env=environment,
                                   stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            link = until(lambda: self.link.exists() and self.link.read_text())
        except AssertionError:
            process.kill()
            raise AssertionError(process.stderr.read()) from None
        if self.process is None or self.process.poll() is not None:
            self.process = process
            at = urlsplit(link)
            origin = f"{at.scheme}://{at.netloc}"
            self.http = httpx.Client(base_url=origin, headers={"Origin": origin}, trust_env=False, timeout=30)
            assert self.http.get(link).status_code == 303
        return process, link

    def ask(self, method, path, **more):
        reply = self.http.request(method, path, **more)
        assert reply.is_success, reply.text
        return reply.json()

    def close(self, how=signal.SIGINT):
        if self.process and self.process.poll() is None:
            if sys.platform == "win32":
                self.process.stdin.close()
            else:
                self.process.send_signal(how)
            self.process.wait(30)


@pytest.fixture
def app(tmp_path):
    made = App(tmp_path)
    yield made
    made.close()


@pytest.fixture
def model():
    """Looks at the first page, then answers from it."""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.keys.add(self.headers["Authorization"])
            if any(message["role"] == "tool" for message in body["messages"]):
                said = {"content": "Everyone has 25 days. [leave, p. 1]"}
            else:
                said = {"content": None, "tool_calls": [{"id": "1", "type": "function", "function": {
                    "name": "read_pages", "arguments": json.dumps({"doc_id": 1, "first_page": 1, "last_page": 1})}}]}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"choices": [{"message": {"role": "assistant"} | said}]}).encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.keys = set()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def state(app, agent):
    return app.ask("GET", f"/api/agents/{agent}")["state"]


def port_of(app, agent):
    logs = app.ask("GET", f"/api/agents/{agent}/logs")["logs"]
    return int(logs.partition("Web   http://127.0.0.1:")[2].partition("/")[0])


def answers(port):
    try:
        httpx.get(f"http://127.0.0.1:{port}/", trust_env=False, timeout=2)
        return True
    except httpx.HTTPError:
        return False


def test_from_opening_it_to_an_answer(app, model):
    app.open()
    assert app.ask("GET", "/api/me")["desktop"] is True
    app.ask("PUT", "/api/providers/mine", json={
        "kind": "openai", "base_url": f"http://127.0.0.1:{model.server_port}/v1", "key": "sk-mine", "answer_models": ["m"]})
    agent = app.ask("POST", "/api/agents", json={"name": "HR", "provider": "mine", "model": "m", "summaries": False})["id"]
    app.ask("PUT", f"/api/agents/{agent}/documents/documents/leave.md", content=b"# Leave\n\nEveryone has 25 days of leave.\n")
    app.ask("POST", f"/api/agents/{agent}/start")
    until(lambda: state(app, agent) == "running")
    until(lambda: any(one["status"] == "ingested" for one in app.ask("GET", f"/agents/{agent}/api/files")["files"]))
    answer = app.ask("POST", f"/agents/{agent}/api/ask", json={"question": "How much leave is there?"})
    assert "25 days" in json.dumps(answer) and model.keys == {"Bearer sk-mine"}

    # Nothing that was saved can be read without the key.
    kept = b"".join(path.read_bytes() for path in app.folder.rglob("*") if path.is_file())
    assert b"sk-mine" not in kept
    # An agent answers nobody but the control plane.
    port = port_of(app, agent)
    assert httpx.get(f"http://127.0.0.1:{port}/api/files", trust_env=False).status_code == 401

    # Opened twice, it only shows its page again.
    second, link = app.open()
    assert second.wait(20) == 0 and app.process.poll() is None
    assert link.startswith(str(app.http.base_url).rstrip("/"))

    # Closed and opened again, all is as it was, at the same address, and closing was not a crash.
    before = app.http.base_url
    app.close()
    assert app.process.returncode == 0 and not answers(port)
    app.open()
    assert app.http.base_url == before
    until(lambda: state(app, agent) == "running")
    assert app.ask("GET", f"/api/agents/{agent}")["failures"] == 0

    # Cut short, it leaves no agent behind.
    port = port_of(app, agent)
    app.process.kill()
    app.process.wait()
    until(lambda: not answers(port))


def test_agents_get_none_of_our_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-1")
    seen = {}

    def popen(command, **options):
        seen.update(options["env"])
        raise OSError(2, "no such program")

    config = tmp_path / "agents" / "hr" / "config"
    config.mkdir(parents=True)
    (config / "agent.yaml").write_text("datasources: [{name: documents, path: /agent/documents/documents}]\nserver: {host: 0.0.0.0}\n")
    monkeypatch.setattr(subprocess, "Popen", popen)
    driver = ProcessDriver(tmp_path, 1234)
    with pytest.raises(LaunchError, match="no such program"):
        driver.start("hr", "0" * 16, 1024, 2, {}, "this-program", {})
    assert "ANTHROPIC_API_KEY" not in seen and seen["MONKEY_CONTROL_URL"] == "http://127.0.0.1:1234"
    settled = (config / "agent.yaml").read_text()
    assert "0.0.0.0" not in settled and str(tmp_path.resolve() / "agents" / "hr" / "documents" / "documents") in settled


def test_what_needs_a_server_says_so(tmp_path):
    driver = ProcessDriver(tmp_path, 1)
    for ask in (lambda: driver.start("hr", "", 1, 1, {}, "", {"documents": {}}),
                lambda: driver.convert("news", "1"), lambda: driver.try_share({})):
        with pytest.raises(LaunchError, match="on a server"):
            ask()
    driver.close()
    assert driver.list() == driver.collectors() == [] and not driver.can_attach() and not driver.can_convert()


def test_passwords_are_in_a_file_that_the_key_opens(tmp_path):
    box, path = Fernet(Fernet.generate_key()), tmp_path / "passwords.json"
    vault = SealedFile(path, box)
    assert vault.read("a") is None
    vault.save("a", "one")
    vault.save("b", "two")
    vault.delete("a")
    vault.delete("a")
    again = SealedFile(path, box)
    assert again.read("a") is None and again.read("b") == "two"
    assert b"two" not in path.read_bytes() and (sys.platform == "win32" or path.stat().st_mode & 0o077 == 0)
    with pytest.raises(VaultError):  # and it is not written over
        SealedFile(path, Fernet(Fernet.generate_key())).save("c", "three")
    assert again.read("b") == "two"


def test_the_key_is_made_once_and_never_replaced(tmp_path):
    first = desktop.master_key(tmp_path, keychain=False)
    assert desktop.master_key(tmp_path, keychain=False).decrypt(first.encrypt(b"x")) == b"x"
    (tmp_path / "control.db").touch()
    (tmp_path / "master_key").unlink()
    with pytest.raises(SetupError, match="is gone"):
        desktop.master_key(tmp_path, keychain=False)
    assert not (tmp_path / "master_key").exists()


def test_a_keychain_that_is_locked(tmp_path, monkeypatch):
    kept = {}
    monkeypatch.setattr(desktop, "_to_keychain", kept.__setitem__)
    monkeypatch.setattr(desktop, "_in_keychain", lambda name: kept.get(name, ""))
    first = desktop.master_key(tmp_path, keychain=True)
    name = (tmp_path / "key-name").read_text()
    assert kept[name] not in name and desktop.master_key(tmp_path, keychain=True).decrypt(first.encrypt(b"x")) == b"x"
    key = kept.pop(name)
    with pytest.raises(SetupError, match="Keychain Access"):
        desktop.master_key(tmp_path, keychain=True)
    assert kept == {}  # it made no other
    kept[name] = key
    desktop.master_key(tmp_path, keychain=True)


@pytest.mark.skipif(sys.platform != "darwin", reason="only a Mac has one")
def test_the_keychain_of_a_mac(tmp_path):
    first = desktop.master_key(tmp_path)
    name = (tmp_path / "key-name").read_text()
    try:
        assert not (tmp_path / "master_key").exists()
        assert desktop.master_key(tmp_path).decrypt(first.encrypt(b"x")) == b"x"
    finally:
        subprocess.run(["/usr/bin/security", "delete-generic-password", "-s", desktop.SERVICE, "-a", name], capture_output=True)


def test_signing_in_is_opening_it(tmp_path):
    plane = Plane(tmp_path, desktop=True)
    client = plane.client()
    reply = client.get(plane.auth.new_link())
    assert reply.status_code == 303 and "Max-Age=31536000" in reply.headers["set-cookie"]
    plane.clock.now += 30 * 86400
    assert client.get("/api/me").json()["desktop"] is True
    assert "Open Search Monkey again" in plane.client().get("/auth/sign-in").text
    assert "./monkey" not in plane.client().get("/auth/link?code=old").text


def test_a_folder_of_this_computer_can_be_read_but_not_our_own(tmp_path):
    driver = ProcessDriver(tmp_path / "app" / "data", 1)
    (tmp_path / "papers" / "2026").mkdir(parents=True)
    assert driver.folders(str(tmp_path / "papers")) == ["2026"]
    for refused in (tmp_path, tmp_path / "app", tmp_path / "nothing", "papers"):
        with pytest.raises(LaunchError):
            driver.folders(str(refused))


def test_a_connector_is_collected_by_a_program_of_this_computer(tmp_path):
    driver = ProcessDriver(tmp_path / "data", 1)
    job = tmp_path / "data" / "connectors" / "news"
    (job / "job").mkdir(parents=True)
    (job / "out").mkdir()
    # An address of this computer, which a connector does not connect to, so that nothing is asked of anyone.
    flow = simple([{"kind": "links", "addresses": ["http://127.0.0.1:1/a.pdf"]}])
    (job / "job" / "job.json").write_text(json.dumps({"flow": flow, "known": {}, "trim": False, "services": {}}))
    driver.collect("news", "1")
    assert driver.collectors()[0] | {"running": True} == {"id": "news", "run": "1", "converts": False, "running": True, "out_of_memory": False}
    for _ in range(300):
        if not driver.collectors()[0]["running"]:
            break
        time.sleep(0.1)
    assert (job / "out" / "result.json").exists()
    driver.drop_collector("news")
    assert driver.collectors() == []


def test_the_app_installs_what_the_connectors_image_has():
    root = Path(__file__).parent.parent
    wanted = tomllib.loads((root / "pyproject.toml").read_text())["project"]["optional-dependencies"]["app"][1:]
    image = (root / "deploy" / "connectors" / "requirements.txt").read_text().splitlines()
    assert [line.split(";")[0] for line in wanted] == [line.split("  #")[0].strip() for line in image if line.startswith(("unstructured", "s3fs"))]


def test_the_mac_app_gets_the_address_and_stops_it_by_closing(tmp_path):
    started = subprocess.Popen(
        [sys.executable, "-m", "search_monkey.cli", "app", "--window", "--folder", str(tmp_path / "app")],
        env=os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)},  # our own HOME, where a Mac has its keychain
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        said = started.stdout.readline()
        assert said.startswith(desktop.WINDOW_LINK + "http://127.0.0.1:")
        with httpx.Client(follow_redirects=True, trust_env=False) as http:
            assert http.get(said.removeprefix(desktop.WINDOW_LINK).strip()).status_code == 200
        started.stdin.close()
        assert started.wait(60) == 0
    finally:
        started.kill()
        started.wait()
