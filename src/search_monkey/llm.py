"""The only module that talks to a model. Swap the provider here.

Messages are plain dicts: {"role", "content"}, plus "tool_calls" (a list of ToolCall)
on assistant messages and "name" on tool messages. A user message can carry "images", a list
of base64 pictures, which only Ollama is given.
"""

import json
import re
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from . import trouble
from .config import EMBEDDING_MODELS, KNOWN_RERANK_MODELS, Settings


class LLMError(RuntimeError):
    pass


class ServiceError(LLMError):
    """A service that did not do what it was asked. It says what happened in plain words, then what the service said."""

    def __init__(self, kind: str, name: str, detail: str = "", status: int | None = None, search: bool = False):
        """kind: one of trouble.KINDS. search: it is the model that searches, not the one that answers."""
        said = trouble.title(kind, name)
        super().__init__(f"{said} ({detail})" if detail else said)
        self.kind, self.name, self.detail, self.status, self.search = kind, name, detail, status, search


def _no_reply(name: str, reason: str, blocked: bool) -> ServiceError:
    return ServiceError("declined" if blocked else "empty", name, f"reason: {reason}" if reason else "")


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
    cut: bool = False  # it reached the most that it may write, so the rest is missing
    why: str = ""  # an empty one is empty, if the provider says so


class LLM(Protocol):
    model: str

    def chat(
        self, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None
    ) -> Reply: ...


class Embedder(Protocol):
    model: str

    def embed(self, texts: list[str], query: bool = False) -> list[list[float]]:
        """A vector for each text. Many models tell what is asked from what is searched."""
        ...


def _to_ollama(message: dict) -> dict:
    out = {"role": message["role"], "content": message["content"]}
    if message.get("tool_calls"):
        out["tool_calls"] = [
            {"function": {"name": c.name, "arguments": c.args}} for c in message["tool_calls"]
        ]
    if message["role"] == "tool":
        out["tool_name"] = message["name"]
    if message.get("images"):
        out["images"] = message["images"]
    return out


