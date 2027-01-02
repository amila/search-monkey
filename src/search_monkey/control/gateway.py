"""What agents can reach, and all they can reach: a heartbeat, and their model.

The agent's secret stands in for the provider's key, which is added here and never leaves.
"""

import json
import re
import time
from collections import Counter

import httpx
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from ..config import PROVIDERS
from . import agents, bodies
from .add_ons import AddOnError, AddOns
from .connectors import left_out, reader
from .db import Database
from .feeds import Feed, Feeds
from .passwords import Passwords, VaultError
from .settings import ControlSettings
from .stores import MAX_FILE, StoreError, Stores
from .supervisor import Supervisor, hash_of

MAX_HEARTBEAT = 64 * 1024
MAX_BODY = 48 * 1024 * 1024  # pages as pictures are large
TIMEOUT = 900
MAX_FETCHES = 4
MAX_LOOKUPS = 4  # in add-ons, at once for each agent
MAX_ARGS = 32 * 1024
MAX_CALLS = 16  # at once for each agent, so that one cannot use up the gateway

# The provider's usual address, what an agent may call there, and how the key is sent.
KINDS = {
    "ollama": ("", re.compile(r"api/chat"), None),
    "gemini": ("https://generativelanguage.googleapis.com",
               re.compile(r"v1beta/models/[A-Za-z0-9._-]+:generateContent"), "x-goog-api-key"),
    "openai": ("https://api.openai.com/v1", re.compile(r"chat/completions"), "authorization"),
    "anthropic": ("https://api.anthropic.com", re.compile(r"v1/messages"), "x-api-key"),
    "cohere": ("https://api.cohere.com", re.compile(r"compatibility/v1/chat/completions"), "authorization"),
}
# The same for the model behind search by meaning. Anthropic has none.
EMBEDDING_PATHS = {
    "ollama": re.compile(r"api/embed"),
    "gemini": re.compile(r"v1beta/models/[A-Za-z0-9._-]+:batchEmbedContents"),
    "openai": re.compile(r"embeddings"),
    "cohere": re.compile(r"v2/embed"),
}
# And for the one that re-sorts what was found.
RERANK_PATHS = {"cohere": re.compile(r"v2/rerank"), "openai": re.compile(r"rerank")}
TEST_TIMEOUT = 120  # Ollama may have to load the model first
HOSTED_TEST_TIMEOUT = 30  # a company that runs models answers in seconds, or something is wrong


class TooLarge(ValueError):
    pass


class NoReply(Exception):
    """A provider that did not answer a test, with why."""


async def read_body(request: Request, limit: int) -> bytes:
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise TooLarge(f"The request is larger than {limit // 1024} KB.")
        chunks.append(chunk)
    return b"".join(chunks)


class _Passing(StreamingResponse):
    """A file on its way through. done runs in any case, also if the agent has gone away."""

    def __init__(self, pieces, size: str, title: str, done):
        super().__init__(pieces, headers={"content-length": size} | ({"x-title": title} if title else {}), media_type="application/octet-stream")
        self._done = done

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._done()


def with_key(kind: str, key: str) -> dict[str, str]:
    header = KINDS[kind][2]
    if not key or not header:
        return {}
    return {header: f"Bearer {key}" if header == "authorization" else key}


