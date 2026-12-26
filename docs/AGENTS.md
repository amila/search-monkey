# Setting up an agent

An agent (a "search monkey") answers questions about folders of documents. It is a folder
with an `agent.yaml` in it, and `search-monkey serve` runs it as a REST and MCP service with a web page.
This guide covers setting one up and what each setting changes. For how ingestion and
answering work inside, see [METHODOLOGY.md](METHODOLOGY.md).

It is about agents that you run yourself. In a [control plane](../deploy/README.md), you change the settings on
its web page instead, and it writes `agent.yaml` and `access.yaml` for you.

## Quick start

The [README](../README.md#quick-start) goes through this step by step. In short:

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
`openai` or `anthropic`) and `--documents` to use a folder you already have. It never changes a folder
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

## What connects to what

```mermaid
flowchart LR
  DS[datasources] --> I[ingestion]
  IN["ingest: watch, summaries, vision_model"] --> I
  I --> F[("agent_workspace:<br/>index, catalogue.json, figures.json, logs")]
  L["llm: provider, model, key"] -->|summaries| I
  F --> Q[question loop]
  L --> Q
  MP[meta_prompt] --> Q
  QS["questions: concurrent, queue_size"] --> Q
  R["roles: datasources, manage"] -->|which documents| Q
  A["access.yaml: providers, bindings"] -->|who has which role| R
  S["server: host, port, protocols, token, tls"] --> E[REST, MCP, web page]
  ND[name, description] --> E
  E --> Q
```

## Every setting

### The agent

| Setting | Default | What it connects to |
|---|---|---|
| `name` | the file's name | The web page's title, the MCP server name, and the wording of its tools. |
| `description` | none | Shown on the web page and given to MCP clients in the `ask` tool's description. A client's model uses it to decide **when to ask this agent**, so say what the documents cover. |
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
  index/          the Tantivy index that questions are answered from
  catalogue.json  titles and summaries written by the model
  figures.json    what a vision model read from pictures
  logs/           ingest.jsonl, worker.log, and questions.jsonl from the command line
  server.json     the agent's address, while it is running
  lock            stops a second process from using the folder
```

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

### `llm`: the model

The same model answers the questions and writes the summaries. Pictures are read by another setting,
[`vision_model`](#ingest-how-files-are-processed).

| Setting | Default | What it connects to |
|---|---|---|
| `provider` | `ollama` | `ollama`, `gemini`, `openai` (OpenAI or any server with the same API) or `anthropic`. With a hosted provider, questions and page text are sent to it. |
| `model` | `qwen3.5:9b-32k` (Ollama; made for the evaluation, so set your own), `gemini-3.8-flash` (Gemini), `claude-opus-5-6` (Anthropic) | Required for `openai`. It must support tool calling. |
| `api_key_env` | `GEMINI_API_KEY`, `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` | The **name** of the variable that holds the key. |
| `api_key` | none | The key itself. Prefer `api_key_env`, which keeps it out of this file. |
| `base_url` | the provider's own address | Another server: `http://gpu.lan:11434` for Ollama, or an address ending in `/v1` for `openai`. Not used for Gemini. An address on this machine also changes the default of `questions.concurrent`. |
| `context_tokens` | 32768 (Ollama), 200000 (Gemini, Anthropic), 128000 (OpenAI) | How much conversation the model is given before the oldest search results are dropped. For Ollama it is also the context size the model is loaded with, so more takes more memory. |
| `requests_per_minute` | 14 (Gemini), no limit (others) | Spaces out calls to stay under a quota. It is shared by all questions and summaries, and each question takes several calls. 0 means no limit. Not used for Ollama. |
| `think` | `false` | Turns on the model's thinking mode. Ollama only. |

Variables are looked up in a `.env` file **in the same folder as the YAML file**, then in the
environment, which takes priority. Changing the model keeps the existing summaries.

### `server`: how others reach it

