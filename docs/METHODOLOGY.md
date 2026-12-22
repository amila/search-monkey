# Methodology

## The idea

Most document question answering splits text into chunks, embeds them, and hands the model
the chunks closest to the question. This project instead lets the model do what a person
with a search box would do: look up words, open pages, try other words, and read on. The
index is a plain keyword index, so it is small, rebuildable and easy to inspect.

```mermaid
flowchart LR
  subgraph Ingest ["Ingest: once, then only changed files"]
    A[documents] -->|Docling| B[markdown, one file per page]
    B --> C[(SQLite FTS5<br/>one row per page)]
    B -->|model| D[catalogue entry per document]
    D --> C
  end
  subgraph Ask ["Ask: every question"]
    E[question + catalogue] <--> F[model]
    F <-->|search, grep, read_pages| C
    F --> G[answer with citations]
    G --> H[citation check]
  end
```

## Why SQLite FTS5 and not just grep

The text is already on disk as one markdown file per page, so the model could be given
nothing but grep. We index it mainly to get **ranking**.

- **Best pages first.** Grep says which lines match, not which page is worth reading. Over
  many long filings (the evaluation corpus is 12,013 pages), a common phrase matches far
  too often. FTS5 orders pages by BM25, which favours rarer words and denser matches. This
  matters because each question has at most 15 tool calls and every page read takes context.
- **Word forms.** Porter stemming lets `purchases` find `purchase`.
- **A page as the unit.** One row per page is what gets ranked, read and cited, and each
  result comes with a snippet.
- **Little extra to run.** SQLite is a library inside Python, not a server. The index is one
  file that can be rebuilt from the markdown, and a changed document is replaced in one
  transaction.

Grep is still one of the model's tools, for exact strings and patterns such as `147(5)` or
`T4-A`, which the FTS5 tokenizer splits at punctuation. It is a Python regex scan over the
page text in the same database, and returns hits in document and page order.

This is the reasoning behind the design, not a measured result: we have not compared it
with a grep-only setup.

## Ingest

- **Extraction.** Docling converts each file to markdown, keeping tables. PDFs are split by
  page and slide decks by slide. Word, HTML, Markdown, CSV and spreadsheets have no pages, so
  they are cut into parts of about 3,000 characters, which is what their citations refer to.
  Only PDFs have been evaluated. Text
  is not HTML-escaped, so `R&D` stays searchable. OCR is off by default, and pages with
  almost no text are reported as probable scans.
- **One row per page.** A page is what gets ranked, read and cited. Page numbers are
  positions in the PDF, not the numbers printed on the page.
- **Change detection.** A file with an unchanged SHA-256 is skipped. A changed file is
  replaced in one transaction, and a deleted file is removed. A failed or partial
  conversion is reported and does not stop the run.
- **Rebuildable.** The markdown is the durable copy. The database can be rebuilt from
  it without converting again, or held in memory.
- **Catalogue.** The model writes a title, type, date and short summary from each
  document's opening pages.

### From file to index

A question is answered from converted text, never by opening the original file. There are
three layers:

| Layer | Where (`.env` setup / agent) | Used for |
|---|---|---|
| Original files | `pdfs/` / the `datasources` | Finding new, changed and deleted files, and converting them. |
| Markdown | `data/markdown/` / `markdown/` in the `ingested` folder | The durable copy of the text: a folder per document, a file per page, and a `meta.json` with the file's hash and catalogue entry. |
| Index | `data/docs.db` / `docs.db` in the `ingested` folder | What `search`, `grep` and `read_pages` read. It holds the full text of every page. |

The original files decide what is in the index, and the markdown supplies its text:

```mermaid
flowchart TD
  A[file in a document folder] --> B{same content as a file<br/>already ingested?}
  B -->|yes| C[recorded as a duplicate, not indexed]
  B -->|no| D{markdown saved<br/>with the same hash?}
  D -->|yes| E[text reused]
  D -->|no| F[converted with Docling,<br/>markdown saved]
  E --> G[(loaded into docs.db)]
  F --> G
  G --> H{has a summary?}
  H -->|no| I[model writes the catalogue entry]
```

