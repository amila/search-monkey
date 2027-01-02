"""Add-ons: services that agents look things up in while they answer, such as Notion or Jira. Each is an MCP server that its
maker runs. An administrator turns one on for the whole of Search Monkey, and each agent is then told which of them it may use.

What there is to turn on is in add_ons.json. The control plane signs in and makes the calls, so an agent gets neither a key nor
the address. Only what looks something up can be used: a tool that says it changes things stays off.
"""

import asyncio
import hashlib
import json
import re
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
from mcp.client import Client
from mcp.client.oauth import AuthorizationRequiredError, OAuthApp, OAuthError, OAuthUnavailableError, PreRegistrationRequiredError
from mcp.client.streamable_http import streamable_http_client
from mcp_types import Implementation
from starlette.concurrency import run_in_threadpool

from .db import Database
from .passwords import Passwords, VaultError

KNOWN: dict[str, dict] = {one["name"]: one for one in json.loads(
    Path(__file__).with_name("add_ons.json").read_text(encoding="utf-8"))["add_ons"]}
CALLBACK = "/add-ons/{issuer_hash}/signed-in"  # where a service sends the browser back to
OURS = "search-monkey"  # one account for all, so one user for the library that signs in
TIMEOUT = 30  # seconds for one step of a service
ALL_OF_IT = 60  # and for all of them together
MAX_REPLY = 8 * 1024**2  # bytes of one reply of a service
MAX_TEXT = 60_000  # characters of a result that an agent gets
MAX_TOOLS = 100
MAX_ABOUT = 600  # characters that a service can say about a tool
MAX_FIELDS = 6000  # characters that describe what a tool wants to know
DEEPEST = 5
TOOL = re.compile(r"[A-Za-z0-9_./-]{1,128}")
TYPES = ("string", "integer", "number", "boolean", "array", "object")


class AddOnError(Exception):
    """What went wrong with a service, in words for people. Never with a key in it."""


class SignInAgain(AddOnError):
    pass


def simple(schema, root=None, depth: int = 0) -> dict:
    """What a tool wants to know, with only what every kind of model understands. It also takes less of the model's room."""
    root = root if root is not None else schema
    if not isinstance(schema, dict) or depth > DEEPEST:
        return {"type": "string"}
    about = {"description": schema["description"][:MAX_ABOUT]} if isinstance(schema.get("description"), str) else {}
    if isinstance(ref := schema.get("$ref"), str):
        found = root
        for part in ref.removeprefix("#/").split("/"):
            found = found.get(part) if isinstance(found, dict) else None
        return simple(found, root, depth + 1) | about
    for either in ("anyOf", "oneOf", "allOf"):
        if isinstance(schema.get(either), list):
            fitting = [one for one in schema[either] if isinstance(one, dict) and one.get("type") != "null"]
            return simple(fitting[0], root, depth + 1) | about if fitting else {"type": "string"} | about
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((one for one in kind if one != "null"), None)
    if kind not in TYPES:
        kind = "object" if "properties" in schema else "array" if "items" in schema else "string"
    found = {"type": kind} | about
    if kind == "string" and isinstance(choices := schema.get("enum"), list) and choices and all(isinstance(one, str) and one for one in choices):
        found["enum"] = choices[:50]
    if kind == "array":
        found["items"] = simple(schema.get("items", {}), root, depth + 1)
    if kind == "object" and isinstance(fields := schema.get("properties"), dict):
        found["properties"] = {str(name): simple(one, root, depth + 1) for name, one in fields.items()}
        wanted = schema.get("required")
        if isinstance(wanted, list) and (wanted := [name for name in wanted if name in found["properties"]]):
            found["required"] = wanted
    return found


def _changes(tool) -> str:
    """Whether it says that it changes something there: no, yes or unsaid."""
    said = tool.annotations
    if said is not None and said.read_only_hint is not None and not said.destructive_hint:
        return "no" if said.read_only_hint else "yes"
    return "yes" if said is not None and said.destructive_hint else "unsaid"


def described(tool) -> dict | None:
    """What is kept of a tool. None if it is not one that a model can be told of."""
    fields = {"properties": {}} | simple(tool.input_schema) | {"type": "object"}
    fields.pop("description", None)
    if not TOOL.fullmatch(tool.name) or len(json.dumps(fields)) > MAX_FIELDS:
        return None
    title = tool.title or (tool.annotations and tool.annotations.title) or tool.name.replace("_", " ").replace("-", " ").strip().capitalize()
    return {"name": tool.name, "title": title[:100], "about": " ".join((tool.description or "").split())[:MAX_ABOUT],
            "fields": fields, "changes": _changes(tool)}


