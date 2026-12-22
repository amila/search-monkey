<p align="center">
  <img src="assets/logo/logo-lens.png" width="220" alt="A cartoon monkey in a detective hat, seen through a magnifying glass">
</p>

# search-monkey: question answering over documents without embeddings

Ask a question in plain English about a folder of documents and get an answer with page
citations. A language model searches a SQLite FTS5 keyword index, reads the promising
pages, searches again if needed, then answers. There are no embeddings, no vector database
and no agent framework.

<p align="center">
  <img src="docs/media/demo.gif" width="860" alt="Recording: a YAML file describes an agent, one command starts it, it converts filings, answers a question with a page citation, says when the documents hold no answer, and searches its files">
</p>
<p align="center"><sub>A real run on seven public company filings with Gemini. Waiting time is cut, and five of the filings were converted beforehand. <a href="docs/media/demo.mp4">Watch it as a video</a>.</sub></p>

How it works, and how well: [docs/METHODOLOGY.md](docs/METHODOLOGY.md).
Running it as a REST and MCP service: [docs/AGENTS.md](docs/AGENTS.md).

## Setup

Needs Python 3.11 or later (tested on 3.13) with an SQLite build that has FTS5.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

This installs the project in editable mode, with pytest, MLflow and the library versions
it was built with. Docling downloads its own models the first time it converts a PDF.

## Choose a model

Settings come from a `.env` file in the project folder, or from the environment, which
takes priority. `.env` is gitignored.

