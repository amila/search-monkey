# Code map

Paths are below `src/search_monkey/` unless they start with another folder. Each module begins with a docstring that says why it is there.

## Finding and answering

| File | What it does | Tests |
|---|---|---|
| `config.py` | Settings from `.env`, and the default model of each provider | `test_llm.py` |
| `extract.py` | A PDF to text, page by page. `READERS` chooses by file extension, and `place` says where a page is | `test_extract.py`, `test_formats.py` |
| `filelock.py` | A lock on a file, on Windows as elsewhere | `test_serve.py`, `test_store.py` |
| `formats.py` | Text, Markdown and web pages, and how files without pages are divided into parts | `test_formats.py` |
| `office.py` | Word and PowerPoint | `test_formats.py` |
| `old_word.py` | Word files of the older kind, `.doc` | `test_old_word.py` |
| `figures.py` | Scans, charts and diagrams to text, with a vision model | `test_figures.py` |
| `store.py` | What was read: pages, documents, file records, snapshots, who may see what. And the Tantivy index, for search by words | `test_store.py` |
| `lance.py` | The same in LanceDB, for search by meaning, and the limits on its memory | `test_store.py`, `test_meaning.py` |
| `meaning.py` | Search by meaning: pieces of pages, their vectors, the closest ones | `test_meaning.py` |
| `chunks.py` | How pages are cut into pieces, also by a recipe | `test_meaning.py`, `test_designer.py` |
| `ingest.py` | Finds changed files, reads them, writes the catalogue | `test_ingest.py` |
| `tools.py` | What the model can call: `list_docs`, `search`, `read_pages` | `test_tools.py` |
| `agent.py` | The system prompt, the question loop, the citation check | `test_agent.py` |
| `clock.py` | The date and time where the person is, for the prompts | `test_clock.py` |
| `links.py` | Which web addresses an answer may have | `test_links.py` |
| `keywords.py` | Extra search terms. Off by default | `test_keywords.py` |
| `trouble.py` | What goes wrong with a model, in plain words, and what is told of it while a question is answered | `test_trouble.py`, `test_agent.py` |
| `llm.py` | The only code that talks to a model, for answers, embeddings or re-sorting results | `test_llm.py`, `test_providers.py`, `test_meaning.py` |
| `add_ons.py` | Services that an agent looks things up in, as the control plane passes them on | `test_add_ons.py` |
| `remote.py` | Documents that the control plane fetches | `test_stores.py`, `test_managed_agent.py` |
| `evaluate.py`, `tracking.py` | Scoring, and MLflow | `test_evaluate.py` |
| `cli.py` | The `search-monkey` command | in most of them |
| `recipes.py` | Loads, checks and runs recipes | `test_recipes.py` |
| `expressions.py` | Runs a recipe's jq expressions, in a process of their own | `test_recipes.py` |
| `server/recipe_runs.py` | Runs an agent's recipes for the web page | `test_recipes.py` |
| `server/job_drawer.py` | Writes a job from what someone says it should do | `test_recipes.py` |
| `server/recipe_shelf.py` | The recipes an agent has: adding, removing, and making one step by step | `test_recipes.py` |

## One agent as a service: `server/`

