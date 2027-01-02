# Agent settings

A knowledge agent (a "monkey") knows one set of documents and answers questions from them. It is a folder
with an `agent.yaml` in it, and `search-monkey serve` runs it as a REST and MCP service with a web page.
This guide covers setting one up and what each setting changes. For how ingestion and
answering work inside, see [Methodology](../how/methodology.md).

It is about agents that you run yourself. In a [control plane](../get-started/install.md), you change the settings on
its web page instead, and it writes `agent.yaml` and `access.yaml` for you.

## Quick start

[One agent, without containers](../get-started/one-agent.md) goes through this step by step. In short:

```bash
.venv/bin/search-monkey new my-agent
```

That creates `my-agent/` with a sample `agent.yaml` and `checks.yaml`, a `documents` folder and a
`.env` for API keys. Add your documents, edit the YAML, then start it and open the Web address it prints:

```bash
.venv/bin/search-monkey serve my-agent
```

`new` takes the agent's name. Its folder gets the same name unless you add `--folder`, as in
`new "HR policies" --folder ~/agents/hr`. `new` also takes `--provider` (`ollama`, `gemini`,
`openai`, `anthropic` or `cohere`), `--search` (`words`, `meaning` or `both`) and `--documents` to use a folder you already have. It never changes a folder
that has something in it. You can also make the folder yourself, anywhere, and write its `agent.yaml`:

```yaml
name: finance
description: Answers questions about company filings
meta_prompt: |
  You are a financial analyst. Give figures with their units and fiscal year.
datasources:
  - /path/to/your/documents
agent_workspace: finance-data
llm:
  provider: ollama
  model: qwen3.5:9b
server:
  port: 8420
```

The document count printed at startup is from before the first check of the folders, so it
is 0 for a new agent. The web page has the current count, and
its Files view lists every file with its status, summary and any error.

Only `datasources` and `agent_workspace` are required. The file is read once, at startup, so
**restart the agent after changing it**. A key that is not listed below is an error.

## Every setting

### The agent

| Setting | Default | What it connects to |
|---|---|---|
| `name` | the file's name | The web page's title, the MCP server name, and the wording of its tools. |
| `description` | none | Shown on the web page and given to MCP clients in the `ask` tool's description. A client's model uses it to decide **when to ask this agent**, so say what the documents cover. The agent itself gets it with every question, and writes its [notes](notes.md) with it in mind. |
| `meta_prompt` | none | Added to the instructions the model gets with every question, after the built-in rules on searching, citing and saying "Not found", which still apply. It shapes tone, format and focus. Clients do not see it, and it is not used for summaries. |

### `datasources`: where the documents are

A list of one or more folders, searched with their subfolders. Each is a path, or a name and
a path:

```yaml
datasources:
  - ~/Documents/reports
  - {name: contracts, path: /Volumes/shared/legal}
```

| Setting | Default | What it connects to |
|---|---|---|
| `path` | required | The folder that ingestion reads and the watcher checks. The agent never writes to it. Several agents may share it. |
| `name` | the folder's name | The first part of each document's path in answers, logs and the catalogue: `contracts/2024/lease.pdf`. Names must differ within an agent. Renaming one renames its documents, which keep their summaries. |

Removing a folder from the list removes its documents from the index. A listed folder that
cannot be read, such as an unplugged drive or a share that does not answer, keeps its documents, and the web page says so.

### `agent_workspace`: where the agent keeps everything

The agent stores all it needs to answer questions in this one folder: the search
index, which holds the text of your documents, the summaries, what was read from pictures, and its
logs. Answers come from
here, not from the original files, which are only read when they are new or changed.

| Setting | Default | What it connects to |
|---|---|---|
| `agent_workspace` | required | Everything the agent produces. Created if missing. Give each agent its own; it cannot be inside a datasource, or contain one. |

```
finance-data/
  index/          by words: the Tantivy index that questions are answered from
  lancedb/        by meaning: the pages and their vectors, in place of index/. By both: the vectors, beside it
  chunking.json   with chunks: custom, the way of cutting that was worked out, and how it did
  catalogue.json  titles and summaries written by the model
  figures.json    what a vision model read from pictures
  logs/           ingest.jsonl, worker.log, and questions.jsonl from the command line
  server.json     the agent's address, while it is running
  lock            stops a second process from using the folder
```

