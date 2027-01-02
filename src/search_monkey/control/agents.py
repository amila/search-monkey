"""What an agent is: its definition, and the files made from it for its container to read.

The files are written by the control plane and mounted read-only. The agent's own state folder could
hold traps, such as links. It is only filled before the first start, and only copied, without
following links, while the agent does not run.
"""

import json
import os
import re
import secrets
import shutil
import tempfile
import unicodedata
from pathlib import Path
from urllib.parse import quote

import yaml

from .add_ons import KNOWN as KNOWN_ADD_ONS
from ..config import CHUNKS, KNOWN_ANSWER_MODELS, KNOWN_EMBEDDING_MODELS, KNOWN_RERANK_MODELS, PROVIDERS, SEARCHES
from ..extract import KINDS, READERS
from ..server.agent_config import CONTROL_SECRET, ConfigError, load_agent
from ..server import access
from .groups import as_typed, to_keycloak
from .launcher import AGENT_PORT, CPUS, MEMORY_MB
from .settings import is_agent_id

USER_HEADER, GROUPS_HEADER = "X-Monkey-User", "X-Monkey-Groups"
MANAGERS = "managers"  # the agent's role for operators and administrators, as far as proxy.py lets them have it
MOUNT = "/agent"
MAX_TEXT = 20_000
KEEP_FREE = 1024**3  # bytes that uploads leave on the disk

DEFAULTS = {
    "name": "",
    "description": "",
    "meta_prompt": "",
    "datasources": ["documents"],
    "folders": {},  # by datasource: the server folder, bucket, share, service or connector it is, instead of uploaded documents
    "search": "words",  # or "meaning", with the five below
    "embedding_provider": "ollama",
    "embedding_model": "",
    "chunks": "passages",
    "rerank_provider": "",  # empty: what is found is not re-sorted
    "rerank_model": "",
    "provider": "ollama",
    "model": "",
    "context_tokens": None,
    "requests_per_minute": None,
    "think": False,
    "protocols": ["mcp", "rest"],
    "concurrent_questions": None,
    "queue_size": 50,
    "watch_minutes": 5,
    "summaries": True,
    "vision_model": "",
    "access": {},  # by group: the datasources that its members may ask about
    "people": {},  # by user name: the same, for single people and programs
    "memory_mb": 1024,
    "cpus": 2,
    "daily_tokens": None,  # the most that its model may read and write in a day; None: no limit
    "add_ons": [],  # services that it may look things up in; see add_ons.py
}
LIVE = ("access", "people", "daily_tokens", "add_ons")  # these apply at once, and all others at the next restart


class BadDefinition(ValueError):
    pass


