# Agent API and web page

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
- **Runs** and **Monitor and improve** show how well the agent does on questions whose answers you know,
  asked on a schedule you set, with the model, prompt and documents behind every score. Compare two runs to see what a change did, or use **Try a change** to run them with another model or prompt while the live agent stays as it is, or **Improvements** to have the agent [look for ways to do better](../agents/checks.md#improving). You decide
  what counts as healthy, deteriorating or poor, and whether the agent tells its users. See
  [Monitor and improve](../agents/checks.md).
- **Users' questions** keeps every question asked, with its answer and whether the person who asked [marked it as wrong](../agents/feedback.md), and can turn one into a test question.
- **Files** lists every file, including duplicates and failures, with its summary, and has the
  ingestion log.
- **What it knows** has what the agent [knows about its subject](../agents/notes.md), and its [skills](../agents/skills.md), to read, change and test.
- **What it learned**, for an agent that searches by meaning, shows the [pieces of text](../use/search.md#see-what-it-learned) in its vector database, and which come closest to a question.
- **Ask a question**, at the top of every view, holds a conversation with the agent and shows each search and page read. People can say whether an answer was right. Before the first question it offers up to four of the test questions to try, but not ones somebody asked, and not to people who may read only some of the datasources. A cited page opens beside the answer on a wide screen, and in a new tab otherwise. Earlier conversations are below it, and can go on.

With roles, people who do not `manage` the agent get only Ask a question, their own questions,
the names of their datasources, and what the agent learned from those.

Checks and questions are kept in `history.db`, beside `agent.yaml`. The ingestion log is in `logs/`
in the `agent_workspace`.

| | |
|---|---|
| ![An answer with the page cited and each step the agent took](../media/answer.png) | ![The agent's front page, with its addresses, datasources and health](../media/overview.png) |
| Every answer shows its cited pages and steps | The overview, with the agent's health |
| ![The file list while documents are being read](../media/ingesting.png) | ![The file search, with one document opened to show its summary](../media/file-details.png) |
| Progress as files are read | Search every file, with its summary and status |

| Address | What it does |
|---|---|
| `POST /api/ask` | `{"question": "..."}` returns the answer, citations, warnings and `add_ons`, the [add-ons](../use/add-ons.md) that it says something is from. A citation has the `path` and `page`, `place`, which says it in words, such as `p. 3`, `slide 3` or `part 3: Leave > Holidays`, the `address` of a [saved web page](../agents/formats.md#web-pages), and a `link` that [opens the cited document](../agents/formats.md#opening-a-cited-document). With `?wait=false` it returns an id at once. `"follows": "<id>"` asks a [follow-up question](#follow-up-questions). |
| `GET /api/questions`, `/api/questions/{id}` | Users' questions, newest first, with their status and tool calls. Among the tool calls, one named `trouble` says what went wrong at that moment (`said`, `detail`), how many seconds it then waited (`wait`), and whether the answer may be worse for it (`matters`). A question that failed has an `error`, and a `problem` with the same in plain words. Takes `q`, `limit` and `offset`, and `mine=true` leaves out those of others. `POST /api/questions` is how the web page asks. |
| `GET /api/ingest`, `/api/ingest/log` | What ingestion is doing now, and what it did. `POST /api/ingest` re-scans. |
| `GET /api/files` | Every file and its status. A file that was read but cannot be found by meaning yet has `"learned": false`. Takes `q`, `status`, `sort`, `limit` and `offset`. While one is being learned or waits for it, `"doing"` says `now` or `waiting`. |
| `GET /api/files/steps?path=...` | What was done to one file that was read, and what is left: reading, learning its meaning (with the pages done), describing it and reading its pictures. Each step is `done`, `now` or `waiting`. |
| `GET /api/learned`, `/api/learned/{id}` | For search by meaning: how many pieces each document has in the vector database, and the pieces of one, by its `doc_id`, with `limit` and `offset`. An agent that searches by words answers with status 404. |
| `POST /api/learned/search` | `{"query": "..."}` returns the closest pieces, 10 at most and one for each page. It calls the embedding model. |
| `GET /api/checks` | The agent's health and test questions. `PUT /api/checks` changes `questions`, `every`, `only_after_changes` or `tell_users`, `POST /api/checks/run` runs them now. |
| `GET /api/checks/drafts`, `/api/checks/drafts/{id}` | Drafts of test questions to decide on, and one with the text of its pages. |
| `POST /api/checks/drafts` | `{"count": 40}` has the model write drafts, 100 at most. With `skill`, the id of a [skill](../agents/skills.md#test-a-skill), they test that skill. `POST /api/checks/drafts/stop` ends it. |
| `POST /api/checks/drafts/{id}` | `{"decision": "good"}` or `"drop"`. With `good`, also what to change: `question`, `expected`, `not_in_documents`, `sources`. |
| `GET /api/checks/runs`, `/api/checks/runs/{id}` | Past checks, with `limit` and `offset`, and one with its answers and setup. `PUT /api/checks/runs/{id}` changes its `name` and `note`. |
| `GET /api/checks/compare`, `/api/checks/questions/{id}` | Two checks, `before` and `after`, on the questions they share, and one question in every check. |
| `POST /api/checks/try` | `{"model": "...", "meta_prompt": "..."}` starts a trial, `POST /api/checks/try/stop` ends it. `GET /api/checks/runs` takes `trials=only` or `trials=none`. |
| `GET /api/improvements` | How far the agent is with [improving](../agents/checks.md#improving): what has to come first, the first and the present score, what waits, what was tried, and what people asked in vain. `PUT` takes `{"mode": "off"}`, `"ask"` or `"self"`. |
| `POST /api/improvements` | Looks for improvements now. `POST /api/improvements/stop` ends it. Status 409 says what has to come first. |
| `GET /api/improvements/log` | What the last look did, step by step. `after=20` leaves out the first 20 entries. |
| `GET /api/improvements/past`, `/api/improvements/{id}` | Everything that was tried, with `limit` and `offset`, and one with its proof and its log. |
| `POST /api/improvements/{id}` | `{"decision": "apply"}`, `"dismiss"` or `"undo"`. |
| `POST /api/improvements/gaps` | `{"questions": ["..."]}`: these questions that people asked in vain are dealt with. |
| `GET /api/notes` | The [Monkey's Notes](../agents/notes.md), the `skills` and `skill_drafts`, and how their last test went. `PUT /api/notes` takes `{"on": false}` to stop using both. |
| `POST /api/notes`, `PUT /api/notes/{id}` | `{"source": "...", "text": "..."}` adds a note on a datasource, and `{"text": "..."}` changes one. `DELETE /api/notes/{id}` deletes it. |
| `POST /api/questions/{id}/feedback` | `{"right": false, "text": "..."}` says of an answer of your own that it was [wrong](../agents/feedback.md), with what it should have said. |
| `POST /api/questions/{id}/done` | For those who manage the agent: an answer marked wrong is dealt with. `GET /api/questions?wrong=true` lists those marked wrong. |
| `POST /api/notes/suggestions/{id}` | Approves a note [suggested from questions](../agents/notes.md#suggestions-from-questions), as it is or with another `{"text": "..."}`. `DELETE` turns it down for good. `GET /api/notes` lists them. |
| `POST /api/questions/{id}/skill` | Suggests an answer of your own as a [skill](../agents/skills.md). |
| `POST /api/skills`, `PUT /api/skills/{id}` | `{"name": "...", "when": "...", "steps": "...", "sources": ["..."]}` adds a skill on these datasources. The same without `sources` changes one. `DELETE /api/skills/{id}` deletes it. |
| `POST /api/skills/drafts/{id}` | Approves a draft with its `name`, `when` and `steps`, as they are or changed. `DELETE` turns it down. |
| `POST /api/notes/test` | Asks the test questions with and without the notes and skills. `POST /api/notes/test/stop` ends it. `GET /api/notes/test/log` has what it did, step by step, with `after` as for the improvements. |
| `GET /api/view?path=&page=&q=` | One cited page: a picture of a PDF page, a Word file, or else the text, as JSON. `/view?path=&page=&q=` is the page that shows it. `q`, the id of a question, has the passage of its answer marked. |
| `GET /api/documents`, `/api/agent`, `/health` | Indexed documents, the agent's details, and whether it is up. |
| `/mcp` | MCP over streamable HTTP, with the tools `ask` and `list_documents`. |

With [roles](../agents/access.md), every address but `/health` needs `Authorization: Bearer <token>`. Status 401 means that
the token was not accepted, and 403 that its owner has no role, or may not use that address. `/api/ask`,
`/api/documents`, `/api/agent`, `/api/questions`, `/api/learned`, `/api/view` and `/mcp` are for every role, each within its own
datasources and questions. The rest needs `manage`.

```bash
curl -s http://127.0.0.1:8420/api/ask -H 'Content-Type: application/json' -d '{"question": "What was the FY2018 capital expenditure?"}'
```

### Follow-up questions

A question stands alone, unless it says which one it follows. Every answer has an `id`. Send it as `follows`, and the agent knows what was said
before:

```bash
curl -s http://127.0.0.1:8420/api/ask -H 'Content-Type: application/json' -d '{"question": "And the year before?", "follows": "3f9c2a17b0de"}'
```

The tool `ask` of MCP takes `follows` too, and gives the id with each answer. Only whoever asked a question can go on from it, and only once it is finished and while
they may still see it. Otherwise the reply has status 400. [What the agent is told](../how/methodology.md#follow-up-questions).

### The person's date and time

The agent always knows the date and time. To have it right for where the person is, send the name of their time zone with a question, or with a job:

```bash
curl -s http://127.0.0.1:8420/api/ask -H 'Content-Type: application/json' -H 'X-Time-Zone: America/Toronto' -d '{"question": "Which contracts end this month?"}'
```

The web page does this by itself. The tool `ask` of MCP takes `time_zone`, which the AI tool fills in if it knows it, and the header works there too. Without either, the agent uses the time zone
that the same person had last time, if it knows who is asking, or else that of the computer it runs on. A name that does not exist counts as none. [What the agent is told](../how/methodology.md#date-and-time).

### Load and access

Two settings under `questions` control load. `concurrent` is how many questions are answered
at the same time: 4 by default, or 1 when the model runs on this machine. `queue_size` is how
many more may wait (50 by default); beyond that, new ones are refused with status 429.

By default only this machine can connect. Any other `server.host` needs an access token
(`auth_token_env`), sent as `Authorization: Bearer <token>`, or
[roles](../agents/access.md), which limit each person to certain datasources. Add `server.tls` for HTTPS;
without it the token crosses the network unencrypted.

## Checking a contract

| Request | Who | Does |
|---|---|---|
| `GET /api/recipes` | anyone | Lists the recipes: `id`, `title`, `summary`, `limits`, `inputs`, `steps` |
| `POST /api/recipes/{id}/runs` | anyone | Runs one. The body gives each input: text, a document's path, or a list of paths |
| `GET /api/recipe-runs/{id}` | who started it | `status`, `progress`, `results` |
| `POST /api/recipes` | managers | Adds a recipe file, `{"recipe": "...", "skills": {"name": "..."}}`, or a draft, `{"draft": {...}, "replaces": "id"}` |
| `POST /api/recipe-drafts/runs` | managers | Runs a draft without saving it: `{"draft": {...}, "given": {...}}` |
| `GET /api/recipes/{id}` | managers | The recipe file, and `draft` if it can be edited on the page |
| `DELETE /api/recipes/{id}` | managers | Removes an added recipe |
