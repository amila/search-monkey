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

## How pages are cut up

Each page is cut into pieces, and the question is compared with every piece. The agent then reads the whole page that the best ones are on, so this decides
what is found, not how much is read. Choose under **How should it cut up the pages?**:

| | What a piece is | Good for | Weak at |
|---|---|---|---|
| **Passages** | About 1,200 characters, a little of it shared with the next | Most documents. Start here | May begin or end in the middle of a sentence |
| **Whole sentences** | As many whole sentences as fit in a passage | Policies, manuals, contracts and other running text | Documents that are mostly lists |
| **Whole pages** | The page | Slides, forms and short pages. It needs the fewest calls to the embedding model | A small detail on a full page |

**What others measured.** [NVIDIA](https://developer.nvidia.com/blog/finding-the-best-chunking-strategy-for-accurate-ai-responses/) compared sizes on five sets
of documents: whole pages were best on average, but not on every set, and an overlap of 15% did best. On financial PDFs,
[another study](https://arxiv.org/pdf/2604.12047) found whole sentences close behind the best and much more costly way. Cutting where the meaning changes needs many more
calls, and was [not consistently better](https://arxiv.org/abs/2410.13070v1), so it is not offered. None of this was measured with Search Monkey yet.

## Where it runs

An agent that searches by meaning keeps its pages and vectors in LanceDB, in its own folder, and has no keyword index. There is nothing to install or start for it, on Docker or Kubernetes. Two kinds of machine cannot use it:

- **A processor without AVX2**, which are Intel and AMD ones from before about 2013, and some virtual machines that hide it. The agent says so. Search by words works.
- **A Mac with an Intel processor**, if you run [one agent without Docker](../get-started/one-agent.md). In Docker it works.

## Changing it later

It is a setting like the others, under **Settings → Edit**, or [`search`](../agents/settings.md#search-how-it-finds-pages) in `agent.yaml`. After a change to
search by meaning, to another embedding model or to another way of cutting up pages, the agent goes through all documents again. Until the first are done it answers no questions. After that, it says which
documents it could not search yet.

An agent made with an earlier version of Search Monkey has to be [upgraded](../deploy/maintenance.md) before it can search by meaning. Otherwise it stops with
`Unknown key: search`.
