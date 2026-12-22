"""One agent as a web service: REST under /api and MCP at /mcp, on one port."""

import asyncio
import contextlib
import json
import os
import random
import signal
import socket
import sys
from pathlib import Path

import uvicorn
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from .. import store
from ..llm import LLM, build_llm
from . import locks
from .agent_config import LOOPBACK, AgentConfig, ConfigError
from .ingestion import Ingestion
from .jobs import Job, NotReady, Questions, QueueFull
from .mcp_server import build_mcp
from .security import Guard

FIRST_PORT, LAST_RANDOM_PORT, LAST_PORT = 8001, 9999, 65535
MAX_BODY = 64 * 1024
STATIC = Path(__file__).parent / "static"
PAGES = {
    "/": "index.html",
    "/static/app.js": "app.js",
    "/static/style.css": "style.css",
    "/static/monkey.png": "monkey.png",
}
PAGE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Content-Type-Options": "nosniff",
    # Even if document text slipped into the page as markup, it could not run or load anything.
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'",
}
WILDCARDS = ("0.0.0.0", "::")


class PortBusy(RuntimeError):
    pass


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status)


async def _read_json(request: Request) -> dict:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise ValueError("The request is too large.")
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ValueError('Send a JSON object such as {"question": "..."}.')
    return data


def _page(name: str):
    async def send(request: Request) -> FileResponse:
        return FileResponse(STATIC / name, headers=PAGE_HEADERS)

    return send


def create_app(config: AgentConfig, questions: Questions, ingestion: Ingestion) -> Guard:
    settings = config.settings

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    def about(request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "name": config.name,
                "description": config.description,
                "protocols": list(config.protocols),
                "provider": settings.provider,
                "model": settings.model,
                "concurrent_questions": config.concurrent_questions,
                "queue_size": config.queue_size,
                "datasources": [
                    {"name": name, "path": str(path)} for name, path in settings.sources
                ],
            }
        )

    def documents(request: Request) -> JSONResponse:
        conn = store.connect(settings.db_path)
        try:
            return JSONResponse({"documents": [dict(row) for row in store.list_documents(conn)]})
        finally:
            conn.close()

    async def submit(request: Request, source: str) -> Job | JSONResponse:
        """The queued question, or the reply that says why it was refused."""
        try:
            data = await _read_json(request)
            question = data.get("question")
            if not isinstance(question, str):
                raise ValueError("question must be text.")
            return await asyncio.to_thread(questions.submit, question, source)
        except ValueError as exc:
            return _error(400, str(exc))
        except NotReady as exc:
            return _error(503, str(exc))
        except QueueFull as exc:
            return _error(429, str(exc))

    async def ask(request: Request) -> JSONResponse:
        job = await submit(request, "rest")
        if isinstance(job, JSONResponse):
            return job
        if request.query_params.get("wait", "").lower() in ("false", "0", "no"):
            location = {"Location": f"/api/questions/{job.id}"}
            return JSONResponse(job.as_dict(), 202, location)
        while not job.finished.is_set():
            await asyncio.sleep(0.1)
        return JSONResponse(job.as_dict(), 200 if job.status == "done" else 502)

    async def test_prompt(request: Request) -> JSONResponse:
        # For the web page, so there whatever server.protocols says.
        job = await submit(request, "web")
        return job if isinstance(job, JSONResponse) else JSONResponse(job.as_dict(), 202)

    async def list_questions(request: Request) -> JSONResponse:
        return JSONResponse({"questions": [job.as_dict() for job in questions.recent()]})

    async def one_question(request: Request) -> JSONResponse:
        job = questions.get(request.path_params["id"])
        return JSONResponse(job.as_dict()) if job else _error(404, "No such question.")

    def ingest_state(request: Request) -> JSONResponse:
        return JSONResponse(ingestion.state())

    def ingest_log(request: Request) -> JSONResponse:
        text = request.query_params.get("limit", "100")
        limit = int(text) if text.isascii() and text.isdigit() else 100
        return JSONResponse({"entries": ingestion.log(min(limit, 500))})

    def files(request: Request) -> JSONResponse:
        query = request.query_params

        def number(name: str, default: int, most: int) -> int:
            text = query.get(name, "")
            return min(int(text), most) if text.isascii() and text.isdigit() and len(text) < 10 else default

        status, order = query.get("status", ""), query.get("sort", "newest")
        if status not in ("", "ingested", "duplicate", "failed"):
            return _error(400, "status must be ingested, duplicate or failed.")
        if order not in store.FILE_ORDERS:
            return _error(400, f"sort must be one of: {', '.join(store.FILE_ORDERS)}.")
        conn = store.connect(settings.db_path)
        try:
            rows, counts = store.find_files(
                conn, query.get("q", "")[:200], status, order,
                number("limit", 50, 200), number("offset", 0, 10**9),
            )
        finally:
            conn.close()
        total = counts.get(status, 0) if status else sum(counts.values())
        return JSONResponse({"files": [dict(row) for row in rows], "total": total, "counts": counts})

    def rescan(request: Request) -> JSONResponse:
        ingestion.rescan()
        return JSONResponse(ingestion.state(), 202)

    routes = [
        *(Route(path, _page(name)) for path, name in PAGES.items()),
        Route("/health", health),
        Route("/api/ingest", ingest_state, methods=["GET"]),
        Route("/api/ingest", rescan, methods=["POST"]),
        Route("/api/ingest/log", ingest_log),
        Route("/api/files", files),
        Route("/api/agent", about),
        Route("/api/documents", documents),
        Route("/api/questions", list_questions, methods=["GET"]),
        Route("/api/questions", test_prompt, methods=["POST"]),
        Route("/api/questions/{id}", one_question),
    ]
    if "rest" in config.protocols:
        routes.append(Route("/api/ask", ask, methods=["POST"]))

    lifespan = None
    if "mcp" in config.protocols:
        server = build_mcp(config, questions)
        # Stateless: clients carry on after the agent restarts. Guard checks Host and Origin;
        # the SDK's own check would only ever allow localhost.
        mcp_app = server.streamable_http_app(
            stateless_http=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )
        routes += mcp_app.routes

        @contextlib.asynccontextmanager
        async def lifespan(app):
            async with server.session_manager.run():
                yield

    app = Starlette(routes=routes, lifespan=lifespan)
    return Guard(app, config.auth_token, local_only=config.host in LOOPBACK, public=tuple(PAGES))


