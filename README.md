<p align="center">
  <img src="assets/logo/logo-lens.png" width="220" alt="A cartoon monkey in a detective hat, seen through a magnifying glass">
</p>

# search-monkey: question answering over documents without embeddings

Point an agent at your folders of PDFs and ask it questions in plain English. It answers
with page citations, and says so when the documents hold no answer. Use it from its web page,
over REST, or from AI tools over MCP, with a model on your own machine or a hosted one. Share one
agent with a team, and each person gets answers only from the documents their role allows.

A language model searches a keyword index ([Tantivy](https://github.com/quickwit-oss/tantivy)), reads the promising pages, searches
again if needed, then answers. There are no embeddings and no vector database.

<p align="center">
  <img src="docs/media/demo.gif" width="860" alt="Recording: one command creates an agent for a folder of filings, its settings say which role may use which documents, another command starts it, it reads the filings, answers a question with a page citation, does not find the answer for someone whose role has other documents, and searches its files">
</p>
<p align="center"><sub>A real run on seven public company filings with Qwen3.5 9B on four CPU cores. Waiting time is cut. <a href="docs/media/demo.mp4">Watch it as a video</a>.</sub></p>

- [Quick start](#quick-start): from nothing to a running agent, step by step
- [Agent settings](docs/AGENTS.md): what every line of `agent.yaml` does, and common problems
- [Who may use what](#who-may-use-what): limit people to certain documents, with tokens or your company sign-in
- [Many agents in one place](#many-agents-in-one-place): a control plane that runs agents in containers, with Docker or Kubernetes
- [Methodology](docs/METHODOLOGY.md): how it works
- [How well it works](#how-well-it-works): results on 164 questions about company filings

## Quick start

From nothing to a running agent that answers questions about your own documents. The commands
are for macOS and Linux.

### 1. Install search-monkey

You need Git and Python 3.11 or later (tested on 3.13).

```bash
git clone https://github.com/amila/search-monkey.git
```

```bash
cd search-monkey
```

```bash
python3 -m venv .venv
```

```bash
.venv/bin/python -m pip install -r requirements.txt
```

Run the commands below from this folder too.

### 2. Choose a model

**On your own machine, free and private.** Install [Ollama](https://ollama.com), then get a model:

```bash
ollama pull qwen3.5:9b
```

This one needs about 8 GB of free memory. Any Ollama model that supports tool calling works.

**Or a hosted model, faster and with nothing to install.** Get an API key from Google Gemini,
OpenAI or Anthropic. Your questions and the pages the agent reads are sent to that company.

### 3. Create an agent

```bash
.venv/bin/search-monkey new my-agent
```

This creates an agent called `my-agent`, in a folder of the same name. You can add:

| Option | What it does | Without it |
|---|---|---|
| `--folder ~/agents/hr` | Creates the agent in this folder. | A folder with the agent's name, where you are |
| `--documents ~/reports` | Reads the documents you already have there. | An empty `documents` folder to fill |
| `--provider gemini` | Uses a hosted model: `gemini`, `openai` or `anthropic`. | `ollama`, on your machine |

For example, `search-monkey new "HR policies" --folder ~/agents/hr --documents ~/reports --provider gemini`.

The new folder has everything in it:

```
my-agent/
  agent.yaml    the agent's settings, ready to edit
  checks.yaml   questions with known answers, to keep an eye on the agent (optional)
  documents/    put your files here
  .env          API keys, if the model needs one
  .gitignore    keeps your keys and the workspace out of Git
```

Make as many agents as you like. To start one, give `serve` its folder, not its name.

### 4. Add your documents

Copy PDF files into `my-agent/documents/`. Subfolders are fine. Other kinds of file are listed on
the web page but not read ([details](#file-formats)). Reading is quick, at over a hundred pages a
second. The summaries take longer, at one model call for each document, once. To have scanned pages
and charts read too, set a [vision model](#file-formats).

### 5. Describe the agent

Open `my-agent/agent.yaml` in a text editor. It runs as it is, but two lines are worth changing:

```yaml
description: Answers questions about our HR policies and staff handbook

meta_prompt: |
  Answer in two or three sentences. Say which policy applies.
```

`description` tells other AI tools when to ask this agent. `meta_prompt` tells it how to answer.

**For a hosted model,** also open `my-agent/.env` and put your key after the `=`:

```
GEMINI_API_KEY=your-key
```

**For `openai`,** set `model` in `agent.yaml` too, because there is no default.

### 6. Start it

Point `serve` at the agent's folder. It expects the `agent.yaml` to be in there.

```bash
.venv/bin/search-monkey serve my-agent
```

It prints its addresses. The number at the end differs each time, unless you set `port`:

```
my-agent is running (Ctrl-C to stop)
  Web   http://127.0.0.1:8437/
  REST  http://127.0.0.1:8437/api/ask
  MCP   http://127.0.0.1:8437/mcp
```

Open the **Web** address. The **Files** panel shows the progress as your files are read. When it
says **Up to date**, the agent is ready.

### 7. Ask it something

On the web page, press **Ask a question**, type a question and press Enter. You see each search it
makes, then the answer with the pages it came from.

From a terminal or your own program, use the **REST** address:

```bash
curl -s http://127.0.0.1:8437/api/ask -H 'Content-Type: application/json' -d '{"question": "How many days of leave do we get?"}'
```

From an AI tool such as Claude Code, add the **MCP** address. Set `port` in `agent.yaml` first, so
that the address stays the same:

```bash
claude mcp add --transport http my-agent http://127.0.0.1:8437/mcp
```

### 8. Keep it going

- **New or changed files** are picked up every five minutes, or at once with **Re-scan folders**.
- **After editing `agent.yaml`,** stop the agent with Ctrl-C and start it again. Files are not read again.
- **Sharing it?** Give each person [their own access](#who-may-use-what).
- **Another agent** is another `search-monkey new`. Agents can run side by side. To run many for a team,
  use the [control plane](#many-agents-in-one-place).
- **Something wrong?** See [the list of common problems](docs/AGENTS.md#if-something-is-wrong).

## Commands

| Command | What it does |
|---|---|
| `search-monkey new my-agent` | Creates an agent and its folder, with a sample `agent.yaml`. `--folder DIR`, `--documents DIR`, `--provider`. |
| `search-monkey serve my-agent` | Runs an agent, with its web page, REST and MCP. |
| `search-monkey ingest` | Reads and indexes new or changed PDFs, and writes catalogue summaries. `--force` reads everything again, `--no-summaries` skips the summaries, `--no-figures` the pictures. |
| `search-monkey docs` | Lists indexed documents and their ids. |
| `search-monkey search "query"` | Ranked pages for a keyword search. `--exact` finds the text as written, such as a figure or a section number. `--doc ID`, `--limit N`. |
| `search-monkey ask "question"` | Answers with page citations. |
| `search-monkey eval` | Runs and scores the [test questions](#the-financebench-test-set). `--sample N`, `--ids a,b`, `--name`, `--resume DIR`, `--no-mlflow`. |
| `search-monkey import my-agent --to URL` | Moves an agent to a [control plane](#many-agents-in-one-place), with its documents and history. `--start`, `--provider NAME`, `--server-folder DATASOURCE=NAME`. |

`ingest`, `docs`, `search` and `ask` work on an agent when you add `--agent my-agent`. Otherwise
they use the [settings in `.env`](#command-line-without-an-agent). A running agent ingests by
itself, so `ingest --agent` is refused until you stop it.

## Agents

An agent is a folder with an `agent.yaml` in it: its document folders, meta prompt, model and
workspace. `search-monkey new` creates one, or copy [examples/agent.yaml](examples/agent.yaml). Relative paths
start from the file, and keys can go in a `.env` beside it. [docs/AGENTS.md](docs/AGENTS.md) explains every
setting. Commands take the folder and expect the `agent.yaml` to be there.

`agent_workspace` is the folder where the agent keeps everything it needs to answer: the
search index, the summaries, what was read from pictures, and the logs. Give each agent its own;
agents may share document folders. Documents are listed as `folder-name/file`. A workspace from the first version still
works, but its files are read again. To keep its summaries, see
[AGENTS.md](docs/AGENTS.md#common-tasks). An index from a version between that one and this must be
deleted first; the agent says so when it starts.

### Run it as a service

```bash
.venv/bin/search-monkey serve my-agent
```

It prints its addresses. Without `server.port` it takes a free port above 8000, different each
time; the current one is in `server.json` in the `agent_workspace`. Set `port` if a client
needs a fixed address. To run more agents, serve more folders. One agent cannot run twice.

**Ingestion** runs when the agent starts, when you press Re-scan, and when a check every
`watch_minutes` finds a new, changed or deleted file. Re-scan also retries files that failed.
Reading happens in a separate process, and questions are answered meanwhile. With a `vision_model`
set, pictures are read last, when the text can already be searched.

**The web page** at the printed address follows your computer's light or dark theme.

- **Overview** has the agent's addresses, model and folders, its health, the latest questions and files, and ingestion progress.
- **Runs** and **Check questions** show how well the agent does on questions whose answers you know,
  asked on a schedule you set, with the model, prompt and documents behind every score. Compare two runs to see what a change did, or use **Try a change** to run them with another model or prompt while the live agent stays as it is. You decide
  what counts as healthy, deteriorating or poor, and whether the agent tells its users. See
  [Checks and health](docs/AGENTS.md#checks-and-health).
- **Users' questions** keeps every question asked, with its answer, and can turn one into a check question.
- **Files** lists every file, including duplicates and failures, with its summary, and has the
  ingestion log.
- **Ask a question**, at the top of every view, puts a question to the agent and shows each search and page read.

With roles, people who do not `manage` the agent get only Ask a question, their own questions and
the names of their datasources.

Checks and questions are kept in `history.db`, beside `agent.yaml`. The ingestion log is in `logs/`
in the `agent_workspace`.

| | |
|---|---|
| ![An answer with the page cited and each search the agent made](docs/media/answer.png) | ![The agent's front page, with its addresses, folders and health](docs/media/overview.png) |
| Every answer shows its cited pages and steps | The overview, with the agent's health |
| ![The file list while PDFs are being read](docs/media/ingesting.png) | ![The file search, with one filing opened to show its summary](docs/media/file-details.png) |
| Progress as files are read | Search every file, with its summary and status |

| Address | What it does |
|---|---|
| `POST /api/ask` | `{"question": "..."}` returns the answer, citations and warnings. With `?wait=false` it returns an id at once. |
| `GET /api/questions`, `/api/questions/{id}` | Users' questions, newest first, with their status and tool calls. Takes `q`, `limit` and `offset`. `POST /api/questions` is how the web page asks. |
| `GET /api/ingest`, `/api/ingest/log` | What ingestion is doing now, and what it did. `POST /api/ingest` re-scans. |
| `GET /api/files` | Every file and its status. Takes `q`, `status`, `sort`, `limit` and `offset`. |
| `GET /api/checks` | The agent's health and check questions. `PUT /api/checks` changes the questions, `POST /api/checks/run` runs them now. |
| `GET /api/checks/runs`, `/api/checks/runs/{id}` | Past checks, with `limit` and `offset`, and one with its answers and setup. `PUT /api/checks/runs/{id}` changes its `name` and `note`. |
| `GET /api/checks/compare`, `/api/checks/questions/{id}` | Two checks, `before` and `after`, on the questions they share, and one question in every check. |
| `POST /api/checks/try` | `{"model": "...", "meta_prompt": "..."}` starts a trial, `POST /api/checks/try/stop` ends it. `GET /api/checks/runs` takes `trials=only` or `trials=none`. |
| `GET /api/documents`, `/api/agent`, `/health` | Indexed documents, the agent's details, and whether it is up. |
| `/mcp` | MCP over streamable HTTP, with the tools `ask` and `list_documents`. |

With [roles](#who-may-use-what), every address but `/health` needs `Authorization: Bearer <token>`. Status 401 means that
the token was not accepted, and 403 that its owner has no role, or may not use that address. `/api/ask`,
`/api/documents`, `/api/agent`, `/api/questions` and `/mcp` are for every role, each within its own
datasources and questions. The rest needs `manage`.

```bash
curl -s http://127.0.0.1:8420/api/ask -H 'Content-Type: application/json' -d '{"question": "What was the FY2018 capital expenditure?"}'
```

Two settings under `questions` control load. `concurrent` is how many questions are answered
at the same time: 4 by default, or 1 when the model runs on this machine. `queue_size` is how
many more may wait (50 by default); beyond that, new ones are refused with status 429.

By default only this machine can connect. Any other `server.host` needs an access token
(`auth_token_env`), sent as `Authorization: Bearer <token>`, or
[roles](#who-may-use-what), which limit each person to certain datasources. Add `server.tls` for HTTPS;
without it the token crosses the network unencrypted.

### Who may use what

By default, whoever can reach the agent can ask about every document. To limit that, define **roles** in
`agent.yaml`, with any names you like, and say who has them in an `access.yaml` beside it:

```yaml
# agent.yaml
roles:
  people-team: {datasources: [hr, handbook]}
  keepers:     {datasources: all, manage: true}   # manage: files, checks and everyone's questions
```

```yaml
# access.yaml
providers:
  company:
    type: oidc
    issuer: https://example.okta.com/oauth2/default
    audience: search-monkey
    groups: groups
bindings:
  - {role: people-team, provider: company, groups: [HR-Staff]}
  - {role: keepers, provider: company, groups: [Agent-Admins]}
```

| Provider `type` | Who says who the user is |
|---|---|
| `tokens` | You: a token for each person, kept in the `.env`. |
| `oidc` | Okta, Entra, Auth0, Keycloak or similar, in a signed token (JWT) that the client sends. |
| `header` | A sign-in proxy, or your own app, in front of the agent. |

Use one or several. Documents that a role does not allow are left out before the model searches, so no
wording of a question can bring them back. The same rules apply to the web page, REST and MCP.
[The guide](docs/AGENTS.md#who-may-use-what) explains each kind, and has
[steps to try a real sign-in server](docs/AGENTS.md#try-signed-tokens-on-your-own-machine) on your own machine.

### Many agents in one place

`serve` runs one agent, on your own machine or a server. The **control plane** runs many, and is the only way
to reach them. On its page, each agent is a monkey:

- **A web page and an API** to create, start, stop, upgrade and delete agents, upload their documents and see how they are.
- **One sign-in** through Keycloak, which decides who may ask which agent about which documents. Scripts and
  AI tools use API tokens.
- **Each agent is shut in**, in a container of its own, without internet access or your model provider's key.
- **Documents from elsewhere**: S3 buckets, SMB and NFS shares, and folders of the server, besides uploads.
- **Daily token limits, alerts to a webhook**, and earlier settings to go back to.

With Docker, this makes its settings and starts it at http://localhost:8400:

```bash
deploy/setup.sh && docker compose -f deploy/compose.yaml up -d --build
```

[The control plane's guide](deploy/README.md) goes on from there, with sign-in, a first agent, backups and the API.
It also runs [on Kubernetes](deploy/kubernetes/README.md), so far without shares, server folders or a backup script.
An agent that you have already can [move in](deploy/README.md#agents-that-you-have-already).

### Duplicate files

The index records the hash of every file seen. A file with the same content
as one already ingested, in any folder and under any name, is recorded as a duplicate and not
indexed again. If the original goes away, a copy takes its place and keeps its summary.

## File formats

Only PDF is read for now, and "p. N" in a citation is page N of the file. Other files are left
alone and listed by `ingest` and on the web page. The text comes from the PDF itself.

**Scanned pages, charts and diagrams** saved as pictures are skipped unless you name a vision model
in `agent.yaml`:

```yaml
ingest:
  vision_model: qwen3.5:9b
```

For the [commands without an agent](#command-line-without-an-agent), it is `SEARCH_MONKEY_VISION_MODEL` in `.env`.

- The model always runs in Ollama, so no page image is sent to a hosted service. Use the same name
  as your answering model if that is a local one, so that only one is loaded.
- It reads each page with a picture over at least 5% of it, about 20 seconds a page on an M1 Pro.
  This is done once; the readings are kept in `figures.json`, and an interrupted run carries on.
- What it reads is added to the page's text, so it is searched and cited like the rest. An answer
  that cites such a page says so, because the model can misread. Values estimated from a chart
  without printed numbers are marked `~`.
- Charts drawn as shapes, not saved as pictures, are not read. Their labels are often in the text.

The reader is chosen by file extension in `extract.py`, and the index only ever sees plain text, so
another format needs only another reader.

## How well it works

On 164 questions about 84 company filings (12,013 pages). For the 156 that have an answer:

| Model | Text and index | Correct | Correct, with borderline ones |
|---|---|---|---|
| Local `qwen3.5:9b`, 32k context | PDF text, Tantivy (first version) | 115 (74%) | 123 (79%) |
| Local `qwen3.5:9b`, 32k context | Docling, SQLite FTS5 (earlier) | 112 (72%) | 119 (76%) |
| `gemini-3.5-flash-lite`, with extra search keywords | Docling, SQLite FTS5 (earlier) | 134 (86%) | 141 (90%) |

All three correctly declined the 8 questions with no answer. The two Qwen runs are too close to
call either better. The Gemini run differs from the others in more than the model, and the answers
were reviewed by an AI coding assistant, not by a person. The local model took about two minutes a
question on a 16 GB Apple M1 Pro.

Since then, table columns are lined up, `search` can look for exact text, and pictures can be read.
Each was checked on part of the questions, and all 164 have not been run again:

| Change | Questions | Correct, before to after |
|---|---|---|
| Table columns lined up | 38 filings questions, 22 of them chosen because earlier runs differed | 29 to 28 |
| Exact search | 40 that had used an earlier exact-text tool | 27 to 29 |
| Pictures read | 10 answered in pictures | 1 to 6 |
| Pictures read | 30 others | 25 to 24 |

These runs used the command line, not the service. Extra keywords are off by default and are not
available to agents yet. Details: [results](docs/RESULTS.md),
[baseline and known limitations](docs/METHODOLOGY.md) and
[why search misses pages](docs/SEARCH_ANALYSIS.md).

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

The model must support tool calling. Set the name of one you have: the built-in default,
`qwen3.5:9b-32k`, is a variant made for the evaluation and cannot be downloaded.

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

Put your PDFs in `pdfs/`, then:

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
| `SEARCH_MONKEY_MODEL` | `qwen3.5:9b-32k` (Ollama; set your own), `gemini-3.8-flash` (Gemini), `claude-opus-5-6` (Claude), none (OpenAI) |
| `GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | none |
| `SEARCH_MONKEY_GEMINI_RPM` | `14` requests a minute (0 turns pacing off) |
| `SEARCH_MONKEY_LLM_URL` | the provider's own; `http://127.0.0.1:11434` for Ollama |
| `SEARCH_MONKEY_NUM_CTX` | `32768` (Ollama), `128000` (OpenAI), `200000` (Gemini, Claude) |
| `SEARCH_MONKEY_KEYWORDS` | off; `1` also searches for terms the model suggests once per question |
| `SEARCH_MONKEY_VISION_MODEL` | off; an Ollama model that reads scanned pages, charts and diagrams |
| `SEARCH_MONKEY_THINK` | off; `1` enables thinking on Ollama |
| `SEARCH_MONKEY_PDF_DIR`, `SEARCH_MONKEY_INDEX` | `pdfs/`, `data/index/` |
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

With the filings in `pdfs/`, run `search-monkey ingest`, then a sample of the questions:

```bash
.venv/bin/search-monkey eval --sample 10
```

Each run is saved in `data/eval/` and tracked with MLflow. To browse the runs:

```bash
MLFLOW_DISABLE_TELEMETRY=true .venv/bin/mlflow ui --backend-store-uri sqlite:///data/mlflow.db --port 5001
```

## Tests

```bash
.venv/bin/python -m pytest
```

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
  extract.py    a PDF to plain text, page by page (PDFium)
  figures.py    scans, charts and diagrams to text, with a vision model
  store.py      the Tantivy index
  ingest.py     change detection, reading, catalogue
  tools.py      list_docs, search, read_pages
  keywords.py   optional extra search terms
  llm.py        the only code that talks to a model (Ollama, Gemini, OpenAI-style, Claude)
  agent.py      question loop, citation check, log
  evaluate.py   scoring
  tracking.py   MLflow
  remote.py     documents that a control plane fetches
  cli.py
  server/       the agent service
    agent_config.py  the YAML file      jobs.py        question queue
    new_agent.py     search-monkey new
    app.py           REST, ports, serve  mcp_server.py  MCP tools
    access.py        sign-in, bindings, roles
    oidc.py          checks signed tokens (JWT)
    security.py      token, Host, Origin locks.py       one writer per agent
    ingestion.py     watcher, log        ingest_worker.py  reads files in its own process
    checks.py        check questions, schedule, health
    history.py       checks and users' questions, in SQLite
    heartbeat.py     tells the control plane how the agent is
    static/          the web page
  control/      the control plane
    app.py           API and web page     auth.py        sign-in, API tokens
    agents.py        agents' settings     db.py          SQLite database
    supervisor.py    keeps agents running alerts.py      webhooks
    launcher.py      Docker containers    kube_launcher.py  Kubernetes pods
    gateway.py       agents' way to models and documents
    proxy.py         people's way to agents
    stores.py        S3 buckets, shares   import_agent.py   search-monkey import
    settings.py      its environment      restored.py    after a backup is put back
    make_token.py    a first API token    static/        the web page
deploy/         runs the control plane with Docker
  kubernetes/   the same on Kubernetes
examples/       a sample agent.yaml, access.yaml and checks.yaml
docs/           guides, results, and the README's pictures
eval/           test questions and review aids
tests/
```
