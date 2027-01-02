# Rules

What must stay true. If a change seems to need an exception, ask first.

## The goal

- **Anyone can build a knowledge agent in a few clicks.** Every change must keep it that simple, for someone who knows their documents and nothing about
  search, models or servers. [AGENTS.md](https://github.com/amila/search-monkey/blob/main/AGENTS.md) says what that asks of a change.
- A new step, choice or setting needs a good default, so that nobody has to understand it to get a good result.
- **Setting something up in more than one step is a [guided flow](design.md#guided-flows)**, one question at a time.

## Security

These are for servers. `search-monkey app` runs agents as ordinary programs for one person, so there nothing but their own code keeps them from the network. All else holds there too, and [it listens only on 127.0.0.1](../how/security.md#on-your-own-computer).

- **Agents reach only port 8100 of the control plane.** No new way out: no DNS, no internet, no other agent.
- **Add-ons are asked by the control plane, never by the agent.** It passes on only tools that an administrator left on and that the agent was given, and never one that says it changes something. The addresses are those in `control/add_ons.json`, and no address comes from an agent. Put none there that opens any web page it is told to.
- **Connectors reach public sites, and one server in a private network only if an administrator allowed it.** They get the keys of the services in their own flow and no others, in a file that is gone once it is read. They never get a document that they did not fetch, and the control plane checks what they leave. What converts documents reaches nothing at all.
- **Agents never get a provider's key**, a store's password or anyone's session. The gateway adds keys, and removes them from replies. It passes on only what `control/bodies.py` knows, to the models that the agent may use. Never open a provider's own tools or addresses of files there.
- **Only the launcher starts containers.** Whoever asks it can choose memory and CPU within bounds. Image, mounts, user and rights are its own.
- **Every API route names the role it needs.** A route without one must be in `OPEN` in `tests/test_control.py`, with a good reason.
- **What an agent sends is data.** The control plane checks each field, and passes on only JSON and event streams.
- **A role does not open documents.** Operators and administrators need access like anyone else. A new route or path that shows text from documents, or questions about them, must not be in `UPKEEP` in `control/proxy.py`.
- **A connector is its owner's.** Others see no more of it than an administrator needs to stop it. A new route for connectors goes through `_connector` or `_own_connector` in `control/app.py`.
- **What touches an agent's documents, questions or answers uses that agent's own model**: answers, test questions, their drafts, tuning. Everything else that needs a model uses
  Search Monkey's own, `_drawer` in `control/app.py`. Otherwise documents would go to a provider that nobody chose for them.
- **Access is decided before the model runs.** Never ask the model to keep something back. The notes on a datasource are written from its documents alone, and go only with the questions of those who may use it. A note made from what people ask is only a suggestion until a person approves it. So is a skill, unless someone chose **Improve by itself** for the agent.
- **An agent improves only on proof from its test questions**, and code decides, not a model. What it adds by itself never counts as what people approved, and all that it changes is written down and can be taken back.
- **Passwords and keys for other services go through `control/passwords.py`** into the vault, and the database has only their name. Its own secrets are encrypted with the master key,
  or hashed if they only have to be recognised. None of them may be in logs, errors, the audit log, process
  lists or Git.
- **Model output is not trusted.** An answer has only the web addresses that `links.py` finds in what the agent was given. Tools return an error text for bad arguments, and the page never shows text as markup.

## People's data

- The index can be deleted and made again. `control.db`, `history.db`, the vault, documents and the master key cannot.
- A change to either database needs a new schema version and a step from the one before, with a test.
- Scripts never replace `deploy/.env`, a master key, or a secret in a cluster. Only the vault's two follow from the master key. They delete data only after someone types that they want it.
- PDFs, extracted text, indexes, databases and keys are never committed.

## Evaluation

- `eval/questions.jsonl` is never edited to improve a result.
- A claim that something answers better needs numbers from before and after, on the same questions.

## Words

- The web page and the messages it shows say **monkey**. Code, API, commands and docs say **agent**. The product is **Search Monkey**.
- Messages say what is wrong and what to do about it, in plain words.
- **Each page, section and form says what it is for**, also the small ones, for someone who has never seen it. In the pages it is a line with the
  class `what`, below the heading. Explain a technical word where it is first needed, or leave it out.

## Style

- Python 3.11, standard library first. Ask before adding a dependency. `pyproject.toml` has ranges, `requirements.txt` what was tested; change both.
- Comments and docstrings say why, not what.
- Scripts are POSIX `sh`, and must work with the tools of macOS and Linux. [ShellCheck](https://www.shellcheck.net) should be silent.
- The web pages are plain HTML, CSS and JavaScript, without a build step or anything from other servers.