class OllamaLLM:
    """A model served by Ollama, by default on this machine."""

    URL = "http://127.0.0.1:11434"

    def __init__(self, model: str, url: str, num_ctx: int, think: bool = False, secret: str = ""):
        self.model = model
        self._headers = {"Content-Type": "application/json"}
        if secret:  # for a control plane's gateway; Ollama itself needs none
            self._headers["Authorization"] = f"Bearer {secret}"
        self._url = (url or self.URL).rstrip("/") + "/api/chat"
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
            self._url, json.dumps(body).encode(), self._headers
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
            body = exc.read().decode(errors="replace")
            raise ServiceError(trouble.kind_of(exc.code, body), "Ollama", f"error {exc.code}: {trouble.said_in(body)}", exc.code) from exc
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ServiceError("away" if isinstance(exc, OSError) else "", "Ollama", f"at {self._url}: {exc}") from exc
        return Reply(
            message.get("content") or "",
            calls,
            data.get("prompt_eval_count", 0),
            data.get("eval_count", 0),
            cut=data.get("done_reason") == "length",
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


def _asked_wait(error: urllib.error.HTTPError, said: str) -> float:
    """The seconds that a service asks to wait, or 0."""
    found = re.search(r"(?:retry|try again) in (?:(\d+)m)?([\d.]+)s", said)
    try:
        return int(found[1] or 0) * 60 + float(found[2]) if found else float(error.headers.get("retry-after") or 0)
    except ValueError:  # a date
        return 0


class _HostedLLM:
    """A model behind an HTTPS API: pacing, retries and errors that never show the key."""

    NAME = "The model server"
    RETRY_WAITS = (5, 15, 30)
    RETRY_CODES = (429, 500, 502, 503, 529)
    LIMIT_WAIT = 60  # once more after those, if too much was asked in a minute: then the minute is over
    MOST_WAIT = 120  # longer than that, nobody waits
    TIMEOUT = 120
    RETRY_WHEN_SLOW = True
    SEARCHES = False  # whether it is a model that searches

    def __init__(self, model: str, api_key: str, sleep=time.sleep, report=None, rpm: int = 0):
        self.model = model
        self._key = api_key
        # Seconds between requests, to stay under a requests-per-minute quota (0: no pacing).
        self._interval = 60 / rpm if rpm else 0
        self._last = float("-inf")
        self._pacing = threading.Lock()  # questions may run side by side
        self._sleep = sleep
        self._report = report or (lambda text: print(text, file=sys.stderr, flush=True))

    def _hide_key(self, text: str) -> str:
        return text.replace(self._key, "***") if self._key else text

    def _post(self, url: str, headers: dict, body: dict) -> dict:
        request = urllib.request.Request(
            url, json.dumps(body).encode(), {"Content-Type": "application/json"} | headers
        )
        for wait in (*self.RETRY_WAITS, self.LIMIT_WAIT, None):
            with self._pacing:
                if (early := self._last + self._interval - time.monotonic()) > 0:
                    self._sleep(early)
                self._last = time.monotonic()
            try:
                with urllib.request.urlopen(
                    request, timeout=self.TIMEOUT, context=_tls_context()
                ) as response:
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                said = self._hide_key(exc.read().decode(errors="replace"))
                kind, detail = trouble.kind_of(exc.code, said), f"error {exc.code}: {trouble.said_in(said)}"
                retry, cause = exc.code in self.RETRY_CODES and kind != "used up", exc
                if wait == self.LIMIT_WAIT and exc.code != 429:
                    wait = None
                # A quota error says how long to wait; retrying sooner fails again.
                if asked := _asked_wait(exc, said):
                    if asked > self.MOST_WAIT:
                        retry, kind = False, "used up" if kind == "limit" else kind
                    elif wait:
                        wait = max(wait, asked + 1)
            except (OSError, ValueError) as exc:
                kind, detail, retry, cause = "away", self._hide_key(str(exc)), True, exc
                if wait == self.LIMIT_WAIT:
                    wait = None
                if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
                    retry = self.RETRY_WHEN_SLOW
            if not retry or not wait:
                raise ServiceError(kind, self.NAME, detail, getattr(cause, "code", None), self.SEARCHES) from cause
            self._report(f"{trouble.title(kind, self.NAME)} ({detail})\n  trying again in {wait} s")
            trouble.tell(trouble.title(kind, self.NAME), detail, wait=wait)
            self._sleep(wait)
        raise AssertionError("unreachable")


GEMINI_BLOCKED = ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII")


class GeminiLLM(_HostedLLM):
    """Google's Gemini API. Document text is sent to Google."""

    NAME = "Gemini"
    URL = "https://generativelanguage.googleapis.com"

    def __init__(self, model: str, api_key: str, url: str = "", **options):
        super().__init__(model, api_key, **options)
        self._url = f"{(url or self.URL).rstrip('/')}/v1beta/models/{model}:generateContent"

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
        # The key goes in a header, never in the URL, so it does not end up in logs.
        data = self._post(self._url, {"x-goog-api-key": self._key}, body)
        try:
            if blocked := (data.get("promptFeedback") or {}).get("blockReason"):
                raise _no_reply(self.NAME, blocked, True)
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
            reason = str(candidate.get("finishReason") or "")
            if not text and not calls and reason in GEMINI_BLOCKED:
                raise _no_reply(self.NAME, reason, True)
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMError(f"Unexpected reply from Gemini: {str(data)[:300]}") from exc
        return Reply(
            text,
            calls,
            usage.get("promptTokenCount", 0),
            usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0),
            content,
            cut=reason == "MAX_TOKENS",
            why="" if reason == "STOP" else reason,
        )


def _closed(schema: dict) -> dict:
    """Structured output needs every object to forbid extra properties."""
    if schema.get("type") == "array":
        return schema | {"items": _closed(schema.get("items", {}))}
    if schema.get("type") != "object":
        return schema
    properties = {name: _closed(value) for name, value in schema.get("properties", {}).items()}
    return schema | {"properties": properties, "additionalProperties": False}


def _to_openai(message: dict) -> dict:
    role = message["role"]
    if role == "tool":
        return {"role": role, "tool_call_id": message.get("call_id") or message["name"],
                "content": message["content"]}
    out = {"role": role, "content": message["content"]}
    if message.get("tool_calls"):
        out["tool_calls"] = [
            {
                "id": c.id or c.name,
                "type": "function",
                "function": {"name": c.name, "arguments": json.dumps(c.args)},
            }
            for c in message["tool_calls"]
        ]
    return out


def _arguments(text) -> dict:
    """A model can produce broken JSON; the tool then reports the missing arguments."""
    try:
        args = json.loads(text or "{}")
    except (ValueError, TypeError):
        return {}
    return args if isinstance(args, dict) else {}


