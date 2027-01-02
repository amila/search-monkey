"""The control plane's API and pages, and the two servers that make it up.

One faces people and scripts. The other faces agents, on their private networks, and is in
gateway.py. Every route here names the role it needs; there is no route without one but the few
for signing in.
"""

import asyncio
import contextlib
import ipaddress
import os
import json
import re
import signal
import socket
import sqlite3
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from search_monkey_connectors import flow
from search_monkey_connectors import services as known_services

from ..config import KNOWN_ANSWER_MODELS, KNOWN_EMBEDDING_MODELS, KNOWN_RERANK_MODELS, PROVIDERS
from ..extract import READERS, check_start
from ..server import oidc
from ..server.app import PAGE_HEADERS, VIEW_HEADERS
from . import agents, draw, keycloak, proxy
from .add_ons import CALLBACK, AddOnError, AddOns
from .alerts import Alerts
from .auth import LOCAL, Auth, Person, SignInError
from .connectors import SHARED, Connectors, left_out, may_change, may_open
from .db import Database
from .directory import Directories
from .feeds import Feeds
from .first_run import FirstRun
from .gateway import KINDS, NoReply, TooLarge, ask_once, ask_text, create_gateway, installed_models, pull_model, read_body, today
from .launcher import INTERNAL_PORT, Driver, LauncherClient, LaunchError
from .newcomers import computer, look_up, near, with_model
from .processes import pick_folder
from .passwords import Caretaker, Passwords, VaultError
from .people import AccountsError, People
from .services import Services
from .settings import KEYCLOAK_PATH, ROLES, TOOLS_CLIENT, ControlSettings, SetupError, is_agent_id, load_settings
from .stores import StoreError, Stores, share_of
from .supervisor import Supervisor
from .updates import AWAY, Updates

