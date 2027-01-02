# Keep the docs up to date

A change is finished when the pages that describe it are right. The site is plain Markdown in `docs/`, and `mkdocs.yml` has its menu.

## Which page to change

| You changed | Look at |
|---|---|
| `monkey`, `deploy/*.sh` | `reference/monkey.md`, `get-started/install.md`, the help text in `monkey` |
| `deploy/compose.yaml` | `deploy/docker.md`, `reference/environment.md` |
| `control/desktop.py`, `control/processes.py`, `control/first_run.py` | `get-started/this-computer.md`, `how/security.md` |
| The guide for the first launch, in `control/static/control.js` | `get-started/first-monkey.md`, `get-started/this-computer.md` |
| `control/updates.py` | `get-started/this-computer.md`, `deploy/maintenance.md`, `how/security.md` |
| `deploy/kubernetes/` | `deploy/kubernetes.md` |
| `control/settings.py` | `reference/environment.md` |
| A route in `control/app.py` | `reference/control-api.md` |
| Roles, accounts or sign-in: `control/auth.py`, `people.py`, `directory.py`, `keycloak.py`, `set_up_accounts.py` | `deploy/sign-in.md`, `use/access.md` |
| `control/stores.py`, `control/services.py`, `control/feeds.py` | `use/documents.md`, `use/connectors.md`, `how/security.md` |
| `add_ons.py`, `control/add_ons.py`, `control/add_ons.json` | `use/add-ons.md`, `how/security.md` |
| Model providers: `control/gateway.py`, the page **Model providers** | `use/models.md` |
| `control/alerts.py` | `use/limits.md` |
| `control/passwords.py`, `deploy/vault/` | `how/security.md` |
| `control/connectors.py`, `control/draw.py`, `search_monkey_connectors/` | `use/connectors.md`, `how/security.md` |
| `control/gateway.py`, a launcher | `how/architecture.md`, `how/security.md` |
| `server/agent_config.py` | `agents/settings.md`, `examples/agent.yaml` |
| `server/access.py`, `server/oidc.py` | `agents/access.md`, `examples/access.yaml` |
| `server/checks.py`, `server/drafts.py`, `server/tuner.py`, `server/improver.py` | `agents/checks.md`, `examples/checks.yaml` |
| `server/notes.py`, `server/suggestions.py` | `agents/notes.md`, `how/methodology.md` |
| `server/skills.py` | `agents/skills.md`, `how/methodology.md`, `how/security.md` |
| What people say of an answer: `server/jobs.py`, `server/history.py` | `agents/feedback.md` |
| A route in `server/app.py` | `reference/agent-api.md` |
| `cli.py`, `config.py` | `reference/cli.md` |
| `extract.py`, `figures.py`, `server/viewing.py` | `agents/formats.md` |
| `agent.py`, `tools.py`, `store.py`, `meaning.py`, `ingest.py` | `how/methodology.md`, `use/search.md` |
| A module that is new, renamed or gone | `contributing/code-map.md` |
| How pages look or behave, in `control/static/` or `server/static/` | `design-system.md`, `contributing/design.md` |
| The menu, or a page in a picture | The pictures in `docs/media`, the video in the README |
| What is built of the roadmap | `ROADMAP.md`, and the list *What you get* in the README |
| An error message that people see | The tables of problems: `deploy/troubleshooting.md`, `agents/tasks.md` |

`tests/test_docs.py` fails if a setting, a route, an option of `./monkey` or a module is missing from its page. It cannot tell whether the text is right.

## How to write

- Say a thing in one place, and link to it from others.
- Lead with what to do. Then say why, if it matters.
- Give commands that work as they are, one to a block.
- Short sentences and plain words. Say "agent", except for what is on the page, where it is a monkey.
- Search Monkey is a platform for building knowledge agents, not a tool for PDFs. Describe it in the words of the README's opening. Say PDF only where the kind of file matters.
- Do not describe what is planned. If something is missing, say so where people would look for it.
- Numbers in `how/results.md` are records of runs. Add new ones, and do not change old ones.

Links to pages are relative and end in `.md`. Links to files outside `docs/` are full GitHub addresses, because they are not on the site.

## See the site

```bash
python3 -m venv .venv-docs && .venv-docs/bin/pip install -r docs/requirements.txt
```
```bash
.venv-docs/bin/zensical serve
```

It is at http://127.0.0.1:8000, and changes as you save. Before you finish, this must pass; it fails on broken links:

```bash
.venv-docs/bin/python docs/build.py
```

`docs/build.py` runs [Zensical](https://zensical.org), which reads `mkdocs.yml`, and adds `llms.txt` and the `.md` copy of each page. To add a page, put it in the menu in `mkdocs.yml` too.

## Publish it

The workflow *Docs* builds the site for pull requests that change it. The site is published together with the apps, once no change has been merged into `main` for 30 minutes, with each release, or when someone starts it on
`main` from the *Actions* tab on GitHub. Before the first time, choose **GitHub Actions** under **Settings → Pages → Source**.
