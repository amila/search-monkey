import io
import json
import urllib.error

import pytest

from search_monkey import llm
from search_monkey.config import load_settings


def fake_server(monkeypatch, *replies):
    """Each reply is a response body, or an HTTP status code to fail with."""
    sent, queue = [], list(replies)

    def urlopen(request, timeout, context=None):
        sent.append(request)
        reply = queue.pop(0)
        if isinstance(reply, int):
            raise urllib.error.HTTPError(
                request.full_url, reply, "no", {}, io.BytesIO(b"bad key SECRET")
            )
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    return sent


def answer(*parts):
    return {
        "candidates": [{"content": {"role": "model", "parts": list(parts)}}],
        "usageMetadata": {
            "promptTokenCount": 7, "candidatesTokenCount": 2, "thoughtsTokenCount": 3
        },
    }


CALL = {"functionCall": {"name": "search", "args": {"query": "x"}, "id": "c1"}, "thoughtSignature": "sig"}


def test_gemini_call_and_result_round_trip(monkeypatch):
    sent = fake_server(monkeypatch, answer(CALL), answer({"text": "done"}))
    model = llm.GeminiLLM("m", "SECRET")
    messages = [{"role": "system", "content": "rules"}, {"role": "user", "content": "q"}]
    tools = [{"name": "search", "description": "d", "parameters": {"type": "object"}}]

    reply = model.chat(messages, tools=tools)
    assert reply.tool_calls == [llm.ToolCall("search", {"query": "x"}, "c1")]
    assert (reply.prompt_tokens, reply.completion_tokens) == (7, 5)

    messages += [
        {"role": "assistant", "content": "", "tool_calls": reply.tool_calls, "raw": reply.raw},
        {"role": "tool", "name": "search", "call_id": "c1", "content": "hits"},
        {"role": "user", "content": "answer now"},
    ]
    assert model.chat(messages).content == "done"

    body = json.loads(sent[1].data)
    assert body["systemInstruction"] == {"parts": [{"text": "rules"}]}
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert body["contents"][1]["parts"] == [CALL]  # signature returned unchanged
    assert body["contents"][2]["parts"] == [
        {"functionResponse": {"name": "search", "response": {"result": "hits"}, "id": "c1"}},
        {"text": "answer now"},
    ]
    assert "SECRET" not in sent[1].full_url
    assert sent[1].get_header("X-goog-api-key") == "SECRET"


def test_gemini_retries_then_reports_without_the_key(monkeypatch):
    waits, reports = [], []
    fake_server(monkeypatch, 429, answer({"text": "ok"}), 400)
    model = llm.GeminiLLM("m", "SECRET", sleep=waits.append, report=reports.append)

    assert model.chat([{"role": "user", "content": "q"}]).content == "ok"
    assert waits == [5]
    assert "429" in reports[0] and "SECRET" not in reports[0]
    with pytest.raises(llm.LLMError) as error:
        model.chat([{"role": "user", "content": "q"}])
    assert "400" in str(error.value) and "SECRET" not in str(error.value)


def test_env_file_is_read_and_environment_wins(tmp_path, monkeypatch):
    for name in ("SEARCH_MONKEY_PROVIDER", "SEARCH_MONKEY_MODEL", "GEMINI_API_KEY", "SEARCH_MONKEY_NUM_CTX"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SEARCH_MONKEY_HOME", str(tmp_path))
    assert load_settings().provider == "ollama"

    (tmp_path / ".env").write_text('# note\nSEARCH_MONKEY_PROVIDER=gemini\nGEMINI_API_KEY="k1"\nSEARCH_MONKEY_MODEL=\n')
    settings = load_settings()
    assert (settings.provider, settings.model, settings.gemini_api_key) == (
        "gemini", "gemini-3.8-flash", "k1"
    )
    assert "k1" not in repr(settings)

    monkeypatch.setenv("SEARCH_MONKEY_PROVIDER", "ollama")
    assert load_settings().model.startswith("qwen")


def test_gemini_paces_requests_and_waits_as_long_as_asked(monkeypatch):
    waits = []

    def urlopen(request, timeout, context=None):
        if not waits:
            body = io.BytesIO(b"Quota exceeded. Please retry in 42.5s.")
            raise urllib.error.HTTPError(request.full_url, 429, "no", {}, body)
        return io.BytesIO(json.dumps(answer({"text": "ok"})).encode())

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    model = llm.GeminiLLM("m", "k", sleep=waits.append, report=lambda text: None, rpm=10)

    model.chat([{"role": "user", "content": "q"}])

    assert waits[0] == 43.5
    assert 5 < waits[1] <= 6  # the second attempt is spaced from the first
