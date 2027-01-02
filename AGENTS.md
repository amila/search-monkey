# Search Monkey, for coding agents

A knowledge platform that lets anyone build knowledge agents from their own documents (PDF, Word, PowerPoint, web pages, Markdown and text) in a few clicks. An agent
answers questions: a language model searches by words (Tantivy) or by meaning (embeddings) or both, reads pages and cites them. One Python package, `src/search_monkey`, that runs in two ways:

- **One agent**: `search-monkey serve FOLDER`, set up by an `agent.yaml`. Code in `server/`, on top of the modules beside it.
- **The control plane**: a web page and API that run many agents, each in a locked-down container or pod. Code in `control/`, deployment in `deploy/`. `search-monkey app` runs the same on one's own computer, for one person, without containers.

Beside it, `src/search_monkey_connectors` is a small package that collects documents. It runs in containers of its own image, and never imports `search_monkey`.

People install the control plane with `./monkey up`, for Docker, or `./monkey up kubernetes`.

## The goal, which every change must serve

**Search Monkey is a very simple knowledge platform: anyone can build a knowledge agent from their own documents in a few clicks, and connect it to
Claude Code and other AI tools.** This comes before everything below except security and people's data. For every change:

- Design for someone who knows their documents and nothing about search, models or servers. They must get a good result without understanding a technical setting.
- Do not add a step, a choice or a setting to building an agent if a good default can do. If one is needed, put it out of the way and explain it in plain words.
- Every page, section and form says what it is for.
- Setting something up that takes more than one step is a guided flow, one question at a time, like New monkey. Follow `docs/contributing/design.md`. The canvases of a connector and of a job are the exceptions.
- When people press something, they see what is going on and cannot press what has to wait: `docs/contributing/design.md`, While people wait.
- If a request would make building an agent harder, say so and suggest a simpler way before you build it.
- Describe the product as a platform for building knowledge agents, not as a tool for PDFs.

## Read before you change something

| For | Read |
|---|---|
| The parts, and how a question travels | `docs/how/architecture.md` |
| Which file does what, and its tests | `docs/contributing/code-map.md` |
| What must stay true | `docs/contributing/rules.md` |
| How pages look and behave, before any change to the UI | `docs/design-system.md`, `docs/contributing/design.md` |
| Steps for common changes | `docs/contributing/recipes.md` |
| Which docs to change with which code | `docs/contributing/docs.md` |

`docs/AGENTS.md` is about writing these docs. The settings of an agent, `agent.yaml`, are in `docs/agents/settings.md`.

## Commands

```bash
python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q                          # all; about two minutes, no keys or Docker needed
.venv/bin/python -m pytest -q tests/test_control.py    # one area
sh -n monkey deploy/*.sh deploy/kubernetes/*.sh        # after changing a script
```

## The rules that matter most

- Agents reach only the control plane's port 8100, and never get a provider's key or a password.
- Only the launcher starts containers. Every API route names the role it needs.
- Never replace or print `deploy/.env`, `deploy/secrets/*` or a cluster's secret `control`. Never commit PDFs, indexes, databases or keys.
- Never run `./monkey`, `docker compose` or `kubectl` against a system in use to try something out. Point `DOCKER_HOST` or `KUBECONFIG` at a throwaway one.
- A database change needs a new schema version, a step from the one before, and a test.
- Ask before adding a dependency.
- The web page says "monkey", everything else "agent".
- Update the docs in the same change. `tests/test_docs.py` checks part of it.
