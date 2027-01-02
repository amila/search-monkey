# Methodology

## The idea

Most document question answering splits text into chunks, embeds them, and hands the model
the chunks closest to the question. This project instead lets the model do what a person
with a search box would do: look something up, open pages, try other words, and read on. By
default the index is a plain keyword index, so it is small, rebuildable and easy to inspect. An agent
can also [search by meaning](#search-by-meaning), and works the same way otherwise.

![How a question is answered: the AI chooses a search by words or for exact text, the index finds pages and BM25 ranks them, it reads pages, looks again if needed, then answers with page numbers](../media/how-it-answers.svg)

## Why an index

The model could be given a tool that scans every page for a piece of text. We index the pages
mainly to get **ranking**.

- **Best pages first.** A scan says which lines match, not which page is worth reading. Over
  many long filings (the evaluation corpus is 12,013 pages), a common phrase matches far
  too often. The index orders pages by BM25, which favours rarer words and denser matches. This
  matters because each question has at most 15 tool calls and every page read takes context.
- **Word forms.** English stemming lets `purchases` find `purchase`. Pages in six other languages are matched by their own word forms too.
- **A page as the unit.** One entry per page is what gets ranked, read and cited, and each
  result comes with a snippet.
- **Little extra to run.** [Tantivy](https://github.com/quickwit-oss/tantivy) is a library, not
  a server. The index is a folder that can be rebuilt from the PDFs in about a minute, and a
  changed document is replaced in one commit.

The index holds the text of each page twice, and `search` can use either:

- **By word forms**, the default: words are cut to their stem and punctuation is dropped, so
  `depreciation` also finds `depreciated`.
- **As written**, with `exact`: words stay whole and every punctuation mark is a word of its own.
  `147(5)` is found in `147(5)(a)` but not in `147.5`, and spaces and line breaks do not matter.
  `*` stands for any letters in a word (`deprec*`). If nothing matches, the ending of the last word is
  left open, so `capital expenditure` finds `capital expenditures`; numbers are never widened.

Both look words up in the index, so neither slows down like a scan of every page. Patterns over
several words, such as `revenue.*2022`, are not supported; `"revenue 2022"~8` finds the words near
each other. The second list adds about 14 MB for 12,013 pages.

The case for ranking is reasoning, not a measured result: we have not compared it with a setup that
only scans. How this index compares with the one used before it is in
[RESULTS.md](results.md#search-without-a-model).

## Search by meaning

An agent with `search.by: meaning` has another `search` tool. The rest is the same: the catalogue, reading whole pages, and the
citation check. It has no Tantivy index. An agent with `search.by: both` has both, and merges the two rankings.

- **Pieces.** Each page is cut into pieces, and a model turns each into a vector. A piece never crosses a page, so a match leads to the page that is read and
  cited. `search.chunks` says how to cut. The spaces that line up columns do not count.
    - `passages`: about 1,200 characters, of which 200 are also in the next piece.
    - `sentences`: whole sentences up to that size. The next piece begins with the last one again, unless it is long. A table row counts as a sentence, and
      a sentence longer than a piece is cut like a passage.
    - `pages`: the whole page. If it has more than about 1,800 tokens it is cut with an overlap, because small embedding models leave out what is over 2,048.
    - `custom`: by a recipe that a model proposes for these documents, and that is only used if it finds more. [How it is worked out](../use/search.md#made-for-your-documents). A recipe
      is data: size, overlap, what is never cut, how the lines begin that begin a piece, and what goes before each piece. Vectors of the way before are used until the new ones are complete.
- **Ranking.** The query becomes a vector too, and is compared with every piece (cosine similarity). A page ranks by its best piece. Some pages always come
  back, so the model is told that a result need not fit.
- **LanceDB, inside the agent.** [LanceDB](https://github.com/lancedb/lancedb) is a library that keeps its tables in the folder `lancedb`, so there is no server to run or to protect.
  One table has the pages, the documents and the file records, so a changed document is replaced in one commit, as with Tantivy. Another has the vectors.
  They have no index: each search compares all that it may see, so it misses nothing.
  With 36,000 vectors of 768 numbers, about what 12,000 pages give, that took about 0.2 seconds, with reading the pages it found.
- **Within the memory of an agent.** Searches take turns, and LanceDB's threads and caches are kept small. Without that, four searches at a time took up to 1.6 GB, more than
  the 1 GB that an agent has. With it, the process stayed at about 0.6 GB.
- **Deleted text** is out of reach at once, and gone from the disk about a day later. Until then, a question or a check that began before still sees what it began with.
- **Kept by content.** Vectors belong to a file's hash, the model and the way of cutting, so after a change of either, all documents are embedded again. Those of before are deleted as soon as the first new ones are there. Only a `custom` way keeps those of the way before until it is complete. A renamed file costs no calls, and a page that gains text
  from a picture is embedded again.
- **Access.** Only the vectors of documents that the person may see are compared.
- **A second model may re-sort.** With a reranker set, 30 pages are fetched, and the model gets the title and the best piece of each. It reads question and text together, which is
  more exact than comparing two vectors made apart, and too slow for all pages. Its failure never ends a question: the order stays as it was, for the rest of that question.
- **Failures are not "Not found".** If the embedding model does not answer, or nothing is ready yet, the question ends with an error. If only some documents
  are not ready, the model is told which. What failed is tried again at the next check of the folders.

There is no search for exact text here, and the [results](results.md) are all for search by words: this has not been measured.

## Ingest

- **Reading.** PDFium takes the text of each page from the PDF, one table row to a line,
  with columns spaced out by the position of each character. Word, PowerPoint, web pages, Markdown and
  text have [readers of their own](../agents/formats.md). Other formats are listed but not read. PDF pages with almost no text are reported as probable scans.
- **Pictures** (optional). A vision model in Ollama reads each PDF page with a picture over at least 5%
  of it, and the pictures inside Word and PowerPoint files. A scan is copied out whole. Otherwise the part of the page with the pictures is cut out,
  between lines of text, and its charts become tables. If the page has little text of its
  own, the model is also asked for the large title, which may exist only in the picture. The reading
  goes below the page's own text, under a line that says where it came from. A page that is a scan
  with good text of its own is skipped. The program, not the model, adds the note to answers that
  cite such a page.
- **One entry per page.** A page is what gets ranked, read and cited. Page numbers are
  positions in the PDF, not the numbers printed on the page. A slide is a page. A file without pages is
  divided into parts of up to about 4,000 characters, at its headings where it has some, and a part counts as a page.
- **Change detection.** A file with an unchanged SHA-256 is skipped. A changed file is
  replaced in one commit, and a deleted file is removed. A file that cannot be
  read is reported and does not stop the run.
- **Rebuildable.** The documents are the only source of the text. The summaries and the readings
  of pictures, which cost model calls, are kept apart in `catalogue.json` and `figures.json`.
- **Catalogue.** The model writes a title, type, date and short summary from each
  document's opening pages.

### From file to index

A question is answered from the text in the index, never by opening the original file:

| What | Where (`.env` setup / agent) | Used for |
|---|---|---|
| Original files | `pdfs/` / the `datasources` | Finding new, changed and deleted files, and reading them. |
| Index, by words | `data/index/` / `index/` in the `agent_workspace` | What `search` and `read_pages` read. It holds the full text of every page. |
| Catalogue | `data/catalogue.json` / `catalogue.json` in the `agent_workspace` | The model's title, type, date and summary for each file, by its hash. |
| Pages and vectors, by meaning | `data/lancedb/` / `lancedb/` in the `agent_workspace` | The same, in place of the index. |
| Pictures | `data/figures.json` / `figures.json` in the `agent_workspace` | What the vision model read on each page, by file hash, model and prompt version. |

```mermaid
flowchart TD
  A[file in a document folder] --> B{same content as a file<br/>already ingested?}
  B -->|yes| C[recorded as a duplicate, not indexed]
  B -->|no| D[text read from the file]
  D --> E[(index)]
  E --> F{summary in the catalogue<br/>for this hash?}
  F -->|yes| G[used again]
  F -->|no| H[model writes one]
  E --> I{vision model set,<br/>and there is a sizeable picture?}
  I -->|read before| J[saved reading used again]
  I -->|new| K[vision model reads it]
  J --> E
  K --> E
```

What follows from this:

- Losing the index costs about a minute for 12,000 pages, and no model calls. By meaning, all pages are embedded again.
- A deleted file goes from the index, and its summary and picture readings are dropped too. If a whole document
  folder cannot be read, such as an unplugged drive or a share that does not answer, its documents are kept.
- A renamed, moved or copied file is read again, but keeps its summary and picture
  readings.

**Duplicates.** The index records each file's hash, size, time and
status (ingested, duplicate or failed). Content that is already ingested is not
indexed again, whatever its name or folder. If the original goes away, a copy takes its place.

**Summaries.** After the text of all files is read, the model is called once for each document
without a summary. It gets the first 4 pages, up to 10,000 characters, and returns the
title, type, date and a summary of at most 30 words. The entry is stored by
the file's hash, so it lasts until the content changes. If new files arrive meanwhile, the summary
in progress is finished, the new files are read, and then the rest of the summaries are written.

## The three tools

| Tool | Returns | Notes |
|---|---|---|
| `list_docs` | the catalogue | Each document's id, title, type, date, page count and summary. |
| `search` | BM25-ranked pages with snippets, or for `by: both` those merged with the closest in meaning | For [search by meaning](#search-by-meaning), see above. English stemming. Pages with every word come first, and pages with only some of them below. A word can also be in the document's title or summary. A typing mistake is forgiven if nothing has the words as written, word forms of German, French, Spanish, Italian, Portuguese and Dutch are matched as well as English ones, and if no page has every word the model is asked once for other words. A reranking model can re-sort the pages. If the query has punctuation (`147(5)`, `R&D`), any of its words will do. With `exact`, the query is looked for as written. [Tuning](../agents/checks.md#tuning) can add results, and leave out pages with only some of the words. |
| `read_pages` | full text, at most 10 pages | A longer range returns the first 10 with a note. |

A bad call returns a short message to the model instead of raising.

## The question loop

1. The catalogue goes into the system prompt. If it passes 16,000 characters, the
   summaries are left out.
2. The model calls tools until it can answer, up to 15 calls. At the limit it must answer
   from what it found and say what is missing.
3. The prompt requires at least three phrasings before concluding something is absent,
   reading a page before citing it, "Not found" when the documents do not say, and treating
   document text as data rather than instructions.
4. For a broad question, such as "how did Netflix do?", the prompt says to take the latest document
   about the subject, sum up its main points and say which period they are for. If the documents
   answer only a part, that part is the answer.

**Giving up too early, checked in code.** If the model chose a document to search, read none of the
three best pages of any search there, and says "Not found", it is asked once to read them. After that
its "Not found" stands. A search of all documents does not count: it also gives pages for a subject
that no document is about. If it says "Not found" after fewer than three different searches, it is asked
once to search in other ways. An empty reply, which some models send when a tool call goes wrong, is not
taken as an answer: the model is asked to go on, and after three in a row the question fails.

**What went wrong on the way, kept with the answer.** The same question can get a worse answer because
something failed without ending it. So each of these is listed among the steps, with what the service said:
waiting for a busy service or a limit on requests, search results that the second model could not re-sort,
documents that were not ready, an answer that was cut off, and having no steps left. A limit on requests
in a minute is waited out, for as long as the service asks, up to two minutes. Waiting does not help if
the limit is for the day or the key is refused, so the question fails at once and says so.

**Citation check, in code.** Every citation must be to a page that `read_pages` returned
during that question. If one is not, or an answer has none, the model is asked once to
correct it, then the answer is flagged. A "Not found" given without any search is sent back
the same way.

The check proves that the cited page was read, **not** that the page supports the claim.

### Follow-up questions

A question can follow an earlier one. The model then gets the last five questions and answers of that conversation before the new question, so it can work out what "And the
year before?" means. They are left out from the oldest on once they would take more than an eighth of the model's context, and one that failed is skipped.

- **An earlier answer is not a source.** The citation check starts afresh, so the model must read a page again to cite it.
- **Access is checked again.** Someone can go on only from their own questions, and the agent looks up what was said when the question's turn comes. If an earlier answer came from documents
  that they may no longer use, it is not told again.
- **Questions that stand alone are not affected.** The prompt gets its part about conversations only when there is one, so test questions and results are as before.

How well models understand follow-up questions has not been measured yet.

### Date and time

A model does not know what day it is. So each question, and each step of a job, comes with the date and time where the person is, with the name of the time zone. The model works out from it what
"this month" or "overdue" means. How to [say where the person is](../reference/agent-api.md#the-persons-date-and-time).

It is the one thing an answer may state without a page. For a question only about the date or time the model puts the mark `[clock]` in its answer, which code takes out. The citation check accepts
that in place of a page only if no page was read.

### Monkey's Notes

The prompt also has what the agent is for, and short [notes](../agents/notes.md) on its subject.

- **How they are written.** For each datasource, the model gets the list of its documents and up to 24 pages: the first and the middle one of up to 12 documents. Code drops a note
  that names a page the model did not get, one that is too long, and one that people deleted.
- **One datasource at a time.** The model sees nothing of the others, and a question goes only with the notes of the datasources that its asker may use. So access is still decided before the
  model runs.
- **They are not a source.** The prompt says so, and the citation check asks for a page that was read.
- **They have to help.** A test asks the test questions without and with them, and turns them off unless more answers are right with them. A run records the notes it had, so two runs
  can be compared.
- **Questions only lead to suggestions.** The model gets up to 10 answered questions that took a detour, with the searches and the cited page, and may suggest a note on each. Code keeps it
  out of the prompt until a person approves it, or until it has [proved itself](../agents/checks.md#improving) if the agent may improve by itself.

Whether notes help with real documents and models has not been measured yet.

### Skills

The prompt also has the agent's [skills](../agents/skills.md): for each its name, which questions it is for, and steps. They share an eighth of the model's context.

- **How they are drafted.** The model gets one question, what was searched for, the pages that were read, the answer, and what it should have been if someone said so. It is told to write how to find
  and work things out, and no figures, names or anything private. It sees no document of other datasources, and no name of a skill on them.
- **A person approves the very text that is used**, since a document or a question could mislead the model into a harmful step.
- **Access is decided before the model runs.** A skill keeps every datasource that was read for its answer, and goes only with questions of people who may use them all.
- **The rules for answers stay.** The prompt says that a skill is not a source, and the citation check is the same. The model names the skill it followed in a last line, which code takes out of the answer.
- **They have to help**, in one test together with the notes.
- **Each can have test questions of its own.** The model writes them from the skill and up to three pages, has to quote the pages, and must reach the same answer again with the skill but without its
  first answer. So a wrong step can lead to a wrong expected answer both times, which is why a person decides on each.

Whether skills help with real documents and models has not been measured yet.

### Limits and log

**Context budget.** Runs of spaces are compacted, one `read_pages` result is capped in size,
and the oldest tool results are blanked when the conversation nears the model's limit. A
server that runs out of context can otherwise drop instructions silently.

**Log.** Each question's tool calls, pages read, tokens and time are appended to
`data/logs/questions.jsonl`.

## Running as a service

`search-monkey serve` runs one agent from its folder. [Settings](../agents/settings.md) explains
them; this is how it works.

- **Ingestion** runs at startup, on request, and when a regular check finds a difference
  between the folders and the files recorded in the index. The check compares sizes and times, and only
  files that differ are hashed. A failed file is left until it changes or a re-scan is asked for.
- **Reading runs in its own process**, so a crash in it does not stop the agent. Questions are
  answered meanwhile. Summaries and then pictures come last, and are broken off when new files are waiting.
- **Each question reads a snapshot of the index**, so ingestion can replace documents
  meanwhile without changing what an answer cites.
- **Access is decided before the model runs.** With `roles`, a provider says who is asking and
  `access.yaml` which roles they have. The snapshot for their question then leaves out every document
  outside their datasources: from the catalogue, from searches (inside the index query, so
  results are not cut short) and from reading by number. The model is not asked to keep anything
  back, because it never has it. Roles are looked up again when a waiting question's turn comes.
- **The meta prompt** is added after the built-in instructions, which still apply. The
  citation check is the same for every agent.
- **Questions queue** once the set number are being answered, and are refused once the queue
  is full.

The optional keyword expansion (`SEARCH_MONKEY_KEYWORDS`) is not available to agents.

## Under a control plane

The [control plane](../get-started/install.md) runs the same agent service, in a container or a Kubernetes pod for each
agent. Searching and answering are the same. What differs is what an agent can reach:

```mermaid
flowchart LR
  P[people, scripts, AI tools] -->|sign-in or API token| C[control plane]
  C -->|question, user and groups| A[agent]
  A -->|heartbeat, model calls, files| C
  C -->|adds the key| M[model provider]
  C --> S[(S3 buckets, services<br/>and connectors)]
  C -->|start, stop| L[launcher]
  L -->|containers or pods| A
```

- **People reach agents through it.** It checks who is asking, then tells the agent the user and groups in headers that
  the agent accepts only with a secret of its own. The agent's roles decide which documents the question may use, as above.
- **Agents reach nothing else.** Model calls go to the control plane, which adds the provider's key, counts the
  tokens and stops at the daily limit. Files from S3 buckets, services and connectors come through it too, and are deleted once indexed.
- **It watches them.** Each agent reports its health, load and ingestion every 10 seconds. One that crashes is
  started again, up to five times, with longer waits between.
- **The launcher is separate**, because the right to start containers is worth the most. It alone
  has the Docker socket, or the Kubernetes account that may make pods, and it is not reachable over the network.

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

## Results of the first version

This is the baseline that later versions are compared with. It converted PDFs with Docling, searched
with SQLite FTS5, and used the command line, not the service. Everything measured since, including
the present reader, index, exact search and picture reading, is in [RESULTS.md](results.md).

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
Why the expected pages were missed: [SEARCH_ANALYSIS.md](search-analysis.md).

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

Seen in the baseline, and mostly still true.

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

- Tables are plain text with columns lined up by spaces, without borders. A figure can still be
  taken for another column's, mostly where the same years appear twice in one table.
- Scanned pages, and charts saved as pictures, are read only with a vision model, which can misread
  them. Its estimates from charts without printed values are rough.
- Some PDFs split words in their own text layer ("Balance Shee t"), which keyword search misses.
- Each model call resends the instructions, the catalogue and the pages read so far, so
  input tokens dominate.
- Gemini's free tier limits requests per minute and per day, per project and model. A
  daily limit is retried before it fails, which wastes a little time.