class OpenAILLM(_HostedLLM):
    """OpenAI, or any server with the same chat completions API."""

    URL = "https://api.openai.com/v1"
    TIMEOUT = 600

    def __init__(self, model: str, api_key: str, url: str = "", **options):
        super().__init__(model, api_key, **options)
        self._url = (url or self.URL).rstrip("/") + "/chat/completions"

    def chat(
        self, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None
    ) -> Reply:
        body = {"model": self.model, "messages": [_to_openai(m) for m in messages]}
        if tools:
            body["tools"] = [{"type": "function", "function": tool} for tool in tools]
        if schema:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "reply", "strict": True, "schema": _closed(schema)},
            }
        headers = {"Authorization": f"Bearer {self._key}"} if self._key else {}
        try:
            data = self._post(self._url, headers, body)
        except ServiceError as exc:
            if not schema or exc.status not in (400, 422):
                raise
            # Not every compatible server takes a schema; ask in words instead.
            del body["response_format"]
            body["messages"].append(
                {"role": "user", "content": "Reply with only JSON matching this schema: "
                 + json.dumps(schema)}
            )
            data = self._post(self._url, headers, body)
        try:
            message = data["choices"][0]["message"]
            calls = [
                ToolCall(c["function"]["name"], _arguments(c["function"].get("arguments")), c.get("id"))
                for c in message.get("tool_calls") or []
            ]
            usage = data.get("usage") or {}
            reason = str(data["choices"][0].get("finish_reason") or "")
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMError(f"Unexpected reply from the model server: {str(data)[:300]}") from exc
        return Reply(
            message.get("content") or "",
            calls,
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
            cut=reason == "length",
            why="" if reason == "stop" else reason,
        )


# Where Cohere speaks OpenAI's language.
COHERE_CHAT = "compatibility/v1"
COHERE_RPM = 18  # the free key takes 20 requests a minute


def _cohere(settings: Settings, key: str, url: str) -> OpenAILLM:
    llm = OpenAILLM(settings.model, key, f"{url.rstrip('/')}/{COHERE_CHAT}", rpm=settings.requests_per_minute or COHERE_RPM)
    llm.NAME = "Cohere"
    return llm


THINKING_BLOCKS = ("thinking", "redacted_thinking")


def _to_anthropic(messages: list[dict]) -> tuple[str, list[dict]]:
    """Split off the system text and put neighbouring user blocks in one message."""
    system: list[str] = []
    turns: list[dict] = []
    # A thinking block is only valid with the history it was written after. Once old
    # tool results have been removed to save space, leave the blocks out.
    edited = any(m.get("elided") for m in messages)

    def add_user(block: dict) -> None:
        if not turns or turns[-1]["role"] != "user":
            turns.append({"role": "user", "content": []})
        turns[-1]["content"].append(block)

    for message in messages:
        role = message["role"]
        if role == "system":
            system.append(message["content"])
        elif role == "user":
            add_user({"type": "text", "text": message["content"]})
        elif role == "tool":
            add_user({"type": "tool_result", "tool_use_id": message.get("call_id"),
                      "content": message["content"]})
        else:
            blocks = (message.get("raw") or {}).get("content")
            if not blocks:
                blocks = [{"type": "text", "text": message["content"]}] if message["content"] else []
                blocks += [
                    {"type": "tool_use", "id": c.id, "name": c.name, "input": c.args}
                    for c in message.get("tool_calls") or []
                ]
            if edited:
                blocks = [b for b in blocks if b.get("type") not in THINKING_BLOCKS]
            turns.append({"role": "assistant",
                          "content": blocks or [{"type": "text", "text": "(no reply)"}]})
    return "\n\n".join(system), turns