OF_ONE_AGENT = re.compile(r"(/api)?/agents/.")  # what a token that is only for some agents may open; _find looks whether it is one of those
PORT = 8000
MAX_BODY = 256 * 1024
UPKEEP_ONLY = "upkeep"
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}")
MAX_DOCUMENT = 200 * 1024 * 1024
MAX_STATE = 1024 * 1024 * 1024
MAX_DRAWN = 4  # flows that models draw at once
STATIC = Path(__file__).parent / "static"
AGENT_STATIC = Path(__file__).parents[1] / "server" / "static"
# The page of every agent is our own copy. What an agent sends is only ever shown as data.
PAGES = {
    "/": STATIC / "index.html",
    "/static/control.js": STATIC / "control.js",
    "/static/flow.js": STATIC / "flow.js",
    "/static/control.css": STATIC / "control.css",
    **{f"/static/logos/{file.name}": file for file in sorted((STATIC / "logos").glob("*.svg"))},
    **{f"/static/examples/{file.name}": file for file in sorted((STATIC / "examples").glob("*.md"))},
    "/agents/{id}/": AGENT_STATIC / "index.html",
    "/agents/{id}/view": AGENT_STATIC / "view.html",
    "/static/view.js": AGENT_STATIC / "view.js",
    "/static/jszip.min.js": AGENT_STATIC / "jszip.min.js",
    "/static/docx-preview.min.js": AGENT_STATIC / "docx-preview.min.js",
    "/static/app.js": AGENT_STATIC / "app.js",
    "/static/notify.js": AGENT_STATIC / "notify.js",
    "/static/menu.js": AGENT_STATIC / "menu.js",
    "/static/style.css": AGENT_STATIC / "style.css",
    "/static/monkey.png": AGENT_STATIC / "monkey.png",
    "/static/atkinson.woff2": AGENT_STATIC / "atkinson.woff2",
    "/static/bricolage.woff2": AGENT_STATIC / "bricolage.woff2",
}
# Where a sign-in may lead back to, besides the front page. Nothing that leads to another site fits.
DOCUMENT_PAGE = re.compile(r"/agents/[A-Za-z0-9_-]+/view\?[A-Za-z0-9._~%+*=&-]*")
GAVE_THEMSELVES, TOOK_CONNECTOR = "give themselves access", "give themselves a connector"
NOTICES = (GAVE_THEMSELVES, TOOK_CONNECTOR, "reset password", "reset two-step verification")  # in the audit log: other administrators are told
NOTICE_DAYS = 30
API_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class Problem(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Call:
    """One API request, by someone who may make it."""

    person: Person
    params: dict
    query: dict
    data: dict
    request: Request


def create_app(settings: ControlSettings, db: Database, driver: Driver, auth: Auth,
               supervisor: Supervisor, http: httpx.AsyncClient, agent_address=proxy.agent_address,
               alerts: Alerts | None = None, people: People | None = None,
               connectors: Connectors | None = None, caretaker: Caretaker | None = None,
               feeds: Feeds | None = None, first_run: FirstRun | None = None,
               directories: Directories | None = None, add_ons: AddOns | None = None) -> Starlette:
    host = urlsplit(settings.public_url).netloc
    files = agents.Folders(settings.data_dir)
    alerts = alerts or Alerts(settings, db)
    passwords = Passwords(settings.vault, db, settings.box)
    stores = Stores(passwords, db, http)
    services = Services(passwords, db)
    add_ons = add_ons or AddOns(passwords, db, settings.public_url)
    connectors = connectors or Connectors(settings, db, driver, stores, services, alerts)
    feeds = feeds or Feeds(settings, driver, services)
    updates = settings.updates or Updates()
    connectors.others = feeds.busy
    if settings.issuer and people is None:
        people = People(settings)
    if people and directories is None:
        directories = Directories(db, people, auth, passwords, alerts)
    if directories:
        auth.arrived = directories.arrived
        auth.as_now = people.as_now

    # --- who is asking

    def _identify(request: Request) -> Person | None:
        """By the token if there is one, and otherwise by the cookie."""
        if "authorization" in request.headers:
            kind, _, given = request.headers["authorization"].partition(" ")
            if kind.lower() != "bearer":
                return None
            try:
                return auth.token(given.strip()) or auth.access_token(given.strip())
            except oidc.SignInFailed as exc:
                raise Problem(exc.status, str(exc)) from None
            except SignInError as exc:
                raise Problem(403, str(exc)) from None
        cookie = request.cookies.get(auth.cookie)
        return auth.session(cookie) if cookie else None

    def _same_site(request: Request) -> bool:
        """Whether a change comes from our own pages, if a browser's cookie is all that vouches for it."""
        return "authorization" in request.headers or request.headers.get("origin", "").lower() == settings.public_url

    async def _person(request: Request, role: str) -> Person:
        if request.headers.get("host", "").lower() != host:
            raise Problem(403, f"The control plane only answers at {settings.public_url}.")
        person = await run_in_threadpool(_identify, request)
        if person is None:
            raise Problem(401, "Sign in, or send an API token as 'Authorization: Bearer <token>'.")
        if person.agents is not None and not OF_ONE_AGENT.match(request.url.path) and (
                request.method not in ("GET", "HEAD") or request.url.path not in ("/api/me", "/api/agents")):
            raise Problem(403, "This token is only for some monkeys, so it cannot be used for anything else.")
        if request.method not in ("GET", "HEAD") and not _same_site(request):
            raise Problem(403, "Requests from other web sites are not allowed.")
        if not person.at_least(role):
            await run_in_threadpool(
                db.log, person.name, "refused", request.path_params.get("id"),
                f"{request.method} {request.url.path} needs the role {role}",
            )
            raise Problem(403, f"This needs the role {role}. Yours is {person.role}.")
        return person

    def route(path: str, method: str, role: str, work) -> Route:
        """work gets the request and who makes it, once they are known to have the role."""
        assert role in ROLES

        async def endpoint(request: Request) -> Response:
            try:
                return await work(request, await _person(request, role))
            except Problem as exc:
                extra = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else {}
                return JSONResponse({"error": str(exc)}, exc.status, API_HEADERS | extra)
            except TooLarge as exc:
                return JSONResponse({"error": str(exc)}, 413, API_HEADERS)
            except json.JSONDecodeError:
                return JSONResponse({"error": "Send a JSON object."}, 400, API_HEADERS)
            except ValueError as exc:
                return JSONResponse({"error": str(exc)}, 400, API_HEADERS)
            except (LaunchError, VaultError) as exc:
                return JSONResponse({"error": str(exc)}, 503, API_HEADERS)
            except AccountsError as exc:
                return JSONResponse({"error": str(exc)}, exc.status, API_HEADERS)
            except AddOnError as exc:
                return JSONResponse({"error": str(exc)}, 502, API_HEADERS)

        return Route(path, endpoint, methods=[method])

    def api(path: str, method: str, role: str, handler, status: int = 200) -> Route:
        async def work(request: Request, person: Person) -> Response:
            data = {}
            if method in ("POST", "PUT") and (body := await read_body(request, MAX_BODY)):
                data = json.loads(body)
                if not isinstance(data, dict):
                    raise ValueError("Send a JSON object.")
            call = Call(person, request.path_params, dict(request.query_params), data, request)
            return JSONResponse(await run_in_threadpool(handler, call), status, API_HEADERS)

        return route(path, method, role, work)

    # --- agents

    def _find(call_or_person, agent_id: str) -> tuple[dict, dict]:
        """The agent and its newest definition. One that may not be seen is as good as not there."""
        person = call_or_person.person if isinstance(call_or_person, Call) else call_or_person
        agent = db.agent(agent_id) if is_agent_id(agent_id) else None
        if agent:
            definition = db.definition(agent_id, agent["version"])
            if person.may_see(agent_id, definition):
                return agent, definition
        raise Problem(404, "There is no such monkey, or you may not use it.")

    def _may_ask(person: Person, definition: dict) -> set[str]:
        """Without accounts there is only one person, the one who runs the machine. There is nobody to keep out."""
        if person.at_least("operator") and not settings.issuer:
            return set(definition["datasources"])
        return agents.may_ask(definition, person.user, person.groups)

    def _not_theirs(person: Person, agent: dict, definition: dict) -> list[str]:
        """The datasources that the agent has or had, and that this person was not given. What was asked then is still there,
        so one that was taken out counts as it was when it was last in. One that still runs counts in any case."""
        if not settings.issuer:
            return []
        runs = db.definition(agent["id"], agent["launched_version"] or agent["version"])
        left_out = {*definition["datasources"], *runs["datasources"]} - _may_ask(person, definition)
        before = db.had_before(agent["id"], agent["version"])
        return sorted(left_out | {source for source, had in before.items() if source not in _may_ask(person, had)})

    def _tell_of_gain(before: Person, was: dict, now_is: Person, agent_id: str, definition: dict) -> None:
        """If someone who runs agents made a change that lets themselves ask about more, the others hear of it.

        So does another folder in the place of one that they may ask about."""
        if not settings.issuer:
            return

        def reach(person: Person, found: dict) -> set[tuple]:
            return {(source, found["folders"].get(source)) for source in _may_ask(person, found)}

        gained = sorted(source for source, _ in reach(now_is, definition) - reach(before, was))
        if gained:
            which, name = ", ".join(gained), definition["name"]
            db.log(before.name, GAVE_THEMSELVES, agent_id, which)
            alerts.announce("access_taken", f"{before.name} gave themselves access to {name}: {which}.",
                            f"#agent/{agent_id}/access", agent_id, name)

    def _restart_needed(agent: dict, definition: dict) -> bool:
        if agent["wanted"] != "running" or agent["launched_version"] in (None, agent["version"]):
            return False
        runs = db.definition(agent["id"], agent["launched_version"])
        return any(runs[name] != value for name, value in definition.items() if name not in agents.LIVE)

    def _shown(person: Person, agent: dict, definition: dict) -> dict:
        status = supervisor.status(agent)
        about = {
            "id": agent["id"], "name": definition["name"], "description": definition["description"],
            "state": status["state"],
        }
        if not person.at_least("operator"):
            return about
        return about | status | {
            "version": agent["version"],
            "may_ask": sorted(_may_ask(person, definition)),
            "not_yours": _not_theirs(person, agent, definition),  # as long as there is any, they do not see what others asked
            "running_version": agent["launched_version"] if agent["wanted"] == "running" else None,
            "restart_needed": _restart_needed(agent, definition),
            "tokens_today": db.tokens_on(agent["id"], today()),
            "definition": definition,
            "created_at": agent["created_at"], "created_by": agent["created_by"],
        }

    def list_agents(call: Call) -> dict:
        shown = []
        for agent in db.agents():
            definition = db.definition(agent["id"], agent["version"])
            if call.person.may_see(agent["id"], definition):
                shown.append(_shown(call.person, agent, definition))
        return {"agents": shown} | (
            {"problem": supervisor.problem, "newest_built": supervisor.newest_built()}
            if call.person.at_least("operator") else {}
        )

    def one_agent(call: Call) -> dict:
        return _shown(call.person, *_find(call, call.params["id"]))

    def _providers() -> dict[str, dict]:
        return {row["name"]: row for row in db.rows("SELECT * FROM providers ORDER BY rowid")}  # as they were added

    def _folders() -> dict[str, str]:
        return {row["name"]: row["path"] for row in db.rows("SELECT * FROM folders ORDER BY name")}

    def _places(person: Person, before: dict | None = None) -> list[str]:
        """All that a datasource can be instead of uploads. A connector that is not shared with this person, or a service that
        is not for their groups, can only stay where it is."""
        mine = {one["name"] for one in connectors.all() if _opens(person, one)}
        return [*_folders(), *stores.names(), *mine, *(one["name"] for one in _usable(person)), *(before["folders"].values() if before else ())]

    def create(call: Call) -> dict:
        definition = agents.check(call.data, _providers(), _places(call.person))
        _only_known(call, definition)
        agent_id = agents.new_id(definition["name"])
        db.add_agent(agent_id, definition, call.person.name)
        db.log(call.person.name, "create agent", agent_id, definition["name"])
        # What will be uploaded is not there yet, but a folder may hold anything.
        _tell_of_gain(call.person, definition | {"folders": {}}, call.person, agent_id, definition)
        return _shown(call.person, db.agent(agent_id), definition)

    def _only_known(call: Call, definition: dict, before: dict | None = None) -> None:
        """Access is given to groups and people that administrators keep, and to no other name: whoever got that name
        later would have the access too. A name that has access already may stay, so that the rest can be changed."""
        new = {setting: set(definition[setting]) - set(before[setting] if before else ()) for setting in ("access", "people")}
        # Whoever came with a link from the server has no account, and can still give themselves access.
        _only_kept(new["access"], new["people"] - {call.person.user})

    def _only_kept(new_groups: set[str], new_people: set[str]) -> None:
        if people is None:
            return
        if new_groups and (gone := new_groups - {group["path"] for group in people.groups()}):
            raise ValueError(f"There is no group {', '.join(sorted(gone))}. An administrator can add it under People.")
        if gone := [user for user in sorted(new_people - directories.user_names() if new_people else ()) if not people.has(user)]:
            raise ValueError(f"Nobody here has the user name {', '.join(gone)}. An administrator can add them under People.")

    def _save(call: Call, agent: dict, expected, definition: dict, action: str) -> dict:
        definition = agents.check(definition, _providers(), _places(call.person, db.definition(agent["id"], agent["version"])))
        if type(expected) is not int:
            raise ValueError("Send the version that you are changing.")
        _only_known(call, definition, db.definition(agent["id"], agent["version"]))
        if db.change_agent(agent["id"], expected, definition, call.person.name) is None:
            raise Problem(409, "Someone changed this monkey since you opened it. Open it again.")
        db.log(call.person.name, action, agent["id"], f"version {expected + 1}")
        _tell_of_gain(call.person, db.definition(agent["id"], expected), call.person, agent["id"], definition)
        return definition

    def edit(call: Call) -> dict:
        agent, definition = _find(call, call.params["id"])
        data = dict(call.data)
        expected, before = data.pop("version", None), definition
        definition = _save(call, agent, expected, definition | data, "edit agent")
        if any(definition[name] != before[name] for name in ("access", "people")):
            _apply_access(agent, definition)
        return _shown(call.person, db.agent(agent["id"]), definition)

    def change_access(call: Call) -> dict:
        agent, definition = _find(call, call.params["id"])
        data = dict(call.data)
        expected = data.pop("version", None)
        if not data or set(data) - {"access", "people"}:
            raise ValueError("Send version, and access, people or both.")
        definition = _save(call, agent, expected, definition | data, "change access")
        _apply_access(agent, definition)
        return _shown(call.person, db.agent(agent["id"]), definition)

    def _apply_access(agent: dict, definition: dict) -> None:
        """At once, but only for the datasources that the running agent knows."""
        if agent["launched_version"] is None:
            return
        known = db.definition(agent["id"], agent["launched_version"])["datasources"]
        supervisor.change_access(agent["id"], {"datasources": known} | agents.access_for(definition, known))

    def known_names(call: Call) -> dict:
        """Groups and people to choose from when giving access: those that administrators keep. Without accounts nobody
        keeps any, so it is those that have been here, or have access."""
        if people is not None:
            # A group whose own name begins with a slash, made in Keycloak, cannot be given access: it would read as another.
            groups, ours = [group for group in people.groups() if not group["path"].startswith("/")], directories.all_groups()
            return {"groups": [group["path"] for group in groups], "company": [group["path"] for group in groups if group["id"] in ours],
                    "people": sorted({*people.names(), *directories.user_names()})}
        groups, names = set(call.person.groups), {call.person.user}
        for row in db.rows("SELECT user, groups FROM sessions UNION ALL SELECT owner, groups FROM tokens"):
            groups.update(json.loads(row["groups"]))
            names.add(row["user"])
        names.update(row["actor"] for row in db.rows("SELECT DISTINCT actor FROM audit WHERE action = 'sign in'"))
        for agent in db.agents():
            definition = db.definition(agent["id"], agent["version"])
            groups.update(definition["access"])
            names.update(definition["people"])
        return {"groups": sorted(groups), "company": [], "people": sorted(names)}

    def versions(call: Call) -> dict:
        agent, _ = _find(call, call.params["id"])
        return {"versions": db.versions(agent["id"])}

    def bring_back(call: Call) -> dict:
        """The settings of an earlier version, as a new one. Who has access stays as it is now: someone
        who was taken off must not come back by the way."""
        agent, now = _find(call, call.params["id"])
        wanted = call.params["version"]
        if set(call.data) != {"version"}:
            raise ValueError("Send the version that you are changing.")
        found = db.row("SELECT version FROM versions WHERE agent = ? AND version = ?", agent["id"],
                       int(wanted) if wanted.isascii() and wanted.isdigit() and len(wanted) < 10 else 0)
        if found is None:
            raise Problem(404, "There is no such version.")
        before = db.definition(agent["id"], found["version"])
        access = agents.access_for(now, before["datasources"])
        definition = _save(call, agent, call.data["version"], before | access,
                           f"bring back version {found['version']}")
        if any(access[name] != now[name] for name in access):
            _apply_access(agent, definition)
        return _shown(call.person, db.agent(agent["id"]), definition)

    def usage(call: Call) -> dict:
        agent, definition = _find(call, call.params["id"])
        return {"daily_tokens": definition["daily_tokens"], "today": today(), "days": db.rows(
            "SELECT day, input, output, calls FROM usage WHERE agent = ? ORDER BY day DESC LIMIT 31", agent["id"])}

    def upgrade_all(call: Call) -> dict:
        chosen = [a["id"] for a in db.agents() if supervisor.status(a)["newer"]]
        for agent_id in chosen:
            supervisor.upgrade(agent_id)
        db.log(call.person.name, "upgrade all agents", detail=", ".join(chosen))
        return {"upgrading": chosen}

    def order(name: str):
        def handler(call: Call) -> dict:
            agent, definition = _find(call, call.params["id"])
            db.log(call.person.name, f"{name} agent", agent["id"])
            getattr(supervisor, name)(agent["id"])
            return _shown(call.person, db.agent(agent["id"]), definition)

        return handler

    def logs(call: Call) -> dict:
        agent, _ = _find(call, call.params["id"])
        lines = call.query.get("lines", "200")
        if not (lines.isascii() and lines.isdigit() and len(lines) < 6):
            raise ValueError("lines must be a number.")
        return {"logs": supervisor.logs(agent["id"], int(lines))}

    def delete(call: Call) -> dict:
        agent, _ = _find(call, call.params["id"])
        if supervisor.status(agent)["state"] != "stopped":
            raise Problem(409, "Stop the monkey first.")
        supervisor.delete(agent["id"])
        db.log(call.person.name, "delete agent", agent["id"])
        return {"deleted": agent["id"]}

    # --- documents

    def _uploads(definition: dict, source: str) -> str:
        """The datasource, if documents are uploaded to it."""
        if source not in definition["datasources"]:
            raise Problem(404, "The monkey has no such datasource.")
        if source in definition["folders"]:
            raise Problem(409, "This datasource is not one for uploads. Change its files where they are kept.")
        return source

    def list_documents(call: Call) -> dict:
        agent, definition = _find(call, call.params["id"])
        attached = definition["folders"]
        return {"datasources": [
            {"name": source, "folder": attached.get(source),
             "documents": [] if source in attached else files.documents(agent["id"], source)}
            for source in definition["datasources"]
        ]}

    async def _look_again(agent_id: str, person: Person) -> None:
        agent = await run_in_threadpool(db.agent, agent_id)
        if agent and agent["wanted"] == "running" and agent["secret"]:
            secret = settings.box.decrypt(agent["secret"]).decode()
            await proxy.rescan(http, agent_id, secret, person, agent_address)

    async def upload(request: Request, person: Person) -> Response:
        """The file itself is the body, so that it goes to the disk piece by piece."""
        agent, definition = await run_in_threadpool(_find, person, request.path_params["id"])
        agent_id, source = agent["id"], _uploads(definition, request.path_params["source"])
        name = agents.document_name(request.path_params["name"])
        replace = request.query_params.get("replace") == "true"

        def keep(place: Path, start: bytes) -> None:
            check_start(name, start)
            try:
                files.keep(place, agent_id, source, name, replace)
            except FileExistsError:
                raise Problem(409, f"There is a document called {name} already.") from None

        size = await _receive(request, agent_id, MAX_DOCUMENT, keep)
        await run_in_threadpool(db.log, person.name, "upload document", agent_id, f"{source}/{name}, {size} bytes")
        return JSONResponse({"name": name, "size": size}, 201, API_HEADERS,
                            background=BackgroundTask(_look_again, agent_id, person))

    async def give_state(request: Request, person: Person) -> Response:
        """For the import of an agent that ran elsewhere; see import_agent.py."""
        agent, _ = await run_in_threadpool(_find, person, request.path_params["id"])
        name = request.path_params["name"]
        if name not in agents.STATE_FILES:
            raise Problem(404, "Monkeys have no such file.")
        size = await _receive(request, agent["id"], MAX_STATE,
                              lambda place, start: supervisor.give_state(agent["id"], name, place))
        await run_in_threadpool(db.log, person.name, "import file", agent["id"], f"{name}, {size} bytes")
        return JSONResponse({"name": name, "size": size}, 201, API_HEADERS)

    async def _receive(request: Request, agent_id: str, most: int, keep) -> int:
        """Puts the body in a file, and lets keep take that away. The size."""
        place = await run_in_threadpool(files.incoming, agent_id)
        size, look_at, start = 0, 0, b""
        try:
            with place.open("xb") as file:
                async for chunk in request.stream():
                    if size >= look_at:
                        look_at = size + 16 * 1024**2
                        if not await run_in_threadpool(files.has_room):
                            raise Problem(507, "The server's disk is nearly full.")
                    size += len(chunk)
                    if size > most:
                        raise TooLarge(f"The file is larger than {most // 1024**2} MB.")
                    if len(start) < 1024:
                        start += chunk[:1024]
                    await run_in_threadpool(file.write, chunk)
            await run_in_threadpool(keep, place, start)
        except ClientDisconnect:
            raise Problem(400, "The upload was cut short.") from None
        finally:
            place.unlink(missing_ok=True)
        if await run_in_threadpool(db.agent, agent_id) is None:  # deleted meanwhile
            await run_in_threadpool(files.delete, agent_id)
            raise Problem(404, "The monkey was deleted.")
        return size

    async def remove_document(request: Request, person: Person) -> Response:
        agent, definition = await run_in_threadpool(_find, person, request.path_params["id"])
        source, name = _uploads(definition, request.path_params["source"]), request.path_params["name"]
        if not await run_in_threadpool(files.remove_document, agent["id"], source, name):
            raise Problem(404, "There is no such document.")
        await run_in_threadpool(db.log, person.name, "delete document", agent["id"], f"{source}/{name}")
        return JSONResponse({"deleted": name}, headers=API_HEADERS,
                            background=BackgroundTask(_look_again, agent["id"], person))

    # --- folders of the server, which administrators make available

    def _using(what) -> list[str]:
        return [a["id"] for a in db.agents() if what(db.definition(a["id"], a["version"]))]

    def list_folders(call: Call) -> dict:
        return {"folders": [{"name": name, "path": path} for name, path in _folders().items()]}

    def browse_folders(call: Call) -> dict:
        return {"folders": driver.folders(call.query.get("path", ""))}

    def set_folder(call: Call) -> dict:
        name, path = call.params["name"], call.data.get("path")
        if not is_agent_id(name):
            raise ValueError("Use small letters, digits and dashes in the folder's name.")
        if set(call.data) != {"path"} or not isinstance(path, str) or not 0 < len(path.strip()) <= 1000:
            raise ValueError("Send path, as text.")
        if name in stores.names():
            raise Problem(409, "There is a bucket or share of this name.")
        if name in connectors.names():
            raise Problem(409, "There is a connector of this name.")
        if name in services.names():
            raise Problem(409, "There is a service of this name.")
        path = path.strip()
        try:
            driver.folders(path)  # the launcher's to decide, and it looks again at every start
        except LaunchError as exc:
            raise ValueError(str(exc)) from None
        db.write("INSERT INTO folders VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET path = excluded.path", name, path)
        db.log(call.person.name, "set server folder", detail=f"{name}: {path}")
        return {"name": name, "path": path}

    def delete_folder(call: Call) -> dict:
        name = call.params["name"]
        if users := _using(lambda definition: name in definition["folders"].values()):
            raise Problem(409, f"These monkeys use it: {', '.join(users)}")
        if not db.write("DELETE FROM folders WHERE name = ?", name):
            raise Problem(404, "There is no such server folder.")
        db.log(call.person.name, "delete server folder", detail=name)
        return {"deleted": name}

    # --- buckets and shares elsewhere

    def list_stores(call: Call) -> dict:
        shown = ("name", "kind", "where") if not call.person.at_least("admin") else None
        return {"stores": [{name: one[name] for name in shown or one} for one in stores.all()]} | ({} if shown else {"attaches": connectors.can_attach()})

    def set_store(call: Call) -> dict:
        name = call.params["name"]
        if not is_agent_id(name):
            raise ValueError("Use small letters, digits and dashes in the name.")
        if name in _folders():
            raise Problem(409, "There is a server folder of this name.")
        if name in connectors.names():
            raise Problem(409, "There is a connector of this name.")
        if name in services.names():
            raise Problem(409, "There is a service of this name.")
        if people is not None and isinstance(groups := call.data.get("connector_groups"), list):
            was = stores.groups(name) or ()
            _only_kept({one for one in groups if isinstance(one, str)} - set(was), set())
        saved = stores.set(name, call.data)
        db.log(call.person.name, "set document store", detail=f"{name}: {saved['kind']}, {saved['where']}")
        return saved

    def _store(name: str) -> dict:
        if (found := stores.get(name)) is None:
            raise Problem(404, "There is no such bucket or share.")
        return found

    def delete_store(call: Call) -> dict:
        name = call.params["name"]
        if name not in stores.names():
            raise Problem(404, "There is no such bucket or share.")
        if users := _using(lambda definition: name in definition["folders"].values()):
            raise Problem(409, f"These monkeys use it: {', '.join(users)}")
        if filled := [one["title"] for one in connectors.all() if name in one["stores"]]:
            raise Problem(409, f"These connectors put documents in it: {', '.join(filled)}")
        stores.delete(name)
        db.log(call.person.name, "delete document store", detail=name)
        return {"deleted": name}

    async def try_store(request: Request, person: Person) -> Response:
        """Reads the list of its files, as an agent would."""
        found = await run_in_threadpool(_store, request.path_params["name"])
        try:
            if found["kind"] == "s3":
                hidden = await run_in_threadpool(left_out, db, stores, found["name"]) if settings.issuer else ()
                listed = await stores.bucket(found["name"], leave_out=hidden).list()
                count = sum(Path(file["name"]).suffix.lower() in READERS for file in listed)
                return JSONResponse({"said": f"It can be read. Documents in it: {count}"}, headers=API_HEADERS)
            count = await run_in_threadpool(driver.try_share, share_of(found))
            return JSONResponse({"said": f"It can be read. Files and folders at its top: {count}"},
                                headers=API_HEADERS)
        except (StoreError, LaunchError) as exc:
            raise Problem(502, str(exc)) from None

    async def try_new(request: Request, person: Person) -> Response:
        """Looks into a place before it is added, so that people see that it is the right one. Nothing is saved. A service answers with
        the id of a look, since its container takes a while, and the others at once."""
        data = json.loads(await read_body(request, MAX_BODY))
        if not isinstance(data, dict) or len(data) != 1 or not isinstance(given := data.get("service", data.get("store", data.get("folder"))), dict | str) \
                or isinstance(given, str) != ("folder" in data):
            raise ValueError("Send service or store with its settings, or folder with its path.")
        if "service" in data:
            return JSONResponse({"id": await run_in_threadpool(connectors.look_before, given, person.user)}, 201, API_HEADERS)
        try:
            if "folder" in data:
                await run_in_threadpool(driver.folders, given.strip())
                return JSONResponse({"found": {}}, headers=API_HEADERS)
            store = stores.not_saved(given)
            if store["kind"] == "s3":
                names = [one["name"] for one in await stores.bucket_of(store).list() if Path(one["name"]).suffix.lower() in READERS]
                return JSONResponse({"found": {"count": len(names), "first": [{"name": name} for name in names[:10]]}}, headers=API_HEADERS)
            return JSONResponse({"found": {"top": await run_in_threadpool(driver.try_share, share_of(store))}}, headers=API_HEADERS)
        except (StoreError, LaunchError) as exc:
            raise Problem(502, str(exc)) from None

    # --- services that connectors collect from, such as SharePoint

    def list_sources(call: Call) -> dict:
        """All for administrators, with what can be added; for others only those that they may use, without the settings."""
        if call.person.at_least("admin"):
            return {"services": [one | {"problem": feeds.problem(one["name"])} for one in services.all()], "kinds": [known_services.shown(kind) for kind in known_services.kinds()]}
        return {"services": _usable(call.person)}

    def _usable(person: Person) -> list[dict]:
        return [{name: one[name] for name in ("name", "kind", "title", "where", "folders")} for one in services.usable(_groups_that_count(person))]

    def set_source(call: Call) -> dict:
        name = call.params["name"]
        if not is_agent_id(name):
            raise ValueError("Use small letters, digits and dashes in the name.")
        if name in _folders() or name in stores.names() or name in connectors.names():
            raise Problem(409, "There is a server folder, bucket, share or connector of this name.")
        if people is not None and isinstance(groups := call.data.get("groups"), list):
            was = (services.get(name) or {}).get("groups") or ()
            _only_kept({one for one in groups if isinstance(one, str)} - set(was), set())
        saved = services.set(name, call.data)
        feeds.forget(name)
        db.log(call.person.name, "set service", detail=f"{name}: {saved['kind']}, {saved['where']}")
        return saved

    def delete_source(call: Call) -> dict:
        name = call.params["name"]
        if name not in services.names():
            raise Problem(404, "There is no such service.")
        if users := _using(lambda definition: name in definition["folders"].values()):
            raise Problem(409, f"These monkeys read it: {', '.join(users)}")
        if used := [one["title"] for one in connectors.all() if name in flow.services_of(one["flow"])]:
            raise Problem(409, f"These connectors collect from it: {', '.join(used)}")
        services.delete(name)
        feeds.forget(name)
        db.log(call.person.name, "delete service", detail=name)
        return {"deleted": name}

    # --- connectors, which bring documents in from elsewhere

    def _opens(person: Person, connector: dict) -> bool:
        """Its owner, and those it is shared with. A role alone does not open it. Without accounts there is nobody to keep out."""
        return not settings.issuer or may_open(connector, person.user, person.groups)

    def _changes(person: Person, connector: dict) -> bool:
        """Its flow, and when it runs: its owner, those they let change it, and administrators who opened it."""
        return _opens(person, connector) and (
            not settings.issuer or person.at_least("admin") or may_change(connector, person.user, person.groups))

    def _changed_connector(call: Call) -> dict:
        found = _connector(call)
        if not _changes(call.person, found):
            raise Problem(403, "Only its owner, and those they let change it, can do this.")
        return found

    def _decides(person: Person, connector: dict) -> bool:
        """Who it is shared with, and whether it stays."""
        return _opens(person, connector) and (
            not settings.issuer or connector["owner"] == person.user or person.at_least("admin"))

    def _any_connector(call: Call) -> dict:
        """Administrators know of all, also of those that they cannot open."""
        found = connectors.get(call.params["name"]) if is_agent_id(call.params["name"]) else None
        if found is None or not (_opens(call.person, found) or call.person.at_least("admin")):
            raise Problem(404, "There is no such connector, or it is not shared with you.")
        return found

    def _connector(call: Call) -> dict:
        found = _any_connector(call)
        if not _opens(call.person, found):
            raise Problem(403, "This connector is not shared with you.")
        return found

    def _own_connector(call: Call) -> dict:
        found = _connector(call)
        if not _decides(call.person, found):
            raise Problem(403, "Only its owner or an administrator can do this.")
        return found

    def _used_by() -> dict[str, list[str]]:
        """The names of the monkeys that answer from each connector."""
        used: dict[str, list[str]] = {}
        for agent in db.agents():
            definition = db.definition(agent["id"], agent["version"])
            for name in set(definition["folders"].values()):
                used.setdefault(name, []).append(definition["name"])
        return used

    def _seen_by(person: Person, connector: dict, used: dict | None = None) -> dict:
        if _opens(person, connector):
            may = _changes(person, connector)
            # Which monkeys are built on it is for those who look after it.
            monkeys = {"used_by": sorted((_used_by() if used is None else used).get(connector["name"], []))} if may else {}
            return connector | monkeys | {"open": True, "decides": _decides(person, connector), "changes": may}
        return {name: connector[name] for name in ("name", "title", "owner", "state", "stopped")} | {"open": False}

    def _groups_that_count(person: Person):
        """For where connectors may put documents. Administrators hold the keys, so nothing is kept from them."""
        return None if not settings.issuer or person.at_least("admin") else person.groups

    def list_connectors(call: Call) -> dict:
        used = _used_by()
        return {"connectors": [_seen_by(call.person, one, used) for one in connectors.all()
                               if _opens(call.person, one) or call.person.at_least("admin")],
                "places": connectors.places(_groups_that_count(call.person)), "services": _usable(call.person), "converts": connectors.can_convert()}

    def add_connector(call: Call) -> dict:
        try:
            made = connectors.create(call.data, [*_folders(), *stores.names(), *services.names()], call.person.name, call.person.user,
                                     _groups_that_count(call.person))
        except StoreError as exc:
            raise Problem(502, str(exc)) from None
        db.log(call.person.name, "create connector", detail=made["name"])  # not from where: that is its owner's to tell
        return _seen_by(call.person, made)

    def change_connector(call: Call) -> dict:
        found = connectors.change(_changed_connector(call)["name"], call.data, _groups_that_count(call.person))
        db.log(call.person.name, "change connector", detail=found["name"])
        return _seen_by(call.person, found)

    def share_connector(call: Call) -> dict:
        before = _own_connector(call)
        new = {what: {one for one in call.data[what] if isinstance(one, str)} - set(before[what])
               if isinstance(call.data.get(what), list) else set() for what in SHARED}
        _only_kept(new["groups"] | new["editor_groups"], (new["people"] | new["editor_people"]) - {call.person.user})
        found = connectors.share(before["name"], call.data)
        who = [*found["groups"], *found["people"],
               *(f"{one} (may change it)" for one in [*found["editor_groups"], *found["editor_people"]])]
        db.log(call.person.name, "share connector", detail=f"{found['name']}: {', '.join(who) or 'nobody'}")
        return _seen_by(call.person, found)

    def _tell_of_connector(who: str, connector: dict) -> None:
        db.log(who, TOOK_CONNECTOR, detail=connector["name"])
        alerts.announce("access_taken", f"{who} gave themselves access to the connector {connector['title']}.",
                        f"#connectors/{connector['name']}")

    def open_connector(call: Call) -> dict:
        found = _any_connector(call)
        if not _opens(call.person, found):
            found = connectors.share(found["name"], {"people": [*found["people"], call.person.user]})
            _tell_of_connector(call.person.name, found)
        return _seen_by(call.person, found)

    def stop_connector(call: Call) -> dict:
        found, stopped = _any_connector(call), call.data.get("stopped")
        if set(call.data) != {"stopped"} or type(stopped) is not bool:
            raise ValueError("Send stopped, as true or false.")
        admin = call.person.at_least("admin")
        if not admin and not _changes(call.person, found):
            raise Problem(403, "Only its owner, and those they let change it, can do this.")
        if found["stopped"] == "admin" and not admin:
            raise Problem(403, "An administrator stopped it, so only an administrator can start it again.")
        # An administrator's own connector is theirs to stop and start like anyone's.
        by = "" if not stopped else "admin" if admin and found["owner"] != call.person.user else "user"
        found = connectors.stop(found["name"], by)
        db.log(call.person.name, "stop connector" if stopped else "start connector", detail=found["name"])
        return _seen_by(call.person, found)

    def delete_connector(call: Call) -> dict:
        name = _own_connector(call)["name"]
        if users := _using(lambda definition: name in definition["folders"].values()):
            raise Problem(409, f"These monkeys use it: {', '.join(users)}")
        connectors.delete(name)
        db.log(call.person.name, "delete connector", detail=name)
        return {"deleted": name}

    def collect_now(call: Call) -> dict:
        name, trim = _changed_connector(call)["name"], call.data.get("remove", False)
        if set(call.data) - {"remove"} or type(trim) is not bool:
            raise ValueError("Send nothing, or remove as true or false.")
        connectors.collect(name, trim)
        db.log(call.person.name, "collect documents", detail=f"{name}{', removing those that are gone' if trim else ''}")
        return _seen_by(call.person, connectors.get(name))

    def new_address(call: Call) -> dict:
        found = _changed_connector(call)
        code = connectors.new_code(found["name"])
        db.log(call.person.name, "make an address that starts a connector", detail=found["name"])
        return {"address": f"{settings.public_url}/start/{code}"}

    async def start_by_call(request: Request) -> JSONResponse:
        """For other systems, which do not sign in: who knows the address may start this one connector, and learns nothing about it."""
        def start() -> None:
            if name := connectors.called(request.path_params["code"]):
                db.log("another system", "start connector by its address", detail=name)

        if request.headers.get("host", "").lower() != host:
            return JSONResponse({"error": f"The control plane only answers at {settings.public_url}."}, 403, API_HEADERS)
        try:
            await run_in_threadpool(start)
        except KeyError:
            return JSONResponse({"error": "There is no such address. It may have been replaced by a new one."}, 404, API_HEADERS)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, 409, API_HEADERS)
        return JSONResponse({"started": True}, 202, API_HEADERS)

    def look(call: Call) -> dict:
        source = call.data.get("source")
        if "flow" not in call.data or set(call.data) - {"flow", "source"} or not isinstance(source, str | None):
            raise ValueError("Send flow and, to look at only one of its sources, the id of that step as source.")
        return {"id": connectors.look(call.data["flow"], source, call.person.user, _groups_that_count(call.person))}

    def looked(call: Call) -> dict:
        try:
            return {"found": connectors.looked(call.params["look"], call.person.user)}
        except KeyError:
            raise Problem(404, "That look is over. Look again.") from None

    def _drawer(name: str = "") -> tuple[dict, str]:
        """The provider and model that draw flows: Search Monkey's own, or those of the provider that was named."""
        every = _providers()
        if name:
            if name not in every or not agents.answer_models(every[name]):
                raise ValueError("That provider has no models that answer.")
            return every[name], agents.answer_models(every[name])[0]
        if own := _own_choice() or _own_usual():
            return every[own["provider"]], own["model"]
        raise Problem(409, "No model is set up yet that could draw it. Choose the steps yourself.")

    def drawer(call: Call) -> dict:
        try:
            provider, model = _drawer()
        except Problem:
            return {"provider": None, "model": None}
        return {"provider": provider["name"], "model": model}

    drawing: set[str] = set()  # who waits for a model

    async def draw_flow(request: Request, person: Person) -> Response:
        """A draft of a flow, from a description. Nothing is saved or started."""
        data = json.loads(await read_body(request, MAX_BODY))
        if not isinstance(data, dict) or "description" not in data or set(data) - {"description", "zone", "provider", "flow"} or not all(
                isinstance(value, str) for key, value in data.items() if key != "flow"):
            raise ValueError("Send description and, if you like, zone and provider, as text, and flow.")
        current = draw.as_form(data["flow"]) if "flow" in data else []
        description, zone = draw.described(data["description"]), flow.check_zone(data.get("zone", "UTC"))
        provider, model = await run_in_threadpool(_drawer, data.get("provider", ""))
        if person.user in drawing:
            raise Problem(429, "One is being drawn for you already.")
        if len(drawing) >= MAX_DRAWN:
            raise Problem(429, "Others are having flows drawn right now. Try again in a moment.")
        drawing.add(person.user)
        spent = 0

        async def ask(said: list[dict]) -> str:
            nonlocal spent
            text, tokens = await ask_text(http, provider, key, model, said)
            spent += tokens
            return text

        try:
            key = await run_in_threadpool(passwords.open, provider["key"])
            places = await run_in_threadpool(connectors.places, _groups_that_count(person))
            drawn = await draw.draw(ask, description, places, zone, await run_in_threadpool(_usable, person), current)
        except NoReply as exc:
            raise Problem(502, f"{provider['name']} did not help. {exc}") from None
        finally:
            drawing.discard(person.user)
            if spent:
                await run_in_threadpool(db.log, person.name, "draw flow", detail=f"{model}, {spent} tokens")
        return JSONResponse(drawn, headers=API_HEADERS)

    # --- the model for Search Monkey's own work
    # Only for what is about no agent's documents or answers. Anything else is for that agent's own model: its documents
    # must not go to another provider unnoticed, and checks and tuning must try what people really use.

    def _own_choice() -> dict | None:
        """What an administrator chose, as provider and model."""
        found = db.row("SELECT value FROM choices WHERE name = 'own_model'")
        return json.loads(found["value"]) if found else None

    def _own_usual() -> dict | None:
        """Without a choice: the default of the provider that was added first. It must not depend on what agents use, or it would
        change unnoticed. Ollama comes last, since it is always listed, also where nobody has installed it."""
        able = [p for p in _providers().values() if agents.answer_models(p)]
        first = min(able, key=lambda p: p["kind"] == "ollama", default=None)
        return first and {"provider": first["name"], "model": agents.answer_models(first)[0]}

    def set_own_model(call: Call) -> dict:
        name, model = call.data.get("provider"), call.data.get("model")
        if set(call.data) != {"provider", "model"} or not (name is model is None or isinstance(name, str) and isinstance(model, str)):
            raise ValueError("Send provider and model, as text, or both as null for the usual one.")
        if name is None:
            db.write("DELETE FROM choices WHERE name = 'own_model'")
        else:
            provider = _providers().get(name)
            if provider is None or model not in _answering(provider):
                raise ValueError("Choose a model that is in the list of a provider, among those that answer questions.")
            db.write("INSERT INTO choices VALUES ('own_model', ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                     json.dumps({"provider": name, "model": model}))
        db.log(call.person.name, "set own model", detail=f"{model} of {name}" if name else "the usual one")
        return {"chosen": _own_choice(), "usual": _own_usual()}

    # --- providers

    def list_providers(call: Call) -> dict:
        providers = _providers()
        used: dict[str, list[dict]] = {name: [] for name in providers}
        for agent in db.agents():
            definition = db.definition(agent["id"], agent["version"])
            own = definition["provider"]
            if own not in providers or not call.person.may_see(agent["id"], definition):
                continue
            who = {"id": agent["id"], "name": definition["name"]}
            if definition["search"] != "words" and (finder := providers.get(definition["embedding_provider"])):
                used[finder["name"]].append(
                    who | {"model": definition["embedding_model"], "for": "search"})
            if sorter := providers.get(definition["rerank_provider"]):
                used[sorter["name"]].append(who | {"model": definition["rerank_model"], "for": "rerank"})
            kind = providers[own]["kind"]
            used[own].append(who | {"model": definition["model"] or PROVIDERS[kind][0], "for": "answers"})
            # Only Ollama reads pictures, so the gateway sends them there from agents of other providers.
            eyes = own if kind == "ollama" else "ollama"
            if definition["vision_model"] and providers.get(eyes, {}).get("kind") == "ollama":
                used[eyes].append(who | {"model": definition["vision_model"], "for": "pictures"})
        return {"providers": [
            {"name": p["name"], "kind": p["kind"], "base_url": p["base_url"], "has_key": bool(p["key"]),
             "usual_model": next(iter(agents.answer_models(p)), ""), "answer_models": _answering(p),
             "embedding_models": agents.embedding_models(p), "rerank_models": agents.rerank_models(p),
             "used_by": used[p["name"]]}
            for p in providers.values()
        ], "usual_models": {kind: found[0] for kind, found in PROVIDERS.items()},
            "own_model": {"chosen": _own_choice(), "usual": _own_usual()},
            "known_answer_models": KNOWN_ANSWER_MODELS, "known_embedding_models": KNOWN_EMBEDDING_MODELS, "known_rerank_models": KNOWN_RERANK_MODELS}

    def _answering(provider: dict) -> list[str]:
        """Its list, and after it what is in use and not in it: agents may bring a model along."""
        offered = agents.answer_models(provider)
        return offered + sorted(_used_models(provider) - set(offered))

    def _used_models(provider: dict) -> set[str]:
        """Those that agents answer with, and the one for our own work."""
        own = _own_choice()
        used = {own["model"]} if own and own["provider"] == provider["name"] else set()
        for agent in db.agents():
            definition = db.definition(agent["id"], agent["version"])
            if definition.get("provider") == provider["name"] and definition["model"]:
                used.add(definition["model"].strip())
        return used

    def _offered_models(name: str, kind: str, what: str, offered) -> str:
        """As it is stored; what is answer, embedding or rerank. Raises unless it is a list of names that has all those in use."""
        models, title = {"answer": (KNOWN_ANSWER_MODELS, "answering"), "embedding": (KNOWN_EMBEDDING_MODELS, "embedding"),
                         "rerank": (KNOWN_RERANK_MODELS, "reranking")}[what]
        known = models.get(kind)
        if not isinstance(offered, list) or len(offered) > 50 or not all(
                isinstance(one, str) and MODEL_NAME.fullmatch(one) for one in offered):
            raise ValueError(f"{what}_models must be a list of up to 50 names of models")
        if len(set(offered)) != len(offered):
            raise ValueError(f"A model is twice in the list of {title} models.")
        if offered and known is None:
            raise ValueError(f"The kind {kind} has no {title} models.")
        own = _own_choice()
        if what == "answer" and own and own["provider"] == name and own["model"] not in offered:
            raise Problem(409, f"Search Monkey uses {own['model']} for its own work. "
                               "Choose another model for that first, on the page Model providers, or keep this one in the list.")
        for agent in db.agents():
            definition = db.definition(agent["id"], agent["version"])
            if what == "answer":
                if definition["provider"] == name and definition["model"] and definition["model"].strip() not in offered:
                    raise Problem(409, f"{definition['name']} answers with {definition['model']}. "
                                       "Give it another model first, or keep this one in the list.")
            elif (definition["search"], definition[f"{what}_provider"]) == ("meaning", name) and (
                    definition[f"{what}_model"] not in offered):
                raise Problem(409, f"{agent['id']} searches with {definition[f'{what}_model']}. "
                                   "Give it another model first, or keep this one in the list.")
        # Someone who did not change the list also gets the models of later versions.
        return "" if offered == list(known or ()) else json.dumps(offered)

    def _check_address(base_url: str) -> None:
        try:
            parts = urlsplit(base_url)
            good = parts.scheme in ("http", "https") and parts.hostname and not parts.query and not parts.fragment
        except ValueError:
            good = False
        if base_url and not good:
            raise ValueError("base_url must be an http or https address")

    def _given_key(data: dict) -> str:
        key = data.get("key", "").strip()
        if not key.isascii() or not key.isprintable():
            raise ValueError("The key has characters that a key cannot have")
        return key

    def set_provider(call: Call) -> dict:
        name, data = call.params["name"], call.data
        if not is_agent_id(name):
            raise ValueError("Use small letters, digits and dashes in the provider's name.")
        lists = ("answer_models", "embedding_models", "rerank_models")
        texts = [value for setting, value in data.items() if setting not in lists]
        if set(data) - {"kind", "base_url", "key", *lists} or not all(isinstance(v, str) for v in texts):
            raise ValueError("Send kind and, if needed, base_url and key, as text, and answer_models, embedding_models and rerank_models.")
        before = _providers().get(name)
        kind = data.get("kind") or (before["kind"] if before else "")
        base_url = data.get("base_url", before["base_url"] if before else "").strip().rstrip("/")
        if kind not in KINDS:
            raise ValueError(f"kind must be one of: {', '.join(KINDS)}")
        if before and before["kind"] != kind:
            raise ValueError("The kind of a provider cannot change; add another provider.")
        _check_address(base_url)
        if kind == "ollama" and not base_url:
            raise ValueError("An ollama provider needs a base_url")
        key = _given_key(data)
        if before and before["key"] and "key" not in data and base_url != before["base_url"]:
            raise ValueError("Send the key again with a new base_url, so that it only goes where you mean it to.")
        kept = [before[setting] if before else "" for setting in lists]
        for at, setting in enumerate(lists):
            if data.get(setting) is not None:
                kept[at] = _offered_models(name, kind, setting.removesuffix("_models"), data[setting])
        if kind == "openai" and not base_url and kept[2]:
            raise ValueError("OpenAI itself has no reranking models. Give the address of a server that has them.")
        old = before["key"] if before else None
        held = (passwords.keep(key) if key else None) if "key" in data else old
        db.write(
            "INSERT INTO providers (name, kind, base_url, key, answer_models, embedding_models, rerank_models) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (name) DO UPDATE SET kind = excluded.kind, base_url = excluded.base_url, key = excluded.key, "
            "answer_models = excluded.answer_models, embedding_models = excluded.embedding_models, rerank_models = excluded.rerank_models",
            name, kind, base_url, held, *kept,
        )
        if held != old:
            passwords.forget(old)
        db.log(call.person.name, "set provider", detail=f"{name}{', with a key' if key else ''}")
        return next(p for p in list_providers(call)["providers"] if p["name"] == name)

    def delete_provider(call: Call) -> dict:
        name = call.params["name"]
        if users := _using(lambda definition: name in agents.providers_of(definition)):
            raise Problem(409, f"These monkeys use it: {', '.join(users)}")
        if (own := _own_choice()) and own["provider"] == name:
            raise Problem(409, "Search Monkey uses it for its own work. Choose another model for that first, on the page Model providers.")
        found = _providers().get(name)
        if not found or not db.write("DELETE FROM providers WHERE name = ?", name):
            raise Problem(404, "There is no such provider.")
        passwords.forget(found["key"])
        db.log(call.person.name, "delete provider", detail=name)
        return {"deleted": name}

    async def try_provider(request: Request, person: Person) -> Response:
        """Asks it one short question, for one vector, or to sort two texts. Without a model, the usual one."""
        found = (await run_in_threadpool(_providers)).get(request.path_params["name"])
        if found is None:
            raise Problem(404, "There is no such provider.")
        body = await read_body(request, MAX_BODY)
        data = json.loads(body) if body else {}
        if not isinstance(data, dict) or set(data) - {"model", "for"} or not isinstance(data.get("model", ""), str) or (
                data.get("for", "answers") not in ("answers", "search", "rerank")):
            raise ValueError("Send model, as text, and for, as answers, search or rerank, or nothing.")
        what = data.get("for", "answers")
        kinds, title = {"answers": (PROVIDERS, "models that answer"), "search": (KNOWN_EMBEDDING_MODELS, "embedding models"),
                        "rerank": (KNOWN_RERANK_MODELS, "reranking models")}[what]
        if found["kind"] not in kinds:
            raise ValueError(f"This kind of provider has no {title}.")
        offered = {"answers": agents.answer_models, "search": agents.embedding_models, "rerank": agents.rerank_models}[what]
        usual = next(iter(offered(found)), "")
        model = data.get("model", "").strip() or usual
        if not model:
            raise ValueError("Name a model to ask. This kind of provider has no usual one.")
        key = await run_in_threadpool(passwords.open, found["key"])
        try:
            await ask_once(http, found, key, model, what)
        except NoReply as exc:
            raise Problem(502, str(exc)) from None
        if found["kind"] == "ollama" and what == "answers":
            await run_in_threadpool(_keep_answered, found["name"])
        return JSONResponse({"said": f"{model} answered."}, headers=API_HEADERS)

    def _answered() -> list[str]:
        """The Ollamas that answered a test question once. Every server lists one from the start, also where none runs."""
        kept = db.row("SELECT value FROM choices WHERE name = 'ollama_answered'")
        return json.loads(kept["value"]) if kept else []

    def _keep_answered(name: str) -> None:
        if name not in (known := _answered()):
            db.write("INSERT INTO choices VALUES ('ollama_answered', ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                     json.dumps([*known, name]))

    def _setup(person: Person) -> dict:
        """What someone needs before they can ask: an AI, and a monkey. It is asked every few seconds, so no provider is asked here."""
        chosen = first_run.state() if first_run else {}
        # One that a monkey uses was set up too, perhaps before this was written down.
        answered = {*_answered(), *(db.definition(agent["id"], agent["version"])["provider"] for agent in db.agents())}
        able = [one["name"] for one in _providers().values() if (
            one["name"] in answered or bool(chosen.get("runs")) and one["base_url"] == first_run.url if one["kind"] == "ollama"
            else bool(agents.answer_models(one)))]
        found = {"ai": bool(able), "monkeys": bool(db.agents())}
        if not person.at_least("operator"):
            return found
        usual = next((one for one in (chosen.get("provider"), "ollama", *reversed(able)) if one in able), None)  # for a new monkey
        return found | {"providers": len(able), "provider": usual}

    async def installed(request: Request, person: Person) -> Response:
        """The models that an Ollama has, so that nobody has to know and type their names."""
        found = (await run_in_threadpool(_providers)).get(request.path_params["name"])
        if found is None:
            raise Problem(404, "There is no such provider.")
        if found["kind"] != "ollama":
            raise ValueError("Only an Ollama can say which models are installed on it.")
        try:
            return JSONResponse({"models": await installed_models(http, found["base_url"])}, headers=API_HEADERS)
        except NoReply as exc:
            raise Problem(502, str(exc)) from None

    async def check_provider(request: Request, person: Person) -> Response:
        """Whether a key works, and what there is to choose from, before anything is saved."""
        data = json.loads(await read_body(request, MAX_BODY) or b"{}")
        if not isinstance(data, dict) or set(data) - {"kind", "base_url", "key"} or not all(isinstance(one, str) for one in data.values()):
            raise ValueError("Send kind and, if needed, base_url and key, as text.")
        kind, base_url = data.get("kind"), data.get("base_url", "").strip().rstrip("/")
        if kind not in KINDS:
            raise ValueError(f"kind must be one of: {', '.join(KINDS)}")
        _check_address(base_url)
        if kind == "ollama" and not base_url:
            raise ValueError("An ollama provider needs a base_url")
        try:
            return JSONResponse(await look_up(http, kind, base_url, _given_key(data)), headers=API_HEADERS)
        except NoReply as exc:
            raise Problem(502, str(exc)) from None

    setting_up: dict[str, str] = {}  # the Ollama that was set up last on a server: its provider and model

    def _setting_up() -> dict | None:
        """How far the model is that someone asked for when they added Ollama."""
        if first_run:
            state = first_run.state()
            if not state["runs"] or state["download"]["state"] == "idle":
                return None
            name = next((p["name"] for p in _providers().values() if p["kind"] == "ollama" and p["base_url"] == first_run.url), "")
            return state["download"] | {"provider": name, "model": state["chosen"], "pauses": True}
        state = downloads.get((setting_up.get("provider"), setting_up.get("model")))
        return state and state | setting_up | {"state": "getting" if state["state"] == "running" else state["state"], "pauses": False}

    async def ollama(request: Request, person: Person) -> Response:
        """Whether there is an Ollama already, whether we can install one, and how far that is."""
        doing = await run_in_threadpool(_setting_up)
        busy = doing and doing["state"] in ("getting", "paused")
        return JSONResponse(await run_in_threadpool(computer, settings, first_run) | {
            "found": None if busy else await near(http, settings, db), "doing": doing}, headers=API_HEADERS)

    def _place_for(address: str, silent: bool) -> dict:
        """The provider for the Ollama at this address. The one that is listed from the start takes the address if it leads nowhere
        and nobody uses it, so that people do not get two."""
        providers = _providers()
        found = next((one for one in providers.values() if one["kind"] == "ollama" and one["base_url"] == address), None)
        if found:
            return found
        first, own = providers.get("ollama"), _own_choice()
        idle = first and first["kind"] == "ollama" and not first["key"] and not (own and own["provider"] == "ollama") and not _using(
            lambda definition: "ollama" in agents.providers_of(definition) or definition["vision_model"])
        if idle and silent:
            db.write("UPDATE providers SET base_url = ? WHERE name = 'ollama'", address)
            return _providers()["ollama"]
        name = next(one for one in ("ollama", *(f"ollama-{i}" for i in range(2, 1000))) if one not in providers)
        db.write("INSERT INTO providers (name, kind, base_url) VALUES (?, 'ollama', ?)", name, address)
        return _providers()[name]

    async def set_up_ollama(request: Request, person: Person) -> Response:
        """Adds the Ollama that is there, or installs one, and gets the model if it is missing."""
        data = json.loads(await read_body(request, MAX_BODY) or b"{}")
        if not isinstance(data, dict) or set(data) - {"model", "base_url"} or not all(isinstance(one, str) for one in data.values()) or (
                not MODEL_NAME.fullmatch(data.get("model", ""))):
            raise ValueError("Send model and, if it is known, the base_url of the Ollama, as text.")
        model, address = data["model"], data.get("base_url", "").strip().rstrip("/")
        _check_address(address)
        ours = first_run is not None and address in ("", first_run.url)
        if ours:
            address = first_run.url
        elif not address:
            raise Problem(409, "Search Monkey cannot install Ollama here. Install it yourself, and send its base_url.")
        try:
            there = {one["name"] for one in await installed_models(http, address)}
        except NoReply as exc:
            if not ours:
                raise Problem(502, str(exc)) from None
            there = set()
        if ours and model not in there and model not in {one["model"] for one in (await run_in_threadpool(computer, settings, first_run))["offers"]}:
            raise ValueError("This model is not installed, and it does not suit this computer.")
        silent, first = True, (await run_in_threadpool(_providers)).get("ollama")
        if first and first["kind"] == "ollama" and first["base_url"] != address:
            with contextlib.suppress(NoReply):
                await installed_models(http, first["base_url"])
                silent = False

        def add() -> dict:
            provider = _place_for(address, silent)
            listed, used = _answering(provider), _used_models(provider)
            db.write("UPDATE providers SET answer_models = ? WHERE name = ?",
                     with_model(listed, provider["answer_models"], model, there | used), provider["name"])
            db.log(person.name, "set up Ollama", detail=f"{provider['name']}, {model}")
            return provider

        provider = await run_in_threadpool(add)
        if ours:
            await run_in_threadpool(first_run.fetch, model)
        elif model.removesuffix(":latest") not in there:
            key = await run_in_threadpool(passwords.open, provider["key"])
            setting_up.update(provider=provider["name"], model=model)
            _begin_download(provider, key, model)
        return JSONResponse({"provider": provider["name"], "model": model, "doing": await run_in_threadpool(_setting_up)}, 202, API_HEADERS)

    # --- add-ons, which monkeys look things up in

    def _with_add_on(name: str) -> list[dict]:
        found = ((agent, db.definition(agent["id"], agent["version"])) for agent in db.agents())
        return [{"id": agent["id"], "name": definition["name"]} for agent, definition in found if name in definition["add_ons"]]

    def list_add_ons(call: Call) -> dict:
        """Who turned one on, and which monkeys use it, is for administrators. Others only choose among them."""
        found = add_ons.all()
        if call.person.at_least("admin"):
            found = [one | {"used_by": _with_add_on(one["name"])} for one in found]
        else:
            found = [{name: one[name] for name in ("name", "title", "text", "need", "logo", "on")} for one in found if one["on"]]
        return {"add_ons": found, "can_sign_in": add_ons.can_sign_in}

    def _add_on(name: str) -> dict:
        try:
            return add_ons.get(name)
        except KeyError:
            raise Problem(404, "There is no such add-on.") from None

    async def set_add_on(request: Request, person: Person) -> Response:
        """Turns it on, looks again at what it can do, or chooses what of that monkeys may use."""
        name, data = request.path_params["name"], json.loads(await read_body(request, MAX_BODY) or b"{}")
        before = await run_in_threadpool(_add_on, name)
        if not isinstance(data, dict) or set(data) not in (set(), {"key"}, {"tools"}) or not isinstance(data.get("key", ""), str):
            raise ValueError("Send key, as text, or tools, as a list, or nothing.")
        if (tools := data.get("tools")) is not None:
            if not isinstance(tools, list) or not all(isinstance(tool, str) for tool in tools):
                raise ValueError("tools must be a list of names.")
            if not before["on"]:
                raise Problem(409, "Turn it on first.")
            found = await run_in_threadpool(add_ons.choose, name, tools)
            await run_in_threadpool(db.log, person.name, "change add-on", None, f"{name}: {', '.join(sorted(tools)) or 'nothing'}")
        else:
            found = await add_ons.turn_on(name, person.name, data.get("key", "").strip())
            await run_in_threadpool(db.log, person.name, "look again at add-on" if before["on"] else "turn on add-on", None, name)
        return JSONResponse(found | {"used_by": await run_in_threadpool(_with_add_on, name)}, headers=API_HEADERS)

    async def delete_add_on(request: Request, person: Person) -> Response:
        """At once, also while monkeys use it: they only stop looking there."""
        name = request.path_params["name"]
        if not (await run_in_threadpool(_add_on, name))["on"]:
            raise Problem(409, "It is not on.")
        await add_ons.turn_off(name)
        await run_in_threadpool(db.log, person.name, "turn off add-on", None, name)
        return JSONResponse({"turned_off": name}, headers=API_HEADERS)

    async def sign_in_add_on(request: Request, person: Person) -> Response:
        """Where to go to let Search Monkey in there. The browser that asks is the one that has to come back."""
        name = request.path_params["name"]
        await run_in_threadpool(_add_on, name)
        if person.token or not (session := request.cookies.get(auth.cookie)):
            raise Problem(403, "This works only on the web page, as the service sends the browser back to it.")
        return JSONResponse({"go": await add_ons.sign_in(name, session)}, headers=API_HEADERS)

    async def signed_in_add_on(request: Request) -> Response:
        """Back from the service. Only the browser that began it can finish it."""
        try:
            person = await _person(request, "admin")
            found = await add_ons.signed_in(request.url.path, request.url.query, request.cookies.get(auth.cookie, ""), person.name)
        except Problem as exc:
            return _page(str(exc), exc.status)
        except (AddOnError, VaultError, ValueError) as exc:
            return _page(str(exc), 502)
        await run_in_threadpool(db.log, person.name, "sign in to add-on", None, found["name"])
        return RedirectResponse(f"/#addons/{found['name']}", 303, API_HEADERS)

    # --- the model that a monkey searches by meaning with

    downloads: dict[tuple[str, str], dict] = {}  # by provider and model, since this control plane started
    fetching: set[asyncio.Task] = set()  # kept, so that a download is not thrown away halfway

    def _search_model(call: Call) -> tuple[dict, str]:
        """The provider and model that this monkey searches by meaning with, as it runs now."""
        agent, definition = _find(call, call.params["id"])
        if agent["wanted"] == "running" and agent["launched_version"] is not None:
            definition = db.definition(agent["id"], agent["launched_version"])
        provider = _providers().get(definition["embedding_provider"]) if definition["search"] != "words" else None
        if provider is None:
            raise Problem(404, "This monkey does not search by meaning.")
        return provider, definition["embedding_model"]

    async def _there(provider: dict, model: str) -> bool | None:
        """Whether an Ollama has the model. None: it cannot be asked."""
        try:
            found = await installed_models(http, provider["base_url"] or KINDS["ollama"][0])
        except NoReply:
            return None
        return model.removesuffix(":latest") in {one["name"] for one in found}

    async def search_model(request: Request, person: Person) -> Response:
        """Whether the model that a monkey searches with is there, and how far a download of it is."""
        provider, model = await run_in_threadpool(_search_model, Call(person, request.path_params, {}, {}, request))
        there = await _there(provider, model) if provider["kind"] == "ollama" else True
        return JSONResponse({
            "model": model, "provider": provider["name"], "missing": there is False, "unreachable": there is None,
            "download": downloads.get((provider["name"], model))}, headers=API_HEADERS)

    def _restart_users(provider: str, model: str) -> None:
        """Those that wait for this model learn what is left at once, and not only at their next look."""
        for agent in db.agents():
            if agent["wanted"] == "running" and agent["launched_version"] is not None:
                runs = db.definition(agent["id"], agent["launched_version"])
                if (runs["search"], runs["embedding_provider"], runs["embedding_model"]) == ("meaning", provider, model):
                    supervisor.restart(agent["id"])

    async def _download(provider: dict, key: str, model: str, state: dict) -> None:
        try:
            await pull_model(http, provider, key, model, lambda done, total: state.update(done=done, total=total))
            await run_in_threadpool(_restart_users, provider["name"], model)
            state.update(state="done")
        except NoReply as exc:
            state.update(state="failed", said=str(exc))
        finally:
            if state["state"] == "running":  # something else went wrong
                state.update(state="failed", said="It could not be downloaded. Try again.")

    def _begin_download(provider: dict, key: str, model: str) -> bool:
        """False if it is under way already."""
        if downloads.get((provider["name"], model), {}).get("state") == "running":
            return False
        state = downloads[provider["name"], model] = {"state": "running", "done": 0, "total": 0, "said": ""}
        task = asyncio.create_task(_download(provider, key, model, state))
        fetching.add(task)
        task.add_done_callback(fetching.discard)
        return True

    async def download_search_model(request: Request, person: Person) -> Response:
        provider, model = await run_in_threadpool(_search_model, Call(person, request.path_params, {}, {}, request))
        if provider["kind"] != "ollama":
            raise ValueError("Only an Ollama downloads models.")
        key = await run_in_threadpool(passwords.open, provider["key"])
        if _begin_download(provider, key, model):
            await run_in_threadpool(db.log, person.name, "download model", request.path_params["id"], model)
        return JSONResponse(downloads[provider["name"], model], 202, API_HEADERS)

    # --- webhooks for alerts

    def list_webhooks(call: Call) -> dict:
        return {"webhooks": alerts.webhooks()}

    def set_webhook(call: Call) -> dict:
        name, url = call.params["name"], call.data.get("url")
        if not is_agent_id(name):
            raise ValueError("Use small letters, digits and dashes in the webhook's name.")
        if set(call.data) != {"url"} or not isinstance(url, str) or not 0 < len(url.strip()) <= 2000:
            raise ValueError("Send url, as text.")
        url = url.strip()
        parts = urlsplit(url)
        plain = url.isascii() and url.isprintable() and " " not in url
        if parts.scheme not in ("http", "https") or not parts.hostname or not plain:
            raise ValueError("url must be an http or https address")
        before = db.row("SELECT url FROM webhooks WHERE name = ?", name)
        db.write(
            "INSERT INTO webhooks (name, url, host) VALUES (?, ?, ?) ON CONFLICT (name) DO UPDATE SET "
            "url = excluded.url, host = excluded.host, problem = '', sent_at = NULL",
            name, passwords.keep(url), parts.hostname,
        )
        passwords.forget(before and before["url"])
        db.log(call.person.name, "set webhook", detail=f"{name}, at {parts.hostname}")
        return next(hook for hook in alerts.webhooks() if hook["name"] == name)

    def _webhook(call: Call) -> str:
        if not db.row("SELECT 1 AS found FROM webhooks WHERE name = ?", call.params["name"]):
            raise Problem(404, "There is no such webhook.")
        return call.params["name"]

    def delete_webhook(call: Call) -> dict:
        name = _webhook(call)
        held = db.row("SELECT url FROM webhooks WHERE name = ?", name)["url"]
        db.write("DELETE FROM webhooks WHERE name = ?", name)
        passwords.forget(held)
        db.log(call.person.name, "delete webhook", detail=name)
        return {"deleted": name}

    def try_webhook(call: Call) -> dict:
        name, text = _webhook(call), "This is a test of the alerts from Search Monkey."
        problem = alerts.send(name, {"event": "test", "message": text, "text": text, "content": text})
        if problem:
            raise Problem(502, f"{problem}.")
        return {"sent": name}

    # --- people, tokens and the log

    def _notices(person: Person) -> list[dict]:
        """What other administrators and operators did lately to get at documents, until this one has seen it."""
        seen = db.row("SELECT audit FROM seen WHERE user = ?", person.user)
        marks = ", ".join("?" * len(NOTICES))
        found = db.rows(
            f"SELECT id, time, actor, action, agent, detail FROM audit WHERE action IN ({marks}) AND id > ? AND time > ? "
            "AND actor != ? ORDER BY id DESC LIMIT 20",
            *NOTICES, seen["audit"] if seen else 0, time.time() - NOTICE_DAYS * 86400, person.user)
        for one in found:
            agent = db.agent(one["agent"]) if one["agent"] else None
            one["name"] = db.definition(agent["id"], agent["version"])["name"] if agent else ""
        return found

    def see_notices(call: Call) -> dict:
        upto = call.data.get("upto")
        if set(call.data) != {"upto"} or type(upto) is not int or not 0 <= upto < 2**62:
            raise ValueError("Send upto, the id of the newest notice that you saw.")
        newest = db.row("SELECT COALESCE(MAX(id), 0) AS id FROM audit")["id"]  # none of those still to come
        db.write("INSERT INTO seen VALUES (?, ?) ON CONFLICT (user) DO UPDATE SET audit = MAX(audit, excluded.audit)",
                 call.person.user, min(upto, newest))
        return {"notices": _notices(call.person)}

    def set_first_run(call: Call) -> dict:
        if first_run is None:
            raise Problem(404, "This is only for Search Monkey on one's own computer.")
        data = call.data
        if data == {"where": "here"}:
            first_run.here()
        elif set(data) == {"where", "provider"} and data["where"] == "online" and isinstance(data["provider"], str):
            first_run.online(data["provider"])
        elif data == {"pause": True}:
            first_run.pause()
        elif data == {"pause": False}:
            first_run.begin()
        else:
            raise ValueError("Send where, as here or online with its provider, or pause.")
        return first_run.state()

    def update(call: Call) -> dict:
        """Gets the newer version of the app, after which it closes and opens again."""
        if settings.updates is None:
            raise Problem(404, "Only the Search Monkey app updates itself.")
        updates.install()
        return {"update": updates.state()}

    def look_for_update(call: Call) -> dict:
        try:
            return updates.check()
        except ConnectionError:
            raise Problem(502, AWAY) from None

    def this_folder(call: Call) -> dict:
        """A folder of this computer, so that a monkey can read it. Without a path, the person is asked with the computer's own window."""
        if not settings.desktop:
            raise Problem(404, "This is only for Search Monkey on one's own computer.")
        path = call.data.get("path")
        if set(call.data) - {"path"} or not (path is None or isinstance(path, str) and len(path) <= 1000):
            raise ValueError("Send path, as text, or nothing.")
        if path is None:
            if sys.platform not in ("darwin", "win32"):
                raise ValueError("Type the full path of the folder.")
            path = pick_folder()
            if not path:
                return {"name": None, "path": None}
        path = os.path.expanduser(path.strip())
        try:
            driver.folders(path)
        except LaunchError as exc:
            raise ValueError(str(exc)) from None
        known = _folders()
        name = next((name for name, kept in known.items() if kept == path), None)
        if name is None:
            slug = re.sub(r"[^a-z0-9]+", "-", os.path.basename(path).lower()).strip("-")[:40].strip("-") or "folder"
            taken = {*known, *stores.names(), *connectors.names(), *services.names()}
            name = next(one for one in (slug, *(f"{slug}-{i}" for i in range(2, 1000))) if one not in taken)
            db.write("INSERT INTO folders VALUES (?, ?)", name, path)
            db.log(call.person.name, "set server folder", detail=f"{name}: {path}")
        return {"name": name, "path": path}

    def me(call: Call) -> dict:
        p = call.person
        notices = {"notices": _notices(p)} if p.at_least("admin") and settings.issuer and p.agents is None else {}
        trouble = next((part.problem for part in (caretaker, directories) if part and part.problem), "") if p.at_least("admin") else ""
        problem = {"problem": trouble} if trouble else {}
        first = {"first_run": first_run.state(), "picks_folders": sys.platform in ("darwin", "win32")} if first_run else {}
        newer = {"update": found} if p.at_least("admin") and (found := updates.state()) else {}
        return notices | problem | first | newer | {"setup": _setup(p)} | {
                "user": p.user, "role": p.role, "groups": sorted(p.groups), "token": p.token or None,
                "tools_client_id": TOOLS_CLIENT if settings.issuer else "", "accounts": bool(settings.issuer),
                "desktop": settings.desktop, "version": updates.current}

    def _accounts(call: Call) -> People:
        """For people at a browser. A token that leaks must not be able to make accounts."""
        if people is None:
            raise Problem(404, "This Search Monkey was started without accounts. ./monkey up --accounts adds them.")
        if call.person.token:
            raise Problem(403, "Accounts can only be managed in a browser, and not with a token.")
        return people

    def _with_access() -> list[tuple[dict, dict]]:
        return [(agent, db.definition(agent["id"], agent["version"])) for agent in db.agents()]

    def _change_all_access(who: str, setting: str, new_name) -> None:
        """For every monkey: new_name gives a name's new one, or None to take it off."""
        for agent, definition in _with_access():
            for _ in range(5):
                changed: dict[str, list[str]] = {}
                for name, sources in definition[setting].items():
                    if (now := new_name(name)) is not None:
                        changed[now] = sorted({*changed.get(now, ()), *sources})
                if changed == definition[setting]:
                    break
                definition = definition | {setting: changed}
                if db.change_agent(agent["id"], agent["version"], definition, who) is not None:
                    db.log(who, "change access", agent["id"], f"version {agent['version'] + 1}")
                    _apply_access(agent, definition)
                    break
                agent = db.agent(agent["id"])  # someone else changed it just now
                if agent is None:
                    break
                definition = db.definition(agent["id"], agent["version"])

    def list_people(call: Call) -> dict:
        """And the names that have access or tokens here, but no account: after a move, or a typing mistake."""
        found = _accounts(call).everyone(directories.entering())
        users, paths = {p["user"] for p in found["people"]}, {g["path"] for g in found["groups"]}
        named = {token["owner"] for token in auth.tokens()}
        grouped: set[str] = set()
        for _, definition in _with_access():
            named.update(definition["people"])
            grouped.update(definition["access"])
        company = directories.all_groups()
        for group in found["groups"]:
            if about := company.get(group["id"]):  # and who may come, but never did
                group["company"] = {"from": about["from"], "enter": about["enter"],
                                    "waiting": [one for one in about["members"] if one["user"] not in users]}
        return found | {"missing": {"people": sorted(named - users - directories.user_names() - {LOCAL}), "groups": sorted(grouped - paths)}}

    def add_person(call: Call) -> dict:
        account, password = _accounts(call).add(call.data, set(directories.all_groups()))
        db.log(call.person.name, "add person", detail=f"{account.user}, {call.data.get('role') or 'no role'}")
        return {"id": account.id, "user": account.user, "password": password}

    def _not_yourself(call: Call) -> None:
        if _accounts(call).person(call.params["person"]).user == call.person.user:
            raise ValueError("You cannot do this to yourself. Ask another administrator.")

    def change_person(call: Call) -> dict:
        _not_yourself(call)
        account = _accounts(call).person(call.params["person"])
        role, groups = _accounts(call).change(account.id, call.data, directories.entering(), set(directories.all_groups()))
        auth.person_changed(account.user, role, groups)
        db.log(call.person.name, "change person", detail=f"{account.user}: {role or 'no role'}, {', '.join(groups) or 'no groups'}")
        return {"user": account.user, "role": role, "groups": groups}

    def _tell_of_reset(call: Call, action: str, what: str, user: str) -> None:
        """Whoever has the new password can sign in as that person, and ask what they may."""
        db.log(call.person.name, action, detail=user)
        if user != call.person.user:
            alerts.announce("sign_in_reset", f"{call.person.name} reset {what} of {user}.", "#people")

    def new_password(call: Call) -> dict:
        account, password = _accounts(call).new_password(call.params["person"])
        _tell_of_reset(call, "reset password", "the password", account.user)
        return {"user": account.user, "password": password}

    def forget_two_step(call: Call) -> dict:
        account = _accounts(call).forget_two_step(call.params["person"])
        _tell_of_reset(call, "reset two-step verification", "the two-step verification", account.user)
        return {"user": account.user}

    def block(call: Call) -> dict:
        _not_yourself(call)
        account = _accounts(call).block(call.params["person"], True)
        revoked = auth.person_gone(account.user)
        db.log(call.person.name, "block person", detail=f"{account.user}, with {revoked} API tokens")
        return {"user": account.user, "tokens_revoked": revoked}

    def unblock(call: Call) -> dict:
        account = _accounts(call).block(call.params["person"], False)
        db.log(call.person.name, "unblock person", detail=account.user)
        return {"user": account.user}

    def remove_person(call: Call) -> dict:
        """And their access, since someone new may get the same name."""
        _not_yourself(call)
        account = _accounts(call).remove(call.params["person"])
        revoked = auth.person_gone(account.user)
        _change_all_access(call.person.name, "people", lambda name: None if name == account.user else name)
        connectors.person_gone(account.user)
        db.log(call.person.name, "remove person", detail=f"{account.user}, with {revoked} API tokens")
        return {"user": account.user, "tokens_revoked": revoked}

    def add_group(call: Call) -> dict:
        path = _accounts(call).add_group(call.data.get("name"))
        db.log(call.person.name, "add group", detail=path)
        return {"path": path}

    def _follow_group(call: Call, before: str, now: str | None) -> None:
        """Access and tokens, for the group and those inside it."""
        def new_name(path: str) -> str | None:
            if path != before and not path.startswith(f"{before}/"):
                return path
            return None if now is None else now + path[len(before):]

        were = {agent["id"]: definition for agent, definition in _with_access()}
        opened = {one["name"] for one in connectors.all() if _opens(call.person, one)}
        auth.groups_changed(new_name)
        _change_all_access(call.person.name, "access", new_name)
        connectors.groups_changed(new_name)
        # A group can get the name of one that is gone but still has access.
        after = replace(call.person, groups=frozenset(filter(None, map(new_name, call.person.groups))))
        for agent, definition in _with_access():
            if agent["id"] in were:
                _tell_of_gain(call.person, were[agent["id"]], after, agent["id"], definition)
        for one in connectors.all():
            if one["name"] not in opened and _opens(after, one):
                _tell_of_connector(call.person.name, one)

    def change_members(call: Call) -> dict:
        add, remove = call.data.get("add", []), call.data.get("remove", [])
        if set(call.data) - {"add", "remove"} or not all(
                isinstance(some, list) and len(some) <= 1000 and all(isinstance(one, str) for one in some) for some in (add, remove)):
            raise ValueError("Send add and remove, each a list of the ids of people.")
        if set(add) & set(remove):
            raise ValueError("The same person cannot be added and removed at once.")
        if add and call.params["group"] in directories.all_groups():
            raise ValueError("Your company decides who is in this group. Add them there.")
        if remove and set(remove) & directories.held(call.params["group"]):
            raise ValueError("Your company decides who is in this group. Take them out there.")
        changed = [_accounts(call).person(one) for one in dict.fromkeys([*remove, *add])]
        if any(account.user == call.person.user for account in changed):
            raise ValueError("You cannot do this to yourself. Ask another administrator.")
        ids = {account.id for account in changed}
        try:
            path = _accounts(call).change_members(
                call.params["group"], [i for i in dict.fromkeys(add) if i in ids], [i for i in dict.fromkeys(remove) if i in ids])
        finally:  # it may have broken off half way
            for account in changed:
                role, groups = _accounts(call).standing(account.id)
                auth.person_changed(account.user, role, groups)
                db.log(call.person.name, "change person", detail=f"{account.user}: {role or 'no role'}, {', '.join(groups) or 'no groups'}")
        return {"path": path, "changed": sorted(account.user for account in changed)}

    def rename_group(call: Call) -> dict:
        before, now = _accounts(call).rename_group(call.params["group"], call.data.get("name"))
        _follow_group(call, before, now)
        db.log(call.person.name, "rename group", detail=f"{before} to {now}")
        return {"path": now}

    def remove_group(call: Call) -> dict:
        if _accounts(call) and call.params["group"] in directories.all_groups():
            raise ValueError("This group comes from your company. Take it off the list under Company sign-in.")
        path = people.remove_group(call.params["group"])
        _follow_group(call, path, None)
        db.log(call.person.name, "remove group", detail=path)
        return {"path": path}

    def list_services(call: Call) -> dict:
        accounts = _accounts(call)
        return {"services": [service | {"directory": directories.about(service["name"])} for service in accounts.services()], "return_address": accounts.return_address("NAME")}

    def one_service(call: Call) -> dict:
        return _accounts(call).service(call.params["name"]) | {"directory": directories.about(call.params["name"])}

    def set_service(call: Call) -> dict:
        """With company_groups, the groups are read from the company's directory, instead of from what each sign-in says."""
        accounts, name, data = _accounts(call), call.params["name"], dict(call.data)
        reads = "company_groups" in data
        if reads and (data.get("groups") or data.get("role")):
            raise ValueError("Send company_groups and enter, or groups and role, but not both.")
        if not reads and directories.about(name):
            raise ValueError("Send company_groups too, the IDs of the groups that are used here.")
        wanted = directories.prepare(name, data) if reads else {}
        if reads:
            data = {key: value for key, value in data.items() if key not in ("company_groups", "ends", "enter")} | {"client_secret": wanted["secret"]}
        there = any(service["name"] == name for service in accounts.services())
        mapped = {group["theirs"].lower(): group["ours"] for group in accounts.service(name)["groups"]} if reads and there else {}
        found = accounts.set_service(name, data)
        db.log(call.person.name, "set sign-in service", detail=f"{found['name']}, {found['kind']}")
        if reads:
            for group_id in (leaving := directories.leaving(name, wanted["ids"])):
                try:
                    path = accounts.remove_group(group_id)
                except AccountsError as exc:
                    if exc.status != 404:
                        raise
                else:
                    _follow_group(call, path, None)
                    db.log(call.person.name, "remove group", detail=path)
                directories.forget_group(group_id)
            directories.save(name, wanted, mapped)
            if leaving:  # coming in at all may have been by that group
                directories.tell_all(name)
            directories.look(name)
        return found | {"directory": directories.about(name)}

    def _those_from(call: Call, name: str) -> list:
        """Whoever signs in with a service, for when that is about to end."""
        those = _accounts(call).from_service(name)
        if any(account.user == call.person.user for account in those):
            raise ValueError("You sign in with this service yourself, so you would lock yourself out. Sign in as another administrator first.")
        return those

    def _send_away(those: list) -> int:
        revoked = 0
        for account in those:
            revoked += auth.person_gone(account.user)
            people.sign_out(account.id)
        return revoked

    def remove_service(call: Call) -> dict:
        name, accounts = call.params["name"], _accounts(call)
        accounts.service(name)
        those = _those_from(call, name)
        directories.remove(name)
        accounts.remove_service(name)
        revoked = _send_away(those)
        db.log(call.person.name, "remove sign-in service", detail=f"{name}, with {revoked} API tokens")
        return {"removed": name}

    def turn_service(call: Call) -> dict:
        """Off, nobody comes in with it, and whoever did is signed out. Accounts, groups and access stay."""
        name, accounts, on = call.params["name"], _accounts(call), call.data.get("on")
        if set(call.data) != {"on"} or type(on) is not bool:
            raise ValueError("Send on, as true or false.")
        accounts.service(name)
        those = [] if on else _those_from(call, name)
        accounts.turn_service(name, on)
        directories.turn(name, on)
        revoked = _send_away(those)
        if on:
            directories.look(name)
        db.log(call.person.name, f"turn sign-in service {'on' if on else 'off'}", detail=f"{name}, with {revoked} API tokens" if those else name)
        return one_service(call)

    def try_directory(call: Call) -> dict:
        _accounts(call)
        directories.try_out(call.data | {"name": call.params["name"]})
        return {"good": True}

    def find_groups(call: Call) -> dict:
        _accounts(call)
        return {"groups": directories.find(call.data | {"name": call.params["name"]})}

    def look_now(call: Call) -> dict:
        _accounts(call)
        if directories.about(call.params["name"]) is None:
            raise Problem(404, "This service does not give its groups.")
        directories.look(call.params["name"])
        return directories.about(call.params["name"])

    def list_tokens(call: Call) -> dict:
        return {"tokens": auth.tokens(None if call.person.at_least("admin") else call.person.user)}

    def new_token(call: Call) -> dict:
        data = call.data
        if set(data) - {"name", "role", "agents", "days"}:
            raise ValueError("Send name, role and, if needed, agents and days.")
        for agent_id in data.get("agents") or ():
            _find(call, agent_id)
        token, about = auth.new_token(
            call.person, data.get("name"), data.get("role"), data.get("agents"),
            **({"days": data["days"]} if "days" in data else {}),
        )
        db.log(call.person.name, "create token", detail=f"{about['name']}, {about['role']}")
        return about | {"token": token}

    def revoke_token(call: Call) -> dict:
        found = auth.tokens(token_id=call.params["token"])
        if not found or not (call.person.at_least("admin") or found[0]["owner"] == call.person.user):
            raise Problem(404, "There is no such token.")
        db.write("DELETE FROM tokens WHERE id = ?", found[0]["id"])
        db.log(call.person.name, "revoke token", detail=f"{found[0]['name']} of {found[0]['owner']}")
        return {"revoked": found[0]["id"]}

    def audit(call: Call) -> dict:
        before = call.query.get("before", "")
        last = int(before) if before.isascii() and before.isdigit() and len(before) < 18 else 2**62
        return {"entries": db.rows("SELECT * FROM audit WHERE id < ? ORDER BY id DESC LIMIT 200", last)}

    # --- asking agents

    about_resource = "/.well-known/oauth-protected-resource"

    def _where_to_sign_in(request: Request) -> str:
        """For AI tools: where it says which service signs people in for this agent (RFC 9728)."""
        agent_id = request.path_params["id"]
        if not settings.issuer or request.path_params["path"] != "mcp" or not is_agent_id(agent_id):
            return "Bearer"
        return f'Bearer resource_metadata="{settings.public_url}{about_resource}/agents/{agent_id}/mcp"'

    async def resource(request: Request) -> Response:
        """The same for any name, so that it does not tell which agents there are."""
        agent_id = request.path_params["id"]
        if not settings.issuer or not is_agent_id(agent_id):
            return JSONResponse({"error": "Not found."}, 404, API_HEADERS)
        return JSONResponse({
            "resource": f"{settings.public_url}/agents/{agent_id}/mcp",
            "authorization_servers": [settings.issuer],
            "scopes_supported": ["openid"],
            "bearer_methods_supported": ["header"],
        }, headers=API_HEADERS)

    def _as_manager(person: Person, agent: dict, definition: dict, path: str):
        """Whether to ask as one who manages the agent, who sees all that is in it: True, False or UPKEEP_ONLY."""
        if not person.at_least("operator"):
            return False
        if not _not_theirs(person, agent, definition):
            return True
        if path in proxy.UPKEEP:
            return UPKEEP_ONLY
        if not _may_ask(person, definition):
            raise Problem(403, "You can run this monkey, but were not given access to its documents. "
                               "See Who can ask, on the monkey's page.")
        return False

    async def to_agent(request: Request) -> Response:
        try:
            person = await _person(request, "viewer")
            agent, definition = await run_in_threadpool(_find, person, request.path_params["id"])
            if agent["wanted"] != "running" or not agent["secret"]:
                raise Problem(503, "The monkey is not running.")
            path = request.path_params["path"]
            manager = await run_in_threadpool(_as_manager, person, agent, definition, path)
        except Problem as exc:
            extra = {"WWW-Authenticate": _where_to_sign_in(request)} if exc.status == 401 else {}
            return JSONResponse({"error": str(exc)}, exc.status, API_HEADERS | extra)
        if request.method not in ("GET", "HEAD") and path != "mcp":
            await run_in_threadpool(db.log, person.name, f"{request.method} {path}"[:200], agent["id"])
        if path == "api/ingest" and request.method == "POST" and manager:  # someone wants it to look now
            for name in set(db.definition(agent["id"], agent["launched_version"] or agent["version"])["folders"].values()) & set(services.names()):
                feeds.renew(name)
        secret = settings.box.decrypt(agent["secret"]).decode()
        if path == "api/files" and manager is UPKEEP_ONLY and request.method in ("GET", "HEAD"):
            return await proxy.files(request, http, agent["id"], secret, person, agent_address)
        return await proxy.forward(request, http, agent["id"], secret, person, path, bool(manager), agent_address,
                                   f"{settings.public_url}/agents/{agent['id']}")

    # --- signing in

    def _page(message: str, status: int) -> Response:
        """Without markup, since the message may hold a name from elsewhere."""
        return Response(f"{message}\n\nGo back to {settings.public_url}/ to try again.\n", status,
                        PAGE_HEADERS | {"Cache-Control": "no-store"}, media_type="text/plain")

    then_cookie = f"{auth.sign_in_cookie}-then"  # the document that someone clicked a link to

    async def sign_in(request: Request) -> Response:
        if request.headers.get("host", "").lower() != host:
            query = f"?{request.url.query}" if request.url.query else ""
            return RedirectResponse(f"{settings.public_url}/auth/sign-in{query}", 302)
        try:
            address, held = await run_in_threadpool(auth.begin)
        except SignInError as exc:
            return _page(str(exc), 503)
        response = RedirectResponse(address, 302, API_HEADERS)
        response.set_cookie(auth.sign_in_cookie, held, max_age=600, path="/", secure=settings.secure,
                            httponly=True, samesite="lax")
        then = request.query_params.get("to", "")
        if DOCUMENT_PAGE.fullmatch(then):
            response.set_cookie(then_cookie, then, max_age=600, path="/", secure=settings.secure,
                                httponly=True, samesite="lax")
        else:
            response.delete_cookie(then_cookie, path="/", secure=settings.secure, httponly=True, samesite="lax")
        return response

    def _signed_in(cookie: str, then: str = "/") -> Response:
        response = RedirectResponse(then, 303, API_HEADERS)
        response.set_cookie(auth.cookie, cookie, max_age=auth.lasts, path="/", secure=settings.secure,
                            httponly=True, samesite="lax")
        return response

    async def link(request: Request) -> Response:
        try:
            if request.headers.get("host", "").lower() != host:
                raise SignInError("This link is for another address.")
            return _signed_in(await run_in_threadpool(auth.follow_link, request.query_params.get("code", "")))
        except SignInError as exc:
            return _page(str(exc), 403)

    async def callback(request: Request) -> Response:
        query = request.query_params
        try:
            if request.headers.get("host", "").lower() != host:
                raise SignInError("The sign-in came back to another address.")
            if "code" not in query:
                raise SignInError("The sign-in was not completed.")
            cookie = await run_in_threadpool(
                auth.finish, request.cookies.get(auth.sign_in_cookie, ""), query.get("state", ""), query["code"]
            )
        except SignInError as exc:
            response = _page(str(exc), 403)
        else:
            then = request.cookies.get(then_cookie, "")
            response = _signed_in(cookie, then if DOCUMENT_PAGE.fullmatch(then) else "/")
        response.delete_cookie(then_cookie, path="/", secure=settings.secure, httponly=True, samesite="lax")
        response.delete_cookie(auth.sign_in_cookie, path="/", secure=settings.secure, httponly=True, samesite="lax")
        return response

    async def sign_out(request: Request) -> Response:
        try:
            person = await _person(request, "viewer")
        except Problem as exc:
            return JSONResponse({"error": str(exc)}, exc.status, API_HEADERS)
        if person.token:
            return JSONResponse({"error": "A token does not sign out; revoke it."}, 400, API_HEADERS)
        await run_in_threadpool(auth.end, request.cookies.get(auth.cookie, ""))
        await run_in_threadpool(db.log, person.name, "sign out")
        response = JSONResponse({"go": "/"}, headers=API_HEADERS)
        response.delete_cookie(auth.cookie, path="/", secure=settings.secure, httponly=True, samesite="lax")
        return response

    async def to_keycloak(request: Request) -> Response:
        if not settings.issuer or request.headers.get("host", "").lower() != host:
            return Response("Not found.\n", 404, media_type="text/plain")
        return await keycloak.forward(request, http, settings.keycloak_url, settings.public_url,
                                      (auth.cookie, auth.sign_in_cookie))

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    def page(path: Path):
        async def send(request: Request) -> FileResponse:
            return FileResponse(path, headers=VIEW_HEADERS if path.name == "view.html" else PAGE_HEADERS)

        return send

    agent = "/api/agents/{id}"
    return Starlette(routes=[
        *(Route(path, page(file)) for path, file in PAGES.items()),
        Route("/health", health),
        Route("/start/{code}", start_by_call, methods=["POST"]),
        Route("/auth/sign-in", sign_in),
        Route("/auth/callback", callback),
        Route("/auth/link", link, methods=["GET"]),
        Route("/auth/sign-out", sign_out, methods=["POST"]),
        api("/api/me", "GET", "viewer", me),
        api("/api/first-run", "POST", "admin", set_first_run),
        api("/api/this-folder", "POST", "admin", this_folder),
        api("/api/update", "POST", "admin", update, 202),
        api("/api/update/look", "POST", "admin", look_for_update),
        api("/api/notices", "PUT", "admin", see_notices),
        api("/api/agents", "GET", "viewer", list_agents),
        api("/api/agents", "POST", "operator", create, 201),
        api(agent, "GET", "viewer", one_agent),
        api(agent, "PUT", "operator", edit),
        api(agent, "DELETE", "admin", delete),
        api(f"{agent}/access", "PUT", "operator", change_access),
        api("/api/known-names", "GET", "operator", known_names),
        api(f"{agent}/versions", "GET", "operator", versions),
        api(f"{agent}/logs", "GET", "operator", logs),
        *(api(f"{agent}/{name}", "POST", "operator", order(name), 202)
          for name in ("start", "stop", "restart", "kill", "upgrade")),
        api(f"{agent}/versions/{{version}}/restore", "POST", "operator", bring_back),
        api(f"{agent}/usage", "GET", "operator", usage),
        route(f"{agent}/state/{{name}}", "PUT", "operator", give_state),
        route(f"{agent}/search-model", "GET", "operator", search_model),
        route(f"{agent}/search-model", "POST", "operator", download_search_model),
        api("/api/upgrade", "POST", "admin", upgrade_all, 202),
        api("/api/webhooks", "GET", "admin", list_webhooks),
        api("/api/webhooks/{name}", "PUT", "admin", set_webhook),
        api("/api/webhooks/{name}", "DELETE", "admin", delete_webhook),
        api("/api/webhooks/{name}/test", "POST", "admin", try_webhook),
        api(f"{agent}/documents", "GET", "operator", list_documents),
        route(f"{agent}/documents/{{source}}/{{name:path}}", "PUT", "operator", upload),
        route(f"{agent}/documents/{{source}}/{{name:path}}", "DELETE", "operator", remove_document),
        api("/api/folders", "GET", "operator", list_folders),
        api("/api/folders/browse", "GET", "admin", browse_folders),
        api("/api/folders/{name}", "PUT", "admin", set_folder),
        api("/api/folders/{name}", "DELETE", "admin", delete_folder),
        api("/api/services", "GET", "operator", list_sources),
        api("/api/services/{name}", "PUT", "admin", set_source),
        api("/api/services/{name}", "DELETE", "admin", delete_source),
        api("/api/stores", "GET", "operator", list_stores),
        api("/api/stores/{name}", "PUT", "admin", set_store),
        api("/api/stores/{name}", "DELETE", "admin", delete_store),
        route("/api/stores/{name}/test", "POST", "admin", try_store),
        route("/api/trials", "POST", "admin", try_new),
        api("/api/connectors", "GET", "operator", list_connectors),
        api("/api/connectors", "POST", "operator", add_connector, 201),
        api("/api/connectors/{name}", "PUT", "operator", change_connector),
        api("/api/connectors/{name}", "DELETE", "operator", delete_connector),
        api("/api/connectors/{name}/collect", "POST", "operator", collect_now, 202),
        api("/api/connectors/{name}/address", "POST", "operator", new_address, 201),
        api("/api/connectors/{name}/access", "PUT", "operator", share_connector),
        api("/api/connectors/{name}/open", "POST", "admin", open_connector),
        api("/api/connectors/{name}/stopped", "PUT", "operator", stop_connector),
        api("/api/drawings", "GET", "operator", drawer),
        route("/api/drawings", "POST", "operator", draw_flow),
        api("/api/looks", "POST", "operator", look, 201),
        api("/api/looks/{look}", "GET", "operator", looked),
        api("/api/own-model", "PUT", "admin", set_own_model),
        api("/api/providers", "GET", "operator", list_providers),
        api("/api/providers/{name}", "PUT", "admin", set_provider),
        api("/api/providers/{name}", "DELETE", "admin", delete_provider),
        route("/api/providers/{name}/test", "POST", "admin", try_provider),
        route("/api/providers/{name}/installed", "GET", "admin", installed),
        route("/api/provider-check", "POST", "admin", check_provider),
        route("/api/ollama", "GET", "admin", ollama),
        route("/api/ollama", "POST", "admin", set_up_ollama),
        api("/api/add-ons", "GET", "operator", list_add_ons),
        route("/api/add-ons/{name}", "PUT", "admin", set_add_on),
        route("/api/add-ons/{name}", "DELETE", "admin", delete_add_on),
        route("/api/add-ons/{name}/sign-in", "POST", "admin", sign_in_add_on),
        Route(CALLBACK, signed_in_add_on),
        api("/api/people", "GET", "admin", list_people),
        api("/api/people", "POST", "admin", add_person, 201),
        api("/api/people/{person}", "PUT", "admin", change_person),
        api("/api/people/{person}", "DELETE", "admin", remove_person),
        *(api(f"/api/people/{{person}}/{name}", "POST", "admin", work) for name, work in (
            ("new-password", new_password), ("forget-two-step", forget_two_step), ("block", block), ("unblock", unblock))),
        api("/api/groups", "POST", "admin", add_group, 201),
        api("/api/groups/{group}", "PUT", "admin", rename_group),
        api("/api/groups/{group}", "DELETE", "admin", remove_group),
        api("/api/groups/{group}/members", "PUT", "admin", change_members),
        api("/api/sign-in-services", "GET", "admin", list_services),
        api("/api/sign-in-services/{name}", "GET", "admin", one_service),
        api("/api/sign-in-services/{name}", "PUT", "admin", set_service),
        api("/api/sign-in-services/{name}", "DELETE", "admin", remove_service),
        *(api(f"/api/sign-in-services/{{name}}/{name}", "POST", "admin", work) for name, work in (
            ("test", try_directory), ("find", find_groups), ("look", look_now), ("turn", turn_service))),
        api("/api/tokens", "GET", "viewer", list_tokens),
        api("/api/tokens", "POST", "viewer", new_token, 201),
        api("/api/tokens/{token}", "DELETE", "viewer", revoke_token),
        api("/api/audit", "GET", "admin", audit),
        Route(about_resource + "/agents/{id}/mcp", resource),
        Route(KEYCLOAK_PATH + "/{path:path}", to_keycloak, methods=keycloak.METHODS),
        Route("/agents/{id}/{path:path}", to_agent, methods=["GET", "POST", "PUT", "DELETE"]),
    ])


def add_ollama(settings: ControlSettings, db: Database) -> None:
    """There from the first start, as it needs no key."""
    if not db.row("SELECT 1 AS found FROM providers"):
        db.write("INSERT INTO providers (name, kind, base_url) VALUES ('ollama', 'ollama', ?)", settings.ollama_url)


def only_people(app, subnets):
    """Docker has no rules for single ports, so what comes from the agents' networks is refused here. Agents have a port of their own."""
    async def refuse(scope, receive, send):
        if scope["type"] == "http" and ipaddress.ip_address(scope["client"][0]) in subnets:
            return await JSONResponse({"error": "This port is for people."}, 403, API_HEADERS)(scope, receive, send)
        return await app(scope, receive, send)

    return refuse if subnets else app


async def serve(settings: ControlSettings, driver: Driver | None = None, agent_address=proxy.agent_address,
                sockets: tuple[socket.socket, socket.socket] | None = None, ready=lambda: None) -> None:
    """sockets: for people and for agents, if not at the usual ports of all addresses. ready is called once both answer."""
    db = Database(settings.db_path)
    add_ollama(settings, db)
    agents.Folders(settings.data_dir).clear_incoming()
    driver = driver or LauncherClient(settings.launcher_socket)
    alerts = Alerts(settings, db)
    supervisor = Supervisor(settings, db, driver, alerts=alerts)
    auth = Auth(settings, db)
    first_run = FirstRun(settings, db) if settings.desktop else None
    passwords = Passwords(settings.vault, db, settings.box)
    caretaker = Caretaker(settings.vault, passwords)
    services = Services(passwords, db)
    add_ons = AddOns(passwords, db, settings.public_url)  # one for both ports, as a sign-in is renewed by one at a time
    people = People(settings) if settings.issuer else None
    directories = Directories(db, people, auth, passwords, alerts) if people else None
    collecting, feeds = Connectors(settings, db, driver, Stores(passwords, db, None), services, alerts), Feeds(settings, driver, services)
    limits = httpx.Limits(max_connections=500, max_keepalive_connections=50)
    async with httpx.AsyncClient(limits=limits, trust_env=False) as http:
        options = {"log_level": "warning", "access_log": False, "server_header": False, "proxy_headers": False,
                   "host": "0.0.0.0", "timeout_graceful_shutdown": 5}
        public = uvicorn.Server(uvicorn.Config(
            only_people(create_app(settings, db, driver, auth, supervisor, http, agent_address, alerts=alerts, people=people, connectors=collecting, caretaker=caretaker,
                                   feeds=feeds, first_run=first_run, directories=directories, add_ons=add_ons), settings.agent_subnets), port=PORT, **options))
        internal = uvicorn.Server(uvicorn.Config(
            create_gateway(settings, db, supervisor, http, feeds, add_ons), port=INTERNAL_PORT, **options))
        for server in (public, internal):  # one handler for the two of them, instead of each its own
            server.capture_signals = contextlib.nullcontext

        def leave() -> None:
            public.should_exit = internal.should_exit = True

        async def tell() -> None:
            while not (public.started and internal.started or public.should_exit):
                await asyncio.sleep(0.05)
            if not public.should_exit:
                await run_in_threadpool(ready)

        loop = asyncio.get_running_loop()
        for name in (signal.SIGTERM, signal.SIGINT):
            if sys.platform == "win32":  # whose loop has no handlers of its own
                signal.signal(name, lambda *_: loop.call_soon_threadsafe(leave))
            else:
                loop.add_signal_handler(name, leave)
        caretaker.begin()
        alerts.begin()
        supervisor.begin()
        collecting.begin()
        if directories:
            directories.begin()
        if first_run:
            first_run.begin()
        print(f"The control plane is running at {settings.public_url}", file=sys.stderr, flush=True)
        try:
            await asyncio.gather(*(server.serve([sockets[i]] if sockets else None) for i, server in enumerate((public, internal))), tell())
        finally:
            if first_run:
                first_run.end()
            if directories:
                directories.end()
            collecting.end()
            supervisor.end()
            caretaker.end()
            db.close()


def main() -> int:
    try:
        asyncio.run(serve(load_settings()))
    except (SetupError, sqlite3.Error, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