def new_id(name: str) -> str:
    """Readable, and never used again, so that an old token or link cannot reach a new agent."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30].strip("-")
    return f"{slug or 'agent'}-{secrets.token_hex(3)}"


def answer_models(provider: dict) -> list[str]:
    """Those that people may choose to write the answers, the usual one first."""
    kept = provider["answer_models"]
    return json.loads(kept) if kept else list(KNOWN_ANSWER_MODELS.get(provider["kind"], ()))


def embedding_models(provider: dict) -> list[str]:
    """The same, for search by meaning."""
    kept = provider["embedding_models"]
    return json.loads(kept) if kept else list(KNOWN_EMBEDDING_MODELS.get(provider["kind"], ()))


def rerank_models(provider: dict) -> list[str]:
    """The same, for re-sorting what was found."""
    kept = provider["rerank_models"]
    return json.loads(kept) if kept else list(KNOWN_RERANK_MODELS.get(provider["kind"], ()))


def check(given: dict, providers: dict[str, dict], folders=()) -> dict:
    """The whole definition, defaults and all. Raises BadDefinition."""
    if unknown := sorted(set(given) - set(DEFAULTS)):
        raise BadDefinition(f"Unknown setting: {', '.join(unknown)}")
    found = DEFAULTS | given

    def need(good: bool, message: str) -> None:
        if not good:
            raise BadDefinition(message)

    for name in ("name", "description", "meta_prompt", "provider", "model", "vision_model", "search",
                 "embedding_provider", "embedding_model", "chunks", "rerank_provider", "rerank_model"):
        need(isinstance(found[name], str) and len(found[name]) <= MAX_TEXT, f"{name} must be text")
    found["name"] = found["name"].strip()
    need(0 < len(found["name"]) <= 100, "The monkey needs a name of up to 100 characters")
    need(found["provider"] in providers, f"There is no provider called {found['provider']}")
    need(providers[found["provider"]]["kind"] in PROVIDERS,
         f"{found['provider']} has no models that answer. Choose another provider for the answers")
    if not found["model"].strip():  # kept by name, so that a change of the list never changes the model of an agent
        offered = answer_models(providers[found["provider"]])
        need(bool(offered), f"Name a model. {found['provider']} has none in its list yet. "
                            "An administrator can add some under Model providers")
        found["model"] = offered[0]
    # Another name is good too: an agent that moves in brings its own, and the list then shows it.

    need(found["search"] in SEARCHES, f"search must be one of: {', '.join(SEARCHES)}")
    need(found["chunks"] in CHUNKS, f"chunks must be one of: {', '.join(CHUNKS)}")
    if found["search"] != "words":
        embedding = found["embedding_provider"]
        need(embedding in providers, f"There is no provider called {embedding}, which search by meaning needs")
        offered = embedding_models(providers[embedding])
        need(bool(offered), f"{embedding} has no models for search by meaning. Choose another provider for it")
        # Kept by name, so that a change of the list never changes the model of an agent.
        found["embedding_model"] = found["embedding_model"].strip() or offered[0]
        need(found["embedding_model"] in offered,
             f"{embedding} does not offer the embedding model {found['embedding_model']}, only: {', '.join(offered)}. "
             "An administrator can add it under Model providers")
    if sorter := found["rerank_provider"]:
        need(sorter in providers, f"There is no provider called {sorter}, which should re-sort the results")
        offered = rerank_models(providers[sorter])
        need(bool(offered), f"{sorter} has no models that re-sort results. Choose another provider for it")
        found["rerank_model"] = found["rerank_model"].strip() or offered[0]
        need(found["rerank_model"] in offered,
             f"{sorter} does not offer the reranking model {found['rerank_model']}, only: {', '.join(offered)}. "
             "An administrator can add it under Model providers")

    sources = found["datasources"]
    need(isinstance(sources, list) and 0 < len(sources) <= 50, "datasources must be a list of names")
    for source in sources:
        need(is_agent_id(source), "Use small letters, digits and dashes in a datasource's name")
    need(len(set(sources)) == len(sources), "Two datasources have the same name")

    attached = found["folders"]
    need(isinstance(attached, dict) and all(isinstance(name, str) for name in attached.values()),
         "folders must give a server folder for each datasource that is one")
    for source, name in attached.items():
        need(source in sources, f"folders names {source}, which is not a datasource of this monkey")
        need(name in folders, f"There is no server folder, bucket, share, service or connector called {name}")

    for setting, kind in (("access", "group"), ("people", "person")):
        rules = found[setting]
        need(isinstance(rules, dict) and len(rules) <= 200, f"{setting} must give the datasources for each {kind}")
        if setting == "access":
            plain: dict = {}
            for who, allowed in rules.items():
                name = as_typed(who)
                need(name not in plain, f"The group {name} is there twice")  # as HR and /HR: which one counts?
                plain[name] = allowed
            rules = found[setting] = plain
        for who, allowed in rules.items():
            need(0 < len(who) <= 200 and who == who.strip() and who.isprintable(), f"A {kind} in {setting} has no usable name")
            need(
                isinstance(allowed, list) and bool(allowed) and all(name in sources for name in allowed),
                f"{setting} for {who} must list some of the monkey's datasources",
            )
    memory, cpus = found["memory_mb"], found["cpus"]
    need(type(memory) is int and MEMORY_MB[0] <= memory <= MEMORY_MB[1],
         f"memory_mb must be a whole number from {MEMORY_MB[0]} to {MEMORY_MB[1]}")
    need(type(cpus) in (int, float) and CPUS[0] <= cpus <= CPUS[1],
         f"cpus must be from {CPUS[0]:g} to {CPUS[1]:g}")

    limit = found["daily_tokens"]
    need(limit is None or type(limit) is int and 0 < limit < 10**12, "daily_tokens must be a whole number above 0")

    chosen = found["add_ons"]
    need(isinstance(chosen, list) and all(isinstance(name, str) for name in chosen) and len(set(chosen)) == len(chosen),
         "add_ons must be a list of names")
    for name in chosen:  # also one that is off now, so that a monkey can be changed after an administrator turned it off
        need(name in KNOWN_ADD_ONS, f"There is no add-on called {name}")

    # The agent has the last word on its own settings.
    with tempfile.TemporaryDirectory() as folder:
        write_files(Path(folder), found, providers, "x" * 43)
        try:
            config = load_agent(Path(folder))
            access.Access(config, access.Audit(Path(folder) / "log"))
        except ConfigError as exc:
            raise BadDefinition(str(exc).replace(f"{folder}/", "")) from None
    return found


def providers_of(definition: dict) -> list[str]:
    """Those that it cannot work without."""
    by_meaning = definition["search"] != "words"
    return [definition["provider"], *(name for name in (
        definition["embedding_provider"] if by_meaning else "", definition["rerank_provider"]) if name)]


def _search_yaml(definition: dict, providers: dict[str, dict]) -> dict:
    """Nothing for plain search by words, which agents of earlier versions do too, without knowing the setting."""
    if definition["search"] == "words" and not definition["rerank_provider"]:
        return {}
    search = {"by": definition["search"]}
    if definition["search"] != "words":
        search |= {"provider": providers[definition["embedding_provider"]]["kind"],
                   "model": definition["embedding_model"], "chunks": definition["chunks"]}
    if sorter := definition["rerank_provider"]:  # left out otherwise, as earlier versions do not know it
        search["rerank"] = {"provider": providers[sorter]["kind"], "model": definition["rerank_model"],
                            "base_url": providers[sorter]["base_url"]}  # only told; the calls go to the gateway
    return {"search": search}


def _agent_yaml(definition: dict, providers: dict[str, dict], fetched=()) -> dict:
    provider = providers[definition["provider"]]
    llm = {"provider": provider["kind"], "think": definition["think"]}
    llm["model"] = definition["model"].strip() or PROVIDERS[provider["kind"]][0]
    if provider["base_url"] and provider["kind"] != "ollama":
        llm["base_url"] = provider["base_url"]  # only told; the calls go to the gateway
    for name in ("context_tokens", "requests_per_minute"):
        if definition[name] is not None:
            llm[name] = definition[name]
    questions = {"queue_size": definition["queue_size"]}
    if definition["concurrent_questions"] is not None:
        questions["concurrent"] = definition["concurrent_questions"]
    roles = {MANAGERS: {"datasources": "all", "manage": True}}
    # A role for each datasource, so that a change in who has them needs no restart.
    roles |= {f"reads-{name}": {"datasources": [name]} for name in definition["datasources"]}
    return {
        "name": definition["name"],
        "description": definition["description"],
        "meta_prompt": definition["meta_prompt"],
        "datasources": [
            {"name": name, "path": f"{MOUNT}/documents/{name}"} | ({"remote": True} if name in fetched else {})
            for name in definition["datasources"]
        ],
        "agent_workspace": f"{MOUNT}/state/workspace",
        **_search_yaml(definition, providers),
        "llm": llm,
        "server": {
            "host": "0.0.0.0", "port": AGENT_PORT, "protocols": definition["protocols"], "page_edits": True,
        },
        "questions": questions,
        "ingest": {
            "watch_minutes": definition["watch_minutes"],
            "summaries": definition["summaries"],
            "vision_model": definition["vision_model"],
        },
        "roles": roles,
    }


def group_names(manager: bool, groups, people=()) -> str:
    """As sent to the agent. A group called 'managers' cannot pass for the role, nor for a person.

    Groups keep Keycloak's slash here, since agents that were started by an earlier version know them that way."""
    return ",".join(["role:managers"] if manager else [
        f"{kind}:{quote(name, safe='')}"
        for kind, names in (("group", map(to_keycloak, groups)), ("person", people)) for name in sorted(names)
    ])


