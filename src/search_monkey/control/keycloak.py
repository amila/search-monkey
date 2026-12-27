"""The sign-in service that comes along: Keycloak, which people see at /keycloak of our own address.

Only the control plane reaches it. It passes on what signing in needs, and nothing else: not the
administration of Keycloak, and no way for a program to register itself.
"""

import re
from urllib.parse import quote

import httpx
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response, StreamingResponse

from .gateway import TooLarge, read_body
from .settings import REALM

METHODS = ["GET", "POST", "PUT", "DELETE", "OPTIONS"]
MAX_BODY = 1024 * 1024
ASKED = ("accept", "accept-encoding", "accept-language", "authorization", "content-type", "if-none-match", "origin",
         "referer", "user-agent", "access-control-request-method", "access-control-request-headers")
NOT_RETURNED = frozenset(("connection", "keep-alive", "server", "te", "trailer", "transfer-encoding", "upgrade"))


def allowed(path: str) -> str | None:
    """The path to ask Keycloak for, or None if people have no business there."""
    parts = path.split("/")
    if any(part in ("", ".", "..") or "\\" in part for part in parts[:-1]) or parts[-1] in (".", ".."):
        return None
    if parts[0] != "resources" and (parts[:2] != ["realms", REALM] or parts[2:3] == ["clients-registrations"]):
        return None
    return "/".join(quote(part, safe="@:+,;=~") for part in parts)


def _cookies(given: str, ours: tuple[str, ...]) -> str:
    """Without the ones of our own page, which Keycloak has no use for."""
    kept = (one.strip() for one in given.split(";"))
    return "; ".join(one for one in kept if one and one.partition("=")[0] not in ours)


def _for_localhost(cookie: bytes) -> bytes:
    """Keycloak has its cookies sent only over https, and Safari takes that at its word at http://localhost too."""
    cookie = re.sub(rb";\s*Secure(?=;|$)", b"", cookie, flags=re.I)
    return re.sub(rb";\s*SameSite=None(?=;|$)", b";SameSite=Lax", cookie, flags=re.I)


async def forward(request: Request, http: httpx.AsyncClient, address: str, public_url: str,
                  our_cookies: tuple[str, ...]) -> Response:
    path = allowed(request.path_params["path"])
    if path is None:
        return PlainTextResponse("Not found.\n", 404)
    scheme, _, host = public_url.partition("://")
    headers = [(name, request.headers[name].encode("latin-1")) for name in ASKED if name in request.headers]
    # Ours alone. Whatever a browser or a proxy before us said about this is left behind.
    headers += [("host", host), ("x-forwarded-host", host), ("x-forwarded-proto", scheme),
                ("x-forwarded-port", host.partition(":")[2] or ("443" if scheme == "https" else "80")),
                ("x-forwarded-for", request.client.host if request.client else "127.0.0.1")]
    if cookies := _cookies(request.headers.get("cookie", ""), our_cookies):
        headers.append(("cookie", cookies.encode("latin-1")))
    query = f"?{request.url.query}" if request.url.query else ""
    try:
        body = await read_body(request, MAX_BODY)
        response = await http.send(
            http.build_request(request.method, f"{address}/{path}{query}", headers=headers, content=body,
                               timeout=httpx.Timeout(60, connect=5)),
            stream=True, follow_redirects=False,
        )
    except TooLarge as exc:
        return PlainTextResponse(f"{exc}\n", 413)
    except httpx.HTTPError:
        return PlainTextResponse("The sign-in service does not answer. It may still be starting. Try again in a minute.\n", 503)
    passed = StreamingResponse(response.aiter_raw(), response.status_code, background=BackgroundTask(response.aclose))
    passed.raw_headers = [
        (name.lower(), _for_localhost(value) if scheme == "http" and name.lower() == b"set-cookie" else value)
        for name, value in response.headers.raw if name.lower().decode("latin-1") not in NOT_RETURNED
    ]
    return passed
