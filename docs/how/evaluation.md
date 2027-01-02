# Evaluation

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

Search by words has changed since these runs: it also finds pages with only some of the words, forgives typing mistakes, and looks for other words once when no page
has them all. That has not been measured.

These runs used the command line, not the service. Extra keywords are off by default and are not
available to agents yet. Details: [results](results.md),
[baseline and known limitations](methodology.md) and
[why search misses pages](search-analysis.md).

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
