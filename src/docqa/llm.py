"""The only module that talks to a model. Swap the provider here.

Messages are plain dicts: {"role", "content"}, plus "tool_calls" (a list of ToolCall)
on assistant messages and "name" on tool messages.
"""

import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


class LLMError(RuntimeError):
    pass


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: dict
    id: str | None = None


@dataclass(frozen=True)
class Reply:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # The provider's own form of the message, for providers that need it sent back unchanged.
    raw: dict | None = None


class LLM(Protocol):
    model: str

    def chat(
        self, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None
    ) -> Reply: ...


def _to_ollama(message: dict) -> dict:
    out = {"role": message["role"], "content": message["content"]}
    if message.get("tool_calls"):
        out["tool_calls"] = [
            {"function": {"name": c.name, "arguments": c.args}} for c in message["tool_calls"]
        ]
    if message["role"] == "tool":
        out["tool_name"] = message["name"]
    return out


class OllamaLLM:
    """A model served by Ollama, by default on this machine."""

    def __init__(self, model: str, url: str, num_ctx: int, think: bool = False):
        self.model = model
        self._url = url.rstrip("/") + "/api/chat"
        self._num_ctx = num_ctx
        self._think = think

    def chat(
        self, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None
    ) -> Reply:
        body = {
            "model": self.model,
            "messages": [_to_ollama(m) for m in messages],
            "stream": False,
            "think": self._think,
            "options": {
                "num_ctx": self._num_ctx,
                "temperature": 0,
                "presence_penalty": 0,
                "num_predict": 4096,
            },
        }
        if tools:
            body["tools"] = [{"type": "function", "function": tool} for tool in tools]
        if schema:
            body["format"] = schema
        request = urllib.request.Request(
            self._url, json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=900) as response:
                data = json.load(response)
            message = data["message"]
            calls = [
                ToolCall(c["function"]["name"], c["function"].get("arguments") or {})
                for c in message.get("tool_calls") or []
            ]
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:300]
            raise LLMError(f"Model server error {exc.code}: {detail}") from exc
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise LLMError(f"Cannot use the model server at {self._url}: {exc}") from exc
        return Reply(
            message.get("content") or "",
            calls,
            data.get("prompt_eval_count", 0),
            data.get("eval_count", 0),
        )


def _to_gemini(messages: list[dict]) -> tuple[str, list[dict]]:
    """Split off the system text and merge neighbouring turns of the same role."""
    system: list[str] = []
    contents: list[dict] = []

    def add(role: str, parts: list[dict]) -> None:
        if contents and contents[-1]["role"] == role == "user":
            contents[-1]["parts"] += parts
        else:
            contents.append({"role": role, "parts": parts})

    for message in messages:
        role = message["role"]
        if role == "system":
            system.append(message["content"])
        elif role == "user":
            add("user", [{"text": message["content"]}])
        elif role == "tool":
            response = {"name": message["name"], "response": {"result": message["content"]}}
            if message.get("call_id"):
                response["id"] = message["call_id"]
            add("user", [{"functionResponse": response}])
        else:
            # Sent back exactly as received: it carries the thought signatures.
            parts = (message.get("raw") or {}).get("parts")
            if not parts:
                parts = [{"text": message["content"]}] if message["content"] else []
                parts += [
                    {"functionCall": {"name": c.name, "args": c.args}}
                    for c in message.get("tool_calls") or []
                ]
            add("model", parts or [{"text": "(no reply)"}])
    return "\n\n".join(system), contents


SYSTEM_CA_FILE = Path("/etc/ssl/cert.pem")


def _tls_context() -> ssl.SSLContext:
    """A verifying context. python.org builds on macOS start with no certificates."""
    context = ssl.create_default_context()
    if not context.get_ca_certs() and SYSTEM_CA_FILE.is_file():
        context.load_verify_locations(SYSTEM_CA_FILE)
    return context


class GeminiLLM:
    """Google's Gemini API. Document text is sent to Google."""

    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    RETRY_WAITS = (5, 15, 30)
    TIMEOUT = 120

    def __init__(self, model: str, api_key: str, sleep=time.sleep, report=None, rpm: int = 0):
        self.model = model
        self._key = api_key
        # Seconds between requests, to stay under a requests-per-minute quota (0: no pacing).
        self._interval = 60 / rpm if rpm else 0
        self._last = float("-inf")
        self._sleep = sleep
        self._report = report or (lambda text: print(text, file=sys.stderr, flush=True))

    def chat(
        self, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None
    ) -> Reply:
        system, contents = _to_gemini(messages)
        body = {"contents": contents, "generationConfig": {"maxOutputTokens": 8192}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if tools:
            body["tools"] = [{"functionDeclarations": tools}]
        if schema:
            body["generationConfig"]["responseMimeType"] = "application/json"
            body["generationConfig"]["responseJsonSchema"] = schema
        data = self._post(body)
        try:
            candidate = data["candidates"][0]
            content = candidate.get("content") or {}
            parts = content.get("parts") or []
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            calls = [
                ToolCall(c["name"], c.get("args") or {}, c.get("id"))
                for p in parts
                if (c := p.get("functionCall"))
            ]
            usage = data.get("usageMetadata") or {}
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMError(f"Unexpected reply from Gemini: {str(data)[:300]}") from exc
        return Reply(
            text,
            calls,
            usage.get("promptTokenCount", 0),
            usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0),
            content,
        )

    def _post(self, body: dict) -> dict:
        request = urllib.request.Request(
            self.URL.format(model=self.model),
            json.dumps(body).encode(),
            # In a header, never in the URL, so the key does not end up in logs.
            {"Content-Type": "application/json", "x-goog-api-key": self._key},
        )
        for wait in (*self.RETRY_WAITS, None):
            if (early := self._last + self._interval - time.monotonic()) > 0:
                self._sleep(early)
            self._last = time.monotonic()
            try:
                with urllib.request.urlopen(
                    request, timeout=self.TIMEOUT, context=_tls_context()
                ) as response:
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode(errors="replace").replace(self._key, "***")
                problem = f"Gemini error {exc.code}: {' '.join(detail.split())[:400]}"
                retry, cause = exc.code in (429, 500, 503), exc
                # A quota error says how long to wait; retrying sooner fails again.
                if wait is not None and (asked := re.search(r"retry in ([\d.]+)s", detail)):
                    wait = max(wait, float(asked[1]) + 1)
            except (OSError, ValueError) as exc:
                problem, retry, cause = f"Cannot reach Gemini: {exc}", True, exc
            if not retry or wait is None:
                raise LLMError(problem) from cause
            self._report(f"{problem}\n  trying again in {wait} s")
            self._sleep(wait)
        raise AssertionError("unreachable")
