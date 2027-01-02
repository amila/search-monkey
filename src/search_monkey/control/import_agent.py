"""Moves an agent that ran on its own, from its folder, to a control plane.

It brings the settings, documents, test questions, history, and what a model wrote about the
documents, so that no model has to read them again. The folder is only read. Keys stay where they
are: a provider must be set up in the control plane first.
"""

import http.client
import json
import os
import re
import sqlite3
import sys
import tempfile
import unicodedata
from contextlib import closing
from pathlib import Path
from urllib.parse import quote, urlsplit

from ..config import PROVIDERS
from ..ingest import FIGURES, find_documents
from ..server.agent_config import AgentConfig, ConfigError, load_agent
from ..server.oidc import is_safe

TOKEN = "MONKEY_TOKEN"
TIMEOUT = 300


class ImportProblem(RuntimeError):
    pass


class Plane:
    """The control plane's API. Redirects are not followed, so the token goes nowhere else."""

    def __init__(self, url: str, token: str):
        parts = urlsplit(url.rstrip("/"))
        if not is_safe(url) or parts.path or parts.query:
            raise ImportProblem("Give the control plane's address, like https://monkeys.example.com")
        if not token or not token.isascii() or not token.isprintable():
            raise ImportProblem(f"Set {TOKEN} to an API token with the role operator")
        kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        self._new = lambda: kind(parts.hostname, parts.port, timeout=TIMEOUT)
        self._token = token

    def call(self, method: str, path: str, data: dict | None = None, file: Path | None = None) -> dict:
        headers = {"Authorization": f"Bearer {self._token}"}
        with closing(self._new()) as connection:
            try:
                if file:
                    with file.open("rb") as body:
                        size = os.fstat(body.fileno()).st_size
                        connection.request(method, path, body, headers | {"Content-Length": str(size)})
                else:
                    connection.request(method, path, None if data is None else json.dumps(data), headers)
                reply = connection.getresponse()
                status, text = reply.status, reply.read()
            except (OSError, http.client.HTTPException) as exc:
                raise ImportProblem(f"The control plane did not take it: {exc or type(exc).__name__}") from exc
        try:
            found = json.loads(text)
        except ValueError:
            found = {}
        if not 200 <= status < 300:
            raise ImportProblem(found.get("error") or f"The control plane answered with status {status}")
        return found


def source_names(config: AgentConfig) -> dict[str, str]:
    """The control plane's name for each datasource: small letters, digits and dashes."""
    names: dict[str, str] = {}
    for name, _ in config.settings.sources:
        plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
        new = base = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:40].strip("-") or "documents"
        number = 2
        while new in names.values():
            new, number = f"{base}-{number}", number + 1
        names[name] = new
    return names


def definition(config: AgentConfig, provider: str, names: dict[str, str], folders: dict[str, str],
               embedding_provider: str = "", rerank_provider: str = "") -> dict:
    settings = config.settings
    search = {
        "search": settings.search, "embedding_provider": embedding_provider, "embedding_model": settings.embedding_model,
        "chunks": settings.chunks, "rerank_provider": rerank_provider, "rerank_model": settings.rerank_model,
    } if settings.search != "words" else {"rerank_provider": rerank_provider, "rerank_model": settings.rerank_model}
    usual_context = PROVIDERS[settings.provider][1]
    return {
        "name": config.name[:100],
        "description": config.description,
        "meta_prompt": settings.instructions,
        "datasources": list(names.values()),
        "folders": {names[source]: folder for source, folder in folders.items()},
        "provider": provider,
        "model": settings.model,
        "context_tokens": None if settings.num_ctx == usual_context else settings.num_ctx,
        "requests_per_minute": settings.requests_per_minute or None,
        "think": settings.think,
        "protocols": list(config.protocols),
        "concurrent_questions": config.concurrent_questions,
        "queue_size": config.queue_size,
        "watch_minutes": config.watch_minutes,
        "summaries": config.summaries,
        "vision_model": settings.vision_model,
    } | search


def choose_provider(plane: Plane, kind: str, wanted: str, option: str = "--provider") -> str:
    known = plane.call("GET", "/api/providers")["providers"]
    fitting = [one["name"] for one in known if one["kind"] == kind]
    if wanted:
        if wanted not in fitting:
            raise ImportProblem(f"The control plane has no provider {wanted} of the kind {kind}")
        return wanted
    if len(fitting) != 1:
        which = f"Choose one with {option}: {', '.join(fitting)}" if fitting else (
            "An administrator must add one first, under Model providers")
        raise ImportProblem(f"The control plane has {len(fitting) or 'no'} providers of the kind {kind}. {which}")
    return fitting[0]