def merged(found: list[dict], before: list[dict] | None) -> list[dict]:
    """With which are on. At first all that look things up. Later only what was on before, so what is new waits for a person."""
    was_on = None if before is None else {one["name"] for one in before if one["on"]}
    return [one | {"on": one["changes"] == "no" if was_on is None else one["name"] in was_on and one["changes"] != "yes"} for one in found]


class _Short(httpx2.AsyncByteStream):
    def __init__(self, stream):
        self._stream = stream

    async def __aiter__(self):
        size = 0
        async for piece in self._stream:
            size += len(piece)
            if size > MAX_REPLY:
                raise httpx2.ReadError("The reply is too long.")
            yield piece

    async def aclose(self) -> None:
        await self._stream.aclose()


class _Limited(httpx2.AsyncBaseTransport):
    """Passes replies on up to a size, so that no service can fill the memory."""

    def __init__(self, inner):
        self._inner = inner

    async def handle_async_request(self, request):
        reply = await self._inner.handle_async_request(request)
        reply.stream = _Short(reply.stream)
        return reply

    async def aclose(self) -> None:
        await self._inner.aclose()


class _Store:
    """Where the library that signs in keeps its tokens: with the add-on, in the vault. What it needs for the minutes that someone
    is signing in, and for an add-on that is not on yet, is only in memory."""

    def __init__(self, owner: "AddOns"):
        self._owner = owner

    async def get(self, key) -> str | None:
        return await run_in_threadpool(self._owner.token, key)

    async def compare_and_set(self, key, expected, value, ttl) -> bool:
        return await run_in_threadpool(self._owner.change_token, key, expected, value, ttl)