def may_ask(definition: dict, user: str, groups) -> set[str]:
    """The datasources that this person was given, by name or through a group. A role gives none."""
    given = [sources for group, sources in definition["access"].items() if group in groups]
    return set().union(*given, definition["people"].get(user, ()))


def access_for(definition: dict, sources) -> dict:
    """Who may ask, for only these datasources. Those left without any go."""
    return {
        setting: {
            who: kept for who, allowed in definition[setting].items()
            if (kept := [source for source in allowed if source in sources])
        }
        for setting in ("access", "people")
    }


def _access_yaml(definition: dict) -> dict:
    by_source = {
        source: [
            *(group_names(False, [group]) for group, allowed in definition["access"].items() if source in allowed),
            *(group_names(False, (), [user]) for user, allowed in definition["people"].items() if source in allowed),
        ]
        for source in definition["datasources"]
    }
    return {
        "providers": {
            "control": {
                "type": "header", "secret_env": CONTROL_SECRET, "user": USER_HEADER, "groups": GROUPS_HEADER,
            }
        },
        "bindings": [{"role": MANAGERS, "provider": "control", "groups": [group_names(True, ())]}] + [
            {"role": f"reads-{source}", "provider": "control", "groups": names}
            for source, names in by_source.items() if names
        ],
    }


