"""One agent as a web service: REST under /api and MCP at /mcp, on one port."""

import asyncio
import contextlib
import functools
import inspect
import json
import os
import random
import signal
import socket
import sys
from dataclasses import replace
from pathlib import Path

import uvicorn
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from .. import clock, meaning, recipes, store
from ..extract import place
from ..llm import LLM, LLMError, build_llm
from . import locks
from .access import Access, Audit, Principal
from .agent_config import LOOPBACK, AgentConfig, ConfigError
from .checks import CheckConflict, Checks, ChecksFile
from .drafts import Drafts
from .heartbeat import Heartbeat
from .history import History
from .ingestion import Ingestion
from .jobs import Job, NotReady, Questions, QueueFull
from .mcp_server import build_mcp
from .job_drawer import draw as draw_job
from .recipe_runs import Busy, RecipeRuns
from .recipe_shelf import Shelf, draft_of, make
from .improver import Improver
from .notes import Notes
from .security import Guard
from . import viewing
from .tuner import Tuner, settled

FIRST_PORT, LAST_RANDOM_PORT, LAST_PORT = 8001, 9999, 65535
MAX_BODY = 64 * 1024
MAX_CHECKS_BODY = 1024 * 1024
MAX_QUERY = 4000  # characters, as for a question
STATIC = Path(__file__).parent / "static"
PAGES = {
    "/": "index.html",
    "/static/app.js": "app.js",
    "/static/flow.js": "flow.js",
    "/static/notify.js": "notify.js",
    "/static/menu.js": "menu.js",
    "/static/style.css": "style.css",
    "/static/atkinson.woff2": "atkinson.woff2",
    "/static/bricolage.woff2": "bricolage.woff2",
    "/static/monkey.png": "monkey.png",
    "/view": "view.html",
    "/static/view.js": "view.js",
    "/static/jszip.min.js": "jszip.min.js",
    "/static/docx-preview.min.js": "docx-preview.min.js",
}
PAGE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Content-Type-Options": "nosniff",
    # Even if document text slipped into the page as markup, it could not run or load anything.
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "img-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-src 'self'; frame-ancestors 'none'",
}
# The page that shows a document. A Word file is drawn with styles and pictures of its own, which come from
# inside it. It still can run nothing and load nothing from elsewhere. Our own pages show it beside an answer.
VIEW_HEADERS = PAGE_HEADERS | {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'self'",
}
CLOSED = (
    "Changes from here are turned off. Edit the checks file, or set "
    "server.page_edits: true in the agent's file."
)
WILDCARDS = ("0.0.0.0", "::")


class PortBusy(RuntimeError):
    pass


def is_number(text: str) -> bool:
    return text.isascii() and text.isdigit() and len(text) < 10


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status)


async def _read_json(request: Request, limit: int = MAX_BODY) -> dict:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise ValueError("The request is too large.")
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ValueError("Send a JSON object.")
    return data


def _page(name: str):
    async def send(request: Request) -> FileResponse:
        # The canvas is the control plane's as well.
        folder = STATIC.parents[1] / "control" / "static" if name == "flow.js" else STATIC
        return FileResponse(folder / name, headers=VIEW_HEADERS if name == "view.html" else PAGE_HEADERS)

    return send