What follows from this:

- Losing `docs.db` costs seconds. It refills from the markdown, titles and summaries included.
- Markdown without its original file is not enough: the document counts as deleted, and its
  index entry and markdown are removed. If a whole document folder is missing, such as an
  unplugged drive, its documents are kept.
- Markdown edited by hand is not picked up, because only the original files are checked.
- A renamed, moved or copied file keeps its converted text, because it is matched by hash.

**Duplicates.** The `files` table in the index records each file's hash, size, time and
status (ingested, duplicate or failed). Content that is already ingested is not converted or
indexed again, whatever its name or folder. If the original goes away, a copy takes its place.

**Summaries.** After all files are converted, the model is called once for each document
without a summary. It gets the first 4 pages, up to 10,000 characters, and returns the
title, type, date and a summary of at most 30 words. The entry is kept until the file's
content changes.

## The four tools

| Tool | Returns | Notes |
|---|---|---|
| `list_docs` | the catalogue | |
| `search` | BM25-ranked pages with snippets | Porter stemming. If the query is not valid FTS5 syntax (`147(5)`, `T4-A`), each term is quoted and joined with OR. |
| `grep` | exact or regex matches | Tries the exact text first, because `147(5)` as a regex means `1475`. |
| `read_pages` | full markdown, at most 10 pages | A longer range returns the first 10 with a note. |

All values are bound as SQL parameters; the model never writes SQL. A bad call returns a
short message to the model instead of raising.

## The question loop

1. The catalogue goes into the system prompt. If it passes 16,000 characters, the
   summaries are left out.
2. The model calls tools until it can answer, up to 15 calls. At the limit it must answer
   from what it found and say what is missing.
3. The prompt requires at least three phrasings before concluding something is absent,
   reading a page before citing it, "Not found" when the documents do not say, and treating
   document text as data rather than instructions.

**Citation check, in code.** Every citation must be to a page that `read_pages` returned
during that question. If one is not, or an answer has none, the model is asked once to
correct it, then the answer is flagged. A "Not found" given without any search is sent back
the same way.

The check proves that the cited page was read, **not** that the page supports the claim.

**Context budget.** Table padding is compacted, one `read_pages` result is capped in size,
and the oldest tool results are blanked when the conversation nears the model's limit. A
server that runs out of context can otherwise drop instructions silently.

**Log.** Each question's tool calls, pages read, tokens and time are appended to
`data/logs/questions.jsonl`.

## Running as a service

`search-monkey serve` runs one agent from a YAML file. [AGENTS.md](AGENTS.md) explains the
settings; this is how it works.

- **Ingestion** runs at startup, on request, and when a regular check finds a difference
  between the folders and the `files` table. The check compares sizes and times, and only
  files that differ are hashed. A failed file is left until it changes or a re-scan is asked for.
- **Conversion runs in its own process**, so a crash in it does not stop the agent and its
  memory is freed afterwards. One process at a time converts on a machine, however many
  agents there are.
- **With a local Ollama model**, running questions are finished, new ones are held and the
  model is unloaded before converting, because both may not fit in memory.
- **Each question reads a snapshot of the index**, so ingestion can replace documents
  meanwhile without changing what an answer cites.
- **The meta prompt** is added after the built-in instructions, which still apply. The
  citation check is the same for every agent.
- **Questions queue** once the set number are being answered, and are refused once the queue
  is full.

The evaluation below used the command line, not the service. The optional keyword expansion
(`SEARCH_MONKEY_KEYWORDS`) is not available to agents.

## Evaluation

`search-monkey eval` scores three things separately:

- **Page found:** an expected page was read, from each expected document.
- **Answer correct:** first a code check (if the expected answer is one number and it
  appears nowhere in the answer, it is wrong), then the model judges. Figures within 1% are
  treated as equal. "Not found" for an answerable question is marked wrong without judging.
