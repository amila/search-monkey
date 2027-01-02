# Recipes

The steps for common changes. Finish each with the tests and [the docs](docs.md).

## Add a setting to an agent

For agents that run by themselves:

1. `server/agent_config.py`: read and check it. An unknown key is an error, so it must be known there.
2. Carry it in `AgentConfig` or `Settings`, and use it.
3. `server/new_agent.py` and `examples/agent.yaml`, if most people should see it.

For the control plane too:

1. `control/agents.py`: add it to `DEFAULTS`, check it in `check`, and write it in `_agent_yaml`. If it applies without a restart, add it to `LIVE`.
2. `control/db.py`: add it to `NEW_SETTINGS`, because older definitions do not have it.
3. `control/static/control.js` and `index.html`: the form, and the settings view.
4. `control/import_agent.py`: bring it along from an agent that moves in.

## Add a route to the control plane

1. `control/app.py`: add `api(path, method, role, handler)` with the lowest role that should have it.
2. If it changes something, write to the audit log with `db.log`.
3. `tests/test_control.py`: add it to `NEEDS`. The test fails until you do.

## Add a screen to the control plane

If people set something up there in more than one step, make it a [guided flow](design.md#guided-flows).

1. `control/static/index.html`: a `<main>` for the list and one for the page of a single thing, `NAME-view`.
2. `control/static/control.js`: both in `VIEWS`, the page in `WITHIN`, its addresses in `ONE_OF` and `ADDING`, and what fills them in `OPEN`. Say who may see them in `NEEDS`.
3. Fill the form, then call `watch(form)`, so that leaving with unsaved changes asks first. After saving, `go(address, { text, key })` leads back to the list and marks the row.
   If a test follows the saving, call `saved()` before it, as the page of a provider does, so that nobody is held up or asked about changes that are saved already.
   Call the API inside `attempt()`, which shows people [that it is busy](design.md#while-people-wait). If people may leave while it works, add [a notice](design.md#when-it-is-done-and-people-are-elsewhere).
4. Tabs for the parts of one thing go in `PARTS`.

A list is only a list, and nothing fills in a form elsewhere on the screen. A small window (`small()`) is for a single field.

## Add a service, or a newer version of its library

The services that connectors collect from are those of [Unstructured Ingest](https://github.com/Unstructured-IO/unstructured-ingest). Do not write one by hand.

1. `deploy/connectors/requirements.txt`: the version, and the name of the service in the brackets.
2. In an environment of its own, install that file and `pytest`. Then make the list anew:
   `PYTHONPATH=src python -m search_monkey_connectors.library > src/search_monkey_connectors/library.json`
3. `search_monkey_connectors/services.py`: a title, plain words for each field, and `steps`: what people do there to get each answer, checked in the
   documentation of the service. Each question that must be answered is in exactly one step. Set `tried` only after a real run.
   Put its logo in `control/static/logos/KIND.svg`, from a collection that may be used freely, such as [Simple Icons](https://simpleicons.org).
4. In that environment, `PYTHONPATH=src python -m pytest -q --noconftest tests/test_layer.py`. The usual tests skip this file, since they do without the library.

## Add an add-on to the list

1. Find it in the [catalog of ToolHive](https://github.com/stacklok/toolhive-catalog). Its company must run it, over `streamable-http`. Leave it out if it opens any web page, or has an `oauth_config`, which means that it lets in only programs it knows.
2. Add it to `control/add_ons.json`, with a `text` that begins with "Look up". `need` is `none`, `key` (with the `header` it goes in, and `key_help`) or `account`. Never take a name out or use it for another service, as agents have it in their settings.
3. Turn it on with a real account, ask an agent something with it, and set `tried` to `true`.

## Store a password or key

1. A column that holds bytes. `passwords.keep(text)` gives what goes into it, and `passwords.open(held)` the text again.
2. After the row is changed or deleted, `passwords.forget(held)` with what was there before.
3. Add the column to `PLACES` in `control/passwords.py`, or it is taken for one that nobody uses, and deleted.
4. If the vault is away, these raise a `VaultError`, which routes answer with 503. Work in the background has to catch it.

## Keep passwords in another vault

1. `control/passwords.py`: a class with the four methods of `Vault`. Names are never used twice, and a name that is gone reads as `None`.
2. `control/settings.py`: how to reach it, and which one to use.
3. `deploy/`: leave out OpenBao, if nothing else needs it.
4. Moving what is in the old vault: read each name from the one and save it to the other. The names in the database stay the same.
5. `tests/test_passwords.py`, then a real one.

## Change a database

1. Raise `SCHEMA_VERSION` in `control/db.py`, and the same in `server/history.py` for that one.
2. New tables go in `SCHEMA`. For new columns, also add the `ALTER TABLE` to `UPDATES` under the new version, or `()` if there are none.
3. Test that a database of the version before still opens.

An older version refuses a newer database, so going back needs a backup.

## Add a model provider

1. `config.py`: `PROVIDERS`, and `KEY_VARIABLES` for its key. The default model must be one that people can get.
2. `llm.py`: a client that turns its replies into `Reply`, and `build_llm`.
3. `control/gateway.py`: `KINDS`, with the only path that agents may call and the header for its key, and `tokens_of`, so that daily limits count. `control/bodies.py`: the fields that `llm.py` sends, since nothing else passes.
4. If it has embedding models: `KNOWN_EMBEDDING_MODELS` in `config.py`, `build_embedder`, and `EMBEDDING_PATHS` in the gateway. If it has reranking models: `KNOWN_RERANK_MODELS`, `build_reranker` and `RERANK_PATHS`.
5. `control/newcomers.py`: how its models are listed, which also tells whether a key works.
6. `VENDORS` in `control/static/control.js`: what people read before they pick it, and each step to get a key. Its logo goes in `control/static/logos/ID.svg`. And `server/new_agent.py`.
7. `tests/test_providers.py` and `tests/test_newcomers.py`: against a fake server.

A company that speaks OpenAI's language needs only an entry in `VENDORS`, with its `address` and `hosts`, its logo, and the models that suit a monkey in `SUITED` in `newcomers.py`.
Walk through its page yourself if you can, and say what is free and what it may do with what people send.

## Read another kind of file

1. Add a reader to `READERS` in `extract.py`. It takes a path and gives the text of each page. If the kind has no pages, make `Block`s and give them to
   `parts` in `formats.py`, which divides them at the headings.
2. In the same file, `KINDS` names the kinds for people, `place` says what a page is called in a citation, and `check_start` refuses uploads that are something else.
3. `unit` in `server/static/app.js` and `control/static/control.js`, and the kinds that `drawSource` in `control.js` names and lets people choose.
4. `tests/test_formats.py`, and [File formats](../agents/formats.md).

## Add a platform for agents

Write a class with the methods of `Driver` in `control/launcher.py`, and a `main` like that of `kube_launcher.py`. Agents need the same
three mounts, no way out but port 8100, no root and a read-only system. Then add a script with the functions of `deploy/docker.sh`.

## Add an option to ./monkey

1. `monkey`: the help text, a default, and the line that reads it. For Kubernetes alone, also set `only_kubernetes`.
2. `deploy/docker.sh`, `deploy/kubernetes/cluster.sh` or both.
3. Running `up` again without the option must keep what was set.
4. `tests/test_deploy.py`, then a real run in a throwaway Docker or cluster.

## Release a version

On GitHub, open **Actions**, **Release**, choose **Run workflow** and say what is in it: fixes, features or a major change. It takes the next version number, runs the tests, builds both apps, makes the release with the apps and a list of what was merged, and publishes this site. Nothing is released if a test or a build fails; choose **Re-run failed jobs** to go on.

Then open the run and follow the link in its summary to bring the new version number into `main`. Until that is merged, copies of `main` think they are the version before.

`.github/set_version.py` knows which files have the version.

## Update the newest apps and the docs

- **By itself**: the workflow "App releases" runs the tests, builds both apps and publishes this site once no merge has landed on `main` for 30 minutes, and each merge starts the wait again. The apps are only built if the tests pass. It replaces the files of the releases `mac-latest` and `windows-latest`.
- **Now**: on GitHub, open **Actions**, **App releases**, and choose **Run workflow**. This also ends a wait that is going on. For the docs alone, run **Docs** instead.
