"""One agent, defined by one YAML file that can live anywhere.

Relative paths are relative to that file, and keys are read from a .env beside it, so
nothing depends on the current directory.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

from ..config import KEY_VARIABLES, PROVIDERS, Settings, read_env_file

LOOPBACK = ("127.0.0.1", "localhost", "::1")
PROTOCOLS = ("mcp", "rest")

# Every key a file may use, by section.
AGENT_FILE = "agent.yaml"
KEYS = {
    "": ("name", "description", "meta_prompt", "datasources", "agent_workspace", "llm", "server",
         "questions", "ingest"),
    "llm": ("provider", "model", "api_key", "api_key_env", "base_url", "context_tokens",
            "requests_per_minute", "think"),
    "server": ("host", "port", "protocols", "auth_token", "auth_token_env", "tls", "page_edits"),
    "server.tls": ("cert", "key"),
    "questions": ("concurrent", "queue_size"),
    "ingest": ("watch_minutes", "ocr", "summaries", "vision_model", "pause_questions"),
    "datasources": ("name", "path"),
    # The checks file, which is separate.
    "checks": ("every", "at", "healthy", "deteriorating", "tell_users", "keep_runs", "questions"),
    "checks.questions": ("question", "expected", "not_in_documents", "sources"),
    "checks.questions.sources": ("path", "pages"),
}


class ConfigError(ValueError):
    pass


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

    @property
    def checks_path(self) -> Path:
        """Beside the agent file. Several agent files can share a folder, so named after it."""
        return self._beside("checks.yaml")

    @property
    def history_path(self) -> Path:
        """Not in the workspace, which can be deleted and built again."""
        return self._beside("history.db")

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
    if key_variable := _text(llm, "api_key_env"):
        api_key = env.get(key_variable, "")
    else:
        api_key = _text(llm, "api_key") or env.get(KEY_VARIABLES.get(provider, ""), "")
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
    if host not in LOOPBACK and not token:
        raise ConfigError(
            f"server.host {host} can be reached from other machines, so set "
            "server.auth_token_env (or auth_token)"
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

    settings = Settings(
        pdf_dir=sources[0][1],
        sources=sources,
        catalogue_path=workspace / "catalogue.json",
        index_path=str(workspace / "index"),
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
        vision_model=_text(ingest, "vision_model"),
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
        # Everyone on a network shares one token, so there it has to be asked for.
        page_edits=_flag(server, "page_edits", host in LOOPBACK),
    )
