"""The OpenAI-style and Claude clients, against a fake server."""

import json
from dataclasses import replace

import pytest

from search_monkey import agent, llm
from search_monkey.config import Settings
from test_llm import fake_server

TOOLS = [{"name": "search", "description": "d", "parameters": {"type": "object"}}]
SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]}
QUESTION = [{"role": "system", "content": "rules"}, {"role": "user", "content": "q"}]


def openai_reply(content="", calls=None):
    message = {"role": "assistant", "content": content, "tool_calls": calls}
    return {"choices": [{"message": message}], "usage": {"prompt_tokens": 7, "completion_tokens": 2}}


def after(reply):
    return [
        *QUESTION,
        {"role": "assistant", "content": reply.content, "tool_calls": reply.tool_calls,
         "raw": reply.raw},
        {"role": "tool", "name": "search", "call_id": reply.tool_calls[0].id, "content": "hits"},
        {"role": "user", "content": "answer now"},
    ]


def test_openai_tool_round_trip(monkeypatch):
    call = {"id": "c1", "type": "function", "function": {"name": "search", "arguments": '{"query": "x"}'}}
    sent = fake_server(monkeypatch, openai_reply(None, [call]), openai_reply("done"))
    model = llm.OpenAILLM("m", "SECRET", "http://localhost:1234/v1")

    reply = model.chat(QUESTION, tools=TOOLS)
    assert reply.tool_calls == [llm.ToolCall("search", {"query": "x"}, "c1")]
    assert (reply.content, reply.prompt_tokens, reply.completion_tokens) == ("", 7, 2)
    assert model.chat(after(reply)).content == "done"

    assert sent[0].full_url == "http://localhost:1234/v1/chat/completions"
    assert sent[0].get_header("Authorization") == "Bearer SECRET"
    messages = json.loads(sent[1].data)["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool", "user"]
    assert messages[2]["tool_calls"] == [
        {"id": "c1", "type": "function", "function": {"name": "search", "arguments": '{"query": "x"}'}}
    ]
    assert messages[3]["tool_call_id"] == "c1"


def test_openai_server_without_schema_support(monkeypatch):
    sent = fake_server(monkeypatch, 400, openai_reply('{"title": "t"}'))
    model = llm.OpenAILLM("m", "", "http://localhost:1234/v1")

    assert model.chat(QUESTION, schema=SCHEMA).content == '{"title": "t"}'
    first, second = (json.loads(request.data) for request in sent)
    assert first["response_format"]["json_schema"]["schema"]["additionalProperties"] is False
    assert "response_format" not in second and "schema" in second["messages"][-1]["content"]


THINKING = {"type": "thinking", "thinking": "", "signature": "sig"}
CALL = {"type": "tool_use", "id": "t1", "name": "search", "input": {"query": "x"}}


def claude_reply(*content, stop="end_turn"):
    usage = {"input_tokens": 3, "cache_read_input_tokens": 4, "output_tokens": 2}
    return {"content": list(content), "stop_reason": stop, "usage": usage}


def test_claude_tool_round_trip(monkeypatch):
    sent = fake_server(
        monkeypatch,
        claude_reply(THINKING, CALL, stop="tool_use"),
        claude_reply({"type": "text", "text": "done"}),
    )
    model = llm.AnthropicLLM("claude-opus-5-6", "SECRET")

    reply = model.chat(QUESTION, tools=TOOLS)
    assert reply.tool_calls == [llm.ToolCall("search", {"query": "x"}, "t1")]
    assert (reply.prompt_tokens, reply.completion_tokens) == (7, 2)
    assert model.chat(after(reply)).content == "done"  # no tools allowed this time

    request = sent[1]
    assert request.full_url == "https://api.anthropic.com/v1/messages"
    assert request.get_header("X-api-key") == "SECRET"
    body = json.loads(request.data)
    assert body["system"] == "rules"
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["messages"][1]["content"] == [THINKING, CALL]  # returned unchanged
    assert body["messages"][2]["content"] == [
        {"type": "tool_result", "tool_use_id": "t1", "content": "hits"},
        {"type": "text", "text": "answer now"},
    ]
    assert body["tools"][0]["name"] == "search" and body["tool_choice"] == {"type": "none"}
    assert body["fallbacks"] == "default"


def test_claude_drops_thinking_once_history_was_trimmed(monkeypatch):
    sent = fake_server(monkeypatch, claude_reply(THINKING, CALL, stop="tool_use"), claude_reply())
    model = llm.AnthropicLLM("claude-opus-5-6", "k")
    messages = after(model.chat(QUESTION, tools=TOOLS))
    messages[3]["content"] = "x" * 100_000
    agent.fit_context(messages, 8000)
    model.chat(messages, tools=TOOLS)

    body = json.loads(sent[1].data)
    assert body["messages"][1]["content"] == [CALL]
    assert body["messages"][2]["content"][0]["content"] == agent.ELIDED


def test_claude_schema_refusal_and_other_address(monkeypatch):
    sent = fake_server(monkeypatch, claude_reply(), claude_reply(stop="refusal"))
    model = llm.AnthropicLLM("claude-opus-5-6", "k", "http://proxy.local")

    model.chat(QUESTION, schema=SCHEMA)
    body = json.loads(sent[0].data)
    assert body["output_config"]["format"]["schema"]["additionalProperties"] is False
    assert "fallbacks" not in body and "cache_control" not in body
    with pytest.raises(llm.LLMError, match="declined"):
        model.chat(QUESTION)


@pytest.mark.parametrize(
    "provider, extra, kind",
    [
        ("ollama", {}, llm.OllamaLLM),
        ("gemini", {"api_key": "k"}, llm.GeminiLLM),
        ("openai", {"api_key": "k"}, llm.OpenAILLM),
        ("openai", {"llm_url": "http://localhost:8000/v1"}, llm.OpenAILLM),
        ("anthropic", {"api_key": "k"}, llm.AnthropicLLM),
        ("cohere", {"api_key": "k"}, llm.OpenAILLM),
    ],
)
def test_build_llm(tmp_path, provider, extra, kind):
    settings = Settings(tmp_path, tmp_path, ":memory:", provider=provider, model="m", **extra)
    assert type(llm.build_llm(settings)) is kind


@pytest.mark.parametrize("provider", ["gemini", "openai", "anthropic", "cohere"])
def test_build_llm_needs_a_key_and_a_known_provider(tmp_path, provider):
    settings = Settings(tmp_path, tmp_path, ":memory:", provider=provider, model="m")
    with pytest.raises(llm.LLMError):
        llm.build_llm(settings)


def test_cohere_speaks_openais_language_at_an_address_of_its_own(tmp_path):
    settings = Settings(tmp_path, tmp_path, ":memory:", provider="cohere", model="m", api_key="k")
    model = llm.build_llm(settings)
    assert model._url == "https://api.cohere.com/compatibility/v1/chat/completions"
    assert model._interval == 60 / llm.COHERE_RPM  # the free key takes few requests a minute
    inside = llm.build_llm(replace(settings, api_key="", gateway="http://control:8100/llm", gateway_secret="s", requests_per_minute=60))
    assert (inside._url, inside._key, inside._interval) == ("http://control:8100/llm/main/compatibility/v1/chat/completions", "s", 1)
