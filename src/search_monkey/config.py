"""Paths and limits. Everything is relative to SEARCH_MONKEY_HOME (default: current directory)."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from .chunks import Recipe

MEMORY_INDEX = ":memory:"
LANCEDB = "lancedb:"  # and a folder: what an agent that searches by meaning has in place of a Tantivy index

# Per provider: default model, context budget in tokens, largest read_pages result.
PROVIDERS = {
    "ollama": ("qwen3.5:9b", 32768, 18000),
    "gemini": ("gemini-3.8-flash", 200000, 40000),
    "openai": ("", 128000, 40000),  # no default: the model depends on the server
    "anthropic": ("claude-opus-5-6", 200000, 40000),
    "cohere": ("command-a-plus-05-2026", 128000, 40000),
}
# The answering models that people may choose, until an administrator changes the list of a provider. For a server that
# speaks OpenAI's language, only its administrator knows them.
KNOWN_ANSWER_MODELS = {kind: (model,) if model else () for kind, (model, _, _) in PROVIDERS.items()}
KNOWN_ANSWER_MODELS["gemini"] += ("gemini-3.5-flash-lite",)
# How an agent finds pages: by the words on them, or by what they mean.
SEARCHES = ("words", "meaning", "both")  # both: by words and by meaning
# For search by meaning: what each vector stands for. chunks.py cuts them, custom ones by a recipe that
# server/designer.py makes for the documents.
CHUNKS = ("passages", "sentences", "pages", "custom")
# The embedding models of each provider that has any, the usual one first. Anthropic offers none. The control plane
# lets people choose from these until an administrator changes the list of a provider. All take at least 2,048
# tokens, which whole pages need.
KNOWN_EMBEDDING_MODELS = {
    "ollama": ("embeddinggemma", "embeddinggemma-2", "qwen3-embedding:0.6b", "bge-m3", "nomic-embed-text"),
    "gemini": ("gemini-embedding-2", "gemini-embedding-001"),
    "openai": ("text-embedding-3-small", "text-embedding-3-large"),
    "cohere": ("embed-v5.0-fast", "embed-v5.0-pro", "embed-v4.0"),  # those of v3 read only 512 tokens
}
EMBEDDING_MODELS = {kind: names[0] for kind, names in KNOWN_EMBEDDING_MODELS.items()}
# Who can re-sort what a search found, and with which models. "openai" is any server with a path /rerank, such
# as vLLM, llama.cpp or OpenRouter; what it has depends on the server. OpenAI itself, Gemini, Anthropic and Ollama have none.
KNOWN_RERANK_MODELS = {
    "cohere": ("rerank-v5.0-fast", "rerank-v5.0-pro", "rerank-v4.0-fast", "rerank-v4.0-pro", "rerank-v3.5"),
    "openai": (),
}
# Where each hosted provider's key is looked for.
KEY_VARIABLES = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "cohere": "COHERE_API_KEY",
}


@dataclass(frozen=True)
class Finding:
    """How a search gives its results. Nobody sets these: server/tuner.py tries them and keeps what helps."""

    results: int = 0  # at least so many pages for each search; 0: as many as the model asks for
    # For search by words, which wants every word on the page: when pages with only some of the words come too.
    # "fill": after those with all words, up to the number of results; "empty": only if no page has them all; "": never
    widen: str = "fill"
    size: int = 0  # for search by meaning in passages: characters in a piece of a page; 0: the usual


@dataclass(frozen=True)
class Settings:
    pdf_dir: Path
    catalogue_path: Path  # the model's titles and summaries
    index_path: str  # a folder for Tantivy, LANCEDB and a folder, or ":memory:" in tests
    # Pages with fewer letters and digits than this are reported as probable scans.
    min_page_chars: int = 50
    log_path: Path | None = Path("data/logs/questions.jsonl")  # None: no log
    provider: str = "ollama"
    model: str = "qwen3.5:9b"
    gemini_api_key: str = field(default="", repr=False)
    gemini_rpm: int = 14  # the free tier allows 15 requests a minute
    llm_url: str = ""  # empty means the provider's usual address
    num_ctx: int = 32768
    think: bool = False
    data_dir: Path = Path("data")
    questions_path: Path = Path("eval/questions.jsonl")
    max_tool_calls: int = 15
    keywords: bool = False  # also search for generated terms
    # Largest read_pages result, so that one call cannot fill the context.
    max_read_chars: int = 18000
    # Set by an agent file. Without sources, pdf_dir is the only document folder.
    sources: tuple[tuple[str, Path], ...] = ()
    api_key: str = field(default="", repr=False)  # OpenAI-style and Claude providers
    requests_per_minute: int = 0  # 0: no pacing; Gemini uses gemini_rpm, and Cohere llm.COHERE_RPM if this is 0
    instructions: str = ""  # the agent's meta prompt
    about: str = ""  # what the agent is for, as people who choose it read it
    # What it knows about its subject: a datasource and a text each. See server/notes.py.
    notes: tuple[tuple[str, str], ...] = ()
    skills: tuple = ()  # of agent.Skill: how-tos that it follows. See server/skills.py.
    vision_model: str = ""  # an Ollama model that reads pictures; empty: they are not read
    search: str = "words"  # one of SEARCHES
    finding: Finding = Finding()
    # Only for search by meaning. The provider can be another than the one that answers.
    embedding_provider: str = "ollama"
    embedding_model: str = EMBEDDING_MODELS["ollama"]
    embedding_url: str = ""
    embedding_key: str = field(default="", repr=False)
    chunks: str = "passages"  # one of CHUNKS
    recipe: Recipe | None = None  # for custom, once there is one: see chunks.settled
    rerank_provider: str = ""  # one of KNOWN_RERANK_MODELS; empty: the results stay as they were found
    rerank_model: str = ""
    rerank_url: str = ""
    rerank_key: str = field(default="", repr=False)
    # Set for an agent that a control plane runs. All model calls go there, with this secret in
    # place of a provider's key, which the agent never gets.
    gateway: str = ""
    gateway_secret: str = field(default="", repr=False)
    documents_url: str = ""  # where the control plane gives out the documents of remote sources
    add_ons_url: str = ""  # where it passes on questions to add-ons
    remote: frozenset[str] = frozenset()  # the sources whose files are not in a folder here


def read_env_file(path: Path) -> dict[str, str]:
    """KEY=value lines; blank lines and # comments are ignored."""
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.strip().partition("=")
        if separator and not name.startswith("#"):
            values[name.removeprefix("export ").strip()] = value.strip().strip("\"'")
    return values