| Setting | Default | What it connects to |
|---|---|---|
| `host` | `127.0.0.1` | The address to listen on. The default accepts this machine only. `0.0.0.0` accepts the network, and needs a token or [`roles`](#who-may-use-what). |
| `port` | a random free port from 8001 | Set it when clients need a fixed address. A fixed port that is in use is an error. A random one moves up until it finds a free port, and `server.json` holds the result. |
| `protocols` | `[mcp, rest]` | Which of `/mcp` and `/api/ask` exist. The web page, where questions can be asked too, is there either way. |
| `auth_token_env`, `auth_token` | none | The access token, by variable name or directly. Once set, every REST and MCP request must send `Authorization: Bearer <token>`. The web page itself opens without it, then asks for it before showing anything. `/health` never needs it. |
| `page_edits` | `true`, or `false` when `host` is not this machine and there are no `roles` | Whether the web page may change the [check questions](#checks-and-health). Everyone shares one token, so on a network anyone who can use the agent could change them. The file can always be edited. |
| `public_url` | none | The address browsers use when a proxy stands in front of the agent, such as `https://agent.example.com`. Without it, the agent refuses requests that name another host than its own. |
| `tls.cert`, `tls.key` | none | Certificate and key files. Together they switch every address to HTTPS. Without them, a token sent over a network is not encrypted. |

### `roles`: who may use which datasources

Without `roles`, whoever can reach the agent can use everything. With them, each person gets
answers only from the datasources of their roles. See [Who may use what](#who-may-use-what).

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
| `summaries` | `true` | One `llm` call per new document, for its title, type, date and summary. These go in the catalogue that helps the model pick a document. |
| `vision_model` | none | An Ollama model, such as `qwen3.5:9b`, that reads scanned pages, charts and diagrams once the text is indexed. It runs in Ollama on this machine, or at `llm.base_url` when the provider is Ollama. A model busy with a picture makes questions to the same Ollama wait. See [File formats](../README.md#file-formats). |

Two settings of earlier versions are gone. `pause_questions` is accepted and ignored. `ocr: true`
is an error; set `vision_model` to read scanned pages.

## Who may use what

Three separate layers decide what a question can be answered from:

| Layer | Question it answers | Where |
|---|---|---|
| **Providers** | Who is this? | `access.yaml` |
| **Bindings** | Which roles do they get? | `access.yaml` |
| **Roles** | Which datasources may a role use? | `agent.yaml` |

The agent knows only its own role names. You can change how people sign in, or use several ways at
once, without touching the roles.

**1. Define roles** in `agent.yaml`, in your own words, and restart:

```yaml
datasources:
  - {name: hr, path: ./hr}
  - {name: contracts, path: ./contracts}
  - {name: handbook, path: ./handbook}

roles:
  people-team: {datasources: [hr, handbook]}
  deal-makers: {datasources: [contracts, handbook]}
  keepers:     {datasources: all, manage: true}
```

**2. Say who has them** in `access.yaml` beside it (`hr.yaml` uses `hr.access.yaml`). Start from
[examples/access.yaml](../examples/access.yaml). Changes to it, and to tokens in the `.env`, apply at once.

*A token for each person.* Good for a few people. Make each with `openssl rand -hex 32` and put it in
the `.env`:

```yaml
providers:
  local:
    type: tokens
    users:
      sam: {token_env: SAM_TOKEN}
bindings:
  - {role: deal-makers, provider: local, users: [sam]}
```

*Signed tokens (JWT) from OAuth or OpenID Connect.* For clients that sign people in with Okta, Entra,
Auth0, Keycloak or similar, and send the token they get as `Authorization: Bearer <token>`:

```yaml
providers:
  company:
    type: oidc
    issuer: https://example.okta.com/oauth2/default
    audience: search-monkey
    groups: groups
bindings:
  - {role: people-team, provider: company, groups: [HR-Staff]}
```

| Setting | Default | What it is |
|---|---|---|
| `issuer` | required | Exactly the `iss` of the tokens, including any `/` at the end. The signing keys are found from it. |
| `audience` | required | The `aud` of tokens meant for this agent, or a list of them. Tokens for other apps are refused. |
| `user` | `sub` | The claim that names the user. `sub` never changes; an email address can pass to someone else. |
| `groups` | none | The claim that holds groups or roles, such as `groups`, `roles` (Entra app roles) or `realm_access.roles` (Keycloak). Without it, bind users. |
| `jwks_url` | found from the issuer | Where the signing keys are, if the issuer does not publish `/.well-known/openid-configuration`. |

The agent checks the signature, issuer, audience and expiry of every token. The issuer has to be set up to
put the groups in it, which many do not do by default. Entra leaves the groups out for people in very many; app roles
avoid that. A token keeps its groups until it expires, so keep its life short. To shut someone out
sooner, block them at the issuer and wait for the token to expire, or remove the binding, which applies at once.

The web page takes such a token in its sign-in field, but does not sign people in with the issuer itself, and
neither does `/mcp`. For that, use a proxy:

*A company sign-in through a proxy.* Put a proxy that signs people in, such as oauth2-proxy, in front of the agent. It
can work with Okta, Entra, Google and others. The groups are those of your directory:

```yaml
providers:
  okta: {type: header, secret_env: PROXY_SECRET, user: X-User, groups: X-Groups}
bindings:
  - {role: people-team, provider: okta, groups: [Okta-HR-Staff]}
```

The proxy must send the secret, and must **replace** these headers, never pass on the user's own. In
nginx, with `$user` and `$groups` set from its sign-in check:

```nginx
proxy_set_header Authorization "Bearer the-value-of-PROXY_SECRET";
proxy_set_header X-User $user;
proxy_set_header X-Groups $groups;
```

Also set `server.public_url` in `agent.yaml` to the address people open.

*Your own app.* It uses the same `header` provider: with each request it sends the secret, and the user
and groups it is asking for.

### How it works

- **Nothing is allowed unless a role allows it.** Someone without a role is refused. Several roles add up.
- **The model never sees the rest.** Documents out of bounds are left out of the catalogue, searches and
  reading, so no wording of a question, or instruction hidden in a document, can bring them back.
- **Names belong to their provider.** `sam` in one is not `sam` in another. User and group names must match exactly.
- **People see their own questions,** only as long as they may use every datasource they could use when
  they asked. Those who `manage` the agent see all questions and who asked.
- **A file in two datasources** can be used by whoever may use either, under the name it has there.
- **A mistake in `access.yaml`,** or its removal, stops the start. While the agent runs, the last good
  version stays in force and managers see the problem on the web page. **To remove someone's access, check
  that no such problem is shown.**
- **`logs/access.jsonl`** in the workspace records each question's id, who asked, their roles and
  datasources, as well as refusals and changes. It has neither tokens nor the questions themselves.

### Try signed tokens on your own machine

[Keycloak](https://www.keycloak.org) is a free sign-in server. These steps create two people in it: `sam`, who
is in `HR-Staff`, and `kim`, who is not. The passwords are for trying it out only.

**1. Start Keycloak**, and wait until http://localhost:8080 opens:

```bash
docker run -d --name keycloak -p 127.0.0.1:8080:8080 \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD=admin \
  quay.io/keycloak/keycloak:26.8.4 start-dev
```

**2. Create the people, the role and the client.** The last command also puts `search-monkey` in the tokens
as their audience:

```bash
kc() { docker exec keycloak /opt/keycloak/bin/kcadm.sh "$@"; }
kc config credentials --server http://localhost:8080 --realm master --user admin --password admin
kc create realms -s realm=monkey -s enabled=true
kc create roles -r monkey -s name=HR-Staff
for name in sam kim; do
  kc create users -r monkey -s username=$name -s enabled=true -s email=$name@example.com \
    -s emailVerified=true -s firstName=$name -s lastName=Test
  kc set-password -r monkey --username $name --new-password test
done
kc add-roles -r monkey --uusername sam --rolename HR-Staff
kc create clients -r monkey -s clientId=search-monkey -s publicClient=true -s directAccessGrantsEnabled=true \
  -s 'protocolMappers=[{"name":"aud","protocol":"openid-connect","protocolMapper":"oidc-audience-mapper","config":{"included.client.audience":"search-monkey","access.token.claim":"true"}}]'
```

**3. Set up the agent.** In `agent.yaml`, set `server.port: 8420`, and give a role one of your datasources, here
`documents`:

```yaml
roles:
  people-team: {datasources: [documents]}
```

Put this in `access.yaml` beside it, then start the agent:

```yaml
providers:
  keycloak:
    type: oidc
    issuer: http://localhost:8080/realms/monkey   # http is accepted for this machine only
    audience: search-monkey
    user: preferred_username
    groups: realm_access.roles
bindings:
  - {role: people-team, provider: keycloak, groups: [HR-Staff]}
```

**4. Get a token for each, and use it:**

```bash
token() { curl -s http://localhost:8080/realms/monkey/protocol/openid-connect/token \
  -d grant_type=password -d client_id=search-monkey -d username=$1 -d password=test \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])'; }

curl -H "Authorization: Bearer $(token sam)" http://127.0.0.1:8420/api/documents   # the documents
curl -H "Authorization: Bearer $(token kim)" http://127.0.0.1:8420/api/documents   # refused: no role
```

For the web page, paste what `token sam` prints into the sign-in field. These tokens last five
minutes. When you are done, `docker rm -f keycloak` removes it all.

### What it does not cover

- A datasource is the smallest unit. To protect some files differently, give them a datasource of their own.
- The `ask`, `search` and `docs` commands are not limited: whoever can run them can read the index itself.
- Whoever has the secret of a `header` provider can claim to be any of its users.
- `name`, `description` and `meta_prompt` are the same for every role, so keep secrets out of them.
- With `summaries`, the title of a file that is in two datasources is written once, from its text and the
  name of one copy.
- Group names can be reused. If your directory has permanent group ids, as Entra has, bind those.
- Group changes reach the agent with the next signed token, or when your proxy next asks the directory.
- Taking `roles` out of `agent.yaml` opens everything again, everyone's earlier questions included.

## Checks and health

Give the agent questions whose answers you know, and it asks them on a schedule, scores itself and
shows its health. They go in `checks.yaml`, beside `agent.yaml`. (An agent file with another name,
`hr.yaml`, uses `hr.checks.yaml`.) **Changes apply without a restart.**

```yaml
every: day
at: "02:00"
healthy: 80
deteriorating: 60
tell_users: when_not_healthy
keep_runs: all

questions:
  - question: How many days of annual leave do staff get?
    expected: 23 days
    sources: [{path: documents/leave.pdf, pages: [1]}]
  - question: What is the dental allowance?
    not_in_documents: true
```

| Setting | Default | What it does |
|---|---|---|
| `every` | `off` | `day`, a weekday such as `monday`, an interval such as `30m`, `6h` or `2d`, or `off`. "Run now" on the page works with any of them. |
| `at` | `"02:00"` | The time of day on this machine. Not used with an interval. |
| `healthy` | 80 | This percentage of correct answers or more is healthy. |
| `deteriorating` | 60 | This percentage or more, up to `healthy`, is deteriorating. Below it, the health is poor. |
| `tell_users` | `when_not_healthy` | `never`, `when_not_healthy` or `always`. REST answers get a `health` object, and MCP answers also a line of text. The answer itself stays the same. |
| `keep_runs` | `all` | How long checks are kept: `all`, or a time such as `365d`. The last finished check always stays. Users' questions are not affected. |
| `questions` | none | Each needs `question`, and either `expected` or `not_in_documents: true`, when the right reply is "Not found". `sources` is optional: it helps explain a wrong answer, and does not change the score. |

Put an answer such as `Yes`, `No` or `4.20` in quotes, or YAML changes it.

**On the web page**

- **Overview** shows the health, a square for each check question, the score over time, and the
  wrong answers first.
- **Runs** lists every check with its score, speed and tokens. Open one for each answer and the
  reason it was marked right or wrong, what changed since the check before, and its setup: the model,
  prompt, settings and documents it used. You can give a run a name and a note.
- **Compare runs**, on the Runs view, puts two beside each other: which answers went from right to
  wrong or back, what was different, down to the words of the prompt, and the speed and tokens. Only
  questions in both, with the same expected answer, count.
- **A question's own page** shows how it went in every check. Open it from an answer or its result.
- **Check questions** is where you add, edit and delete them, and change `tell_users`.
- **Try a change** asks the check questions with another model or prompt; see below.
- **Users' questions** has every question asked, with a search. "Add to check questions" copies one
  over; you write the expected answer, since the agent's own may be wrong.

Each answer lists what the agent did: every search with the pages it found, every page read, and when.
If the question has `sources`, it also says whether the page that holds the answer was found and
read. Checks from before this was recorded show less.

A setup has a number, which changes with the model, prompt, settings or documents. The chart marks
where that happened.

Saving from the page keeps all settings but drops your comments, and leaves the file as it was
in `checks.yaml.bak`.

**How a check runs**

- One question at a time, and only while no user is waiting for an answer and no file is being read.
  A very busy agent can delay a check.
- A check missed because the agent was off runs once after the next start.
- A question that fails, such as when the model does not respond, is asked once more, then counts as
  wrong. If three in a row fail, or all of them, the check did not finish and the health stays as it was.
- Check questions do not appear among the users' questions.

**Trying a change**

A trial asks the check questions with another model, another `meta_prompt`, or both, and leaves the live
agent as it is. Trials are marked as such under Runs, and do not count in the health, the score chart, a
question's own page or the schedule. Open a finished one to compare it with the last check of the live
agent and to copy the lines for `agent.yaml`. The page never edits that file.

- The provider and all other settings stay those of the agent.
- The live agent's model marks the answers, so both are judged alike.
- Users' questions go first, as with any check. A trial can be stopped; the question being asked is finished.
- A trial costs what a check costs. With Ollama the model must be installed already, and two models taking
  turns on one machine slow down answers to users.
- Anyone who may edit the check questions (`page_edits`) may start one.

**Before relying on the score**

- The agent's own model does the marking. A small one is often too strict: in one test it gave
  itself 71% where a person gave 79%. Read some of the results before you settle the thresholds.
- The same agent asked twice does not always answer the same. When two runs differ by so little that
  this could explain it, the comparison says "This could be chance". It takes at least six answers
  changing, all the same way, to rule that out (a sign test at 5%).
- With 5 questions, one answer moves the score by 20 points. Aim for 20 or more.
- With a hosted model, each question costs several calls from the same quota as users' questions.
- Anyone with the agent's token can read the expected answers on its page. With `roles`, only managers can.

## Common tasks

**Read everything again.** Stop the agent first:

```bash
.venv/bin/search-monkey ingest --agent my-agent --force
```

**Rebuild the index.** Stop the agent, delete `index/` from the `agent_workspace`, and start it.
It reads the documents again, and takes the summaries from `catalogue.json` and the readings of
pictures from `figures.json`. To have the pictures read again, delete `figures.json` too.

**Keep the summaries of the first version.** It kept them in a `markdown/` folder. Before the first
start, copy them. For a workspace in `my-agent/workspace`:

```bash
.venv/bin/python eval/import_catalogue.py my-agent/workspace/markdown my-agent/workspace/catalogue.json
```

**Use it from an MCP client**, such as Claude Code:

```bash
claude mcp add --transport http finance http://127.0.0.1:8420/mcp
```

If the agent needs a token, add `--header "Authorization: Bearer <token>"`. A signed token lasts only
until it expires, so a [token for each person](#who-may-use-what) suits such clients better.

**Share it on a network.** To give each person their own access, see [Who may use what](#who-may-use-what).
For one token that everybody shares, put `MONKEY_TOKEN=a-long-random-value` in the `.env`, then:

```yaml
server:
  host: 0.0.0.0
  port: 8420
  auth_token_env: MONKEY_TOKEN
  tls: {cert: cert.pem, key: key.pem}
```

**Run several agents.** Give each its own folder, `agent_workspace` and, if set, `port`. To run many in one
place, isolated from each other and with one sign-in, use the [control plane](../deploy/README.md).

**Move it to a control plane.** `search-monkey import` brings its settings, documents, check questions and history.
See [Agents that you have already](../deploy/README.md#agents-that-you-have-already).

**Try it without the service.** `ask`, `search` and `docs` also take `--agent my-agent`.

## If something is wrong

| What you see | Why, and what to do |
|---|---|
| "There is no agent.yaml in ..." | Point at the agent's own folder, and check that the file has exactly that name. |
| "Another process is using ..." | The agent is already running, or an `ingest --agent` is. |
| "No API key for ..." or "GEMINI_API_KEY is empty" | The `.env` is not beside the YAML file, or the variable has another name. |
| "agent_workspace ... and a datasource ... must not contain each other" | Move `agent_workspace` outside the document folder. |
| "No documents are indexed yet" (status 503) | The first files are still being read. Watch the web page. |
| "Cannot open the index in ..." | Another version made it. Delete that `index/` folder and start again; the summaries and picture readings are kept. |
| "Not read, because only PDF files are" | Other formats are not supported yet. Save the file as a PDF. |
| A file is marked "Failed" | Fix or replace it and it is tried again, or press Re-scan. Details are in `logs/worker.log`. |
| "Almost no text ... probably scans" | Those pages are pictures, or blank. Set `ingest.vision_model` and restart, or run them through a text recognition (OCR) program and replace the file. |
| "Pictures not read in ..." | Check that Ollama is running and has the model (`ollama list`), then press Re-scan. Pages already read are kept. |
| "Changes from here are turned off" | The agent is open to a network. Edit `checks.yaml`, or set `server.page_edits: true`. |
| "The checks file has changed since this was opened" | Someone edited it meanwhile. Cancel, open the question again and repeat the change. |
| Status 403 | The request came from another web site, or used a host name other than localhost while `host` is the default. Behind a proxy, set `server.public_url`. With `roles`, it can also mean that only those who `manage` the agent may use that address. |
| "The token has expired" | Get a new one from where you signed in. |
| "You are signed in, but have no role in this agent" | No binding in `access.yaml` fits this user or their groups. `logs/access.jsonl` has the user's name as the agent sees it. |
| "The token is not for this agent" | The token's `aud` is not the `audience` in `access.yaml`. |
| "Send the access token", though a signed one was sent | Its `iss` is not exactly the `issuer` in `access.yaml`. |
| "The keys of ... cannot be fetched" (status 503) | The agent cannot reach the issuer, or `issuer` is wrong. Open `<issuer>/.well-known/openid-configuration` from the agent's machine. |
| "The last good version stays in force" | `access.yaml` has a mistake or is gone, so recent changes to it do not apply yet. |
