"""What people are told when a model fails, and what is told while a question is answered."""

import io
import json
import urllib.error

import pytest

from search_monkey import llm, trouble

PER_DAY = {"error": {"code": 429, "message": "You exceeded your current quota. Please retry in 7.1s.", "details": [
    {"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}


@pytest.mark.parametrize("status, body, kind", [
    (400, {"error": {"message": "API key not valid. Please pass a valid API key."}}, "key"),
    (401, {"error": "unauthorized"}, "key"),
    (403, {"error": {"message": "Permission denied"}}, "key"),
    (403, {"error": "This monkey has used its 500 tokens for today. More are free at 00:00 UTC."}, "tokens"),
    (403, {"error": "Monkeys may only ask the model."}, ""),
    (402, {}, "used up"),
    (400, {"error": {"message": "Your credit balance is too low"}}, "used up"),
    (429, PER_DAY, "used up"),
    (429, {"error": {"message": "You exceeded your current quota, please check your plan and billing details."}}, "limit"),
    (404, {"error": "model 'x' not found"}, "model"),
    (502, {"error": "Cannot reach Google: ConnectError"}, "away"),
    (503, {"error": {"message": "overloaded"}}, "busy"),
    (400, {"error": {"message": "too long"}}, ""),
    (None, {}, "away"),
])
def test_what_an_error_means(status, body, kind):
    assert trouble.kind_of(status, json.dumps(body)) == kind


def test_says_it_in_plain_words():
    error = llm.ServiceError("key", "Gemini", "error 400: API key not valid", 400)
    assert str(error) == "Gemini did not accept the key (error 400: API key not valid)"
    found = trouble.explain(error)
    assert (found["title"], found["detail"], found["fix"]) == ("Gemini did not accept the key", "error 400: API key not valid", True)
    assert trouble.explain(TypeError("x"))["title"].startswith("Something went wrong")
    assert trouble.said_in('[{"error": {"message": "No  such\\nkey"}}]') == "No such key" and trouble.said_in("<html>") == "<html>"


def server(monkeypatch, *replies):
    """Each is a status with a body and headers, or what the model answers."""
    left = list(replies)

    def urlopen(request, timeout, context=None):
        reply = left.pop(0)
        if isinstance(reply, tuple):
            status, body, headers = reply
            raise urllib.error.HTTPError(request.full_url, status, "no", headers, io.BytesIO(json.dumps(body).encode()))
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    return left


GOOD = {"candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}]}
ASK = [{"role": "user", "content": "q"}]


def gemini(waits):
    return llm.GeminiLLM("m", "SECRET", sleep=waits.append, report=lambda text: None)


def test_waiting_is_told_and_outlasts_a_limit_per_minute(monkeypatch):
    limit = (429, {"error": {"message": "slow down SECRET"}}, {})
    server(monkeypatch, *[limit] * 4, GOOD)
    waits, told = [], []
    with trouble.heard_by(told.append):
        assert gemini(waits).chat(ASK).content == "ok"
    assert waits == [5, 15, 30, 60] == [one["wait"] for one in told]
    assert told[0]["said"] == "Gemini allows no more requests right now" and "SECRET" not in str(told)
    trouble.tell("nobody listens any more")
    assert len(told) == 4


def test_waits_as_long_as_the_service_says(monkeypatch):
    server(monkeypatch, (429, {}, {"retry-after": "40"}), GOOD)
    waits = []
    gemini(waits).chat(ASK)
    assert waits == [41]


@pytest.mark.parametrize("reply, kind", [
    ((429, PER_DAY, {}), "used up"), ((429, {}, {"retry-after": "9000"}), "used up"), ((400, {}, {}), ""), ((404, {}, {}), "model"),
])
def test_does_not_wait_for_what_waiting_cannot_change(monkeypatch, reply, kind):
    server(monkeypatch, reply)
    waits = []
    with pytest.raises(llm.ServiceError) as error:
        gemini(waits).chat(ASK)
    assert error.value.kind == kind and waits == []


def test_a_busy_service_gets_no_minute(monkeypatch):
    left = server(monkeypatch, *[(503, {}, {})] * 5)
    waits = []
    with pytest.raises(llm.ServiceError, match="Gemini is busy"):
        gemini(waits).chat(ASK)
    assert waits == [5, 15, 30] and len(left) == 1


def test_replies_without_an_answer(monkeypatch):
    def reply(reason, *parts):
        return {"candidates": [{"content": {"parts": list(parts)}, "finishReason": reason}]}

    server(monkeypatch, reply("SAFETY"), {"promptFeedback": {"blockReason": "OTHER"}},
           reply("MALFORMED_FUNCTION_CALL"), reply("MAX_TOKENS", {"text": "So far"}))
    model = gemini([])
    for _ in range(2):
        with pytest.raises(llm.ServiceError, match="declined"):
            model.chat(ASK)
    assert model.chat(ASK).why == "MALFORMED_FUNCTION_CALL"
    assert model.chat(ASK).cut