class AddOns:
    def __init__(self, passwords: Passwords, db: Database, public_url: str, transport=httpx2.AsyncHTTPTransport, known=None):
        self._passwords, self._db, self._public_url, self._transport = passwords, db, public_url, transport
        self._known = KNOWN if known is None else known
        self._lock = threading.RLock()
        self._passing: dict[str, tuple[str, float]] = {}  # sign-ins under way
        self._drafts: dict[str, dict] = {}  # what belongs to an add-on that is not on yet
        self._app = OAuthApp("Search Monkey", store=_Store(self), redirect_uri=f"{public_url}{CALLBACK}", http_client_factory=self._http)

    # --- what there is, and what is on

    @property
    def can_sign_in(self) -> bool:
        """Services send the browser back only to an address with https, or to one on the same computer."""
        address = urlsplit(self._public_url)
        return address.scheme == "https" or address.hostname in ("localhost", "127.0.0.1", "::1")

    def _row(self, name: str) -> dict | None:
        return self._db.row("SELECT * FROM add_ons WHERE name = ?", name) if name in self._known else None

    def is_on(self, name: str) -> bool:
        return self._row(name) is not None

    def title(self, name: str) -> str:
        return self._about(name)["title"]

    def _about(self, name: str) -> dict:
        if name not in self._known:
            raise KeyError(name)
        return self._known[name]

    def all(self) -> list[dict]:
        """Without secrets or addresses, in the order of the list."""
        rows = {row["name"]: row for row in self._db.rows("SELECT * FROM add_ons")}
        return [self._shown(one, rows.get(one["name"])) for one in self._known.values()]

    def get(self, name: str) -> dict:
        return self._shown(self._about(name), self._row(name))

    @staticmethod
    def _shown(one: dict, row: dict | None) -> dict:
        shown = {name: one[name] for name in ("name", "title", "kind", "text", "need", "site", "logo", "tried")} | {
            "key_help": one.get("key_help", ""), "on": row is not None}
        if row is None:
            return shown
        return shown | {
            "problem": row["problem"], "used_at": row["used_at"], "added_by": row["added_by"],
            "tools": [{name: tool[name] for name in ("name", "title", "about", "changes", "on")} for tool in json.loads(row["tools"])]}

    # --- for an agent

    def offered(self, names: list[str]) -> list[dict]:
        """What an agent that may use these is told of their tools."""
        return [{"name": name, "title": self.title(name), "tools": [
            {part: tool[part] for part in ("name", "about", "fields")} for tool in json.loads(row["tools"]) if tool["on"]]}
            for name in names if (row := self._row(name))]

    def may_call(self, name: str, tool: str) -> bool:
        row = self._row(name)
        return row is not None and any(one["name"] == tool and one["on"] for one in json.loads(row["tools"]))

    async def call(self, name: str, tool: str, args: dict) -> dict:
        """text, and whether it failed. Raises AddOnError and VaultError."""
        try:
            async with self._client(name) as client:
                result = await client.call_tool(tool, args)
        except SignInAgain as exc:
            await run_in_threadpool(self._note, name, str(exc))
            raise
        await run_in_threadpool(self._note, name, "")
        return {"text": _text(result)[:MAX_TEXT], "failed": bool(result.is_error)}

    def _note(self, name: str, problem: str) -> None:
        self._db.write("UPDATE add_ons SET problem = ?, used_at = CASE WHEN ? = '' THEN ? ELSE used_at END WHERE name = ?",
                       problem, problem, time.time(), name)

    # --- turning on and off

    async def turn_on(self, name: str, who: str, key: str = "") -> dict:
        """Connects, asks what it can do, and keeps it. Also to look again at one that is on, and to give it another key."""
        one, row = self._about(name), await run_in_threadpool(self._row, name)
        if key and one["need"] != "key":
            raise ValueError(f"{one['title']} takes no key.")
        if not key and row is None and one["need"] == "key":
            raise ValueError(f"Enter a key from {one['title']}.")
        if key and not re.fullmatch(r"[\x21-\x7e]{1,2000}", key):
            raise ValueError("A key has no spaces or special letters. Copy it again.")
        async with self._client(name, key) as client:
            listed, cursor = [], None
            while len(listed) < MAX_TOOLS:
                page = await client.list_tools(cursor=cursor)
                listed += page.tools
                if not (cursor := page.next_cursor):
                    break
        tools = [found for tool in listed[:MAX_TOOLS] if (found := described(tool))]
        if not tools:
            raise AddOnError(f"{one['title']} was reached, but it offers nothing that monkeys can use.")
        await run_in_threadpool(self._keep, name, who, key, tools)
        return await run_in_threadpool(self.get, name)

    def _keep(self, name: str, who: str, key: str, tools: list[dict]) -> None:
        with self._lock:
            row, held, before = self._row(name), None, None
            if row:
                held, before = row["secret"], json.loads(row["tools"])
            fresh = json.dumps({"key": key}) if key else json.dumps(self._drafts[name]) if row is None and name in self._drafts else ""
            new = self._passwords.keep(fresh) if fresh else held
            self._db.write(
                "INSERT INTO add_ons (name, secret, tools, problem, used_at, added_at, added_by) VALUES (?, ?, ?, '', NULL, ?, ?) "
                "ON CONFLICT (name) DO UPDATE SET secret = excluded.secret, tools = excluded.tools, problem = ''",
                name, new, json.dumps(merged(tools, before), ensure_ascii=False), time.time(), who)
            self._drafts.pop(name, None)
            if held != new:
                self._passwords.forget(held)

    def choose(self, name: str, chosen: list[str]) -> dict:
        """Which of its tools monkeys may use. Raises ValueError."""
        with self._lock:
            tools = json.loads(self._row(name)["tools"])
            by_name = {tool["name"]: tool for tool in tools}
            for one in chosen:
                if one not in by_name:
                    raise ValueError(f"{self.title(name)} has nothing called {one}.")
                if by_name[one]["changes"] == "yes":
                    raise ValueError(f"{by_name[one]['title']} changes things in {self.title(name)}. Monkeys can only look things up.")
            self._db.write("UPDATE add_ons SET tools = ? WHERE name = ?",
                           json.dumps([tool | {"on": tool["name"] in chosen} for tool in tools], ensure_ascii=False), name)
        return self.get(name)

    async def turn_off(self, name: str) -> None:
        """The service is told that the sign-in is over, if it can be reached."""
        one = self._about(name)
        if one["need"] == "account":
            try:
                async with asyncio.timeout(10):
                    await self._auth(one).delete_tokens()
            except (OAuthError, VaultError, TimeoutError, httpx2.HTTPError):
                pass  # it ends here in any case
        await run_in_threadpool(self._drop, name)

    def _drop(self, name: str) -> None:
        with self._lock:
            row = self._row(name)
            self._db.write("DELETE FROM add_ons WHERE name = ?", name)
            self._drafts.pop(name, None)
            self._passwords.forget(row and row["secret"])

    # --- signing in

    def _auth(self, one: dict):
        return self._app.auth(one["address"], user_id=OURS)

    async def sign_in(self, name: str, session: str) -> str:
        """The address of the service's own page where someone lets Search Monkey in. session: of that person's browser."""
        one = self._about(name)
        if one["need"] != "account":
            raise ValueError(f"{one['title']} has no sign-in.")
        if not self.can_sign_in:
            raise ValueError("Signing in there works only when Search Monkey has an address that begins with https.")
        with _in_words(one["title"]):
            return (await self._auth(one).start_authorization(session_id=_hashed(session), data={"name": name})).url

    async def signed_in(self, path: str, query: str, session: str, who: str) -> dict:
        """The browser is back from there. Finishes the sign-in and turns the add-on on."""
        with _in_words("The service"):
            result = await self._app.finish_authorization(f"{self._public_url}{path}?{query}", user_id=OURS, session_id=_hashed(session))
        return await self.turn_on(result.data["name"], who)

    # --- for _Store

    def _name_at(self, address: str) -> str:
        return next(name for name, one in self._known.items() if one["address"] == address)

    def _held(self, name: str) -> dict:
        row = self._row(name)
        return json.loads(self._passwords.open(row["secret"]) or "{}") if row else self._drafts.get(name, {})

    def token(self, key) -> str | None:
        with self._lock:
            kept = self._passing if key.context is None else self._held(self._name_at(key.context.server_url))
            value, until = kept.get(str(key), (None, None))
            return value if until is None or time.time() < until else None

    def change_token(self, key, expected: str | None, value: str | None, ttl: int | None) -> bool:
        with self._lock:
            if self.token(key) != expected:
                return False
            entry = {} if value is None else {str(key): (value, None if ttl is None else time.time() + ttl)}
            if key.context is None:
                self._passing = {name: one for name, one in self._passing.items() if name != str(key) and (one[1] or 0) > time.time()} | entry
                return True
            name = self._name_at(key.context.server_url)
            held = {kept: one for kept, one in self._held(name).items() if kept != str(key)} | entry
            if (row := self._row(name)) is None:
                self._drafts[name] = held
            else:
                new = self._passwords.keep(json.dumps(held))
                self._db.write("UPDATE add_ons SET secret = ? WHERE name = ?", new, name)
                self._passwords.forget(row["secret"])
            return True

    # --- reaching a service

    def _http(self, **more) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=_Limited(self._transport()), timeout=httpx2.Timeout(TIMEOUT, connect=10), trust_env=False, **more)

    def _key(self, name: str) -> str:
        return self._held(name).get("key", "")

    @asynccontextmanager
    async def _client(self, name: str, key: str = ""):
        """A connection for a moment. Everything that goes wrong in it becomes an AddOnError."""
        one, more = self._about(name), {}
        if one["need"] == "account":
            more = {"auth": self._auth(one)}
        elif one["need"] == "key":
            key = key or await run_in_threadpool(self._key, name)
            more = {"headers": {one["header"]: f"Bearer {key}" if one["header"] == "Authorization" else key}}
        refused = []

        async def look(reply) -> None:
            if reply.status_code in (401, 403):
                refused.append(reply.status_code)

        with _in_words(one["title"], refused if one["need"] == "key" else None):
            async with asyncio.timeout(ALL_OF_IT), self._http(event_hooks={"response": [look]}, **more) as http:
                async with Client(streamable_http_client(one["address"], http_client=http), read_timeout_seconds=TIMEOUT,
                                  client_info=Implementation(name=OURS, version="1")) as client:
                    yield client


