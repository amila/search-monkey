"""Who may talk to the agent. Applies to every request, MCP and REST alike."""

import hmac
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse

from .access import UNRESTRICTED, Access, Principal
from .agent_config import LOOPBACK
from .oidc import SignInFailed


NO_TOKEN = "Send the access token as 'Authorization: Bearer <token>'."


def _host_name(host: str) -> str:
    try:
        return urlsplit(f"//{host}").hostname or ""
    except ValueError:
        return ""


class Guard:
    """Plain ASGI, so that streamed MCP replies pass straight through."""

    def __init__(self, app, token: str, local_only: bool, public: tuple[str, ...] = (),
                 access: Access | None = None, public_url: str = ""):
        self._app, self._token, self._local_only = app, token, local_only
        self._public = ("/health", *public)  # need no token: they hold nothing of the agent's
        self._access, self._public_url = access, public_url

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self._app(scope, receive, send)
        if scope["type"] != "http":  # there are no websockets here
            return None
        problem = self._problem(scope)
        if not problem and scope["path"] not in self._public:
            # Whatever answers the request goes by this, and refuses if it is missing.
            scope["principal"], problem = await self._principal(scope)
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
        known = host.lower() == urlsplit(self._public_url).netloc if self._public_url else False
        if self._local_only and not known and _host_name(host) not in LOOPBACK:
            return 403, "This agent only answers requests addressed to localhost."
        origin = headers.get("origin")
        own = (f"{scope['scheme']}://{host}".lower(), self._public_url or None)
        if origin is not None and origin.lower() not in own:
            return 403, "Requests from other web sites are not allowed."
        if self._token and scope["path"] not in self._public:
            kind, _, given = headers.get("authorization", "").partition(" ")
            expected = self._token.encode()
            if kind.lower() != "bearer" or not hmac.compare_digest(given.strip().encode(), expected):
                return 401, NO_TOKEN
        return None

    async def _principal(self, scope) -> tuple[Principal | None, tuple[int, str] | None]:
        if self._access is None:
            return UNRESTRICTED, None
        conn = HTTPConnection(scope)
        about = {"path": scope["path"], "address": conn.client.host if conn.client else None}
        try:
            identity = await self._access.identify(conn)
        except SignInFailed as exc:
            self._access.audit.refused(str(exc), **about)
            return None, (exc.status, str(exc))
        if identity is None:
            if "authorization" in conn.headers:  # the web page first asks without any
                self._access.audit.refused("not known", **about)
            return None, (401, NO_TOKEN)
        principal = self._access.principal(identity)
        if principal is None:
            self._access.audit.refused("no role", user=f"{identity.provider}:{identity.user}", **about)
            return None, (403, "You are signed in, but have no role in this agent. Ask whoever runs it.")
        return principal, None
