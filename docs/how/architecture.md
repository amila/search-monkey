# Architecture

Search Monkey is a platform for building knowledge agents. It is one Python package that runs in two ways: `search-monkey serve` runs a single agent, and the control plane runs many of
those, each in a container.

```mermaid
flowchart LR
  P[people, scripts, AI tools] -->|sign-in or API token| C[control plane]
  C -->|sign-in pages, accounts| K[Keycloak]
  K --> D[(Postgres)]
  C -->|question, user and groups| A[agent]
  A -->|heartbeat, model calls, files| C
  C -->|adds the key| M[model provider]
  C -->|keeps passwords and keys| V[(vault)]
  C --> S[(S3 buckets)]
  C -->|start, stop| L[launcher]
  L -->|containers or pods| A
  L -->|containers or pods| N[connector]
  N -->|fetches documents| W[websites and services]
```

## The parts

| Part | What it does | What it may reach |
|---|---|---|
| **Control plane** | Web page, API, sign-in, agents' settings, model keys, daily limits. Port 8000 is for people, 8100 for agents | Agents, model providers, [add-ons](../use/add-ons.md), buckets, Keycloak, the vault, and Microsoft if its groups are used |
| **Launcher** | Starts and stops agents and connectors, on a Unix socket that only the control plane shares | Docker, or the Kubernetes API for pods and services of one namespace |
| **Vault** | [OpenBao](security.md#passwords-and-keys). Keeps the keys of model providers, passwords of document stores and webhooks | Nothing |
| **Keycloak** | Accounts, passwords, two-step verification, and sign-in with other services | Its database, and those services |
| **Agent** | Reads documents, keeps their index, answers questions | Port 8100 of the control plane, and nothing else |
| **Connector** | Fetches documents from links, websites and services such as SharePoint, then ends. Runs only while it works, from an image of its own | Public sites, and a server in your network if an administrator allowed that |
| **Converter** | Turns what a connector fetched into Markdown, then ends. A large image, which is there only if whoever runs the server asked for it | Nothing |

The launcher is separate because the right to start containers is worth the most.

People reach Keycloak only through the control plane, at `/keycloak` of the same address. It passes on the pages for signing in and for one's own
account, and nothing else: not the administration, and not other realms. So Keycloak needs no address or certificate of its own. The page **People** uses
Keycloak's API, with a service account that may manage people, groups and sign-in services in this one realm.

### On one's own computer

`search-monkey app` runs the same control plane [for one person](../get-started/this-computer.md), with four parts swapped. Agents are ordinary programs that the control plane starts itself. There is no
Keycloak, since opening it signs in. An encrypted file takes the place of the vault. Connectors are ordinary programs too, and collect only while it is open; there is no Convert to Markdown. `control/desktop.py` puts this together.

## What happens to a question

1. The control plane finds out who is asking, from a session, an API token or a signed token, and whether they may see the agent.
2. It passes the question on, with the user and groups in headers that the agent accepts only with a secret of its own.
3. The agent works out which datasources these groups may use, and takes a snapshot of its index without the rest.
4. The model searches and reads that snapshot. Each call goes to the control plane, which adds the provider's key and counts tokens.
5. The agent checks that each cited page was read, and answers.

[Methodology](methodology.md) explains steps 4 and 5.

## How agents are kept running

The control plane keeps in its database what is wanted, and every two seconds makes what runs match it. An agent that crashes is started
again, up to five times, with longer waits between. A new version of search-monkey must report within two minutes and run for 30 seconds, or the
agent gets its earlier version and state back.

## How connectors work

What fetches documents is a package of its own, `src/search_monkey_connectors`, with its own image. Agents never contain it, and it contains nothing of theirs. The two
sides share only `job.json`, which says what to fetch, `passwords.json` with the keys for that, and `result.json`, which says what came.

All services go through one thin layer, `layer.py`, over the library [Unstructured Ingest](https://github.com/Unstructured-IO/unstructured-ingest). It lists what is there and fetches one document, the same way for
each. What people are asked for comes from the library's own settings, in `library.json`, so the control plane needs no part of the library. `services.py` puts plain words to them.

An agent can also have a service as a datasource. While it reads, a container of the same image runs, `hand.py`: it lists all documents and fetches the ones that are asked for. The control plane leaves
what it wants as small files in the container's folder, takes the replies from there, and deletes them once they are passed on. So the container needs no way to the control plane. It ends a minute after the last question.
The list stays in `/data/services`, so agents can look often while the service is asked about once an hour. At most three services work at a time.

When a [connector](../use/connectors.md) is due, the control plane writes down its flow and what it has already, and the launcher starts a container that fetches what is new
into an empty folder, with the name and place that the flow gives each document. When that has ended, the control plane checks each file and puts it there: in a folder
on the server, or one in a bucket. An agent then gets the documents from port 8100, like those of a bucket. At most two connectors work at a time.

A flow can also [leave documents where they are](../use/connectors.md#leave-documents-where-they-are). The connector then only says what is there and how to fetch it, and when an agent asks for one, a `hand.py`
container fetches it, from the service or the website.

If the flow has the step [Convert to Markdown](../use/connectors.md#convert-to-markdown), a second container runs in between, of the image in `deploy/converter`. It reads what the first one left and
`convert.json`, and writes Markdown into the folder `made`. [Docling](https://github.com/docling-project/docling), under the MIT licence, does the work there, as a library, with models for layout, tables
and scanned text that are inside the image. It notes each document before it begins, so if one takes the container down, the next container leaves that one out. One connector converts at a time, since it takes
4 GB of memory.

## What is kept, and where

| What | Where | Can it be made again? |
|---|---|---|
| Agents, settings, access, tokens, the audit log | `/control/control.db`, SQLite | No |
| Passwords and keys for other services | `/control/vault`, encrypted, by OpenBao. The database has their names in it | No, they must be entered again |
| Accounts, groups and connected sign-in services | Keycloak's Postgres, in the volume `monkey-accounts` or `accounts` | No |
| Uploaded documents | `/data/agents/<id>/documents` | No |
| What connectors collected | `/data/connectors/<name>/kept`, or their bucket. `known.json` beside it says where each came from | Yes, from the sites, if they still have it |
| Questions, checks, [notes](../agents/notes.md), [skills](../agents/skills.md) and what people said of answers | `/data/agents/<id>/state/history.db`, SQLite | No |
| By words, or both: the Tantivy index | `/data/agents/<id>/state/workspace/index` | Yes, from the documents |
| By meaning, or both: vectors, in LanceDB, and by meaning alone also the pages | `/data/agents/<id>/state/workspace/lancedb` | Yes, with calls to the embedding model |
| Summaries and readings of pictures | `catalogue.json`, `figures.json` in the same workspace | Yes, with calls to a model |
| `agent.yaml`, `access.yaml` for the agent | `/data/agents/<id>/config` | Yes, at each start |

Agents see their own `config` and `documents` read-only, and can write to `state`.

[How agents are kept apart](security.md) says what this protects from, and what not.
