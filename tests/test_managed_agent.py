"""An agent that a control plane runs: its model, its files and its heartbeat."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from search_monkey.llm import build_llm, build_vision_llm
from search_monkey.server.agent_config import ConfigError, load_agent
from search_monkey.server.heartbeat import Heartbeat


def make(tmp_path, monkeypatch, url, llm="{provider: ollama, model: m}"):
    (tmp_path / "docs").mkdir(exist_ok=True)
    (tmp_path / "agent.yaml").write_text(
        f"datasources: [docs]\nagent_workspace: w\nllm: {llm}\ningest: {{vision_model: see}}\n")
    (tmp_path / ".env").write_text("MONKEY_CONTROL_SECRET=hush\n")
    monkeypatch.setenv("MONKEY_CONTROL_URL", url)
    monkeypatch.setenv("MONKEY_STATE_DIR", str(tmp_path / "state"))
    return load_agent(tmp_path)


@pytest.fixture
def control():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.asked.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(self.server.reply).encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.url, server.asked, server.reply = f"http://127.0.0.1:{server.server_port}", [], {}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


CLAUDE = {"content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn"}


@pytest.mark.parametrize("llm, path, header, reply", [
    ("{provider: ollama, model: m}", "/llm/main/api/chat", "authorization", {"message": {"content": "hi"}}),
    ("{provider: gemini, model: m}", "/llm/main/v1beta/models/m:generateContent", "x-goog-api-key",
     {"candidates": [{"content": {"parts": [{"text": "hi"}]}}]}),
    ("{provider: openai, model: m, base_url: 'https://x.example/v1'}", "/llm/main/chat/completions", "authorization",
     {"choices": [{"message": {"content": "hi"}}]}),
    ("{provider: anthropic, model: claude-opus-5-6}", "/llm/main/v1/messages", "x-api-key", CLAUDE),
])
def test_every_model_goes_through_the_gateway(tmp_path, monkeypatch, control, llm, path, header, reply):
    config = make(tmp_path, monkeypatch, control.url, llm)
    control.reply = reply
    assert build_llm(config.settings).chat([{"role": "user", "content": "?"}]).content == "hi"
    asked, headers, body = control.asked[0]
    assert asked == path and headers[header].removeprefix("Bearer ") == "hush"
    if "anthropic" in llm:
        assert "cache_control" in body  # it is Anthropic itself, if by way of the gateway


def test_pictures_too(tmp_path, monkeypatch, control):
    config = make(tmp_path, monkeypatch, control.url, "{provider: gemini, model: m}")
    control.reply = {"message": {"content": "a chart"}}
    build_vision_llm(config.settings).chat([{"role": "user", "content": "?"}])
    assert control.asked[0][0] == "/llm/vision/api/chat"
    assert control.asked[0][1]["authorization"] == "Bearer hush"


def test_files_go_to_the_state_folder(tmp_path, monkeypatch):
    config = make(tmp_path, monkeypatch, "http://control:8100/")
    assert config.history_path == tmp_path / "state" / "history.db"
    assert config.checks_path == tmp_path / "state" / "checks.yaml"
    assert config.access_path == tmp_path.resolve() / "access.yaml"  # this one is the control plane's
    assert "hush" not in repr(config)
    (tmp_path / ".env").unlink()
    with pytest.raises(ConfigError, match="MONKEY_CONTROL_SECRET"):
        load_agent(tmp_path)


def test_heartbeat(tmp_path, monkeypatch, control):
    class Part:
        def load(self): return {"running": 1, "waiting": 0}
        def health(self): return {"status": "healthy"}
        def state(self):
            return dict.fromkeys(("status", "current", "position", "total", "error", "meaning_error", "missing", "unsupported",
                                  "files", "next_check_at"))

        def news(self): return {"waiting": 1, "number": 2, "event": "waiting"}

    config = make(tmp_path, monkeypatch, control.url)
    Heartbeat(config, Part(), Part(), Part(), Part())._send()
    path, headers, body = control.asked[0]
    assert path == "/heartbeat" and headers["authorization"] == "Bearer hush"
    assert body["health"]["status"] == "healthy" and body["questions"]["running"] == 1
    assert "next_check_at" not in body["ingest"] and body["improvements"]["waiting"] == 1