def create_app(
    config: AgentConfig, questions: Questions, ingestion: Ingestion, checks: Checks,
    drafts: Drafts, improver: Improver, notes: Notes, access: Access | None = None,
) -> Guard:
    settings = config.settings

    def health_note() -> dict:
        """The agent's health, for those who use it, if they are to be told."""
        notice = checks.notice()
        return {"health": notice} if notice else {}

    def linked(request: Request, record: dict) -> dict:
        """With an address for each citation, for programs that show the answer elsewhere."""
        base = viewing.base_of(request, config.public_url)
        return record | {"citations": [c | {"link": viewing.link(base, c, record["id"])} for c in record.get("citations") or []]}

    def answered(request: Request, job: Job) -> dict:
        return linked(request, job.as_dict()) | (health_note() if job.status == "done" else {})

    def who(request: Request) -> Principal:
        return request.scope["principal"]  # from Guard; without it, this fails

    def managers_only(endpoint):
        @functools.wraps(endpoint)
        async def guarded(request: Request) -> JSONResponse:
            principal = who(request)
            if not principal.manage:
                return _error(403, "Only those who manage this agent can do this.")
            if access and request.method not in ("GET", "HEAD"):
                access.audit.write(f"{request.method} {request.url.path}", principal)
            if inspect.iscoroutinefunction(endpoint):
                return await endpoint(request)
            return await run_in_threadpool(endpoint, request)

        return guarded

    def route(path: str, endpoint, methods: list[str] | None = None, everyone: bool = False) -> Route:
        """For managers, unless it says that it shows each person only what is theirs."""
        return Route(path, endpoint if everyone else managers_only(endpoint), methods=methods)

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    def examples(principal: Principal) -> list[str]:
        """Questions to try, from the test questions. Not for someone who may read only some of the
        documents, and never a question that somebody asked."""
        if principal.datasources is not None and any(name not in principal.datasources for name, _ in settings.sources):
            return []
        return [
            q["question"] for q in checks.file.refresh().questions
            if q["origin"] != "user" and not q["not_in_documents"] and len(q["question"]) <= 90
        ][:4]

    def about(request: Request) -> JSONResponse:
        principal = who(request)
        sources = [
            {"name": name} | ({"path": str(path)} if principal.manage else {})
            for name, path in settings.sources
            if principal.datasources is None or name in principal.datasources
        ]
        return JSONResponse(
            {
                "name": config.name,
                "description": config.description,
                "protocols": list(config.protocols),
                "provider": settings.provider,
                "model": settings.model,
                "search": settings.search,
                "concurrent_questions": config.concurrent_questions,
                "queue_size": config.queue_size,
                "feedback": True,
                "recipes": True,
                "skills": notes.skills.takes(),  # whether an answer can be suggested as one
                "follow_ups": True,  # the control plane's page also serves agents of versions without them
                "open_documents": True,  # likewise
                "datasources": sources,
                "examples": examples(principal),
                "user": principal.identity.display_name if principal.identity else None,
                "roles": list(principal.roles),
                "manage": principal.manage,
            }
            | ({"suggested_notes": notes.waiting(), "marked_wrong": questions.count_wrong(), "improvements": improver.waiting()} if principal.manage else {})
            | ({"access_error": access.error} if access and principal.manage else {})
            | health_note()
        )

    def documents(request: Request) -> JSONResponse:
        principal = who(request)
        if access:
            access.audit.write("list documents", principal)
        conn = store.snapshot(settings.index_path, principal.datasources)
        try:
            return JSONResponse({"documents": [dict(row) for row in store.list_documents(conn)]})
        finally:
            conn.close()

    def view(request: Request) -> JSONResponse:
        """A cited page, for whoever may use its datasource at the time of asking."""
        principal = who(request)
        path = request.query_params.get("path", "")
        conn = None
        try:
            conn = store.snapshot(settings.index_path, principal.datasources)
            asked = request.query_params.get("q", "")
            record = questions.get(asked, principal) if asked else None  # only one that they may see
            shown = viewing.show(settings, conn, path, number(request, "page", 1, 10**9), record)
        except viewing.Unknown as exc:
            return _error(404, str(exc))
        except store.IndexUnusable as exc:
            return _error(502, str(exc))
        finally:
            if conn is not None:
                conn.close()
        if access:
            access.audit.write(f"open document {path}"[:300], principal)
        return JSONResponse(shown, headers={"Cache-Control": "no-store"})

    def by_meaning(endpoint):
        """For what an agent that searches by meaning has learned. Each person sees only what is in their datasources."""
        def shown(request: Request, *given) -> JSONResponse:
            principal = who(request)
            if settings.search == "words":
                return _error(404, "This monkey searches by words, so it has no pieces to show.")
            if access:
                access.audit.write(f"{request.method} {request.url.path}", principal)
            conn = None
            try:
                conn = store.snapshot(settings.index_path, principal.datasources)
                return endpoint(request, conn, *given)
            except meaning.NotReady as exc:
                return _error(503, str(exc))
            except (LLMError, store.IndexUnusable) as exc:
                return _error(502, str(exc))
            finally:
                if conn is not None:
                    conn.close()

        return shown

    @by_meaning
    def learned(request: Request, conn: store.Store) -> JSONResponse:
        return JSONResponse(meaning.learned(conn, settings))

    @by_meaning
    def learned_from(request: Request, conn: store.Store) -> JSONResponse:
        doc_id = request.path_params["id"]
        found = meaning.learned_from(conn, settings, int(doc_id), number(request, "limit", 50, 200),
                                     number(request, "offset", 0, 10**9)) if is_number(doc_id) else None
        return JSONResponse(found) if found else _error(404, "No such document. It may have been read again since.")

    @by_meaning
    def closest(request: Request, conn: store.Store, query: str) -> JSONResponse:
        rows, waiting = meaning.Search(settings).pages(conn, query, None, 10)
        paths = {doc["doc_id"]: doc["path"] for doc in store.list_documents(conn)}
        return JSONResponse({"waiting": len(waiting), "pieces": [
            {"doc_id": row["doc_id"], "title": row["title"], "path": paths[row["doc_id"]], "page": row["page"],
             "place": place(paths[row["doc_id"]], row["page"]), "text": row["piece"]} for row in rows
        ]})

    async def search_learned(request: Request) -> JSONResponse:
        try:
            query = (await _read_json(request)).get("query")
            if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY:
                raise ValueError(f"query must be text, of up to {MAX_QUERY:,} characters.")
        except ValueError as exc:
            return _error(400, str(exc))
        return await run_in_threadpool(closest, request, query.strip())

    async def submit(request: Request, source: str) -> Job | JSONResponse:
        """The queued question, or the reply that says why it was refused."""
        try:
            data = await _read_json(request)
            question = data.get("question")
            if not isinstance(question, str):
                raise ValueError("question must be text.")
            follows = data.get("follows")
            if follows is not None and not isinstance(follows, str):
                raise ValueError("follows must be the id of an earlier question.")
            return await asyncio.to_thread(questions.submit, question, source, who(request), follows, request.headers.get(clock.HEADER))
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
        return JSONResponse(answered(request, job), 200 if job.status == "done" else 502)

    async def test_prompt(request: Request) -> JSONResponse:
        # For the web page, so there whatever server.protocols says.
        job = await submit(request, "web")
        return job if isinstance(job, JSONResponse) else JSONResponse(job.as_dict(), 202)

    def number(request: Request, name: str, default: int, most: int) -> int:
        text = request.query_params.get(name, "")
        return min(int(text), most) if is_number(text) else default

    def list_questions(request: Request) -> JSONResponse:
        found, total = questions.find(
            request.query_params.get("q", "")[:200],
            number(request, "limit", 50, 200), number(request, "offset", 0, 10**9), who(request),
            request.query_params.get("mine", "").lower() in ("true", "1", "yes"),
            request.query_params.get("wrong", "").lower() in ("true", "1", "yes"),
        )
        return JSONResponse({"questions": found, "total": total} | questions.load())

    def one_question(request: Request) -> JSONResponse:
        question = questions.get(request.path_params["id"], who(request))
        if question is None:
            return _error(404, "No such question.")
        return JSONResponse(linked(request, question) | (health_note() if question["status"] == "done" else {}))

    async def rate_answer(request: Request) -> JSONResponse:
        principal, question_id = who(request), request.path_params["id"]
        try:
            data = await _read_json(request)
            right, text = data.get("right"), data.get("text", "")
            if not isinstance(right, bool) or not isinstance(text, str):
                raise ValueError('Send {"right": true or false}, with "text" for what it should have said.')
            record = await asyncio.to_thread(questions.rate, question_id, principal, right, text)
        except ValueError as exc:
            return _error(400, str(exc))
        if record is None:
            return _error(404, "No such question of yours.")
        if not right:
            await asyncio.to_thread(notes.rated, question_id)
        return JSONResponse(record)

    async def suggest_skill(request: Request) -> JSONResponse:
        principal, question_id = who(request), request.path_params["id"]
        try:
            if not notes.skills.takes():
                raise CheckConflict("This monkey takes no suggestions for skills now.")
            record = await asyncio.to_thread(questions.suggest_skill, question_id, principal)
            if record is None:
                return _error(404, "No such question of yours.")
            name = principal.identity and principal.identity.display_name
            await asyncio.to_thread(notes.skills.suggested, question_id, name)
        except CheckConflict as exc:
            return _error(409, str(exc))
        except ValueError as exc:
            return _error(400, str(exc))
        return JSONResponse(record)

    def done_with_answer(request: Request) -> JSONResponse:
        if not questions.done_with(request.path_params["id"]):
            return _error(404, "No such answer marked wrong.")
        return JSONResponse({})

    def ingest_state(request: Request) -> JSONResponse:
        return JSONResponse(ingestion.state())

    def ingest_log(request: Request) -> JSONResponse:
        return JSONResponse({"entries": ingestion.log(number(request, "limit", 100, 500))})

    def files(request: Request) -> JSONResponse:
        query = request.query_params
        status, order = query.get("status", ""), query.get("sort", "newest")
        if status not in ("", "ingested", "duplicate", "failed"):
            return _error(400, "status must be ingested, duplicate or failed.")
        if order not in store.FILE_ORDERS:
            return _error(400, f"sort must be one of: {', '.join(store.FILE_ORDERS)}.")
        conn = store.connect(settings.index_path)
        try:
            rows, counts = store.find_files(
                conn, query.get("q", "")[:200], status, order,
                number(request, "limit", 50, 200), number(request, "offset", 0, 10**9),
            )
            waiting = ingestion.unlearned(conn)
        finally:
            conn.close()
        state = ingestion.state() if waiting else {}

        def learning(path: str) -> dict:
            """For one that cannot be found by meaning yet: whether it is being learned, or will be."""
            if state["status"] == "idle" or state["meaning_error"]:
                return {"learned": False}
            return {"learned": False, "doing": "now" if state["status"] == "embedding" and state["current"] == path
                    else "waiting"}

        total = counts.get(status, 0) if status else sum(counts.values())
        found = [dict(row) | (learning(row["path"]) if row["status"] == "ingested" and row["path"] in waiting else {})
                 for row in rows]
        return JSONResponse({"files": found, "total": total, "counts": counts})

    def file_steps(request: Request) -> JSONResponse:
        conn = store.connect(settings.index_path)
        try:
            steps = ingestion.steps(conn, request.query_params.get("path", ""))
        finally:
            conn.close()
        return JSONResponse({"steps": steps}) if steps else _error(404, "No such file.")

    def rescan(request: Request) -> JSONResponse:
        ingestion.rescan()
        return JSONResponse(ingestion.state(), 202)

    def chunking(request: Request) -> JSONResponse:
        return JSONResponse(ingestion.design())

    def design_chunking(request: Request) -> JSONResponse:
        try:
            ingestion.redesign()
        except ValueError as exc:
            return _error(409, str(exc))
        return JSONResponse(ingestion.design(), 202)

    def check_state(request: Request) -> JSONResponse:
        return JSONResponse(checks.state())

    async def change_checks(request: Request) -> JSONResponse:
        if not checks.editable:
            return _error(403, CLOSED)
        try:
            data = await _read_json(request, MAX_CHECKS_BODY)
            version = data.pop("version", None)
            if not isinstance(version, str) or not data or set(data) - {"questions", "tell_users", "every", "only_after_changes"}:
                raise ValueError("Send version, and questions, tell_users, every or only_after_changes.")
            await asyncio.to_thread(checks.file.save, version, data)
        except CheckConflict as exc:
            return _error(409, str(exc))
        except ValueError as exc:  # also a ConfigError
            return _error(400, str(exc))
        return JSONResponse(await asyncio.to_thread(checks.state))

    def run_checks(request: Request) -> JSONResponse:
        try:
            checks.request()
        except CheckConflict as exc:
            return _error(409, str(exc))
        return JSONResponse(checks.state(), 202)

    async def try_change(request: Request) -> JSONResponse:
        if not checks.editable:
            return _error(403, CLOSED)
        try:
            data = await _read_json(request, MAX_CHECKS_BODY)
            model, prompt = data.get("model"), data.get("meta_prompt")
            if not isinstance(model, str) or not isinstance(prompt, str):
                raise ValueError("Send model and meta_prompt, as text.")
            await asyncio.to_thread(checks.try_change, model, prompt)
        except CheckConflict as exc:
            return _error(409, str(exc))
        except ValueError as exc:
            return _error(400, str(exc))
        return JSONResponse(await asyncio.to_thread(checks.state), 202)

    def stop_trial(request: Request) -> JSONResponse:
        if not checks.editable:
            return _error(403, CLOSED)
        try:
            checks.stop_trial()
        except CheckConflict as exc:
            return _error(409, str(exc))
        return JSONResponse(checks.state(), 202)

    def list_drafts(request: Request) -> JSONResponse:
        return JSONResponse(drafts.state())

    def one_draft(request: Request) -> JSONResponse:
        found = drafts.details(request.path_params["id"])
        return JSONResponse(found) if found else _error(404, "No such draft.")

    async def write_drafts(request: Request) -> JSONResponse:
        if not drafts.editable:
            return _error(403, CLOSED)
        try:
            data = await _read_json(request)
            count, skill = data.get("count"), data.get("skill")
            if type(count) is not int or not isinstance(skill, str | None):
                raise ValueError("Send count, a whole number. With skill, the id of the skill to test.")
            await asyncio.to_thread(drafts.start, count, skill)
        except CheckConflict as exc:
            return _error(409, str(exc))
        except ValueError as exc:
            return _error(400, str(exc))
        return JSONResponse(await asyncio.to_thread(drafts.state), 202)

    def stop_drafts(request: Request) -> JSONResponse:
        if not drafts.editable:
            return _error(403, CLOSED)
        drafts.stop()
        return JSONResponse(drafts.state(), 202)

    async def decide_draft(request: Request) -> JSONResponse:
        if not drafts.editable:
            return _error(403, CLOSED)
        draft_id = request.path_params["id"]
        try:
            data = await _read_json(request)
            decision = data.pop("decision", None)
            changeable = {"question", "expected", "not_in_documents", "sources"}
            if decision not in ("good", "drop") or set(data) - (changeable if decision == "good" else set()):
                raise ValueError("Send decision, good or drop. With good, also what to change: "
                                 "question, expected, not_in_documents or sources.")
            if decision == "drop":
                await asyncio.to_thread(drafts.drop, draft_id)
            else:
                await asyncio.to_thread(drafts.approve, draft_id, data)
        except CheckConflict as exc:
            return _error(409, str(exc))
        except ValueError as exc:  # also a ConfigError
            return _error(400, str(exc))
        return JSONResponse(await asyncio.to_thread(drafts.state))

    def improvements(request: Request) -> JSONResponse:
        return JSONResponse(improver.state())

    def improving_log(request: Request) -> JSONResponse:
        return JSONResponse(improver.steps.read(number(request, "after", 0, 10**9)))

    def past_improvements(request: Request) -> JSONResponse:
        return JSONResponse(improver.attempts(number(request, "limit", 50, 200), number(request, "offset", 0, 10**9)))

    def one_improvement(request: Request) -> JSONResponse:
        found = improver.attempt(request.path_params["id"])
        return JSONResponse(found) if found else _error(404, "No such improvement.")

    def improving(work, body: bool = True):
        """work gets what was sent, the improvement's id and who sent it."""
        async def change(request: Request) -> JSONResponse:
            if not improver.editable:
                return _error(403, CLOSED)
            identity = who(request).identity
            try:
                data = await _read_json(request) if body else {}
                await asyncio.to_thread(work, data, request.path_params.get("id"), identity and identity.display_name)
            except CheckConflict as exc:
                return _error(409, str(exc))
            except ValueError as exc:  # also a ConfigError
                return _error(400, str(exc))
            return JSONResponse(await asyncio.to_thread(improver.state), 202)

        return change

    def decide_improvement(data: dict, attempt_id: str, name: str | None) -> None:
        decisions = {"apply": improver.apply, "dismiss": improver.dismiss, "undo": improver.undo}
        if data.get("decision") not in decisions:
            raise ValueError("Send decision: apply, dismiss or undo.")
        decisions[data["decision"]](attempt_id, name)

    def close_gap(data: dict, _: None, name: str | None) -> None:
        asked = data.get("questions")
        if not isinstance(asked, list) or not all(isinstance(one, str) for one in asked):
            raise ValueError("Send questions, a list of their ids.")
        improver.close_gap(asked)

    def list_notes(request: Request) -> JSONResponse:
        return JSONResponse(notes.state())

    def notes_log(request: Request) -> JSONResponse:
        return JSONResponse(notes.steps.read(number(request, "after", 0, 10**9)))

    def notes_action(work, body: bool = True):
        """work gets what was sent, the note's id and who sent it. If it returns False, there is none."""
        async def change(request: Request) -> JSONResponse:
            if not notes.editable:
                return _error(403, CLOSED)
            identity = who(request).identity
            try:
                data = await _read_json(request) if body else {}
                found = await asyncio.to_thread(work, data, request.path_params.get("id"), identity and identity.display_name)
            except CheckConflict as exc:
                return _error(409, str(exc))
            except ValueError as exc:
                return _error(400, str(exc))
            return _error(404, "No such note or skill.") if found is False else JSONResponse(await asyncio.to_thread(notes.state))

        return change

    def words(data: dict, name: str) -> str:
        if not isinstance(data.get(name), str):
            raise ValueError(f"{name} must be text.")
        return data[name]

    def switch_notes(data: dict, note_id: None, name: str | None) -> None:
        if not isinstance(data.get("on"), bool):
            raise ValueError("on must be true or false.")
        notes.switch(data["on"])

    def approve_note(data: dict, suggestion_id: str, name: str | None) -> None:
        notes.approve(suggestion_id, words(data, "text") if "text" in data else None, name)

    def skill_in(data: dict) -> dict:
        return {key: words(data, key) for key in ("name", "when", "steps")}

    def add_skill(data: dict, skill_id: None, name: str | None) -> None:
        sources = data.get("sources")
        if not isinstance(sources, list) or not all(isinstance(one, str) for one in sources):
            raise ValueError("sources must be a list of datasources.")
        notes.skills.add(skill_in(data), sources, name)

    def check_run(request: Request) -> JSONResponse:
        run = checks.run_details(request.path_params["id"])
        return JSONResponse(run) if run else _error(404, "No such finished check.")

    def check_runs(request: Request) -> JSONResponse:
        runs, total = checks.list_runs(
            number(request, "limit", 50, 200), number(request, "offset", 0, 10**9),
            {"only": True, "none": False}.get(request.query_params.get("trials")),
        )
        return JSONResponse({"runs": runs, "total": total})

    def compare_runs(request: Request) -> JSONResponse:
        query = request.query_params
        found = checks.compare_runs(query.get("before", ""), query.get("after", ""))
        return JSONResponse(found) if found else _error(404, "Both must be finished checks.")

    def check_question(request: Request) -> JSONResponse:
        found = checks.question_details(
            request.path_params["id"], number(request, "limit", 50, 200), number(request, "offset", 0, 10**9)
        )
        return JSONResponse(found) if found else _error(404, "No finished check has this question.")

    async def describe_run(request: Request) -> JSONResponse:
        if not checks.editable:
            return _error(403, CLOSED)
        try:
            data = await _read_json(request)
            name, note = data.get("name"), data.get("note")
            if not isinstance(name, str) or not isinstance(note, str):
                raise ValueError("Send name and note, as text.")
            found = await asyncio.to_thread(checks.describe, request.path_params["id"], name, note)
        except ValueError as exc:
            return _error(400, str(exc))
        return JSONResponse({"saved": True}) if found else _error(404, "No such check.")

    def _texts(given) -> dict:
        """What was given for a job: text, or for several documents a list of texts."""
        if not isinstance(given, dict) or not all(
                isinstance(one, str) for value in given.values() for one in (value if isinstance(value, list) else [value])):
            raise ValueError("Send each input as text.")
        return given

    recipe_runs = RecipeRuns(settings, lambda: questions.llm, access)
    shelf = Shelf(config.recipes_path)

    def start_run(request: Request, recipe: recipes.Recipe, given: dict) -> dict:
        principal = who(request)
        zone = questions.zone_of(principal, request.headers.get(clock.HEADER))
        return recipe_runs.start(recipe, given, principal, zone)

    def list_recipes(request: Request) -> JSONResponse:
        return JSONResponse({"recipes": shelf.list()})

    async def add_recipe(request: Request) -> JSONResponse:
        """From a recipe file, or from a draft made on the page. replaces: the job that the draft was edited from."""
        try:
            data = await _read_json(request, MAX_CHECKS_BODY)
            if "draft" in data:
                replaces = str(data.get("replaces") or "")
                if replaces and not (shelf.file(replaces) and shelf.added(replaces)):
                    return _error(404, "No such job.")
                data = make(data["draft"], replaces)
                if not replaces and shelf.file(shelf.name_of(data)):
                    raise ValueError("There is already a job with this name. Give yours another.")
            return JSONResponse(await asyncio.to_thread(shelf.add, data), 201)
        except (ValueError, TypeError) as exc:
            return _error(400, str(exc))

    async def write_recipe(request: Request) -> JSONResponse:
        """A draft from what someone says the job should do. Nothing is saved."""
        try:
            data = await _read_json(request, MAX_CHECKS_BODY)
            return JSONResponse(await asyncio.to_thread(draw_job, questions.llm, data.get("description"), data.get("draft")))
        except ValueError as exc:
            return _error(400, str(exc))
        except LLMError as exc:
            return _error(502, f"The model did not answer: {exc}")

    async def try_recipe(request: Request) -> JSONResponse:
        """Runs a draft without saving it."""
        try:
            data = await _read_json(request, MAX_CHECKS_BODY)
            recipe = await asyncio.to_thread(shelf.tried, make(data.get("draft")))
            run = await asyncio.to_thread(start_run, request, recipe, _texts(data.get("given")))
        except (ValueError, TypeError, recipes.RecipeError) as exc:
            return _error(400, str(exc))
        except Busy as exc:
            return _error(429, str(exc))
        return JSONResponse(run, 202)

    def recipe_file(request: Request) -> JSONResponse:
        found = shelf.file(request.path_params["id"])
        if not found:
            return _error(404, "No such recipe.")
        return JSONResponse(found | {"draft": draft_of(found)})

    def remove_recipe(request: Request) -> JSONResponse:
        found = shelf.remove(request.path_params["id"])
        return JSONResponse({"removed": True}) if found else _error(404, "No such recipe.")

    async def start_recipe(request: Request) -> JSONResponse:
        try:
            given = await _read_json(request)
            recipe = shelf.load(request.path_params["id"])
            if recipe is None:
                return _error(404, "No such recipe.")
            run = await asyncio.to_thread(start_run, request, recipe, _texts(given))
        except (ValueError, recipes.RecipeError) as exc:
            return _error(400, str(exc))
        except Busy as exc:
            return _error(429, str(exc))
        return JSONResponse(run, 202)

    def recipe_run(request: Request) -> JSONResponse:
        run = recipe_runs.get(request.path_params["id"], who(request))
        return JSONResponse(run) if run else _error(404, "That result is no longer here. Run the recipe again.")

    routes = [
        *(Route(path, _page(name)) for path, name in PAGES.items()),
        route("/health", health, everyone=True),
        route("/api/ingest", ingest_state, methods=["GET"]),
        route("/api/ingest", rescan, methods=["POST"]),
        route("/api/ingest/log", ingest_log),
        route("/api/files", files),
        route("/api/files/steps", file_steps),
        route("/api/chunking", chunking, methods=["GET"]),
        route("/api/chunking", design_chunking, methods=["POST"]),
        route("/api/checks", check_state, methods=["GET"]),
        route("/api/checks", change_checks, methods=["PUT"]),
        route("/api/checks/run", run_checks, methods=["POST"]),
        route("/api/checks/try", try_change, methods=["POST"]),
        route("/api/checks/try/stop", stop_trial, methods=["POST"]),
        route("/api/checks/drafts", list_drafts, methods=["GET"]),
        route("/api/checks/drafts", write_drafts, methods=["POST"]),
        route("/api/checks/drafts/stop", stop_drafts, methods=["POST"]),
        route("/api/checks/drafts/{id}", one_draft, methods=["GET"]),
        route("/api/checks/drafts/{id}", decide_draft, methods=["POST"]),
        route("/api/improvements", improvements, methods=["GET"]),
        route("/api/improvements", improving(lambda data, _, name: improver.choose(words(data, "mode"))), methods=["PUT"]),
        route("/api/improvements", improving(lambda data, _, name: improver.start(name), body=False), methods=["POST"]),
        route("/api/improvements/stop", improving(lambda *_: improver.stop(), body=False), methods=["POST"]),
        route("/api/improvements/log", improving_log),
        route("/api/improvements/past", past_improvements),
        route("/api/improvements/gaps", improving(close_gap), methods=["POST"]),
        route("/api/improvements/{id}", one_improvement, methods=["GET"]),
        route("/api/improvements/{id}", improving(decide_improvement), methods=["POST"]),
        route("/api/notes", list_notes, methods=["GET"]),
        route("/api/notes", notes_action(lambda data, _, name: notes.add(words(data, "source"), words(data, "text"), name)),
              methods=["POST"]),
        route("/api/notes", notes_action(switch_notes), methods=["PUT"]),
        route("/api/notes/suggestions/{id}", notes_action(approve_note), methods=["POST"]),
        route("/api/notes/suggestions/{id}", notes_action(lambda data, one, name: notes.dismiss(one), body=False),
              methods=["DELETE"]),
        route("/api/notes/test", notes_action(lambda *_: notes.test(), body=False), methods=["POST"]),
        route("/api/notes/test/log", notes_log),
        route("/api/notes/test/stop", notes_action(lambda *_: notes.stop(), body=False), methods=["POST"]),
        route("/api/notes/{id}", notes_action(lambda data, note_id, name: notes.edit(note_id, words(data, "text"), name)),
              methods=["PUT"]),
        route("/api/notes/{id}", notes_action(lambda data, note_id, name: notes.delete(note_id), body=False),
              methods=["DELETE"]),
        route("/api/skills", notes_action(add_skill), methods=["POST"]),
        route("/api/skills/drafts/{id}", notes_action(lambda data, one, name: notes.skills.approve(one, skill_in(data), name)), methods=["POST"]),
        route("/api/skills/drafts/{id}", notes_action(lambda data, one, name: notes.skills.dismiss(one), body=False), methods=["DELETE"]),
        route("/api/skills/{id}", notes_action(lambda data, one, name: notes.skills.edit(one, skill_in(data), name)), methods=["PUT"]),
        route("/api/skills/{id}", notes_action(lambda data, one, name: notes.skills.delete(one), body=False), methods=["DELETE"]),
        route("/api/checks/runs", check_runs),
        route("/api/checks/compare", compare_runs),
        route("/api/checks/questions/{id}", check_question),
        route("/api/checks/runs/{id}", check_run, methods=["GET"]),
        route("/api/checks/runs/{id}", describe_run, methods=["PUT"]),
        route("/api/agent", about, everyone=True),
        route("/api/recipes", list_recipes, methods=["GET"], everyone=True),
        route("/api/recipes", add_recipe, methods=["POST"]),
        route("/api/recipe-drafts", write_recipe, methods=["POST"]),
        route("/api/recipe-drafts/runs", try_recipe, methods=["POST"]),
        route("/api/recipes/{id}", recipe_file, methods=["GET"]),
        route("/api/recipes/{id}", remove_recipe, methods=["DELETE"]),
        route("/api/recipes/{id}/runs", start_recipe, methods=["POST"], everyone=True),
        route("/api/recipe-runs/{id}", recipe_run, everyone=True),
        route("/api/documents", documents, everyone=True),
        route("/api/view", view, methods=["GET"], everyone=True),
        route("/api/learned", learned, methods=["GET"], everyone=True),
        route("/api/learned/search", search_learned, methods=["POST"], everyone=True),
        route("/api/learned/{id}", learned_from, methods=["GET"], everyone=True),
        route("/api/questions", list_questions, methods=["GET"], everyone=True),
        route("/api/questions", test_prompt, methods=["POST"], everyone=True),
        route("/api/questions/{id}", one_question, everyone=True),
        route("/api/questions/{id}/feedback", rate_answer, methods=["POST"], everyone=True),
        route("/api/questions/{id}/skill", suggest_skill, methods=["POST"], everyone=True),
        route("/api/questions/{id}/done", done_with_answer, methods=["POST"]),
    ]
    if "rest" in config.protocols:
        routes.append(route("/api/ask", ask, methods=["POST"], everyone=True))

    lifespan = None
    if "mcp" in config.protocols:
        server = build_mcp(config, questions, checks, access)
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
    return Guard(
        app, config.auth_token, local_only=config.host in LOOPBACK, public=tuple(PAGES),
        access=access, public_url=config.public_url,
    )


