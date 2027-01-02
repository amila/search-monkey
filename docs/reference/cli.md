# search-monkey command

| Command | What it does |
|---|---|
| `search-monkey new my-agent` | Creates an agent and its folder, with a sample `agent.yaml`. `--folder DIR`, `--documents DIR`, `--provider`, `--search` (`words`, `meaning` or `both`), `--chunks` (`passages`, `sentences`, `pages` or `custom`). Without `--search` it asks, or takes words in a script. |
| `search-monkey serve my-agent` | Runs an agent, with its web page, REST and MCP. |
| `search-monkey app` | Runs Search Monkey [on your own computer](../get-started/this-computer.md), for you alone, and opens its page. `--folder DIR` keeps everything there. |
| `search-monkey ingest` | Reads and indexes new or changed documents, and writes catalogue summaries. `--force` reads everything again, `--no-summaries` skips the summaries, `--no-figures` the pictures. |
| `search-monkey docs` | Lists indexed documents and their ids. |
| `search-monkey search "query"` | Ranked pages, found the way the agent searches. `--exact`, for search by words, finds the text as written, such as a figure or a section number. `--doc ID`, `--limit N`. |
| `search-monkey ask "question"` | Answers with page citations. |
| `search-monkey recipe FOLDER -i NAME=DOCUMENT` | Runs a [recipe](../agents/recipes.md). |
| `search-monkey eval` | Runs and scores the [test questions](../how/evaluation.md#the-financebench-test-set). `--sample N`, `--ids a,b`, `--name`, `--resume DIR`, `--no-mlflow`. |
| `search-monkey import my-agent --to URL` | Moves an agent to a [control plane](../get-started/install.md), with its documents and history. `--start`, `--provider NAME`, `--embedding-provider NAME`, `--rerank-provider NAME`, `--server-folder DATASOURCE=NAME`. |

`ingest`, `docs`, `search` and `ask` work on an agent when you add `--agent my-agent`. Otherwise
they use the [settings in `.env`](#command-line-without-an-agent). A running agent ingests by
itself, so `ingest --agent` is refused until you stop it.

## Command line without an agent

The commands also work on one folder of documents, with settings from a `.env` file instead of an
`agent.yaml`. The evaluation runs this way.

### Choose a model

Settings come from a `.env` file in the project folder, or from the environment, which
takes priority. `.env` is gitignored.

**Local, with [Ollama](https://ollama.com)** (the default provider). No document text leaves your machine.

```bash
SEARCH_MONKEY_PROVIDER=ollama
SEARCH_MONKEY_MODEL=qwen3.5:9b
```

The model must support tool calling. The default is `qwen3.5:9b`.

**Google Gemini.** Page text and questions are sent to Google, and on the free tier Google
may use them to improve its products.

```bash
SEARCH_MONKEY_PROVIDER=gemini
SEARCH_MONKEY_MODEL=gemini-3.5-flash-lite
GEMINI_API_KEY=your-key
```

**OpenAI, or any server with the same API** (OpenRouter, vLLM, LM Studio). There is no
default model. Set `SEARCH_MONKEY_LLM_URL` (ending in `/v1`) for a server other than OpenAI's.

```bash
SEARCH_MONKEY_PROVIDER=openai
SEARCH_MONKEY_MODEL=your-model
OPENAI_API_KEY=your-key
```

**Anthropic Claude.** Page text and questions are sent to Anthropic.

```bash
SEARCH_MONKEY_PROVIDER=anthropic
SEARCH_MONKEY_MODEL=claude-opus-5-6
ANTHROPIC_API_KEY=your-key
```

### Use

Put your documents in `pdfs/`, then:

```bash
.venv/bin/search-monkey ingest
```

```bash
.venv/bin/search-monkey ask "What was 3M's FY2018 capital expenditure?"
```

### All `.env` settings

| Variable | Default |
|---|---|
| `SEARCH_MONKEY_PROVIDER` | `ollama` |
| `SEARCH_MONKEY_MODEL` | `qwen3.5:9b` (Ollama), `gemini-3.8-flash` (Gemini), `claude-opus-5-6` (Claude), `command-a-plus-05-2026` (Cohere), none (OpenAI) |
| `GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `COHERE_API_KEY` | none |
| `SEARCH_MONKEY_GEMINI_RPM` | `14` requests a minute (0 turns pacing off) |
| `SEARCH_MONKEY_LLM_URL` | the provider's own; `http://127.0.0.1:11434` for Ollama |
| `SEARCH_MONKEY_NUM_CTX` | `32768` (Ollama), `128000` (OpenAI, Cohere), `200000` (Gemini, Claude) |
| `SEARCH_MONKEY_KEYWORDS` | off; `1` also searches for terms the model suggests once per question. Only for search by words |
| `SEARCH_MONKEY_VISION_MODEL` | off; an Ollama model that reads scanned pages, charts and diagrams |
| `SEARCH_MONKEY_SEARCH` | `words`; `meaning` searches [by meaning](../use/search.md), and `both` does both |
| `SEARCH_MONKEY_EMBEDDING_PROVIDER` | `ollama`; `gemini`, `openai` and `cohere` use the keys above |
| `SEARCH_MONKEY_EMBEDDING_MODEL` | `embeddinggemma` (Ollama), `gemini-embedding-2` (Gemini), `text-embedding-3-small` (OpenAI), `embed-v5.0-fast` (Cohere) |
| `SEARCH_MONKEY_EMBEDDING_URL` | `SEARCH_MONKEY_LLM_URL` if the provider is the same, or else the provider's own |
| `SEARCH_MONKEY_CHUNKS` | `passages`; also `sentences` and `pages`, for search by meaning. `custom` needs an agent that runs |
| `SEARCH_MONKEY_RERANK_PROVIDER` | off; `cohere`, or `openai` for a server with a path `/rerank`, [re-sorts the results](../use/search.md#re-sorting-the-results) |
| `SEARCH_MONKEY_RERANK_MODEL`, `SEARCH_MONKEY_RERANK_URL` | `rerank-v5.0-fast` (Cohere), none (`openai`); Cohere's own address |
| `SEARCH_MONKEY_THINK` | off; `1` enables thinking on Ollama |
| `SEARCH_MONKEY_PDF_DIR`, `SEARCH_MONKEY_INDEX` | `pdfs/`, `data/index/` (by meaning: `data/lancedb/`) |
| `SEARCH_MONKEY_HOME` | the current directory |
