"""One agent, defined by one YAML file that can live anywhere.

Relative paths are relative to that file, and keys are read from a .env beside it, so
nothing depends on the current directory.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from ..config import (
    CHUNKS, EMBEDDING_MODELS, KEY_VARIABLES, KNOWN_RERANK_MODELS, LANCEDB, PROVIDERS, SEARCHES, Settings, read_env_file,
)

LOOPBACK = ("127.0.0.1", "localhost", "::1")
PROTOCOLS = ("mcp", "rest")

# In the environment, or the .env, of an agent that a control plane runs. See control/.
CONTROL_URL, CONTROL_SECRET, STATE_DIR = "MONKEY_CONTROL_URL", "MONKEY_CONTROL_SECRET", "MONKEY_STATE_DIR"

# Every key a file may use, by section.
AGENT_FILE = "agent.yaml"
KEYS = {
    "": ("name", "description", "meta_prompt", "datasources", "agent_workspace", "search", "llm", "server",
         "questions", "ingest", "roles"),
    "roles": ("datasources", "manage"),
    "llm": ("provider", "model", "api_key", "api_key_env", "base_url", "context_tokens",
            "requests_per_minute", "think"),
    "search": ("by", "provider", "model", "api_key", "api_key_env", "base_url", "chunks", "rerank"),
    "search.rerank": ("provider", "model", "api_key", "api_key_env", "base_url"),
    "server": ("host", "port", "protocols", "auth_token", "auth_token_env", "tls", "page_edits",
               "public_url"),
    "server.tls": ("cert", "key"),
    "questions": ("concurrent", "queue_size"),
    "ingest": ("watch_minutes", "ocr", "summaries", "vision_model", "pause_questions"),
    "datasources": ("name", "path", "remote"),
    # The checks file, which is separate.
    "checks": ("every", "at", "only_after_changes", "healthy", "deteriorating", "tell_users", "keep_runs", "questions"),
    "checks.questions": ("question", "expected", "not_in_documents", "sources", "origin", "skill"),
    "checks.questions.sources": ("path", "pages"),
}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Role:
    datasources: frozenset[str] | None  # None: all of them
    manage: bool = False  # may see and change everything on the web page


@dataclass(frozen=True)
class AgentConfig:
    path: Path
    name: str
    description: str
    workspace: Path  # the index, the catalogue and logs
    settings: Settings
    host: str = "127.0.0.1"
    port: int | None = None  # None: pick a free one
    protocols: tuple[str, ...] = PROTOCOLS
    auth_token: str = field(default="", repr=False)
    tls_cert: Path | None = None
    tls_key: Path | None = None
    concurrent_questions: int = 1  # answered at the same time
    queue_size: int = 50  # waiting beyond those; more are refused
    watch_minutes: float = 5
    summaries: bool = True
    page_edits: bool = True  # whether the web page may change the checks file
    public_url: str = ""  # how browsers reach the agent through a proxy
    roles: dict[str, Role] = field(default_factory=dict)  # empty: everyone may use everything
    state_dir: Path | None = None  # for what the agent writes, if it may not write beside its file
    control_url: str = ""  # the control plane that runs this agent, if one does
    control_secret: str = field(default="", repr=False)

    @property
    def checks_path(self) -> Path:
        """Beside the agent file. Several agent files can share a folder, so named after it."""
        return self._written("checks.yaml")

    @property
    def history_path(self) -> Path:
        """Not in the workspace, which can be deleted and built again."""
        return self._written("history.db")

    @property
    def recipes_path(self) -> Path:
        """The recipes that were added to this agent, one folder each."""
        return self._written("recipes")

    @property
    def access_path(self) -> Path:
        """Who has which role. Needed only with roles."""
        return self._beside("access.yaml")

    def _written(self, name: str) -> Path:
        beside = self._beside(name)
        return self.state_dir / beside.name if self.state_dir else beside

    def _beside(self, name: str) -> Path:
        return self.path.with_name(name if self.path.name == AGENT_FILE else f"{self.path.stem}.{name}")


def _section(value, name: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{name or 'The file'} must be a list of 'key: value' lines")
    if unknown := sorted(str(key) for key in set(value) - set(KEYS[name])):
        where = f" under {name}" if name else ""
        raise ConfigError(f"Unknown key{where}: {', '.join(unknown)}")
    return value


def _text(section: dict, key: str, default: str = "") -> str:
    value = section.get(key)
    if value is None:
        return default
    if not isinstance(value, str):
        raise ConfigError(f"{key} must be text")
    return value.strip()


def _flag(section: dict, key: str, default: bool) -> bool:
    value = section.get(key)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ConfigError(f"{key} must be true or false")
    return value


def _number(section: dict, key: str, default, kind=int, minimum=0):
    value = section.get(key)
    if value is None:
        return default
    allowed = (int, float) if kind is float else (int,)
    if isinstance(value, bool) or not isinstance(value, allowed) or value < minimum:
        raise ConfigError(f"{key} must be a number, {minimum} or more")
    return value


def _resolve(base: Path, text: str) -> Path:
    path = Path(text).expanduser()
    return (path if path.is_absolute() else base / path).resolve()


def _sources(raw, base: Path) -> tuple[tuple[str, Path], ...]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError("datasources must be a list of at least one folder")
    sources: dict[str, Path] = {}
    for item in raw:
        if isinstance(item, str):
            item = {"path": item}
        item = _section(item, "datasources")
        if not (text := _text(item, "path")):
            raise ConfigError("Every datasource needs a path")
        folder = _resolve(base, text)
        name = _text(item, "name", folder.name)
        if not name or "/" in name:
            raise ConfigError(f"Datasource name is empty or has a '/': {name!r}")
        if name.lower() in (other.lower() for other in sources):
            raise ConfigError(f"Two datasources are called {name!r}; give one a 'name'")
        sources[name] = folder
    return tuple(sources.items())


def _remote(raw: list, sources: tuple[tuple[str, Path], ...], control_url: str) -> frozenset[str]:
    """The names of the sources that a control plane fetches."""
    found = frozenset(
        name for (name, _), item in zip(sources, raw) if isinstance(item, dict) and _flag(item, "remote", False))
    if found and not control_url:
        raise ConfigError("datasources: remote is only for agents that a control plane runs")
    return found


def _roles(raw, sources: tuple[tuple[str, Path], ...]) -> dict[str, Role]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not raw:
        raise ConfigError("roles must have at least one role; to let everyone use everything, remove it")
    known = [name for name, _ in sources]
    roles = {}
    for name, given in raw.items():
        if not isinstance(name, str) or not name.strip():
            raise ConfigError(f"The role name {name!r} must be text; put it in quotes")
        given = _section(given, "roles")
        names, manage = given.get("datasources"), _flag(given, "manage", False)
        if names == "all":
            roles[name] = Role(None, manage)
            continue
        if not isinstance(names, list) or not names:
            raise ConfigError(f"roles.{name}.datasources must be all, or a list of datasource names")
        if unknown := [str(item) for item in names if item not in known]:
            raise ConfigError(
                f"roles.{name}: there is no datasource {', '.join(unknown)}; there is {', '.join(known)}"
            )
        if manage:
            raise ConfigError(
                f"roles.{name}: manage needs datasources: all, since checks, files and other "
                "people's questions can show what is in any of them"
            )
        roles[name] = Role(frozenset(names))
    for name, folder in sources:
        for other, inside in sources:
            if name != other and inside.is_relative_to(folder):
                raise ConfigError(
                    f"The datasource {other} is inside {name}, so whoever may use {name} could read "
                    "it. With roles, no datasource may be inside another"
                )
    return roles


def _key(section: dict, provider: str, env: dict[str, str]) -> str:
    if variable := _text(section, "api_key_env"):
        return env.get(variable, "")
    return _text(section, "api_key") or env.get(KEY_VARIABLES.get(provider, ""), "")


def _search(raw, llm: dict, llm_provider: str, llm_key: str, env: dict[str, str]) -> dict:
    """The settings of the search, by their names in Settings."""
    section = _section(raw, "search")
    by = _text(section, "by", "words").lower()
    if by not in SEARCHES:
        raise ConfigError(f"search.by must be one of: {', '.join(SEARCHES)}")
    if by == "words":
        if set(section) - {"by", "rerank"}:
            raise ConfigError("search: provider, model and chunks are only for by: meaning or both")
        return _rerank(section.get("rerank"), env)
    chunks = _text(section, "chunks", "passages").lower()
    if chunks not in CHUNKS:
        raise ConfigError(f"search.chunks must be one of: {', '.join(CHUNKS)}")
    provider = _text(section, "provider", "ollama").lower()
    if provider not in EMBEDDING_MODELS:
        raise ConfigError(
            f"search.provider must be one of: {', '.join(EMBEDDING_MODELS)}. It can be another than llm.provider")
    url, key = _text(section, "base_url"), _key(section, provider, env)
    if provider == llm_provider and not url:  # the same server, unless another is named
        url, key = _text(llm, "base_url"), key or llm_key
    return {
        "search": by, "embedding_provider": provider, "embedding_url": url, "embedding_key": key,
        "embedding_model": _text(section, "model") or EMBEDDING_MODELS[provider], "chunks": chunks,
        **_rerank(section.get("rerank"), env),
    }


def _rerank(raw, env: dict[str, str]) -> dict:
    section = _section(raw, "search.rerank")
    if not section:
        return {}
    provider = _text(section, "provider").lower()
    if provider not in KNOWN_RERANK_MODELS:
        raise ConfigError(f"search.rerank.provider must be one of: {', '.join(KNOWN_RERANK_MODELS)}")
    model = _text(section, "model") or next(iter(KNOWN_RERANK_MODELS[provider]), "")
    if not model:
        raise ConfigError(f"search.rerank.model is required for the {provider} provider")
    url = _text(section, "base_url")
    if provider == "openai" and not url:
        raise ConfigError("search.rerank.base_url is required for openai, as OpenAI itself has no reranking models")
    return {
        "rerank_provider": provider, "rerank_model": model, "rerank_url": url, "rerank_key": _key(section, provider, env),
    }


def _public_url(server: dict) -> str:
    url = _text(server, "public_url").rstrip("/").lower()
    if not url:
        return ""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or url != f"{parts.scheme}://{parts.netloc}":
        raise ConfigError("server.public_url must be like https://agent.example.com, with nothing after it")
    return url


def load_agent(path: Path | str) -> AgentConfig:
    import yaml  # part of the 'serve' extra

    path = Path(path).expanduser().resolve()
    if path.is_dir():
        path /= AGENT_FILE
        if not path.is_file():
            raise ConfigError(
                f"There is no {AGENT_FILE} in {path.parent}. "
                "To create an agent, run: search-monkey new NAME"
            )
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"Cannot read {path}: {exc.strerror}") from exc
    except yaml.YAMLError as exc:
        # The full message quotes the file, which may hold a key.
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark else ""
        raise ConfigError(f"{path} is not valid YAML{where}") from None
    if isinstance(data, dict) and "ingested" in data:  # its name in earlier versions
        if "agent_workspace" in data:
            raise ConfigError("ingested is the old name of agent_workspace; keep only agent_workspace")
        data["agent_workspace"] = data.pop("ingested")
    data = _section(data, "")
    base = path.parent
    env = read_env_file(base / ".env") | dict(os.environ)
    control_url, control_secret = env.get(CONTROL_URL, "").rstrip("/"), env.get(CONTROL_SECRET, "")
    if control_url and not control_secret:
        raise ConfigError(f"{CONTROL_URL} is set, so {CONTROL_SECRET} must be too")

    name = _text(data, "name", path.stem)
    sources = _sources(data.get("datasources"), base)
    if not (workspace_text := _text(data, "agent_workspace")):
        raise ConfigError("agent_workspace (the folder where the agent keeps its files) is required")
    workspace = _resolve(base, workspace_text)
    for _, folder in sources:
        if workspace.is_relative_to(folder) or folder.is_relative_to(workspace):
            raise ConfigError(
                f"agent_workspace ({workspace}) and a datasource ({folder}) must not contain each "
                "other, or the agent would index its own output"
            )

    llm = _section(data.get("llm"), "llm")
    provider = _text(llm, "provider", "ollama").lower()
    if provider not in PROVIDERS:
        raise ConfigError(f"llm.provider must be one of: {', '.join(PROVIDERS)}")
    model, context_tokens, max_read_chars = PROVIDERS[provider]
    model = _text(llm, "model", model)
    if not model:
        raise ConfigError(f"llm.model is required for the {provider} provider")
    base_url = _text(llm, "base_url")
    api_key = _key(llm, provider, env)
    rpm = _number(llm, "requests_per_minute", None)

    server = _section(data.get("server"), "server")
    host = _text(server, "host", "127.0.0.1").strip("[]")
    port = _number(server, "port", None, minimum=1)
    if port is not None and port > 65535:
        raise ConfigError("server.port must be 65535 or less")
    protocols = server.get("protocols", list(PROTOCOLS))
    if not isinstance(protocols, list) or not protocols or set(map(str, protocols)) - set(PROTOCOLS):
        raise ConfigError("server.protocols must list mcp, rest or both")
    if token_variable := _text(server, "auth_token_env"):
        token = env.get(token_variable, "")
        if not token:
            raise ConfigError(f"{token_variable} (server.auth_token_env) is not set")
    else:
        token = _text(server, "auth_token")
    if not token.isascii():
        raise ConfigError("The access token must be plain ASCII")
    roles = _roles(data.get("roles"), sources)
    if roles and token:
        raise ConfigError(
            "Remove server.auth_token or auth_token_env: a token that everyone shares does not say "
            "who is asking. With roles, access.yaml says how people sign in"
        )
    if host not in LOOPBACK and not token and not roles:
        raise ConfigError(
            f"server.host {host} can be reached from other machines, so set "
            "server.auth_token_env (or auth_token), or roles"
        )
    tls = _section(server.get("tls"), "server.tls")
    cert = key = None
    if tls:
        if not (_text(tls, "cert") and _text(tls, "key")):
            raise ConfigError("server.tls needs both cert and key")
        cert, key = _resolve(base, _text(tls, "cert")), _resolve(base, _text(tls, "key"))
        for file in (cert, key):
            if not file.is_file():
                raise ConfigError(f"TLS file not found: {file}")

    ingest = _section(data.get("ingest"), "ingest")
    if _flag(ingest, "ocr", False):
        raise ConfigError(
            "ingest.ocr is not available; to read scanned pages, replace it with "
            "vision_model: qwen3.5:9b"
        )
    _flag(ingest, "pause_questions", False)  # from earlier versions; no longer needed
    on_this_machine = any(name in base_url for name in ("127.0.0.1", "localhost", "[::1]"))
    local_model = provider == "ollama" and (not base_url or on_this_machine)
    questions = _section(data.get("questions"), "questions")
    # Questions to a model on this machine would only slow each other down.
    concurrent = 1 if local_model or on_this_machine else 4

    search = _search(data.get("search"), llm, provider, api_key, env)

    settings = Settings(
        pdf_dir=sources[0][1],
        sources=sources,
        catalogue_path=workspace / "catalogue.json",
        index_path=f"{LANCEDB}{workspace / 'lancedb'}" if search.get("search") == "meaning" else str(workspace / "index"),
        log_path=workspace / "logs" / "questions.jsonl",
        data_dir=workspace,
        provider=provider,
        model=model,
        api_key=api_key,
        requests_per_minute=rpm or 0,
        gemini_rpm=Settings.gemini_rpm if rpm is None else rpm,
        llm_url=base_url,
        num_ctx=_number(llm, "context_tokens", context_tokens, minimum=4096),
        max_read_chars=max_read_chars,
        think=_flag(llm, "think", False),
        instructions=_text(data, "meta_prompt"),
        about=_text(data, "description"),
        vision_model=_text(ingest, "vision_model"),
        gateway=f"{control_url}/llm" if control_url else "",
        gateway_secret=control_secret if control_url else "",
        documents_url=f"{control_url}/documents" if control_url else "",
        add_ons_url=f"{control_url}/add-ons" if control_url else "",
        remote=_remote(data["datasources"], sources, control_url),
        **search,
    )
    return AgentConfig(
        path=path,
        name=name,
        description=_text(data, "description"),
        workspace=workspace,
        settings=settings,
        host=host,
        port=port,
        protocols=tuple(p for p in PROTOCOLS if p in protocols),
        auth_token=token,
        tls_cert=cert,
        tls_key=key,
        concurrent_questions=_number(questions, "concurrent", concurrent, minimum=1),
        queue_size=_number(questions, "queue_size", 50),
        watch_minutes=_number(ingest, "watch_minutes", 5, kind=float),
        summaries=_flag(ingest, "summaries", True),
        # Everyone on a network shares one token, so there it has to be asked for. With roles,
        # only those who manage the agent get that far.
        page_edits=_flag(server, "page_edits", host in LOOPBACK or bool(roles)),
        public_url=_public_url(server),
        roles=roles,
        state_dir=Path(env[STATE_DIR]) if env.get(STATE_DIR) else None,
        control_url=control_url,
        control_secret=control_secret,
    )