**Local, with [Ollama](https://ollama.com)** (the default). No document text leaves your machine.

```bash
SEARCH_MONKEY_PROVIDER=ollama
SEARCH_MONKEY_MODEL=qwen3.5:9b-32k
```

The model must support tool calling. `qwen3.5:9b-32k` is a locally created 32k-context
variant of `qwen3.5:9b`; use whichever tag you have.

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

## Use

Put your files in `pdfs/` (the folder keeps that name whatever the format), then:

```bash
.venv/bin/search-monkey ingest
```

```bash
.venv/bin/search-monkey ask "What was 3M's FY2018 capital expenditure?"
```

| Command | What it does |
|---|---|
| `search-monkey ingest` | Converts and indexes new or changed files, and writes catalogue summaries. `--force` converts everything again, `--ocr` reads scanned pages (only in files being converted), `--no-summaries` skips the model. |
| `search-monkey docs` | Lists indexed documents and their ids. |
| `search-monkey search "query"` | Ranked pages for a keyword search. `--doc ID`, `--limit N`. |
| `search-monkey ask "question"` | Answers with page citations. |
| `search-monkey serve agent.yaml` | Runs an agent as a REST and MCP service (see [Agent files](#agent-files)). |
| `search-monkey eval` | Runs and scores the test questions. `--sample N`, `--ids a,b`, `--name`, `--resume DIR`, `--no-mlflow`. |

## Agent files

An agent is one YAML file: its document folders, meta prompt, model and the folder for its
index. Copy [examples/agent.yaml](examples/agent.yaml) anywhere. Relative paths start from
the file, and keys can go in a `.env` beside it. [docs/AGENTS.md](docs/AGENTS.md) explains every
setting. `ingest`, `ask`, `search` and `docs` take it:

```bash
.venv/bin/search-monkey ingest --agent path/to/agent.yaml
```

```bash
.venv/bin/search-monkey ask "What was 3M's FY2018 capital expenditure?" --agent path/to/agent.yaml
```

Documents are listed as `folder-name/file`. Give each agent its own `ingested` folder;
agents may share document folders. To reuse files already converted, copy `data/markdown/`
to `markdown/` inside the `ingested` folder before the first run.

### Run it as a service

```bash
.venv/bin/search-monkey serve path/to/agent.yaml
```

It prints its addresses. Without `server.port` it takes a free port above 8000, different each
time; the current one is in `server.json` in the `ingested` folder. Set `port` if a client
needs a fixed address. To run more agents, start more files. One agent cannot run twice,
and `ingest --agent` is refused while it is running, because the agent ingests by itself.

**Ingestion** runs when the agent starts, when you press Re-scan, and when a check every
`watch_minutes` finds a new, changed or deleted file. Re-scan also retries files that failed.
Converting happens in a separate process, and agents on one machine take turns at it. With
local Ollama, questions wait while files are converted, because the model and the converter
may not fit in memory together; `pause_questions` changes that.

**The web page** at the printed address shows the questions being handled with each search and
page read, ingestion progress and the last ten files ingested. Test a prompt opens a screen for
trying questions on the agent and seeing each step. Its Files view searches all of them,
including duplicates and failures, and has the ingestion log. The logs themselves are in `logs/` in the `ingested` folder.

| | |
|---|---|
| ![An answer with the page cited and each search the agent made](docs/media/answer.png) | ![The agent's front page, with questions from the test screen and MCP](docs/media/overview.png) |
| Every answer shows its cited pages and steps | Questions from the page, REST and MCP in one place |
| ![A PDF being converted, with the magnifying glass ring as progress](docs/media/ingesting.png) | ![The file search, with one filing opened to show its summary](docs/media/file-details.png) |
| The magnifying glass fills as files are converted | Search every file, with its summary and status |

| Address | What it does |
|---|---|
| `POST /api/ask` | `{"question": "..."}` returns the answer, citations and warnings. With `?wait=false` it returns an id at once. |
| `GET /api/questions`, `/api/questions/{id}` | The latest questions, with their status and tool calls. `POST /api/questions` is how the web page asks. |
| `GET /api/ingest`, `/api/ingest/log` | What ingestion is doing now, and what it did. `POST /api/ingest` re-scans. |
| `GET /api/files` | Every file and its status. Takes `q`, `status`, `sort`, `limit` and `offset`. |
| `GET /api/documents`, `/api/agent`, `/health` | Indexed documents, the agent's details, and whether it is up. |
| `/mcp` | MCP over streamable HTTP, with the tools `ask` and `list_documents`. |

```bash
curl -s http://127.0.0.1:8420/api/ask -H 'Content-Type: application/json' -d '{"question": "What was the FY2018 capital expenditure?"}'
```

Two settings under `questions` control load. `concurrent` is how many questions are answered
at the same time: 4 by default, or 1 when the model runs on this machine. `queue_size` is how
many more may wait (50 by default); beyond that, new ones are refused with status 429.

By default only this machine can connect. Any other `server.host` needs an access token
(`auth_token_env`), sent as `Authorization: Bearer <token>`. Add `server.tls` for HTTPS;
without it the token crosses the network unencrypted.

## Duplicate files

The index has a `files` table with the hash of every file seen. A file with the same content
as one already ingested, in any folder and under any name, is recorded as a duplicate and not
converted or indexed again. If the original goes away, a copy takes its place without being
converted again.

To browse tracked experiments:

```bash
MLFLOW_DISABLE_TELEMETRY=true .venv/bin/mlflow ui --backend-store-uri sqlite:///data/mlflow.db --port 5001
```

## File formats

| Format | What a citation's "p. N" means |
|---|---|
| PDF | page N of the file |
| PowerPoint (`.pptx`) | slide N |
| Excel (`.xlsx`) | part N of the workbook; each sheet starts a new part and is labelled with its name |
| Word, HTML, Markdown, CSV (`.docx`, `.html`, `.htm`, `.md`, `.csv`) | part N, about 3,000 characters, broken at headings where possible |

The last two groups have no printed pages, so open the converted text in
`data/markdown/` to find a cited part. Older `.doc`, `.xls` and `.ppt` files and images
are ignored.

## Settings

| Variable | Default |
|---|---|
| `SEARCH_MONKEY_PROVIDER` | `ollama` |
| `SEARCH_MONKEY_MODEL` | `qwen3.5:9b-32k` (Ollama), `gemini-3.8-flash` (Gemini), `claude-opus-5-6` (Claude), none (OpenAI) |
| `GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | none |
| `SEARCH_MONKEY_GEMINI_RPM` | `14` requests a minute (0 turns pacing off) |
| `SEARCH_MONKEY_LLM_URL` | the provider's own; `http://127.0.0.1:11434` for Ollama |
| `SEARCH_MONKEY_NUM_CTX` | `32768` (Ollama), `128000` (OpenAI), `200000` (Gemini, Claude) |
| `SEARCH_MONKEY_KEYWORDS` | off; `1` also searches for terms the model suggests once per question |
| `SEARCH_MONKEY_THINK` | off; `1` enables thinking on Ollama |
| `SEARCH_MONKEY_PDF_DIR`, `SEARCH_MONKEY_MARKDOWN_DIR`, `SEARCH_MONKEY_DB` | `pdfs/`, `data/markdown/`, `data/docs.db` |
| `SEARCH_MONKEY_HOME` | the current directory |

## The FinanceBench test set

`eval/questions.jsonl` holds 164 questions: the 150 open-source questions from
[FinanceBench](https://github.com/patronus-ai/financebench) with page numbers shifted to
start at 1, plus 14 drafted here (6 spanning two documents, 8 with no answer).

The PDFs are not in this repository. To fetch the 84 filings the questions use:

```bash
mkdir -p pdfs data/financebench
curl -fsSL -o data/financebench/financebench_open_source.jsonl https://raw.githubusercontent.com/patronus-ai/financebench/main/data/financebench_open_source.jsonl
python3 -c "import json; print('\n'.join(sorted({json.loads(line)['doc_name'] for line in open('data/financebench/financebench_open_source.jsonl')})))" |
  while read -r name; do
    curl -fsSLg -o "pdfs/$name.pdf" "https://raw.githubusercontent.com/patronus-ai/financebench/main/pdfs/$name.pdf"
  done
```

`eval/check_sources.py` checks that each cited page holds the annotated evidence.

FinanceBench is © Patronus AI, licensed
[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) (non-commercial use).
The questions and answers in `eval/` that come from it remain under that licence.

## Tests

```bash
.venv/bin/python -m pytest -m "not slow"
```

Leave out `-m "not slow"` to also run the real PDF converter.

## Licence

The code and documentation are licensed under the [Apache License 2.0](LICENSE).

The exception is the material from FinanceBench in `eval/` (its questions and answers,
including where they are combined or listed for review). That remains under
[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/), for non-commercial use,
and the Apache licence does not apply to it.

## Layout

```
src/search_monkey/
  config.py     settings and .env
  extract.py    documents to per-page markdown (Docling)
  sections.py   splits formats that have no pages
  store.py      SQLite schema and queries
  ingest.py     change detection, extraction, catalogue
  tools.py      list_docs, search, grep, read_pages
  keywords.py   optional extra search terms
  llm.py        the only code that talks to a model (Ollama, Gemini, OpenAI-style, Claude)
  agent.py      question loop, citation check, log
  evaluate.py   scoring
  tracking.py   MLflow
  cli.py
  server/       the agent service
    agent_config.py  the YAML file      jobs.py        question queue
    app.py           REST, ports, serve  mcp_server.py  MCP tools
    security.py      token, Host, Origin locks.py       one writer per agent
    ingestion.py     watcher, log        ingest_worker.py  converts in its own process
    static/          the web page
examples/       a sample agent file
eval/           test questions and review aids
tests/
```
