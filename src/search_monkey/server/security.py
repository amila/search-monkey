"""Who may talk to the agent. Applies to every request, MCP and REST alike."""

import hmac
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from .agent_config import LOOPBACK


def _host_name(host: str) -> str:
    try:
        return urlsplit(f"//{host}").hostname or ""
    except ValueError:
        return ""


class Guard:
    """Plain ASGI, so that streamed MCP replies pass straight through."""

    def __init__(self, app, token: str, local_only: bool, public: tuple[str, ...] = ()):
        self._app, self._token, self._local_only = app, token, local_only
        self._public = ("/health", *public)  # need no token: they hold nothing of the agent's

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self._app(scope, receive, send)
        if scope["type"] != "http":  # there are no websockets here
            return None
        problem = self._problem(scope)
        if problem:
            status, message = problem
            headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
            return await JSONResponse({"error": message}, status, headers)(scope, receive, send)
        return await self._app(scope, receive, send)

    def _problem(self, scope) -> tuple[int, str] | None:
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        # A web page can point its own domain at 127.0.0.1 and then read local servers.
        # The browser still sends that domain as the Host.
        if self._local_only and _host_name(host) not in LOOPBACK:
            return 403, "This agent only answers requests addressed to localhost."
        origin = headers.get("origin")
        if origin is not None and origin.lower() != f"{scope['scheme']}://{host}".lower():
            return 403, "Requests from other web sites are not allowed."
        if self._token and scope["path"] not in self._public:
            kind, _, given = headers.get("authorization", "").partition(" ")
            expected = self._token.encode()
            if kind.lower() != "bearer" or not hmac.compare_digest(given.strip().encode(), expected):
                return 401, "Send the access token as 'Authorization: Bearer <token>'."
        return None