| File | What it does | Tests |
|---|---|---|
| `agent_config.py` | Reads and checks `agent.yaml` | `test_agent_files.py` |
| `designer.py` | Has a model propose recipes for the documents, and judges them | `test_designer.py` |
| `new_agent.py` | `search-monkey new` | `test_new_agent.py` |
| `app.py`, `mcp_server.py` | REST, MCP, `serve` | `test_serve.py` |
| `security.py` | Token, `Host` and `Origin`, for every request | `test_serve.py` |
| `access.py`, `oidc.py` | Who someone is, their roles, their datasources | `test_access.py`, `test_oidc.py` |
| `jobs.py` | The queue of questions | `test_serve.py` |
| `viewing.py` | Shows a cited document: what of it is sent, and the link to it | `test_view.py` |
| `ingestion.py`, `ingest_worker.py` | When files are read, and the process that does it | `test_ingestion.py` |
| `checks.py` | Test questions, schedule, health, trials | `test_checks.py` |
| `drafts.py` | Drafts of test questions: the prompts, what is let through, what a person decides | `test_drafts.py` |
| `search_score.py` | How high the page with the answer came in the searches of a check | `test_drafts.py` |
| `tuner.py` | Tries other ways of searching on the test questions, proves the best on those held back, applies it and goes back | `test_tuner.py` |
| `improver.py` | Looks for improvements at night or when asked: why, the order, what counts as proof, applying, going back, and the record of it all | `test_improver.py` |
| `suggestions.py` | Notes that the model suggests from questions that took a detour or were answered wrongly, for a person to approve | `test_suggestions.py`, `test_feedback.py` |
| `skills.py` | How-tos that the agent follows: drafts from answers, what people approve and write, and for whom each is | `test_skills.py` |
| `steps.py` | The log of a look for improvements, or of a test of the notes, that people can follow | `test_tuner.py`, `test_notes.py` |
| `notes.py` | What the agent knows about its subject: has a model write notes, keeps what people change, and tests whether they help | `test_notes.py` |
| `history.py` | `history.db`: checks, drafts, users' questions, and what was tried to improve the agent | `test_history.py` |
| `heartbeat.py` | Tells the control plane how the agent is | `test_managed_agent.py` |
| `locks.py` | One process for each workspace | `test_agent_files.py` |
| `static/` | The agent's web page. The control plane serves the same files. `notify.js` tells people, on both pages, when work they started is done. `menu.js` is the menu of a monkey, on both pages | `test_serve.py`, and by hand |

## The control plane: `control/`

| File | What it does | Tests |
|---|---|---|
| `app.py` | API, pages, and starting it all | `test_control.py` |
| `auth.py` | Sign-in, sessions, API tokens, one-time links | `test_control_auth.py` |
| `keycloak.py` | Passes on Keycloak's pages at `/keycloak`, and nothing else of it | `test_people.py` |
| `people.py` | Accounts, groups and sign-in services, by Keycloak's API | `test_people.py` |
| `directory.py` | The groups of a company, from Microsoft: reads who is in them, and has Keycloak say the same | `test_directory.py` |
| `groups.py` | How a group is written: without the slash that Keycloak puts in front | `test_people.py` |
| `set_up_accounts.py` | Prepares Keycloak: realm, roles, clients, rights. `up` runs it each time | `test_people.py` |
| `settings.py` | Its environment, and the three roles | `test_control.py` |
| `db.py` | `control.db`, its schema and the steps between versions | `test_control_daily.py` |
| `agents.py` | Checks an agent's definition, and writes its files and folders | `test_control.py` |
| `supervisor.py` | Makes what runs match what is wanted; upgrades and going back | `test_control_supervisor.py`, `test_control_daily.py` |
| `launcher.py` | The `Driver` that others implement, the one for Docker, and the launcher's socket | `test_control.py`, `test_stores.py` |
| `kube_launcher.py` | The driver for Kubernetes | `test_kube_launcher.py` |
| `desktop.py` | `search-monkey app`: all of it on one's own computer, and the key in the Mac's keychain or sealed by Windows | `test_desktop.py` |
| `first_run.py` | The first start of the app: choosing where the model runs, and fetching Ollama and the model, also for Model providers later | `test_first_run.py` |
| `newcomers.py` | Looks at a model provider before it is added: whether its key works, its models, and where an Ollama is | `test_newcomers.py` |
| `updates.py` | Which version this is, and newer ones from the releases on GitHub. Only the app installs them | `test_updates.py` |
| `windows.py` | What `desktop.py` needs of Windows: sealing the key, memory, choosing a folder | the Windows job of the tests |
| `../../../desktop/` | The app for the Mac and Windows: a window around `search-monkey app`. `build.sh` makes the disk image, `build-windows.ps1` the installer | `test_desktop.py`, the Mac app and Windows app workflows |
| `processes.py` | The driver that runs agents and connectors without containers, for `desktop.py` | `test_desktop.py` |
| `gateway.py` | What agents reach: heartbeat, model, files, add-ons | `test_control.py`, `test_stores.py` |
| `bodies.py` | What an agent may send to its model | `test_bodies.py` |
| `proxy.py` | Passes people's requests on to agents | `test_control.py` |
| `stores.py` | S3 buckets, SMB and NFS shares | `test_stores.py` |
| `services.py` | Services that agents and connectors read, such as SharePoint: their settings, keys and groups | `test_services.py` |
| `feeds.py` | Agents that read a service straight: its list, and the container that fetches for them, also what connectors left at its source | `test_feeds.py`, `test_left.py` |
| `control/add_ons.py`, `add_ons.json` | Add-ons: the list, signing in there, and the calls for agents | `test_add_ons.py` |
| `connectors.py` | When connectors collect, checks what they left, and puts it on the disk or in a bucket. Also whose they are, and the list of what was left at its source | `test_connectors.py`, `test_connector_owners.py`, `test_connector_starts.py`, `test_left.py` |
| `draw.py` | What a model is told so that it draws a flow, and what is made of its reply | `test_draw.py` |
| `alerts.py` | Webhooks, also when someone who runs agents gives themselves access | `test_control_daily.py` |
| `passwords.py` | Keeps passwords and keys in a vault, and the one place that knows which vault it is | `test_passwords.py` |
| `import_agent.py` | `search-monkey import` | `test_control_daily.py` |
| `make_token.py`, `sign_in_link.py`, `reachable.py`, `restored.py` | Small commands that scripts run inside the container | `test_control_auth.py`, `test_deploy.py` |
| `static/` | The control plane's web page. `flow.js` is the canvas of a connector, and of a job on the agent's page | by hand |