def _write(path: Path, text: str) -> None:
    """Whole or not at all, since the agent may be reading it."""
    new = path.with_name(f"{path.name}.new")
    new.unlink(missing_ok=True)
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
        file.write(text)
    new.replace(path)


def _yaml(data: dict) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def write_access(config_dir: Path, definition: dict) -> None:
    _write(config_dir / "access.yaml", _yaml(_access_yaml(definition)))


def write_files(config_dir: Path, definition: dict, providers: dict[str, dict], secret: str, fetched=()) -> None:
    """fetched: the datasources whose files the control plane gives out one by one."""
    _write(config_dir / ".env", f"{CONTROL_SECRET}={secret}\n")
    write_access(config_dir, definition)
    _write(config_dir / "agent.yaml", _yaml(_agent_yaml(definition, providers, fetched)))


def settle_here(folder: Path, host: str, port: int, attached: dict[str, str] | None = None) -> None:
    """For an agent that is no container: where its folders really are, and where it listens."""
    path = folder / "config" / "agent.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for source in data["datasources"]:
        source["path"] = (attached or {}).get(source["name"]) or str(folder / "documents" / source["name"])
    data["agent_workspace"] = str(folder / "state" / "workspace")
    data["server"] |= {"host": host, "port": port}
    _write(path, _yaml(data))


def document_name(given: str) -> str:
    """As the file is called here, with the folders it is in. Raises ValueError for one that an agent
    would not read."""
    parts = unicodedata.normalize("NFC", given).strip().split("/")
    if len(parts) > 10:
        raise ValueError("The file is in too many folders")
    for part in parts:
        if "\\" in part or part != part.strip() or not part.isprintable() or not 0 < len(part.encode()) <= 200:
            raise ValueError("The file and its folders need plain names of up to 200 characters")
        if part.startswith((".", "~$")):
            raise ValueError("Files with such a name are hidden, and monkeys leave them out. Rename it")
    name = "/".join(parts)
    if Path(name).suffix.lower() not in READERS:
        raise ValueError(f"Monkeys read only these kinds of file: {KINDS}")
    return name


# What an agent can bring from elsewhere: its checks, their history, and the model's work on its documents.
STATE_FILES = {
    "checks.yaml": "checks.yaml", "history.db": "history.db",
    "catalogue.json": "workspace/catalogue.json", "figures.json": "workspace/figures.json",
}


def _copy(source: Path, target: Path) -> None:
    """Folders and plain files only, so that nothing leads elsewhere or never ends."""
    target.mkdir()
    with os.scandir(source) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                _copy(Path(entry.path), target / entry.name)
            elif entry.is_file(follow_symlinks=False):
                if shutil.disk_usage(target).free - entry.stat(follow_symlinks=False).st_size < KEEP_FREE:
                    raise OSError("there is no room for a copy of what it wrote")
                shutil.copy2(entry.path, target / entry.name, follow_symlinks=False)