def _bind(host: str, port: int, reuse: bool) -> socket.socket:
    address = "127.0.0.1" if host == "localhost" else host
    family, kind, _, _, target = socket.getaddrinfo(address, port, type=socket.SOCK_STREAM)[0]
    sock = socket.socket(family, kind)
    try:
        if sys.platform == "win32":  # where reuse would let another program take a port that is in use
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        elif reuse:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(target)
        sock.listen(128)
    except OSError:
        sock.close()
        raise
    return sock


def _answers(host: str, port: int, seconds: float = 1) -> bool:
    target = "127.0.0.1" if host in ("localhost", "0.0.0.0") else "::1" if host == "::" else host
    try:
        with socket.create_connection((target, port), timeout=seconds):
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
        # Windows binds one address although another program listens on the port on all of them. What listens answers at once.
        if sys.platform == "win32" and _answers(host, candidate, 0.2):
            continue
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


def _announce(config: AgentConfig, url: str, port: int, access: Access | None) -> None:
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
    for warning in access.warnings() if access else ():
        say(f"  warning: {warning}")
    conn = store.connect(config.settings.index_path)
    try:
        count = len(store.document_hashes(conn))
    finally:
        conn.close()
    say(f"  {count} documents indexed; checking the folders for changes")


def serve(config: AgentConfig, llm: LLM | None = None) -> int:
    """Run until stopped. Raises LLMError, ConfigError, Busy or PortBusy if it cannot start."""
    llm = llm or build_llm(config.settings)
    checks_file = ChecksFile(config.checks_path)
    with locks.workspace(config.workspace):
        access = Access(config, Audit(config.workspace / "logs" / "access.jsonl")) if config.roles else None
        history = History(config.history_path)
        config = replace(config, settings=settled(config.settings, history))
        sock = open_socket(config.host, config.port)
        port = sock.getsockname()[1]
        url = base_url(config, port)
        questions = Questions(
            config.settings, llm, history, config.concurrent_questions, config.queue_size,
            access,
        )
        ingestion = Ingestion(config, llm)
        checks = Checks(
            config, llm, checks_file, history, busy=lambda: questions.busy() or ingestion.busy()
        )
        drafts = Drafts(
            config.settings, llm, checks_file, history, config.page_edits,
            busy=lambda: questions.busy() or ingestion.busy() or checks.busy(),
        )
        tuner = Tuner(
            config.settings, history, checks, questions, config.page_edits,
            busy=lambda: questions.busy() or ingestion.busy(), learn=ingestion.cut_as,
        )
        notes = ingestion.notes = Notes(
            config.settings, history, checks, questions, tuner, config.page_edits, config.summaries)
        drafts.skill = notes.skills.get
        improver = Improver(
            llm, history, checks, drafts, tuner, notes, config.page_edits, busy=lambda: questions.busy() or ingestion.busy())
        uvicorn_config = uvicorn.Config(
            create_app(config, questions, ingestion, checks, drafts, improver, notes, access),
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
        info = config.workspace / "server.json"
        info.write_text(
            json.dumps({"name": config.name, "url": url, "port": port, "pid": os.getpid()}, indent=2),
            encoding="utf-8",
        )
        heartbeat = Heartbeat(config, questions, ingestion, checks, improver) if config.control_url else None
        # uvicorn stops cleanly, then raises the signal again; make that an ordinary exit.
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        try:
            _announce(config, url, port, access)
            ingestion.start()
            checks.start()
            notes.suggestions.start(llm, busy=lambda: questions.busy() or ingestion.busy() or checks.busy())
            improver.start_watching()
            if heartbeat:
                heartbeat.start()
            server.run(sockets=[sock])
        except KeyboardInterrupt:
            pass
        finally:
            if heartbeat:
                heartbeat.stop()
            improver.close()
            drafts.stop()
            tuner.stop()
            notes.close()
            checks.stop()
            ingestion.stop()
            info.unlink(missing_ok=True)
            sock.close()
    return 0
