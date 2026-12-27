# Architecture

Search Monkey is one Python package that runs in two ways: `search-monkey serve` runs a single agent, and the control plane runs many of
those, each in a container.

```mermaid
flowchart LR
  P[people, scripts, AI tools] -->|sign-in or API token| C[control plane]
  C -->|question, user and groups| A[agent]
  A -->|heartbeat, model calls, files| C
  C -->|adds the key| M[model provider]
  C --> S[(S3 buckets)]
  C -->|start, stop| L[launcher]
  L -->|containers or pods| A
```

## The parts

| Part | What it does | What it may reach |
|---|---|---|
| **Control plane** | Web page, API, sign-in, agents' settings, model keys, daily limits. Port 8000 is for people, 8100 for agents | Agents, model providers, buckets, the sign-in service |
| **Launcher** | Starts and stops agents, on a Unix socket that only the control plane shares | Docker, or the Kubernetes API for pods and services of one namespace |
| **Agent** | Reads documents, keeps their index, answers questions | Port 8100 of the control plane, and nothing else |

The launcher is separate because the right to start containers is worth the most.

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

## What is kept, and where

| What | Where | Can it be made again? |
|---|---|---|
| Agents, settings, access, tokens, the audit log | `/control/control.db`, SQLite | No |
| Uploaded documents | `/data/agents/<id>/documents` | No |
| Questions and checks of an agent | `/data/agents/<id>/state/history.db`, SQLite | No |
| The search index | `/data/agents/<id>/state/workspace/index` | Yes, from the documents |
| Summaries and readings of pictures | `catalogue.json`, `figures.json` beside the index | Yes, with calls to a model |
| `agent.yaml`, `access.yaml` for the agent | `/data/agents/<id>/config` | Yes, at each start |

Agents see their own `config` and `documents` read-only, and can write to `state`.

[How agents are kept apart](security.md) says what this protects from, and what not.