## What runs in a connector's container: `src/search_monkey_connectors/`

A package of its own with its own image. It must not import `search_monkey`, which is not in that image. The control plane may import from it.

| File | What it does | Tests |
|---|---|---|
| `collect.py` | Fetches links, websites and services. Reads `job.json`, and writes files and `result.json` | `test_collect.py`, `test_collect_services.py` |
| `services.py` | The services there are, and what people are asked for. No part of the library is needed for it | `test_services.py` |
| `library.py`, `library.json` | What Unstructured Ingest says about its services, and what writes that down | `test_layer.py` |
| `layer.py` | One way to use all services of that library | `test_layer.py`, which needs the library |
| `hand.py` | Lists a service and hands out its documents while agents read it. Also fetches web documents that were left where they are | `test_feeds.py`, `test_left.py` |
| `reach.py` | Which addresses may be reached | `test_collect.py`, `test_collect_services.py` |
| `texts.py` | Turns tables, emails and records into Markdown | `test_collect_services.py` |
| `convert.py` | Turns what was fetched into Markdown, in an image of its own. Alone it needs Docling, and the tests do without | `test_convert.py` |
| `flow.py` | What a flow may look like, when it is due, which way a document goes, and its name | `test_flow.py` |
| `names.py` | Names that every file system takes | `test_collect.py` |

## Around it

| Path | What it is |
|---|---|
| `monkey` | Reads options, then runs a command from one of the next two |
| `deploy/docker.sh`, `deploy/kubernetes/cluster.sh` | Each defines `up`, `sign_in`, `status`, `logs`, `down`, `uninstall`, `backup`, `restore` and `keycloak_console` |
| `deploy/guide.sh` | The questions of `./monkey setup`, which then does `up` with the answers |
| `deploy/setup.sh` | Makes `deploy/.env` and the secrets |
| `deploy/vault/`, `deploy/keys.sh` | How OpenBao starts and sets itself up, and its two secrets, made from the master key |
| `deploy/compose.yaml`, `deploy/Dockerfile`, `deploy/Caddyfile` | Docker. One image for control plane, launcher and agents |
| `deploy/connectors/` | The image of connectors, and what it needs |
| `deploy/converter/` | The image that converts to Markdown, what it needs, and the exact versions of its models |
| `deploy/kubernetes/*.yaml` | Kubernetes. `cluster.sh` fills in image, storage and address |
| `deploy/backup.sh`, `deploy/restore.sh` | For Docker. `cluster.sh` has the same for Kubernetes |
| `deploy/accounts.sh` | Puts accounts back, for both |
| `deploy/keycloak/theme/` | How the sign-in pages look |
| `tests/test_deploy.py` | The scripts, with pretended `docker` and `kubectl` |
| `tests/control_fakes.py` | `Plane`, a whole control plane without containers. Use it for new tests |
| `examples/` | A commented `agent.yaml`, `access.yaml` and `checks.yaml` |
| `eval/` | Test questions and tools for reviewing them |
| `docs/`, `mkdocs.yml` | This site |
| `.github/workflows/`, `.github/set_version.py` | Tests, builds and releases on GitHub. See [Release a version](recipes.md#release-a-version). `test_release.py` tests the version numbers |
