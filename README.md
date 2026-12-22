<p align="center">
  <img src="assets/logo/logo-lens.png" width="220" alt="A cartoon monkey in a detective hat, seen through a magnifying glass">
</p>

# search-monkey: question answering over documents without embeddings

Ask a question in plain English about a folder of documents and get an answer with page
citations. A language model searches a SQLite FTS5 keyword index, reads the promising
pages, searches again if needed, then answers. There are no embeddings, no vector database
and no agent framework.

How it works, and how well: [docs/METHODOLOGY.md](docs/METHODOLOGY.md).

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
| `search-monkey eval` | Runs and scores the test questions. `--sample N`, `--ids a,b`, `--name`, `--resume DIR`, `--no-mlflow`. |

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
| `SEARCH_MONKEY_MODEL` | `qwen3.5:9b-32k` (Ollama), `gemini-3.8-flash` (Gemini) |
| `GEMINI_API_KEY` | none |
| `SEARCH_MONKEY_GEMINI_RPM` | `14` requests a minute (0 turns pacing off) |
| `SEARCH_MONKEY_LLM_URL` | `http://127.0.0.1:11434` |
| `SEARCH_MONKEY_NUM_CTX` | `32768` (Ollama), `200000` (Gemini) |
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
  llm.py        the only code that talks to a model (Ollama, Gemini)
  agent.py      question loop, citation check, log
  evaluate.py   scoring
  tracking.py   MLflow
  cli.py
eval/           test questions and review aids
tests/
```
