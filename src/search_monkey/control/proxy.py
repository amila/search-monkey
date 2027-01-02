"""Passes requests on to agents, saying who asks. Agents answer nobody else.

Nothing that an agent sends back can act as a page of the control plane: only JSON and event
streams come through, whatever the agent calls them.

Operators and administrators run agents, but that alone does not let them see what is in the documents. The
agent has one role for those who manage it, which sees everything. So it is only claimed for someone who was given
all datasources, and for the few paths in UPKEEP. This works with agents of earlier versions too.
"""

from urllib.parse import quote

import httpx
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from ..clock import HEADER as ZONE_HEADER
from ..server.viewing import PAGE_HEADER
from .agents import GROUPS_HEADER, USER_HEADER, group_names
from .auth import Person
from .gateway import TooLarge, read_body
from .launcher import AGENT_PORT, container_name

MAX_BODY = 1024 * 1024
# What looking after an agent takes: whether files were read, and why not.
UPKEEP = ("api/ingest", "api/ingest/log", "api/files")
FILE_FIELDS = ("path", "status", "error", "pages", "page_count", "duplicate_of", "updated_at", "doc_id")
TIMEOUT = 900  # an answer from a slow model
SENT = ("accept", "content-type", "mcp-protocol-version", "mcp-session-id", "last-event-id", ZONE_HEADER)
RETURNED = ("mcp-session-id", "mcp-protocol-version", "location", "allow")
KINDS = ("application/json", "text/event-stream")
SAFE = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}


def agent_address(agent_id: str) -> str:
    return f"http://{container_name(agent_id)}:{AGENT_PORT}"


def clean_path(path: str) -> str | None:
    """The agent's API and MCP, and nothing else of it."""
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts) or not (parts[0] == "api" and len(parts) > 1 or path == "mcp"):
        return None
    return "/".join(quote(part, safe="") for part in parts)


def _signed(secret: str, person: Person, manager: bool) -> list[tuple]:
    return [
        ("authorization", f"Bearer {secret}".encode()),
        (USER_HEADER, person.user.encode()),
        (GROUPS_HEADER, group_names(manager, person.groups, [person.user]).encode()),
    ]


async def rescan(http: httpx.AsyncClient, agent_id: str, secret: str, person: Person, address=agent_address) -> None:
    """Has the agent look at its documents now. If it cannot, it finds changes by itself, later."""
    try:
        await http.post(f"{address(agent_id)}/api/ingest", headers=_signed(secret, person, True), timeout=5)
    except httpx.HTTPError:
        pass


async def files(request: Request, http: httpx.AsyncClient, agent_id: str, secret: str, person: Person,
                address=agent_address) -> Response:
    """The state of the files, without their titles and summaries, for someone who may not ask about them all.

    Nor can they search, since that looks at the summaries too."""
    query = {name: value for name, value in request.query_params.items() if name in ("limit", "offset", "status", "sort")}
    try:
        reply = await http.get(f"{address(agent_id)}/api/files", params=query, timeout=30,
                               headers=_signed(secret, person, True))
        data = reply.json()
        if reply.is_success:
            data = {"files": [{name: file[name] for name in FILE_FIELDS if name in file} for file in data["files"]],
                    "total": data["total"], "counts": data["counts"]}
        return JSONResponse(data, reply.status_code, SAFE)
    except httpx.HTTPError:
        return JSONResponse({"error": "The monkey does not answer. It may be starting, or have stopped."}, 503)
    except (ValueError, KeyError, TypeError, AttributeError):
        return JSONResponse({"error": "The monkey gave no usable reply."}, 502)


async def forward(
    request: Request, http: httpx.AsyncClient, agent_id: str, secret: str, person: Person, path: str,
    manager: bool, address=agent_address, page: str = "",
) -> Response:
    target = clean_path(path)
    if target is None:
        return JSONResponse({"error": "Not found."}, 404)
    # Made anew. Whatever the caller sent as a token, a cookie or these names is left behind.
    headers = [(name, request.headers[name].encode("latin-1")) for name in SENT if name in request.headers]
    headers += _signed(secret, person, manager)
    if page:  # so that links in answers lead to where people open this agent
        headers.append((PAGE_HEADER, page.encode()))
    query = f"?{request.url.query}" if request.url.query else ""
    try:
        body = await read_body(request, MAX_BODY)
        response = await http.send(
            http.build_request(
                request.method, f"{address(agent_id)}/{target}{query}", headers=headers, content=body,
                timeout=httpx.Timeout(TIMEOUT, connect=5),
            ),
            stream=True,
        )
    except TooLarge as exc:
        return JSONResponse({"error": str(exc)}, 413)
    except httpx.HTTPError:
        return JSONResponse({"error": "The monkey does not answer. It may be starting, or have stopped."}, 503)
    kind = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    returned = {name: response.headers[name] for name in RETURNED if name in response.headers}
    if "location" in returned:  # such as /api/questions/<id>, which here is further down
        place = returned.pop("location")
        if place.startswith("/api/") and clean_path(place[1:]):
            returned["location"] = f"/agents/{agent_id}/{clean_path(place[1:])}"
    if kind not in KINDS:
        await response.aclose()
        if response.status_code in (202, 204):
            return Response(None, response.status_code, returned | SAFE)
        return JSONResponse({"error": "The monkey gave no usable reply."}, 502)

    async def body_of():
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        except httpx.HTTPError:
            return  # the agent went away; what was sent so far is all there is

    return StreamingResponse(
        body_of(), response.status_code, returned | SAFE, media_type=kind, background=BackgroundTask(response.aclose),
    )