- **Correct refusals:** questions with no answer that got "Not found".

It also records false refusals, flagged citations, tool calls, tokens, seconds and a cause
for each failure. Each run is saved under `data/eval/` and logged to a local MLflow store
with fingerprints of the prompt, code, questions and documents. MLflow telemetry is off.

## Results

Later runs, with extra search keywords and with Gemini on the full index, are in
[RESULTS.md](RESULTS.md).

### Full baseline: local `qwen3.5:9b-32k`, all 84 filings (12,013 pages)

All 164 questions, run on a 16 GB Apple M1 Pro.

| | Automatic score (Qwen grading itself) | Hand review |
|---|---|---|
| Correct, 156 questions with an answer | 107 (69%) | **112 (72%)**, or 119 (76%) with borderline ones |
| Correct refusals, 8 no-answer questions | 6 | **8** |
| Correct, all 164 | 113 (69%) | 120 (73%) |

- **Page found:** 89 of 156 (57%). Many answers were right from a different page than the
  annotated one, so this understates retrieval.
- **Per question, on average:** 126 seconds, 5.5 tool calls, about 67,000 tokens.
- **Citations flagged:** 15% of answers.
- **Cross-document questions** were weakest: 1 of 6 clearly correct.

The 37 wrong answers by cause:

| Cause | Questions |
|---|---|
| Right filing, expected page not read | 16 |
| Expected filing not read | 11 |
| Read the right page, still wrong | 10 |

About half of the 37 were the model saying it could not find or calculate something.
Why the expected pages were missed: [SEARCH_ANALYSIS.md](SEARCH_ANALYSIS.md).

The hand review is by an AI coding assistant, and no person has verified it. "Borderline"
means the main conclusion is right but a detail is missing or wrong.

Targets set at the start were 90% page found and 85% answer correct. Neither is met.

### Earlier comparison with Gemini, partial index

The same 27 questions, with about 34 of the 84 filings converted. Do not compare these
with the full baseline.

| | Local `qwen3.5:9b-32k` | `gemini-3.5-flash-lite` |
|---|---|---|
| Correct, 23 questions with an answer (hand review) | 16 (70%) | 20 (87%) |
| Correct refusals, 4 questions | 4 | 4 |
| Page found | 10 of 23 (43%) | 19 of 23 (83%) |
| Average seconds per question | 80 | 27 |

This is not model against model only: the Gemini run also had a much larger context, larger
reads, and the fix that returns 10 pages instead of refusing a longer range. Figures are
first attempts.

## What has gone wrong, and why

- **Expected page not read.** The largest cause with the local model. Questions use analyst
  terms ("capital expenditure") while statements use line items ("purchases of property,
  plant and equipment").
- **Arithmetic on the wrong line**, such as net loss including minority owners instead of
  the company's own.
- **Units**, such as reporting thousands as millions.
- **Declining to calculate** a ratio because the filing does not name it.
- **The judge.** It can pass an answer whose conclusion is right and supporting detail is
  wrong, because it grades the conclusion.
- **The judge, too strict.** It also failed correct answers, for example over rounding or
  over a refusal that did not open with "Not found".
- **The test data.** For `financebench_id_00585` (Boeing's effective tax rate) the expected
  answer has the opposite signs to the filing, and one Pfizer question expects a spin-off
  that finished in 2020. Some questions name no company, which cannot be answered fairly
  across 84 filings. The questions are left unchanged.

## Known limitations

- Docling drops running headers and footers, including any reference numbers in them.
- Some PDFs split words in their own text layer ("Balance Shee t"), which keyword search misses.
- On a 16 GB Apple M1 Pro, a 9B local model and Docling conversion cannot run at once.
- Conversion is slow: roughly 1.1 to 1.5 seconds a page on that machine.
- Each model call resends the instructions, the catalogue and the pages read so far, so
  input tokens dominate.
- Gemini's free tier limits requests per minute and per day, per project and model. A
  daily limit is retried before it fails, which wastes a little time.
