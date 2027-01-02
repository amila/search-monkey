# Contributing to Search Monkey

Thank you for helping. This page is for anyone who wants to report a problem, suggest something, or change the code or the docs.

Search Monkey is a very simple knowledge platform: anyone can build a knowledge agent from their own documents in a few clicks. Every change has to
keep it that simple, for someone who knows their documents and nothing about search, models or servers.

## Report a problem or suggest something

[Open an issue](https://github.com/amila/search-monkey/issues). For a problem, say:

- what you did, what you expected and what happened instead
- how you run it: Docker, Kubernetes, the Mac or Windows app or `search-monkey serve`
- which model you use, if it is about an answer

Leave out keys, passwords and anything private from your documents, also in logs and screenshots.

**For a security problem, do not open an issue.** [Report it privately](https://github.com/amila/search-monkey/security/advisories/new) instead.

## Before you start on a change

- **Small fixes**, such as a bug or a mistake in the docs: go ahead and open a pull request.
- **Anything larger**: open an issue first, so that we agree on it before you do the work. The [roadmap](ROADMAP.md) shows what is planned.
- **Always ask first** about a new dependency, or an exception to one of the [rules](docs/contributing/rules.md).

## Set up

You need Python 3.11 or later. Fork the project on GitHub, then get your copy:

```bash
git clone https://github.com/YOUR-NAME/search-monkey.git && cd search-monkey
```
```bash
python3 -m venv .venv
```
```bash
.venv/bin/python -m pip install -r requirements.txt
```

To see your change working on a Mac or Linux, run Search Monkey without Docker or accounts. The first line is needed once:

```bash
.venv/bin/python -m pip install -e '.[app]'
```
```bash
.venv/bin/search-monkey app --folder ~/search-monkey-trial
```

`--folder` keeps your trial apart from monkeys you may already have. Restart it to see a change in the Python code.
[On your own computer](docs/get-started/this-computer.md) says more about it.

Do not try changes out with `./monkey` on a Docker or cluster that somebody uses. [Start here](docs/contributing/index.md#test) says how to do it safely.

## Make the change

[Start here](docs/contributing/index.md) introduces the code. These are the pages you are most likely to need:

| To | Read |
|---|---|
| Find the right file and its tests | [Code map](docs/contributing/code-map.md) |
| Know what must stay true, for security, data, wording and style | [Rules](docs/contributing/rules.md) |
| Change anything people see | [Design system](docs/design-system.md), [how pages behave](docs/contributing/design.md) |
| Add a setting, a screen, a model provider or a kind of file | [Recipes](docs/contributing/recipes.md) |
| Change the docs, which belong in the same pull request as the code | [Keep the docs up to date](docs/contributing/docs.md) |

Using a coding agent is fine. It should follow [AGENTS.md](AGENTS.md), and you should understand and check what it wrote.

## Test it

```bash
.venv/bin/python -m pytest -q
```

This takes about two minutes, and needs no keys, model or Docker. Add a test for what you changed.

If you changed a script, check that too:

```bash
sh -n monkey deploy/*.sh deploy/kubernetes/*.sh
```

## Open a pull request

Work on a branch, and open the pull request against `main`. Keep it to one thing, and say:

- what changes for the people who use Search Monkey, and why
- how you tested it, and what you could not test
- what it looks like, with a screenshot, if you changed a page

Before you open it, check that:

- [ ] the tests pass
- [ ] the docs describe what you changed
- [ ] building an agent is no harder than before
- [ ] there are no keys, private documents, indexes or databases in it

GitHub then runs the tests and builds the docs. Both must pass.

## Licence

Search Monkey is under the [Apache License 2.0](LICENSE), and what you contribute will be too. The exception is the material from FinanceBench in
`eval/`, which the [README](README.md#licence) explains.