def load_settings() -> Settings:
    """Read SEARCH_MONKEY_HOME/.env, then the environment, which takes priority."""
    home = Path(os.environ.get("SEARCH_MONKEY_HOME", "."))
    env = read_env_file(home / ".env") | dict(os.environ)

    def get(name: str, default):
        return env.get(name) or default

    provider = get("SEARCH_MONKEY_PROVIDER", "ollama").lower()
    model, num_ctx, max_read_chars = PROVIDERS.get(provider, PROVIDERS["ollama"])
    search = get("SEARCH_MONKEY_SEARCH", "words").lower()
    if search not in SEARCHES:
        raise ValueError(f"SEARCH_MONKEY_SEARCH must be one of: {', '.join(SEARCHES)}")
    chunks = get("SEARCH_MONKEY_CHUNKS", "passages").lower()
    if chunks not in CHUNKS[:-1]:  # recipes are made by an agent that runs
        raise ValueError(f"SEARCH_MONKEY_CHUNKS must be one of: {', '.join(CHUNKS[:-1])}")
    embedding_provider = get("SEARCH_MONKEY_EMBEDDING_PROVIDER", "ollama").lower()
    same = embedding_provider == provider
    rerank_provider = get("SEARCH_MONKEY_RERANK_PROVIDER", "").lower()
    if rerank_provider and rerank_provider not in KNOWN_RERANK_MODELS:
        raise ValueError(f"SEARCH_MONKEY_RERANK_PROVIDER must be one of: {', '.join(KNOWN_RERANK_MODELS)}")
    index = get("SEARCH_MONKEY_INDEX", str(home / "data" / ("lancedb" if search == "meaning" else "index")))
    return Settings(
        pdf_dir=Path(get("SEARCH_MONKEY_PDF_DIR", home / "pdfs")),
        catalogue_path=home / "data" / "catalogue.json",
        index_path=LANCEDB + index if search == "meaning" else index,
        log_path=home / "data" / "logs" / "questions.jsonl",
        data_dir=home / "data",
        questions_path=home / "eval" / "questions.jsonl",
        provider=provider,
        model=get("SEARCH_MONKEY_MODEL", model),
        gemini_api_key=get("GEMINI_API_KEY", ""),
        gemini_rpm=int(get("SEARCH_MONKEY_GEMINI_RPM", Settings.gemini_rpm)),
        llm_url=get("SEARCH_MONKEY_LLM_URL", Settings.llm_url),
        api_key=get(KEY_VARIABLES.get(provider, ""), "") if provider != "gemini" else "",
        num_ctx=int(get("SEARCH_MONKEY_NUM_CTX", num_ctx)),
        max_read_chars=max_read_chars,
        think=get("SEARCH_MONKEY_THINK", "") == "1",
        keywords=get("SEARCH_MONKEY_KEYWORDS", "") == "1",
        vision_model=get("SEARCH_MONKEY_VISION_MODEL", ""),
        search=search,
        embedding_provider=embedding_provider,
        embedding_model=get("SEARCH_MONKEY_EMBEDDING_MODEL", EMBEDDING_MODELS.get(embedding_provider, "")),
        embedding_url=get("SEARCH_MONKEY_EMBEDDING_URL", get("SEARCH_MONKEY_LLM_URL", "") if same else ""),
        embedding_key=get(KEY_VARIABLES.get(embedding_provider, ""), ""),
        chunks=chunks,
        rerank_provider=rerank_provider,
        rerank_model=get("SEARCH_MONKEY_RERANK_MODEL", next(iter(KNOWN_RERANK_MODELS.get(rerank_provider, ())), "")),
        rerank_url=get("SEARCH_MONKEY_RERANK_URL", ""),
        rerank_key=get(KEY_VARIABLES.get(rerank_provider, ""), ""),
    )
