# Start here

For whoever changes the code: Claude Code, Codex and other coding agents, and people. `AGENTS.md` in the project's root is the short version
that coding agents load by themselves, and leads here.

## Read this first

1. [Architecture](../how/architecture.md): the parts, and what each may reach.
2. [Code map](code-map.md): which file does what, and which test covers it.
3. [Rules](rules.md): what must stay true. Most of them guard security or people's data.
4. [Design system](../design-system.md) and [how pages behave](design.md). Read it before you change anything that people see.
5. [Recipes](recipes.md): the steps for common changes, so that no place is forgotten.
6. [Keep the docs up to date](docs.md): which page to change with which code.

The whole site is also plain Markdown: [`llms.txt`](https://amila.github.io/search-monkey/llms.txt) lists the pages, and each page is there as `.md` too.

## Set up

Python 3.11 or later:

```bash
python3 -m venv .venv
```
```bash
.venv/bin/python -m pip install -r requirements.txt
```

## Test

```bash
.venv/bin/python -m pytest -q
```

This takes about two minutes. The tests need no keys, model, Docker or network: they use fakes. For one area, name its file from the
[code map](code-map.md).

What the tests cannot show is whether real containers behave. After changing a launcher, the image or `deploy/`, also run `./monkey up` in a
Docker or cluster that is **not** one that somebody uses.

!!! warning "Do not try things out on a system in use"

    `./monkey` works on the Docker context and cluster of this machine, under fixed names such as `monkey-control`. Set `DOCKER_HOST` or
    `KUBECONFIG` to a throwaway one first, and run it from a copy of the project, so that `deploy/.env` and `deploy/secrets` stay as they are.