async def ask_once(http: httpx.AsyncClient, provider: dict, key: str, model: str, what: str = "answers") -> None:
    """One short question, one text for a vector ("search") or two texts to sort ("rerank"), as an agent would ask it. Raises NoReply, never with the key in it."""
    kind, words = provider["kind"], "Reply with the word OK."
    said = [{"role": "user", "content": words}]
    allowed = KINDS[kind][1]
    path, body, holds = {
        "ollama": ("api/chat", {"model": model, "messages": said, "stream": False, "think": False}, "message"),
        "gemini": (f"v1beta/models/{model}:generateContent", {"contents": [{"role": "user", "parts": [{"text": words}]}]},
                   "candidates"),
        "openai": ("chat/completions", {"model": model, "messages": said}, "choices"),
        "anthropic": ("v1/messages", {"model": model, "max_tokens": 16, "messages": said}, "content"),
        "cohere": ("compatibility/v1/chat/completions", {"model": model, "messages": said}, "choices"),
    }[kind]
    if what == "rerank":
        allowed = RERANK_PATHS[kind]
        path, body, holds = "v2/rerank" if kind == "cohere" else "rerank", {
            "model": model, "query": "How many days of leave?", "documents": ["23 days of leave.", "Lunch is at noon."],
            "top_n": 2}, "results"
    if what == "search":
        allowed = EMBEDDING_PATHS[kind]
        path, body, holds = {
            "ollama": ("api/embed", {"model": model, "input": [words]}, "embeddings"),
            "gemini": (f"v1beta/models/{model}:batchEmbedContents", {"requests": [
                {"model": f"models/{model}", "content": {"parts": [{"text": words}]}}]}, "embeddings"),
            "openai": ("embeddings", {"model": model, "input": [words]}, "data"),
            "cohere": ("v2/embed", {"model": model, "input_type": "search_query", "texts": [words],
                                    "embedding_types": ["float"]}, "embeddings"),
        }[kind]
    await _ask(http, provider, key, path, body, holds, allowed)


async def ask_text(http: httpx.AsyncClient, provider: dict, key: str, model: str, said: list[dict]) -> tuple[str, int]:
    """What a model says to these messages, of which the first is the system's, and the tokens that took. For what the control
    plane asks itself, not for an agent. Raises NoReply, never with the key in it."""
    kind, (system, *turns) = provider["kind"], said
    path, body, holds = {
        "ollama": lambda: ("api/chat", {"model": model, "messages": said, "stream": False, "think": False, "format": "json",
                                        "options": {"num_ctx": 8192}}, "message"),
        "gemini": lambda: (f"v1beta/models/{model}:generateContent", {
            "systemInstruction": {"parts": [{"text": system["content"]}]},
            "contents": [{"role": "model" if one["role"] == "assistant" else "user", "parts": [{"text": one["content"]}]} for one in turns],
            "generationConfig": {"responseMimeType": "application/json"}}, "candidates"),
        "openai": lambda: ("chat/completions", {"model": model, "messages": said}, "choices"),
        "anthropic": lambda: ("v1/messages", {"model": model, "max_tokens": 8000, "system": system["content"], "messages": turns}, "content"),
        "cohere": lambda: ("compatibility/v1/chat/completions", {"model": model, "messages": said}, "choices"),
    }[kind]()
    data = await _ask(http, provider, key, path, body, holds, KINDS[kind][1])
    try:
        text = {
            "ollama": lambda: data["message"]["content"],
            "gemini": lambda: "".join(one.get("text", "") for one in data["candidates"][0]["content"]["parts"] if not one.get("thought")),
            "openai": lambda: data["choices"][0]["message"]["content"] or "",
            "anthropic": lambda: "".join(one["text"] for one in data["content"] if one["type"] == "text"),
            "cohere": lambda: data["choices"][0]["message"]["content"] or "",
        }[kind]()
    except (KeyError, IndexError, TypeError, AttributeError):
        raise NoReply("It gave no answer.") from None
    if not isinstance(text, str):
        raise NoReply("It gave no answer.")
    return text, sum(tokens_of(kind, json.dumps(body).encode(), json.dumps(data).encode()))


