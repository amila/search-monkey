# What an agent is

A knowledge agent knows one set of documents and answers questions from them. One that you run yourself is a folder with an `agent.yaml` in it: its document folders, meta prompt, model and
workspace. `search-monkey new` creates one, or copy [examples/agent.yaml](https://github.com/amila/search-monkey/blob/main/examples/agent.yaml). Relative paths
start from the file, and keys can go in a `.env` beside it. [Settings](settings.md) explains every
one. Commands take the folder and expect the `agent.yaml` to be there.

`agent_workspace` is the folder where the agent keeps everything it needs to answer: the
search index, the summaries, what was read from pictures, and the logs. Give each agent its own;
agents may share document folders. Documents are listed as `folder-name/file`. A workspace from the first version still
works, but its files are read again. To keep its summaries, see
[Common tasks](tasks.md#common-tasks). An index from a version between that one and this must be
deleted first; the agent says so when it starts.

## Duplicate files

The index records the hash of every file seen. A file with the same content
as one already ingested, in any folder and under any name, is recorded as a duplicate and not
indexed again. If the original goes away, a copy takes its place and keeps its summary.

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