After a change of `search.by`, the folder of the other kind stays, so that changing back is quick. It holds the text of your
documents, so delete it if you will not. Do that while the agent is stopped.

One file is kept outside the workspace, beside `agent.yaml`: `history.db`, a SQLite database with
this agent's checks and its users' questions and answers. (`hr.yaml` uses `hr.history.db`.) Unlike the
workspace, it cannot be made again from your documents. **To back it up,** stop the agent and
copy the file. It is readable only by your account; keep it out of git with the line `history.db*`
(`*.history.db*` for other names) in `.gitignore`, which `search-monkey new` adds for you. Questions logged by an earlier version are copied into
it at the next start.

**To move the agent,** stop it, move its whole folder, and update any paths in `agent.yaml` that no
longer fit.

**To start over,** stop it and delete only the workspace folder, not the agent's folder, which may
hold your documents and keys. Every document is then read and summarised again, and its pictures too.

### `search`: how it finds pages

[By words, by meaning or both](../use/search.md) says which suits what. Without this section, it is by words.

```yaml
search:
  by: meaning
  provider: ollama
  model: embeddinggemma
  chunks: passages
  rerank:
    provider: cohere
    model: rerank-v5.0-fast
```

| Setting | Default | What it connects to |
|---|---|---|
| `by` | `words` | `words`, `meaning`, or `both`, which merges the two. The settings below are for `meaning` and `both`; `rerank` also works with `words`. |
| `provider` | `ollama` | Who runs the embedding model: `ollama`, `gemini`, `openai` or `cohere`. It can be another than `llm.provider`. With a hosted one, the text of all pages is sent to it. |
| `model` | `embeddinggemma` (Ollama), `gemini-embedding-2` (Gemini), `text-embedding-3-small` (OpenAI), `embed-v5.0-fast` (Cohere) | The embedding model. After a change, all documents are embedded again. |
| `api_key_env`, `api_key` | as for `llm` | The key. If the provider is that of `llm`, its key is used. |
| `base_url` | that of `llm` if the provider is the same, or else the provider's own | Another server. The key of `llm` is not sent to an address given here. |
| `chunks` | `passages` | How pages are cut up before they are embedded: `passages`, `sentences`, `pages` or `custom`, which a model works out for these documents. [Which to choose](../use/search.md#how-pages-are-cut-up). After a change, all documents are embedded again. |
| `rerank` | none | A second model that [re-sorts the results](../use/search.md#re-sorting-the-results). Without it, they stay in the order they were found. |
| `rerank.provider` | none | `cohere`, or `openai` for any server with a path `/rerank`, such as vLLM, llama.cpp or OpenRouter. The question and the pieces of text it sorts are sent to it. |
| `rerank.model` | `rerank-v5.0-fast` (Cohere) | The reranking model. For `openai` it is required. |
| `rerank.api_key_env`, `rerank.api_key` | `COHERE_API_KEY` or `OPENAI_API_KEY` | The key, if it needs one. |
| `rerank.base_url` | Cohere's own | The address, such as `http://gpu.lan:8081/v1`. For `openai` it is required. |

`requests_per_minute` does not count these calls.

### `llm`: the model

The same model answers the questions and writes the summaries. Pictures are read by another setting,
[`vision_model`](#ingest-how-files-are-processed).

| Setting | Default | What it connects to |
|---|---|---|
| `provider` | `ollama` | `ollama`, `gemini`, `openai` (OpenAI or any server with the same API), `anthropic` or `cohere`. With a hosted provider, questions and page text are sent to it. |
| `model` | `qwen3.5:9b` (Ollama), `gemini-3.8-flash` (Gemini), `claude-opus-5-6` (Anthropic), `command-a-plus-05-2026` (Cohere) | Required for `openai`. It must support tool calling. |
| `api_key_env` | `GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` or `COHERE_API_KEY` | The **name** of the variable that holds the key. |
| `api_key` | none | The key itself. Prefer `api_key_env`, which keeps it out of this file. |
| `base_url` | the provider's own address | Another server: `http://gpu.lan:11434` for Ollama, or an address ending in `/v1` for `openai`. Not used for Gemini. An address on this machine also changes the default of `questions.concurrent`. |
| `context_tokens` | 32768 (Ollama), 200000 (Gemini, Anthropic), 128000 (OpenAI, Cohere) | How much conversation the model is given before the oldest search results are dropped. For Ollama it is also the context size the model is loaded with, so more takes more memory. |
| `requests_per_minute` | 14 (Gemini), 18 (Cohere), no limit (others) | Spaces out calls to stay under a quota. It is shared by all questions and summaries, and each question takes several calls. 0 means no limit, or the default for Cohere. Not used for Ollama. |
| `think` | `false` | Turns on the model's thinking mode. Ollama only. |

Variables are looked up in a `.env` file **in the same folder as the YAML file**, then in the
environment, which takes priority. Changing the model keeps the existing summaries.

### `server`: how others reach it

| Setting | Default | What it connects to |
|---|---|---|
| `host` | `127.0.0.1` | The address to listen on. The default accepts this machine only. `0.0.0.0` accepts the network, and needs a token or [`roles`](access.md). |
| `port` | a random free port from 8001 | Set it when clients need a fixed address. A fixed port that is in use is an error. A random one moves up until it finds a free port, and `server.json` holds the result. |
| `protocols` | `[mcp, rest]` | Which of `/mcp` and `/api/ask` exist. The web page, where questions can be asked too, is there either way. |
| `auth_token_env`, `auth_token` | none | The access token, by variable name or directly. Once set, every REST and MCP request must send `Authorization: Bearer <token>`. The web page itself opens without it, then asks for it before showing anything. `/health` never needs it. |
| `page_edits` | `true`, or `false` when `host` is not this machine and there are no `roles` | Whether the web page may change the [test questions](checks.md). Everyone shares one token, so on a network anyone who can use the agent could change them. The file can always be edited. |
| `public_url` | none | The address browsers use when a proxy stands in front of the agent, such as `https://agent.example.com`. Without it, the agent refuses requests that name another host than its own. |
| `tls.cert`, `tls.key` | none | Certificate and key files. Together they switch every address to HTTPS. Without them, a token sent over a network is not encrypted. |

### `roles`: who may use which datasources

Without `roles`, whoever can reach the agent can use everything. With them, each person gets
answers only from the datasources of their roles. See [Who may use what](access.md).

| Setting | Default | What it connects to |
|---|---|---|
| `roles.<name>` | none | A role, with any name you like. `access.yaml` says who has it. |
| `datasources` | required | A list of datasource names, or `all`. |
| `manage` | `false` | Opens the rest of the web page: files, checks, trials, and everyone's questions. Needs `datasources: all`, because these can show what is in any of them. |

### `questions`: how much at once

| Setting | Default | What it connects to |
|---|---|---|
| `concurrent` | 4, or 1 for a model on this machine | How many questions are answered at the same time. Each makes its own model calls, so `requests_per_minute` or a local GPU may be the real limit. |
| `queue_size` | 50 | How many more may wait. Beyond that, REST returns status 429 and MCP an error. 0 means nothing waits. |

### `ingest`: how files are processed

| Setting | Default | What it connects to |
|---|---|---|
| `watch_minutes` | 5 | How often the `datasources` are checked for new, changed and deleted files. 0 leaves only startup and the Re-scan button. |
| `summaries` | `true` | One `llm` call per new document, for its title, type, date and summary. These go in the catalogue that helps the model pick a document. Then one call for each datasource, for the [Monkey's Notes](notes.md). |
| `vision_model` | none | An Ollama model, such as `hf.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF` or `qwen3.5:9b`, that reads scanned pages, charts and diagrams once the text is indexed. It runs in Ollama on this machine, or at `llm.base_url` when the provider is Ollama. A model busy with a picture makes questions to the same Ollama wait. PaddleOCR-VL is small and reads text and many charts well, but not every pie chart or chart with a single series of bars, so check numbers against the page. See [File formats](formats.md). |

Two settings of earlier versions are gone. `pause_questions` is accepted and ignored. `ocr: true`
is an error; set `vision_model` to read scanned pages.