async def _ask(http: httpx.AsyncClient, provider: dict, key: str, path: str, body: dict, holds: str, allowed) -> dict:
    """The reply, which has the field that it holds in one of this kind."""
    kind, usual = provider["kind"], KINDS[provider["kind"]][0]
    if not allowed or not allowed.fullmatch(path):
        raise ValueError("That is not the name of a model.")
    headers = with_key(kind, key) | ({"anthropic-version": "2023-06-01"} if kind == "anthropic" else {})
    try:
        response = await http.post(f"{(provider['base_url'] or usual).rstrip('/')}/{path}", json=body, headers=headers,
                                   timeout=httpx.Timeout(TEST_TIMEOUT if kind == "ollama" else HOSTED_TEST_TIMEOUT, connect=10))
    except httpx.ReadTimeout:
        raise NoReply("It was reached, but did not answer in time. Try again in a minute.") from None
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise NoReply(f"It cannot be reached ({type(exc).__name__}).") from None
    try:
        data = response.json()
    except ValueError:
        data = None
    if response.is_success and isinstance(data, dict) and holds in data:
        return data
    why = data.get("error") or data.get("message") if isinstance(data, dict) else None
    if isinstance(why, dict):
        why = why.get("message")
    if isinstance(why, str) and why:
        why = why.replace(key, "***") if key else why
        raise NoReply(f"It refused: {why[:300]}")
    if response.is_success:
        raise NoReply("Something answers there, but not as a model does. Is the address right?")
    raise NoReply(f"It answered with status {response.status_code}.")


async def installed_models(http: httpx.AsyncClient, address: str) -> list[dict]:
    """What an Ollama has, and what each is for: answers or search. Raises NoReply."""
    try:
        response = await http.get(f"{address.rstrip('/')}/api/tags", timeout=10)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise NoReply(f"It cannot be reached ({type(exc).__name__}).") from None
    try:
        listed = response.json()["models"]
        found = []
        for one in listed:
            name, can = one["name"].removesuffix(":latest"), one.get("capabilities")
            # Earlier versions of Ollama do not say what a model can do.
            finds = "embedding" in can if can else "embed" in name or name.startswith("bge-")
            found.append({"name": name, "for": "search" if finds else "answers"})
    except (ValueError, KeyError, TypeError, AttributeError):
        raise NoReply("Something answers there, but not as Ollama does. Is the address right?") from None
    return sorted(found, key=lambda one: one["name"])


async def pull_model(http: httpx.AsyncClient, provider: dict, key: str, model: str, progress) -> None:
    """Has an Ollama download a model. progress(done, total) is told in bytes. Raises NoReply."""
    address = (provider["base_url"] or KINDS["ollama"][0]).rstrip("/")
    layers: dict[str, tuple[int, int]] = {}
    failed = "It could not be downloaded. Check the internet connection and the free space on the disk, and try again."
    try:
        async with http.stream("POST", f"{address}/api/pull", json={"model": model}, headers=with_key("ollama", key),
                               timeout=httpx.Timeout(30, read=600)) as reply:
            if not reply.is_success:
                raise NoReply(failed)
            async for line in reply.aiter_lines():
                said = json.loads(line or "{}")
                if "error" in said:
                    raise NoReply(failed)
                if type(said.get("total")) is int:
                    layers[str(said.get("digest", ""))] = (int(said.get("completed") or 0), said["total"])
                    progress(*map(sum, zip(*layers.values())))
                if said.get("status") == "success":
                    return
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, AttributeError):
        raise NoReply(failed) from None
    raise NoReply(failed)


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status)


def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def tokens_of(kind: str, sent: bytes, received: bytes, writes: bool = True) -> tuple[int, int]:
    """Read and written, as the provider counts them. A reply without a count is estimated, so that
    an agent cannot get around its limit by asking for replies in another form."""
    def count(data, *names) -> int:
        return sum(data[n] for n in names if type(data.get(n)) is int and data[n] >= 0)

    try:
        data = json.loads(received)
        if kind == "ollama":
            found = count(data, "prompt_eval_count"), count(data, "eval_count")
        elif kind == "gemini":
            data = data["usageMetadata"]
            found = (count(data, "promptTokenCount", "toolUsePromptTokenCount"),
                     count(data, "candidatesTokenCount", "thoughtsTokenCount"))
        elif kind == "cohere" and "usage" not in data:  # it has usage when it answers, and a server like Cohere may always
            found = count(data["meta"]["billed_units"], "input_tokens"), 0
        elif kind in ("openai", "cohere"):
            found = count(data["usage"], "prompt_tokens"), count(data["usage"], "completion_tokens")
        else:
            found = (count(data["usage"], "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"),
                     count(data["usage"], "output_tokens"))
        if any(found):
            return found
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    if not writes:  # vectors are long, and nobody counts them as text
        return len(sent) // 4, 0
    return len(sent) // 4, len(received) // 4