def _hashed(session: str) -> str:
    return hashlib.sha256(session.encode()).hexdigest()


def _causes(exc: BaseException):
    """The library may put an error in a group."""
    if isinstance(exc, BaseExceptionGroup):
        for one in exc.exceptions:
            yield from _causes(one)
    else:
        yield exc


class _in_words:
    """Turns what may go wrong while a service is asked into an AddOnError. Only the kind of an error is told, as its text may
    hold what was sent."""

    def __init__(self, title: str, refused: list | None = None):
        self._title, self._refused = title, refused

    def __enter__(self):
        return self

    def __exit__(self, kind, exc, trace) -> bool:
        if exc is None or not isinstance(exc, Exception) or isinstance(exc, AddOnError):
            return False
        causes, title = list(_causes(exc)), self._title
        for one in causes:
            if isinstance(one, (AddOnError, VaultError)):
                raise one from None
        if self._refused:
            raise SignInAgain(f"{title} did not accept the key. An administrator can enter another under Add-ons.") from None
        found = lambda kinds: any(isinstance(one, kinds) for one in causes)
        if found(AuthorizationRequiredError):
            raise SignInAgain(f"{title} no longer accepts the sign-in. An administrator can sign in again under Add-ons.") from None
        if found(PreRegistrationRequiredError):
            raise AddOnError(f"{title} lets in only programs that it knows, and Search Monkey is not one of them yet.") from None
        if found(OAuthUnavailableError):
            raise AddOnError(f"{title} cannot be reached right now. Try again in a minute.") from None
        if found(OAuthError):
            raise AddOnError(f"The sign-in to {title} did not work. Try again.") from None
        if found(TimeoutError):
            raise AddOnError(f"{title} did not answer in time.") from None
        raise AddOnError(f"{title} could not be used ({type(causes[0]).__name__}).") from None


def _text(result) -> str:
    """What a tool gave back, as text. Pictures and sound are left out."""
    parts = []
    for block in result.content:
        if block.type == "text":
            parts.append(block.text)
        elif block.type == "resource" and isinstance(getattr(block.resource, "text", None), str):
            parts.append(block.resource.text)
        elif block.type == "resource_link":
            parts.append(f"{block.title or block.name}: {block.uri}")
    if not parts and result.structured_content is not None:
        parts.append(json.dumps(result.structured_content, ensure_ascii=False))
    return "\n\n".join(parts) or "Nothing was found."
