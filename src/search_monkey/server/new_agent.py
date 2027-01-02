"""Creates the folder for a new agent: a sample config, a place for documents and for keys."""

import json
from pathlib import Path

from ..config import EMBEDDING_MODELS, KEY_VARIABLES, KNOWN_RERANK_MODELS
from .agent_config import AGENT_FILE, ConfigError
from .checks import HEADER

DOCUMENTS = "documents"
# Ones that anybody can get; an OpenAI-style server has no usual model.
MODELS = {
    "ollama": "qwen3.5:9b",
    "gemini": "gemini-3.5-flash-lite",
    "openai": "your-model",
    "anthropic": "claude-opus-5-6",
    "cohere": "command-a-plus-05-2026",
}

CONFIG = """\
# One search monkey. Restart it after changing this file.
# Relative paths start from this folder. Every setting is explained in
# https://github.com/amila/search-monkey/blob/main/docs/agents/settings.md

# Shown on the web page and to AI tools. Change it freely; the folder can keep its name.
name: {name}

# What the documents cover. Other AI tools read this to decide when to ask this agent.
description: Answers questions about my documents

# How to answer: tone, format and what to focus on.
meta_prompt: |
  Answer briefly and in plain language.

# The folders to read. Subfolders are included, and the files are never changed.
datasources:
  - {documents}
  # - ~/Documents/reports
  # - {{name: contracts, path: /path/to/contracts}}

# Everything the agent needs to answer is kept here: the search index, the summaries
# and the logs. It is created on the first start.
agent_workspace: workspace

{search}
llm:
  provider: {provider}   # ollama | gemini | openai | anthropic | cohere
  model: {model}
  # base_url: http://127.0.0.1:1234/v1   # for an OpenAI-style server of your own

server:
  # port: 8420              # a fixed address; without it, a free port is picked each time
  protocols: [mcp, rest]

questions:
  # concurrent: 4           # answered at the same time; default 4, or 1 for a model on this machine
  queue_size: 50            # how many more may wait

ingest:
  watch_minutes: 5          # how often to look for new or changed files; 0 turns it off
  summaries: true           # one model call per document, to help pick the right one
  # vision_model: qwen3.5:9b   # an Ollama model that reads scans and charts; slow, once per page
"""

SEARCHES = {
    "words": """\
# How it finds pages. By words suits names, codes, figures and exact terms. By meaning suits
# questions in everyday language, and needs an embedding model. both does the two at once.
search:
  by: words   # words | meaning | both
""",
    "meaning": f"""\
# How it finds pages. By meaning suits questions in everyday language. By words suits names,
# codes, figures and exact terms, and needs no embedding model.
search:
  by: meaning   # words | meaning | both; for words, remove the lines below
  provider: ollama   # ollama | gemini | openai | cohere; it can be another than the one that answers
  model: {EMBEDDING_MODELS["ollama"]}
  chunks: CHUNKS   # passages | sentences | pages | custom: what is compared with a question
  # rerank:                   # a second model that re-sorts the results; without it, nothing is re-sorted
  #   provider: cohere        # cohere, or openai for a server of your own with a path /rerank
  #   model: {KNOWN_RERANK_MODELS["cohere"][0]}
""",
}
SEARCHES["both"] = SEARCHES["meaning"].replace("by: meaning ", "by: both    ")

CHECKS = HEADER + """
every: day
at: "02:00"
only_after_changes: true
healthy: 80
deteriorating: 60
tell_users: when_not_healthy
keep_runs: all

# Write your own in place of these, and take away the first # of each line.
# questions:
#   - question: How many days of annual leave do staff get?
#     expected: 23 days
#     sources: [{path: documents/leave.pdf, pages: [1]}]
#   - question: What is the dental allowance?
#     not_in_documents: true
"""


def _keys(provider: str) -> str:
    lines = ["# API keys for this agent. Keep this file private. Ollama needs none."]
    for name, variable in KEY_VARIABLES.items():
        lines.append(f"{'' if name == provider else '# '}{variable}=")
    return "\n".join(lines) + "\n"


def create_agent(
    name: str, folder: Path | None = None, provider: str = "ollama", documents: Path | None = None,
    search: str = "words", chunks: str = "passages",
) -> Path:
    """Returns the new agent file. Raises ConfigError rather than touch a folder in use."""
    name = name.strip()
    if not name:
        raise ConfigError("The agent's name is empty")
    if folder is None:
        if name in (".", "..") or "/" in name or "\\" in name:
            raise ConfigError(
                f"{name} cannot be used as a folder name; give the agent's name first and "
                "its folder with --folder"
            )
        folder = Path(name)
    folder = folder.expanduser().resolve()
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise ConfigError(f"{folder} already exists and is not empty; choose another with --folder")
    if documents:
        documents = documents.expanduser().resolve()
        if not documents.is_dir():
            raise ConfigError(f"Document folder not found: {documents}")
        if folder.is_relative_to(documents):
            raise ConfigError(
                f"{folder} is inside the document folder {documents}, so the agent would "
                "index its own files; create it somewhere else"
            )
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if not documents:
            (folder / DOCUMENTS).mkdir()
        # JSON text is also YAML text, so any name or path is safe.
        config = CONFIG.format(
            name=json.dumps(name, ensure_ascii=False),
            documents=json.dumps(str(documents), ensure_ascii=False) if documents else DOCUMENTS,
            search=SEARCHES[search].replace("CHUNKS", chunks),
            provider=provider,
            model=MODELS[provider],
        )
        (folder / ".gitignore").write_text(".env\nworkspace/\nhistory.db*\n", encoding="utf-8")
        keys = folder / ".env"
        keys.touch(mode=0o600)
        keys.write_text(_keys(provider), encoding="utf-8")
        (folder / "checks.yaml").write_text(CHECKS, encoding="utf-8")
        path = folder / AGENT_FILE
        path.write_text(config, encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Cannot create {folder}: {exc.strerror or exc}") from exc
    return path