INGESTING = ("idle", "checking", "converting", "embedding", "summarising", "picturing", "designing")
HEALTHS = ("unknown", "healthy", "deteriorating", "poor")
IMPROVING = ("waiting", "applied", "undone")


def tidy(report: dict) -> dict:
    """What people are shown of a report, each part of the kind it should be, whatever the agent sent."""
    def part(name: str) -> dict:
        return report[name] if isinstance(report.get(name), dict) else {}

    def count(value) -> int | None:
        return value if type(value) is int and 0 <= value < 10**9 else None

    def text(value) -> str:
        return value[:500] if isinstance(value, str) else ""

    health, ingest, asked, improving = part("health"), part("ingest"), part("questions"), part("improvements")
    files = ingest["files"] if isinstance(ingest.get("files"), dict) else {}
    missing = ingest["missing"] if isinstance(ingest.get("missing"), list) else []
    return {
        "version": text(report.get("version")),
        "health": {
            "status": health["status"] if health.get("status") in HEALTHS else "unknown",
            "checked_at": text(health.get("checked_at")),
            **{name: count(health.get(name)) for name in ("score", "correct", "total")},
        },
        "questions": {name: count(asked.get(name)) for name in ("running", "waiting")},
        "improvements": {
            "event": improving["event"] if improving.get("event") in IMPROVING else "",
            **{name: count(improving.get(name)) for name in ("waiting", "number")},
        },
        "ingest": {
            "status": ingest["status"] if ingest.get("status") in INGESTING else "idle",
            "current": text(ingest.get("current")), "error": text(ingest.get("error")),
            "meaning_error": text(ingest.get("meaning_error")),
            "unsupported": text(ingest.get("unsupported")), "missing": [text(name) for name in missing[:50]],
            **{name: count(ingest.get(name)) for name in ("position", "total")},
            "files": {name: count(files.get(name)) for name in ("ingested", "duplicate", "failed")}
            | ({"unlearned": count(files["unlearned"])} if "unlearned" in files else {}),
        },
    }