class Folders:
    """agents/<id>/config, documents and state, which are mounted one by one.

    incoming is mounted nowhere: uploads wait there until they are whole.
    """

    def __init__(self, data_dir: Path):
        self._root = data_dir / "agents"

    def _of(self, agent_id: str) -> Path:
        if not is_agent_id(agent_id):
            raise ValueError("not an agent id")
        return self._root / agent_id

    def prepare(self, agent_id: str, definition: dict, providers: dict[str, dict], secret: str, fetched=()) -> None:
        folder = self._of(agent_id)
        for part in ("config", "state", *(f"documents/{name}" for name in definition["datasources"])):
            (folder / part).mkdir(parents=True, exist_ok=True)
        write_files(folder / "config", definition, providers, secret, fetched)

    def change_access(self, agent_id: str, definition: dict) -> None:
        """For an agent that has been launched; it notices by itself."""
        config = self._of(agent_id) / "config"
        if (config / "agent.yaml").is_file():
            write_access(config, definition)

    # --- uploaded documents, which agents can read and not change

    def documents(self, agent_id: str, source: str) -> list[dict]:
        found, root = [], self._documents(agent_id, source)
        for folder, _, names in os.walk(root):  # nothing, if nothing was uploaded yet
            for name in names:
                path = Path(folder, name)
                try:
                    about = path.lstat()
                except FileNotFoundError:
                    continue  # deleted meanwhile
                found.append({"name": path.relative_to(root).as_posix(), "size": about.st_size,
                              "changed_at": about.st_mtime})
        return sorted(found, key=lambda file: file["name"].lower())

    def _documents(self, agent_id: str, source: str) -> Path:
        if not is_agent_id(source):
            raise ValueError("not a datasource")
        return self._of(agent_id) / "documents" / source

    def incoming(self, agent_id: str) -> Path:
        """An empty place for one upload."""
        folder = self._of(agent_id) / "incoming"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / secrets.token_hex(8)

    def has_room(self) -> bool:
        return shutil.disk_usage(self._root.parent).free > KEEP_FREE

    def keep(self, upload: Path, agent_id: str, source: str, name: str, replace: bool) -> None:
        """Raises FileExistsError, unless an earlier document of that name is to be replaced."""
        target = self._documents(agent_id, source) / name
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_dir():
                raise NotADirectoryError
        except (FileExistsError, NotADirectoryError):
            raise ValueError("A document and a folder cannot have the same name") from None
        if replace:
            upload.replace(target)
        else:
            os.link(upload, target)  # unlike a rename, it fails if the name is taken
            upload.unlink()

    def remove_document(self, agent_id: str, source: str, name: str) -> bool:
        root = self._documents(agent_id, source)
        path = root / document_name(name)
        try:
            path.unlink()
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError, PermissionError):
            return False
        for folder in path.parents:
            if folder == root or any(folder.iterdir()):
                break
            folder.rmdir()
        return True

    # --- the agent's own state

    def give_state(self, agent_id: str, name: str, upload: Path) -> None:
        target = self._of(agent_id) / "state" / STATE_FILES[name]
        target.parent.mkdir(parents=True, exist_ok=True)
        upload.replace(target)

    def keep_state(self, agent_id: str) -> None:
        """A copy from before a new version of search-monkey, unless there is one already."""
        folder = self._of(agent_id)
        if not (folder / "state-before").exists() and (folder / "state").exists():
            shutil.rmtree(folder / "state-copy", ignore_errors=True)
            _copy(folder / "state", folder / "state-copy")
            (folder / "state-copy").rename(folder / "state-before")

    def put_state_back(self, agent_id: str) -> None:
        folder = self._of(agent_id)
        if (folder / "state-before").exists():
            shutil.rmtree(folder / "state", ignore_errors=True)
            (folder / "state-before").rename(folder / "state")

    def forget_state(self, agent_id: str) -> None:
        shutil.rmtree(self._of(agent_id) / "state-before", ignore_errors=True)

    def clear_incoming(self) -> None:
        """What was cut short when the control plane last ended."""
        for folder in self._root.glob("*/incoming"):
            shutil.rmtree(folder, ignore_errors=True)

    def delete(self, agent_id: str) -> None:
        folder = self._of(agent_id)
        if folder.exists():
            shutil.rmtree(folder)  # it does not follow links that the agent may have made