class AnthropicLLM(_HostedLLM):
    """Anthropic's Claude API. Document text is sent to Anthropic."""

    NAME = "Claude"
    URL = "https://api.anthropic.com"
    TIMEOUT = 600
    MAX_TOKENS = 16000
    # Models whose safety classifiers can decline a request; the API then retries it
    # on a fallback model if asked to.
    FALLBACK_MODELS = ("claude-fable-5", "claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6")

    def __init__(
        self, model: str, api_key: str, url: str = "", direct: bool | None = None, **options
    ):
        """direct: whether the URL leads to Anthropic itself, by default only without one."""
        super().__init__(model, api_key, **options)
        self._url = (url or self.URL).rstrip("/") + "/v1/messages"
        self._direct = not url if direct is None else direct

    def chat(
        self, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None
    ) -> Reply:
        system, turns = _to_anthropic(messages)
        body = {"model": self.model, "max_tokens": self.MAX_TOKENS, "messages": turns}
        headers = {"x-api-key": self._key, "anthropic-version": "2023-06-01"}
        if system:
            body["system"] = system
        if tools:
            body["tools"] = [
                {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                for t in tools
            ]
        else:
            # "No more tool calls" must not change the tool list mid-conversation.
            earlier = next(
                (tools for m in reversed(messages) if (tools := (m.get("raw") or {}).get("tools"))),
                None,
            )
            if earlier:
                body["tools"], body["tool_choice"] = earlier, {"type": "none"}
        if schema:
            body["output_config"] = {"format": {"type": "json_schema", "schema": _closed(schema)}}
        if self._direct:
            body["cache_control"] = {"type": "ephemeral"}  # the loop resends the history
            if self.model.startswith(self.FALLBACK_MODELS):
                headers["anthropic-beta"] = "server-side-fallback-2026-07-01"
                body["fallbacks"] = "default"
        data = self._post(self._url, headers, body)
        try:
            content, stop = data["content"], data.get("stop_reason")
            text = "".join(b["text"] for b in content if b["type"] == "text")
            calls = [
                ToolCall(b["name"], b.get("input") or {}, b["id"])
                for b in content
                if b["type"] == "tool_use"
            ]
            usage = data.get("usage") or {}
        except (KeyError, TypeError, AttributeError) as exc:
            raise LLMError(f"Unexpected reply from Claude: {str(data)[:300]}") from exc
        if stop == "refusal":
            raise ServiceError("declined", self.NAME)
        if stop == "schema_enforcement_failed" or (stop == "max_tokens" and calls):
            raise LLMError(f"Claude's reply was unusable (stopped: {stop}).")
        read = sum(
            usage.get(name) or 0
            for name in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        )
        raw = {"content": content, "tools": body.get("tools")}
        return Reply(text, calls, read, usage.get("output_tokens") or 0, raw, cut=stop == "max_tokens")


def _worded(model: str, texts: list[str], query: bool) -> list[str]:
    """The texts as the makers of the model say to write them. Without this it finds less."""
    name = model.rsplit("/", 1)[-1]
    if name.startswith(("embeddinggemma", "gemini-embedding-2")):
        before = "task: search result | query: " if query else "title: none | text: "
    elif name.startswith("nomic-embed-text"):
        before = "search_query: " if query else "search_document: "
    elif name.startswith("qwen3-embedding") and query:
        before = "Instruct: Given a question, retrieve passages that answer it\nQuery: "
    else:
        before = ""
    return [before + text for text in texts]


def _vectors(found, count: int) -> list[list[float]]:
    """As many as were asked for, all of numbers and of one length. Raises LLMError."""
    good = (
        isinstance(found, list) and len(found) == count
        and all(isinstance(v, list) and v and len(v) == len(found[0]) for v in found)
        and all(type(n) in (int, float) for v in found for n in v)
    )
    if not good:
        raise LLMError("Unexpected reply from the embedding model")
    return found


class OllamaEmbedder:
    def __init__(self, model: str, url: str = "", secret: str = ""):
        self.model = model
        self._headers = {"Content-Type": "application/json"}
        if secret:
            self._headers["Authorization"] = f"Bearer {secret}"
        self._url = (url or OllamaLLM.URL).rstrip("/") + "/api/embed"

    def embed(self, texts: list[str], query: bool = False) -> list[list[float]]:
        body = {"model": self.model, "input": _worded(self.model, texts, query)}
        request = urllib.request.Request(self._url, json.dumps(body).encode(), self._headers)
        try:
            with urllib.request.urlopen(request, timeout=900) as response:
                found = json.load(response)["embeddings"]
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")
            raise ServiceError(
                trouble.kind_of(exc.code, body), "Ollama", f"error {exc.code}: {trouble.said_in(body)}", exc.code, True) from exc
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ServiceError("away" if isinstance(exc, OSError) else "", "Ollama", f"at {self._url}: {exc}", search=True) from exc
        return _vectors(found, len(texts))


class GeminiEmbedder(_HostedLLM):
    """Google's Gemini API. Document text is sent to Google."""

    NAME = "Gemini"
    SEARCHES = True
    DIMENSIONS = 768  # a quarter of the usual, for little loss

    def __init__(self, model: str, api_key: str, url: str = "", **options):
        super().__init__(model, api_key, **options)
        self._url = f"{(url or GeminiLLM.URL).rstrip('/')}/v1beta/models/{model}:batchEmbedContents"

    def embed(self, texts: list[str], query: bool = False) -> list[list[float]]:
        about = {"model": f"models/{self.model}", "outputDimensionality": self.DIMENSIONS}
        if self.model.startswith("gemini-embedding-001"):  # later ones are told in the text
            about["taskType"] = "RETRIEVAL_QUERY" if query else "RETRIEVAL_DOCUMENT"
        body = {"requests": [
            about | {"content": {"parts": [{"text": text}]}} for text in _worded(self.model, texts, query)
        ]}
        data = self._post(self._url, {"x-goog-api-key": self._key}, body)
        try:
            found = [one["values"] for one in data["embeddings"]]
        except (KeyError, TypeError) as exc:
            raise LLMError("Unexpected reply from the embedding model") from exc
        return _vectors(found, len(texts))


class OpenAIEmbedder(_HostedLLM):
    """OpenAI, or any server with the same embeddings API."""

    SEARCHES = True

    def __init__(self, model: str, api_key: str, url: str = "", **options):
        super().__init__(model, api_key, **options)
        self._url = (url or OpenAILLM.URL).rstrip("/") + "/embeddings"

    def embed(self, texts: list[str], query: bool = False) -> list[list[float]]:
        headers = {"Authorization": f"Bearer {self._key}"} if self._key else {}
        data = self._post(self._url, headers, {"model": self.model, "input": _worded(self.model, texts, query)})
        try:
            found = [one["embedding"] for one in sorted(data["data"], key=lambda one: one["index"])]
        except (KeyError, TypeError) as exc:
            raise LLMError("Unexpected reply from the embedding model") from exc
        return _vectors(found, len(texts))


class CohereEmbedder(_HostedLLM):
    """Cohere's API. Document text is sent to Cohere."""

    NAME = "Cohere"
    SEARCHES = True
    URL = "https://api.cohere.com"
    DIMENSIONS = 1024  # half of the usual or less, for little loss

    def __init__(self, model: str, api_key: str, url: str = "", **options):
        super().__init__(model, api_key, **options)
        self._url = (url or self.URL).rstrip("/") + "/v2/embed"

    def embed(self, texts: list[str], query: bool = False) -> list[list[float]]:
        body = {"model": self.model, "input_type": "search_query" if query else "search_document",
                "texts": texts, "embedding_types": ["float"]}
        if not re.search(r"-v[1-3]\.", self.model):  # the early ones have one length, and refuse to be told
            body["output_dimension"] = self.DIMENSIONS
        data = self._post(self._url, {"Authorization": f"Bearer {self._key}"}, body)
        try:
            found = data["embeddings"]["float"]
        except (KeyError, TypeError) as exc:
            raise LLMError("Unexpected reply from the embedding model") from exc
        return _vectors(found, len(texts))


def build_embedder(settings: Settings) -> Embedder:
    """The model behind search by meaning, which is a choice of its own."""
    provider, model = settings.embedding_provider, settings.embedding_model
    url, key = settings.embedding_url, settings.embedding_key
    if provider not in EMBEDDING_MODELS:
        raise LLMError(f"The provider {provider} has no embedding models")
    if not model:
        raise LLMError(f"Name an embedding model for the {provider} provider")
    if settings.gateway:
        url, key = f"{settings.gateway}/embedding", settings.gateway_secret
    if provider == "ollama":
        return OllamaEmbedder(model, url, key)
    if not key and not (provider == "openai" and url):
        raise LLMError(f"No API key for the embedding provider {provider}")
    if provider == "gemini":
        return GeminiEmbedder(model, key, url)
    if provider == "cohere":
        return CohereEmbedder(model, key, url)
    return OpenAIEmbedder(model, key, url)


class Reranker(_HostedLLM):
    """A model that reads the question and a text together, and says how well they fit.

    Cohere's API, which vLLM, llama.cpp and OpenRouter speak too.
    """

    NAME = "The reranking model"
    # Someone waits, and there is an answer without it: see meaning.Search.
    RETRY_WAITS = (2,)
    LIMIT_WAIT = 0
    MOST_WAIT = 20
    SEARCHES = True
    TIMEOUT = 60
    RETRY_WHEN_SLOW = False  # a machine that is too slow would only have to do the same twice

    def __init__(self, model: str, api_key: str, url: str, sleep=time.sleep, report=None):
        super().__init__(model, api_key, sleep, report)
        self._url = url

    def best(self, query: str, texts: list[str], limit: int) -> list[int]:
        """The places in texts of those that fit the query best, best first."""
        body = {"model": self.model, "query": query, "documents": texts, "top_n": min(limit, len(texts))}
        headers = {"Authorization": f"Bearer {self._key}"} if self._key else {}
        data = self._post(self._url, headers, body)
        try:
            scores = {one["index"]: float(one["relevance_score"]) for one in data["results"]}
            if not scores or not all(type(place) is int and 0 <= place < len(texts) for place in scores):
                raise ValueError("no such text")
        except (KeyError, TypeError, ValueError) as exc:
            raise LLMError(f"Unexpected reply from the reranking model: {self._hide_key(str(data))[:300]}") from exc
        return sorted(scores, key=lambda place: (-scores[place], place))[:limit]


def build_reranker(settings: Settings) -> Reranker | None:
    """None for an agent that reads the results in the order they were found."""
    provider, model = settings.rerank_provider, settings.rerank_model
    url, key = settings.rerank_url, settings.rerank_key
    if not provider:
        return None
    if provider not in KNOWN_RERANK_MODELS:
        raise LLMError(f"The provider {provider} has no reranking models")
    if not model:
        raise LLMError(f"Name a reranking model for the {provider} provider")
    if settings.gateway:
        url, key = f"{settings.gateway}/rerank", settings.gateway_secret
    elif provider == "cohere":
        url = url or CohereEmbedder.URL
        if not key:
            raise LLMError("No API key for the reranking provider cohere")
    elif not url:
        raise LLMError("OpenAI has no reranking models. Give the address of a server that has them")
    return Reranker(model, key, f"{url.rstrip('/')}/{'v2/' if provider == 'cohere' else ''}rerank")


VISION_NUM_CTX = 8192  # one picture and what is written about it


def build_vision_llm(settings: Settings) -> LLM:
    """The model that reads pictures. Always Ollama, so that no hosted service is sent pages."""
    same_server = settings.provider == "ollama"
    # The same model with another context size would be loaded again for every switch.
    same_model = same_server and settings.vision_model == settings.model
    url = settings.llm_url if same_server else ""
    if settings.gateway:
        url = f"{settings.gateway}/vision"
    return OllamaLLM(
        settings.vision_model, url, settings.num_ctx if same_model else VISION_NUM_CTX,
        secret=settings.gateway_secret,
    )


def _through_gateway(settings: Settings) -> LLM:
    """The provider's own API, at the control plane, which adds the key and passes it on."""
    url, secret = f"{settings.gateway}/main", settings.gateway_secret
    if not settings.model:
        raise LLMError(f"Name a model for the {settings.provider} provider")
    if settings.provider == "ollama":
        return OllamaLLM(settings.model, url, settings.num_ctx, settings.think, secret)
    if settings.provider == "gemini":
        return GeminiLLM(settings.model, secret, url, rpm=settings.gemini_rpm)
    rpm = settings.requests_per_minute
    if settings.provider == "openai":
        return OpenAILLM(settings.model, secret, url, rpm=rpm)
    if settings.provider == "cohere":
        return _cohere(settings, secret, url)
    if settings.provider == "anthropic":
        return AnthropicLLM(settings.model, secret, url, direct=not settings.llm_url, rpm=rpm)
    raise LLMError(f"Unknown provider: {settings.provider}")


def build_llm(settings: Settings) -> LLM:
    provider = settings.provider
    if settings.gateway:
        return _through_gateway(settings)
    if provider == "ollama":
        return OllamaLLM(settings.model, settings.llm_url, settings.num_ctx, settings.think)
    if provider == "gemini":
        key = settings.api_key or settings.gemini_api_key
        if not key:
            raise LLMError("GEMINI_API_KEY is empty; add it to the .env file")
        return GeminiLLM(settings.model, key, rpm=settings.gemini_rpm)
    if provider not in ("openai", "anthropic", "cohere"):
        raise LLMError(f"Unknown provider: {provider}")
    if not settings.model:
        raise LLMError(f"Name a model for the {provider} provider")
    # A server of your own may need no key.
    if not settings.api_key and not (provider == "openai" and settings.llm_url):
        raise LLMError(f"No API key for the {provider} provider")
    if provider == "cohere":
        return _cohere(settings, settings.api_key, settings.llm_url or CohereEmbedder.URL)
    kind = OpenAILLM if provider == "openai" else AnthropicLLM
    return kind(settings.model, settings.api_key, settings.llm_url, rpm=settings.requests_per_minute)