def copy_history(source: Path, target: Path) -> None:
    """A whole copy, even while the agent runs."""
    try:
        with closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as old:
            with closing(sqlite3.connect(target)) as new:
                old.backup(new)
                new.execute("PRAGMA journal_mode = DELETE")  # one file, with nothing beside it
    except sqlite3.Error as exc:
        raise ImportProblem(f"Cannot read {source}: {exc}") from exc


def renamed_checks(text: str, names: dict[str, str]) -> str:
    """With the new names in the paths of the pages that answers are on."""
    import yaml

    if all(old == new for old, new in names.items()):
        return text  # with its comments
    data = yaml.safe_load(text)
    for question in (data or {}).get("questions") or []:
        for source in question.get("sources") or []:
            first, slash, rest = str(source.get("path", "")).partition("/")
            if slash and first in names:
                source["path"] = f"{names[first]}/{rest}"
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def state_files(config: AgentConfig, names: dict[str, str], folder: Path) -> dict[str, Path]:
    """What it brings besides documents, by the control plane's name for it."""
    found = {}
    if config.history_path.is_file():
        copy_history(config.history_path, folder / "history.db")
        found["history.db"] = folder / "history.db"
    if config.checks_path.is_file():
        text = renamed_checks(config.checks_path.read_text(encoding="utf-8"), names)
        (folder / "checks.yaml").write_text(text, encoding="utf-8")
        found["checks.yaml"] = folder / "checks.yaml"
    catalogue = config.settings.catalogue_path
    for name, path in (("catalogue.json", catalogue), ("figures.json", catalogue.with_name(FIGURES))):
        if path.is_file():
            found[name] = path
    return found


def bring(config: AgentConfig, plane: Plane, provider: str = "", folders: dict[str, str] | None = None,
          start: bool = False, say=print, embedding_provider: str = "",
          rerank_provider: str = "") -> tuple[str, list[str]]:
    """The new agent's id, and what did not work. With problems, the agent is there but not started."""
    folders = folders or {}
    known = [name for name, _ in config.settings.sources]
    if unknown := sorted(set(folders) - set(known)):
        raise ImportProblem(f"There is no datasource {', '.join(unknown)}; there is {', '.join(known)}")
    if missing := [str(path) for name, path in config.settings.sources if name not in folders and not path.is_dir()]:
        raise ImportProblem(f"Folder not found: {', '.join(missing)}")
    names = source_names(config)
    settings = config.settings
    provider = choose_provider(plane, settings.provider, provider)
    if settings.search != "words":
        if not embedding_provider and settings.embedding_provider == settings.provider:
            embedding_provider = provider
        embedding_provider = choose_provider(
            plane, settings.embedding_provider, embedding_provider, "--embedding-provider")
        rerank_provider = choose_provider(
            plane, settings.rerank_provider, rerank_provider, "--rerank-provider") if settings.rerank_provider else ""
    problems: list[str] = []
    with tempfile.TemporaryDirectory() as place:  # only this user can read it
        brought = state_files(config, names, Path(place))
        made = plane.call("POST", "/api/agents", definition(
            config, provider, names, folders, embedding_provider, rerank_provider))
        agent = f"/api/agents/{made['id']}"
        say(f"Made the agent {made['id']}")
        for name, path in brought.items():
            try:
                plane.call("PUT", f"{agent}/state/{name}", file=path)
                say(f"  {name}")
            except (ImportProblem, OSError) as exc:
                problems.append(f"{name}: {exc}")
        for source, folder in config.settings.sources:
            if source in folders:
                continue
            documents = find_documents(folder)
            for number, (name, path) in enumerate(documents.items(), 1):
                say(f"  {names[source]}: {number} of {len(documents)}, {name}")
                try:
                    plane.call("PUT", f"{agent}/documents/{names[source]}/{quote(name)}", file=path)
                except (ImportProblem, OSError) as exc:
                    problems.append(f"{source}/{name}: {exc}")
    if start and not problems:
        plane.call("POST", f"{agent}/start")
    return made["id"], problems


def run(folder: Path, url: str, provider: str, attached: list[str], start: bool,
        embedding_provider: str = "", rerank_provider: str = "") -> int:
    try:
        folders = dict(item.split("=", 1) for item in attached)
    except ValueError:
        print("error: --server-folder needs DATASOURCE=NAME", file=sys.stderr)
        return 2
    try:
        config = load_agent(folder)
        plane = Plane(url, os.environ.get(TOKEN, ""))
        made, problems = bring(config, plane, provider, folders, start, embedding_provider=embedding_provider,
                              rerank_provider=rerank_provider)
    except (ConfigError, ImportProblem) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"\n{url.rstrip('/')}/#agent/{made}")
    if config.roles:
        print("Who has which role was not brought along. Give access again, on its page.")
    if config.settings.llm_url:
        print("It had a model address of its own (llm.base_url). The provider in the control plane says where that is now.")
    if problems:
        print(f"\n{len(problems)} could not be brought, so the agent was not started:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print("It is started." if start else "Look it over, then start it.")
    return 0
