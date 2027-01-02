"""What passes to a model's provider: all that an agent sends, and nothing else."""

import json

import httpx
import pytest
from control_fakes import Plane
from starlette.testclient import TestClient

from search_monkey import llm
from search_monkey.control import bodies
from search_monkey.control.gateway import create_gateway

TOOL = {"name": "search", "description": "Finds pages", "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}
SCHEMA = {"type": "object", "properties": {"a": {"type": "array", "items": {"type": "string"}}}}
RAW = {
    "gemini": {"parts": [{"text": "hm", "thought": True}, {"functionCall": {"id": "1", "name": "search", "args": {"q": "x"}}, "thoughtSignature": "s"}]},
    "anthropic": {"content": [{"type": "thinking", "thinking": "hm", "signature": "s"}, {"type": "redacted_thinking", "data": "x"},
                              {"type": "fallback", "from": {"model": "a"}, "to": {"model": "b"}},
                              {"type": "text", "text": "I look", "citations": None},
                              {"type": "tool_use", "id": "1", "name": "search", "input": {"q": "x"}, "caller": {"type": "direct"}}],
                  "tools": [{"name": "search", "description": "Finds pages", "input_schema": TOOL["parameters"]}]},
}
MODELS = {
    "ollama": (llm.OllamaLLM("m", "", 8192), "api/chat"),
    "gemini": (llm.GeminiLLM("m", "k"), "v1beta/models/m:generateContent"),
    "openai": (llm.OpenAILLM("m", "k"), "chat/completions"),
    "anthropic": (llm.AnthropicLLM("m", "k"), "v1/messages"),
    "cohere": (llm.OpenAILLM("m", "k", f"https://api.cohere.com/{llm.COHERE_CHAT}"), "compatibility/v1/chat/completions"),
}


def sent(monkeypatch, work) -> list[bytes]:
    """The bodies that it sends, to a server that never understands."""
    found = []

    def urlopen(request, **options):
        found.append(request.data)
        raise llm.urllib.error.HTTPError("x", 400, "no", {}, __import__("io").BytesIO(b"no"))

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    with pytest.raises(llm.LLMError):
        work()
    return found


@pytest.mark.parametrize("kind", MODELS)
def test_all_that_agents_ask_passes(monkeypatch, kind):
    model, path = MODELS[kind]
    talk = [{"role": "system", "content": "Be good"}, {"role": "user", "content": "?"},
            {"role": "assistant", "content": "I look", "tool_calls": [llm.ToolCall("search", {"q": "x"}, "1")]},
            {"role": "tool", "name": "search", "call_id": "1", "content": "Page 3"}]
    with_raw = [talk[0], talk[1], talk[2] | {"raw": RAW.get(kind)}, talk[3]]
    for messages in (talk, with_raw, [*with_raw, {"role": "assistant", "content": ""}, {"role": "user", "content": "So?"}]):
        for options in ({}, {"tools": [TOOL]}, {"schema": SCHEMA}):
            for body in sent(monkeypatch, lambda: model.chat(messages, **options)):
                assert json.loads(bodies.checked("main", kind, path, body, {"m"})) == json.loads(body)
    picture = [{"role": "user", "content": "What is this?", "images": ["aGk="]}]
    if kind == "ollama":
        assert bodies.checked("vision", kind, path, sent(monkeypatch, lambda: model.chat(picture))[0], {"m"})


def test_claude_with_a_stand_in_passes(monkeypatch):
    model = llm.AnthropicLLM("claude-opus-5-6", "k")
    body = sent(monkeypatch, lambda: model.chat([{"role": "user", "content": "?"}]))[0]
    assert json.loads(body)["fallbacks"] == "default"
    assert bodies.checked("main", "anthropic", "v1/messages", body, {"claude-opus-5-6"})


@pytest.mark.parametrize("kind, model, path", [
    ("ollama", llm.OllamaEmbedder("m"), "api/embed"), ("gemini", llm.GeminiEmbedder("m", "k"), "v1beta/models/m:batchEmbedContents"),
    ("gemini", llm.GeminiEmbedder("gemini-embedding-001", "k"), "v1beta/models/gemini-embedding-001:batchEmbedContents"),
    ("openai", llm.OpenAIEmbedder("m", "k"), "embeddings"), ("cohere", llm.CohereEmbedder("m", "k"), "v2/embed"),
])
def test_what_search_sends_passes(monkeypatch, kind, model, path):
    for query in (True, False):
        body = sent(monkeypatch, lambda: model.embed(["a", "b"], query))[0]
        assert bodies.checked("embedding", kind, path, body, {model.model})
        with pytest.raises(bodies.NotAllowed, match="may not use the model"):
            bodies.checked("embedding", kind, path, body, {"other"})


def test_what_sorts_passes(monkeypatch):
    model = llm.Reranker("m", "k", "https://x.example/rerank", sleep=lambda seconds: None)
    assert bodies.checked("rerank", "cohere", "v2/rerank", sent(monkeypatch, lambda: model.best("?", ["a", "b"], 2))[0], {"m"})


def said(*content):
    return {"model": "m", "messages": [{"role": "user", "content": list(content)}]}


@pytest.mark.parametrize("kind, body", [
    ("anthropic", {"model": "other", "messages": []}), ("anthropic", {"messages": []}), ("anthropic", []),
    ("anthropic", {"model": "m", "x": 1}), ("anthropic", {"model": "m", "fallbacks": [{"model": "other"}]}),
    ("anthropic", {"model": "m", "tools": [{"type": "x_1", "name": "x"}]}), ("anthropic", said({"type": "image"})),
    ("anthropic", said({"type": "document"})), ("anthropic", said("x")), ("anthropic", {"model": "m", "system": [{"type": "text"}]}),
    ("anthropic", said({"type": "tool_result", "tool_use_id": "1", "content": [{"type": "image"}]})),
    ("openai", {"model": "m", "x": 1}), ("openai", {"model": "m", "tools": [{"type": "x"}]}), ("openai", said({"type": "image_url"})),
    ("gemini", {"tools": [{"x": {}}]}), ("gemini", {"x": 1}), ("gemini", {"contents": [{"parts": [{"fileData": {"fileUri": "x"}}]}]}),
    ("gemini", {"systemInstruction": {"parts": [{"file_data": {"file_uri": "x"}}]}}),
    ("gemini", {"contents": [{"parts": [{"functionResponse": {"name": "x", "parts": []}}]}]}),
    ("ollama", {"model": "other", "messages": []}), ("ollama", {"model": "m", "X": 1}), ("ollama", said({"type": "x"})),
])
def test_nothing_else_passes(kind, body):
    with pytest.raises(bodies.NotAllowed):
        bodies.checked("main", kind, MODELS[kind][1], json.dumps(body).encode(), {"m"})


def test_what_is_read_twice_is_written_once():
    twice = b'{"model": "m", "messages": [], "tools": [{"type": "x"}], "tools": []}'
    assert json.loads(bodies.checked("main", "openai", "chat/completions", twice, {"m"})) == {"model": "m", "messages": [], "tools": []}
    assert b'"x"' not in bodies.checked("main", "openai", "chat/completions", twice, {"m"})
    for broken in (b"", b"{", b"\xff", b"[" * 100_000, b'{"model": "m", "messages": [], "response_format": NaN}'):
        with pytest.raises(bodies.NotAllowed):
            bodies.checked("main", "openai", "chat/completions", broken, {"m"})


def test_which_models(tmp_path):
    asked = []

    def upstream(request):
        asked.append(request)
        return httpx.Response(200, json={})

    plane = Plane(tmp_path, upstream=upstream)
    plane.client("admin").put("/api/providers/claude", json={"kind": "anthropic", "key": "k", "answer_models": ["offered"]})
    agent = plane.create(provider="claude", model="mine")
    mine = {"x-api-key": plane.run(agent)}
    gateway = TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http))

    def ask(model, **headers):
        return gateway.post("/llm/main/v1/messages", json={"model": model, "messages": []}, headers=mine | headers)

    assert ask("mine").status_code == ask("offered").status_code == 200  # the second for a trial in the checks
    reply = ask("other")
    assert reply.status_code == 403 and "add it under Model providers" in reply.json()["error"] and len(asked) == 2
    ask("mine", **{"anthropic-beta": bodies.ANTHROPIC_BETAS[0]})
    ask("mine", **{"anthropic-beta": f"{bodies.ANTHROPIC_BETAS[0]},x-1"})
    assert [one.headers.get("anthropic-beta") for one in asked[2:]] == [bodies.ANTHROPIC_BETAS[0], None]
