# By words or by meaning

When you create an agent, choose how it finds pages. Everything else is the same: the model searches, reads whole pages and cites them, and
each citation is checked.

| | By words | By meaning |
|---|---|---|
| Finds | Pages with the words that are searched for | Pages that say the same, also in other words |
| Good for | Names, codes, figures, exact terms | Questions in everyday language, policies, manuals |
| Weak at | Documents that use other words than the question | Exact figures, codes and section numbers |
| Needs | Nothing more | An embedding model |

**If you are not sure, choose by words.** It has been [measured](../how/results.md), and search by meaning has not. An agent cannot use both.

## The embedding model

It turns text into numbers that can be compared, and is a choice of its own, beside the model that answers. Anthropic offers none, so an agent
that answers with Claude needs another provider for this.

| Provider | Usual model | Where the text of your documents goes |
|---|---|---|
| Ollama | `embeddinggemma` | Nowhere, if Ollama is on your machine |
| Gemini | `gemini-embedding-2` | To Google |
| OpenAI, or a server like it | `text-embedding-3-small` | To OpenAI, or that server |

Ollama needs the model first:

```bash
ollama pull embeddinggemma
```

With `./monkey up --with-ollama`, on Docker:

```bash
docker exec monkey-ollama ollama pull embeddinggemma
```

The calls count towards the [daily limit](limits.md).

## Changing it later

It is a setting like the others, under **Settings → Edit**, or [`search`](../agents/settings.md#search-how-it-finds-pages) in `agent.yaml`. After a change to
search by meaning, or to another embedding model, the agent goes through all documents again. Until the first are done it answers no questions. After that, it says which
documents it could not search yet.

An agent made with an earlier version of Search Monkey has to be [upgraded](../deploy/maintenance.md) before it can search by meaning. Otherwise it stops with
`Unknown key: search`.