def create_gateway(settings: ControlSettings, db: Database, supervisor: Supervisor,
                   http: httpx.AsyncClient, feeds: Feeds | None = None, add_ons: AddOns | None = None) -> Starlette:
    calls: Counter[str] = Counter()  # under way, by agent
    fetching: Counter[str] = Counter()
    looking: Counter[str] = Counter()
    passwords = Passwords(settings.vault, db, settings.box)
    stores = Stores(passwords, db, http)
    add_ons = add_ons or AddOns(passwords, db, settings.public_url)

    def caller(request: Request) -> dict | None:
        given = (
            request.headers.get("authorization", "").removeprefix("Bearer ")
            or request.headers.get("x-goog-api-key") or request.headers.get("x-api-key") or ""
        )
        if not given:
            return None
        return db.row("SELECT * FROM agents WHERE secret_hash = ?", hash_of(given))

    async def heartbeat(request: Request) -> JSONResponse:
        agent = await run_in_threadpool(caller, request)
        if agent is None:
            return _error(401, "Not known.")
        try:
            report = json.loads(await read_body(request, MAX_HEARTBEAT))
        except ValueError:
            return _error(400, "Not understood.")
        if not isinstance(report, dict):
            return _error(400, "Not understood.")
        supervisor.heard(agent, tidy(report))
        return JSONResponse({"status": "ok"})

    def target(agent: dict, which: str) -> dict | None:
        """The provider for this call, with its key."""
        definition = db.definition(agent["id"], agent["launched_version"])
        name = definition["provider"]
        if which == "vision":
            if not definition["vision_model"]:
                return None
            found = db.row("SELECT * FROM providers WHERE name = ?", name)
            if found is None or found["kind"] != "ollama":
                found = db.row("SELECT * FROM providers WHERE name = 'ollama' AND kind = 'ollama'")
        else:
            if which in ("embedding", "rerank"):
                if which == "embedding" and definition["search"] == "words":
                    return None
                name = definition[f"{which}_provider"]  # empty for rerank unless it is chosen, so nothing is found
            found = db.row("SELECT * FROM providers WHERE name = ?", name)
        if found is None:
            return None
        return found | {"key": passwords.open(found["key"])}

    def models(agent: dict, which: str, provider: dict) -> set[str]:
        """Those that the agent may ask for: its own, and for a trial in its checks those that the provider's list offers."""
        found = set()
        for version in (agent["launched_version"], agent["version"]):  # a trial may have begun before or after a change
            definition = db.definition(agent["id"], version)
            named = {"main": "model"}.get(which, f"{which}_model")
            found.add(definition[named].strip() or (PROVIDERS[provider["kind"]][0] if which == "main" else ""))
        return (found | set(agents.answer_models(provider) if which == "main" else ())) - {""}

    async def model(request: Request) -> Response:
        agent = await run_in_threadpool(caller, request)
        if agent is None:
            return _error(401, "Not known.")
        which = request.path_params["which"]
        known = which in ("main", "vision", "embedding", "rerank")
        try:
            provider = await run_in_threadpool(target, agent, which) if known else None
            may = await run_in_threadpool(models, agent, which, provider) if provider else set()
        except VaultError as exc:
            return _error(503, str(exc))
        if provider is None:
            return _error(403, "This monkey has no such model.")
        usual, allowed, _ = KINDS[provider["kind"]]
        if which in ("embedding", "rerank"):
            allowed = (EMBEDDING_PATHS if which == "embedding" else RERANK_PATHS).get(provider["kind"])
        path = request.path_params["path"]
        if not allowed or not allowed.fullmatch(path):
            return _error(403, "Monkeys may only ask the model.")
        headers = {"content-type": "application/json"}
        if provider["kind"] == "anthropic":
            headers["anthropic-version"] = request.headers.get("anthropic-version", "2023-06-01")
            if (beta := request.headers.get("anthropic-beta")) in bodies.ANTHROPIC_BETAS:
                headers["anthropic-beta"] = beta
        key = provider["key"]
        headers |= with_key(provider["kind"], key)
        limit = (await run_in_threadpool(db.definition, agent["id"], agent["version"]))["daily_tokens"]
        if limit is not None and await run_in_threadpool(db.tokens_on, agent["id"], today()) >= limit:
            # Not 429, after which the agent would only try again.
            return _error(403, f"This monkey has used its {limit:,} tokens for today. More are free at 00:00 UTC.")
        if calls[agent["id"]] >= MAX_CALLS:
            return _error(429, "This monkey has too many calls to its model under way.")
        calls[agent["id"]] += 1
        try:
            body = await run_in_threadpool(
                bodies.checked, which, provider["kind"], path, await read_body(request, MAX_BODY), may)
            response = await http.post(
                f"{(provider['base_url'] or usual).rstrip('/')}/{path}", content=body, headers=headers,
                timeout=httpx.Timeout(TIMEOUT, connect=10),
            )
        except TooLarge as exc:
            return _error(413, str(exc))
        except bodies.NotAllowed as exc:
            return _error(403, str(exc))
        except httpx.HTTPError as exc:
            # 502 makes the agent try again, as it would with the provider itself.
            return _error(502, f"Cannot reach {provider['name']}: {type(exc).__name__}")
        finally:
            calls[agent["id"]] -= 1
        content = response.content
        if response.is_success:
            await run_in_threadpool(db.count_tokens, agent["id"], today(), *tokens_of(
                provider["kind"], body, content, writes=which in ("main", "vision")))
        if key:
            content = content.replace(key.encode(), b"***")
        # How long the provider asks to wait, which the agent keeps to.
        wait = response.headers.get("retry-after", "")
        return Response(content, response.status_code, {"retry-after": wait} if wait.isdigit() else None, media_type="application/json")

    def bucket(agent: dict, source: str):
        """The bucket, connector or service that this datasource of the agent is, if any."""
        definition = db.definition(agent["id"], agent["launched_version"])
        if source not in definition["folders"]:
            return None
        name = definition["folders"][source]
        hidden = left_out(db, stores, name) if settings.issuer else ()
        return stores.bucket(name, leave_out=hidden) or reader(settings.data_dir, db, stores, name, feeds and feeds.left) or feeds and feeds.reader(name)

    async def documents(request: Request) -> Response:
        """What is in a bucket, a connector or a service, or one file of it."""
        agent = await run_in_threadpool(caller, request)
        if agent is None:
            return _error(401, "Not known.")
        try:
            found = await run_in_threadpool(bucket, agent, request.path_params["source"])
        except VaultError as exc:
            return _error(503, str(exc))
        if found is None:
            return _error(404, "This monkey has no such bucket.")
        if fetching[agent["id"]] >= MAX_FETCHES:
            return _error(429, "This monkey is fetching too much at once.")
        fetching[agent["id"]] += 1
        handed_over = False
        try:
            name = request.path_params.get("name")
            if name is None:
                return JSONResponse({"files": await found.list()})
            opened = found.file(name, request.query_params.get("tag", ""))
            file = await opened.__aenter__()
            size = file.headers.get("content-length", "")
            if not size.isdigit() or int(size) > MAX_FILE:
                await opened.__aexit__(None, None, None)
                return _error(413, f"The file is larger than {MAX_FILE // 1024**2} MB.")

            async def done() -> None:
                fetching[agent["id"]] -= 1
                await opened.__aexit__(None, None, None)

            handed_over = True
            return _Passing(file.aiter_raw(), size, file.headers.get("x-title", "") if feeds and isinstance(found, Feed) else "", done)
        except StoreError as exc:
            return _error(502, str(exc))
        finally:
            if not handed_over:
                fetching[agent["id"]] -= 1

    def chosen(agent: dict) -> list[str]:
        """The add-ons that the newest settings of this agent name, so a change counts from the next question on."""
        return db.definition(agent["id"], agent["version"])["add_ons"]

    async def list_add_ons(request: Request) -> Response:
        agent = await run_in_threadpool(caller, request)
        if agent is None:
            return _error(401, "Not known.")
        return JSONResponse({"add_ons": await run_in_threadpool(lambda: add_ons.offered(chosen(agent)))})

    async def look_up(request: Request) -> Response:
        """One question to an add-on. The sign-in is added here and never leaves."""
        agent = await run_in_threadpool(caller, request)
        if agent is None:
            return _error(401, "Not known.")
        name, tool = request.path_params["name"], request.path_params["tool"]
        if not await run_in_threadpool(lambda: name in chosen(agent) and add_ons.may_call(name, tool)):
            return _error(403, "This monkey may not use that.")
        if looking[agent["id"]] >= MAX_LOOKUPS:
            return _error(429, "This monkey is looking up too much at once.")
        looking[agent["id"]] += 1
        try:
            args = json.loads(await read_body(request, MAX_ARGS))
            if not isinstance(args, dict):
                raise ValueError
            return JSONResponse(await add_ons.call(name, tool, args))
        except TooLarge as exc:
            return _error(413, str(exc))
        except (ValueError, RecursionError):
            return _error(400, "Not understood.")
        except VaultError as exc:
            return _error(503, str(exc))
        except AddOnError as exc:
            return _error(502, str(exc))
        finally:
            looking[agent["id"]] -= 1

    return Starlette(routes=[
        Route("/add-ons", list_add_ons),
        Route("/add-ons/{name}/{tool:path}", look_up, methods=["POST"]),
        Route("/documents/{source}", documents),
        Route("/documents/{source}/{name:path}", documents),
        Route("/heartbeat", heartbeat, methods=["POST"]),
        Route("/llm/{which:str}/{path:path}", model, methods=["POST"]),
    ])