def _bind(host: str, port: int, reuse: bool) -> socket.socket:
    address = "127.0.0.1" if host == "localhost" else host
    family, kind, _, _, target = socket.getaddrinfo(address, port, type=socket.SOCK_STREAM)[0]
    sock = socket.socket(family, kind)
    try:
        if reuse:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(target)
        sock.listen(128)
    except OSError:
        sock.close()
        raise
    return sock


def _answers(host: str, port: int) -> bool:
    target = "127.0.0.1" if host in ("localhost", "0.0.0.0") else "::1" if host == "::" else host
    try:
        with socket.create_connection((target, port), timeout=1):
            return True
    except OSError:
        return False


def open_socket(host: str, port: int | None, start: int | None = None) -> socket.socket:
    """Listen on port, or on the first free one from a random start above 8000.

    The socket is kept open, so no other agent can take the port in between.
    """
    if port is not None:
        # Reuse lets an agent restart at once, but on macOS it could also share a busy port.
        if _answers(host, port):
            raise PortBusy(f"Port {port} is already in use on {host}")
        try:
            return _bind(host, port, reuse=True)
        except OSError as exc:
            raise PortBusy(f"Cannot listen on {host} port {port}: {exc.strerror or exc}") from exc
    first = start or random.randint(FIRST_PORT, LAST_RANDOM_PORT)
    problem: OSError | None = None
    for candidate in range(first, min(first + 1000, LAST_PORT) + 1):
        try:
            return _bind(host, candidate, reuse=False)
        except OSError as exc:
            problem = exc
            if isinstance(exc, socket.gaierror):
                break  # the address itself is wrong
    raise PortBusy(f"Cannot listen on {host}: {problem}")


def base_url(config: AgentConfig, port: int) -> str:
    host = "127.0.0.1" if config.host == "0.0.0.0" else "::1" if config.host == "::" else config.host
    scheme = "https" if config.tls_cert else "http"
    return f"{scheme}://{f'[{host}]' if ':' in host else host}:{port}"


def _announce(config: AgentConfig, url: str, port: int) -> None:
    def say(text: str) -> None:
        print(text, file=sys.stderr, flush=True)

    say(f"{config.name} is running (Ctrl-C to stop)")
    say(f"  Web   {url}/")
    if "rest" in config.protocols:
        say(f"  REST  {url}/api/ask")
    if "mcp" in config.protocols:
        say(f"  MCP   {url}/mcp")
    if config.host in WILDCARDS:
        say(f"  also on this machine's other addresses, port {port}")
    if config.host not in LOOPBACK and not config.tls_cert:
        say("  warning: without server.tls, the token and answers cross the network unencrypted")
    conn = store.connect(config.settings.db_path)
    try:
        count = len(store.document_hashes(conn))
    finally:
        conn.close()
    say(f"  {count} documents indexed; checking the folders for changes")


def serve(config: AgentConfig, llm: LLM | None = None) -> int:
    """Run until stopped. Raises LLMError, ConfigError, Busy or PortBusy if it cannot start."""
    llm = llm or build_llm(config.settings)
    with locks.ingested_folder(config.ingested):
        store.use_wal(config.settings.db_path)
        sock = open_socket(config.host, config.port)
        port = sock.getsockname()[1]
        url = base_url(config, port)
        questions = Questions(
            config.settings, llm, config.concurrent_questions, config.queue_size
        )
        ingestion = Ingestion(config, questions, llm)
        uvicorn_config = uvicorn.Config(
            create_app(config, questions, ingestion),
            log_level="warning",
            access_log=False,
            server_header=False,
            proxy_headers=False,
            timeout_graceful_shutdown=3,
            ssl_certfile=config.tls_cert,
            ssl_keyfile=config.tls_key,
        )
        try:
            uvicorn_config.load()  # reads the certificate
        except OSError as exc:
            sock.close()
            raise ConfigError(f"Cannot use the TLS certificate and key: {exc}") from exc
        server = uvicorn.Server(uvicorn_config)
        # Where other programs can find the agent, since the port may differ each time.
        info = config.ingested / "server.json"
        info.write_text(
            json.dumps({"name": config.name, "url": url, "port": port, "pid": os.getpid()}, indent=2),
            encoding="utf-8",
        )
        # uvicorn stops cleanly, then raises the signal again; make that an ordinary exit.
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        try:
            _announce(config, url, port)
            ingestion.start()
            server.run(sockets=[sock])
        except KeyboardInterrupt:
            pass
        finally:
            ingestion.stop()
            info.unlink(missing_ok=True)
            sock.close()
    return 0
