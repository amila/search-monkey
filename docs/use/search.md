# By words, by meaning or both

When you create an agent, choose how it finds pages. Everything else is the same: the model searches, reads whole pages and cites them, and
each citation is checked.

| | By words | By meaning |
|---|---|---|
| Finds | Pages with the words that are searched for | Pages that say the same, also in other words |
| Good for | Names, codes, figures, exact terms | Questions in everyday language, policies, manuals |
| Weak at | Documents that use other words than the question | Exact figures, codes and section numbers |
| Needs | Nothing more | An embedding model |

**If you are not sure, choose by words.** It has been [measured](../how/results.md), and search by meaning has not. **Words and meaning** does both at once and merges what they find, and each search is a little slower.
It needs an embedding model too, and has not been measured yet either.
Once it has test questions, [the agent can look](../agents/checks.md#improving) for better settings within the kind that you chose.

## The embedding model

It turns text into numbers that can be compared, and is a choice of its own, beside the model that answers. Anthropic offers none, so an agent
that answers with Claude needs another provider for this.

| Provider | Usual model | Also in the list | Where the text of your documents goes |
|---|---|---|---|
| Ollama | `embeddinggemma` | `embeddinggemma-2`, `qwen3-embedding:0.6b`, `bge-m3`, `nomic-embed-text` | Nowhere, if Ollama is on your machine |
| Gemini | `gemini-embedding-2` | `gemini-embedding-001` | To Google |
| OpenAI, or a server like it | `text-embedding-3-small` | `text-embedding-3-large` | To OpenAI, or that server |
| Cohere | `embed-v5.0-fast` | `embed-v5.0-pro`, `embed-v4.0` | To Cohere |

A new agent gets Ollama, or else the first provider that has such models. To choose another, use *Show the other settings* in the last step of **New monkey**, or the *Search* tab when you edit it. Administrators change the list of each provider under [Model providers](models.md). For documents in other languages than
English, take one that was made for many, such as any of the first four of Ollama.

Ollama needs the model first. If it does not have it, the monkey's page says so, with **Download it** and **Choose another model**. Files that cannot be found by meaning yet are marked **Not learned yet**. While it works, they are marked **Learning now** or **Waiting**. Open a file under **Documents → Summaries and reading log** to see its steps, and how many pages are learned.

To get it by hand:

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
| **Made for your documents** | What a model works out from a sample | Sets of documents that are all built alike, such as contracts, FAQs or forms | It takes many calls, and needs enough documents to judge by |

### Made for your documents

The agent works this out by itself, once it has read the documents, and then cuts up all of them that way:

1. It takes pages from up to 10 documents, and the answering model writes up to 48 questions about them.
2. The model looks at sample pages and proposes ways to cut them: where a piece begins, such as at each "Article 4" or "Q:", what is never cut, how long a piece is, and what is put
   before it, such as its heading. It sees how they did and tries again, up to three times.
3. Each way is judged by how near the top the questions find their page. That is counted, not left to the model.
4. Half of the questions are held back until the end. On these, the best way of its own has to beat the best of the three above. If it does not, that one is used.

Until it is done, the agent answers with passages. It is worked out again once there are five documents, if it was made from fewer, and when you choose **Work it out again** under **History and logs**. There you
also see the way it found, the model's reason, and how each question did. With a model on your own machine this can take an hour or more.

- **The model proposes rules, not code.** Documents can hold instructions meant to mislead a model, so nothing that it writes is run.
- **The questions are the model's.** They tend to use the words of the page, and real questions may go differently. If the gain could be chance, the page says so.
- **The answering model matters.** A small one may write poor questions, or propose nothing usable. Then the agent keeps to passages, and says why.

**What others measured.** [NVIDIA](https://developer.nvidia.com/blog/finding-the-best-chunking-strategy-for-accurate-ai-responses/) compared sizes on five sets
of documents: whole pages were best on average, but not on every set, and an overlap of 15% did best. On financial PDFs,
[another study](https://arxiv.org/pdf/2604.12047) found whole sentences close behind the best and much more costly way. Cutting where the meaning changes needs many more
calls, and was [not consistently better](https://arxiv.org/abs/2410.13070v1), so it is not offered. None of this was measured with Search Monkey yet, and neither are the ways that a model works out.

## Re-sorting the results

A second model can re-sort what was found. It reads the question beside the best piece of each of the 30 closest pages, and puts the best pages first. The agent then sees the first ones. Choose it under **Should a second model re-sort the
results?** Without it, which is usual, the results stay in the order they were found. It also works with search by words.

| Provider | Models in the list | Where the question and the pieces go |
|---|---|---|
| Cohere | `rerank-v5.0-fast` (usual), `rerank-v5.0-pro`, `rerank-v4.0-fast`, `rerank-v4.0-pro`, `rerank-v3.5` | To Cohere |
| A server of your own, or OpenRouter, added as the kind `openai` with its address | None until an administrator adds some, such as `bge-reranker-v2-m3` | To that server |

Ollama, Gemini, OpenAI and Anthropic offer no such models. To keep documents on your own machine, run one beside Ollama, such as with [llama.cpp](https://github.com/ggml-org/llama.cpp/tree/master/tools/server):

```bash
llama-server -m bge-reranker-v2-m3.gguf --reranking --host 0.0.0.0 --port 8081 --batch-size 8192 --ubatch-size 8192
```

Then add a provider of the kind OpenAI with an address like `http://192.168.1.60:8081/v1`, and the model under **Reranking models**. That server has no password unless you give it one with `--api-key`. [vLLM](https://docs.vllm.ai/en/latest/) works in the same way.

- **It is one more call for each search**, so answers take a little longer. The calls count towards the [daily limit](limits.md).
- **On your own machine it needs a graphics card.** On four processor cores without one, `Qwen3-Reranker-0.6B` took over a minute for 30 passages.
- **If it does not answer** within a minute, the results stay in the order they were found, and the question goes on. The agent's log says why.
- **It never sees a document that the person asking may not see.**
- It can be changed at any time. Nothing is embedded again.

Rerankers improved search clearly in [a comparison of 22 methods](https://arxiv.org/html/2508.16757v1). A small first test with Search Monkey agrees: 30 FinanceBench questions
on 12 documents of 298 pages, with `embeddinggemma` and `Qwen3-Reranker-0.6B`, each question searched as it was written.

| The right page is | First | In the first 3 | In the first 5 | In the first 10 |
|---|---|---|---|---|
| Without the reranker | 10 of 30 | 15 | 22 | 25 |
| With it | 15 of 30 | 20 | 22 | 28 |

It moved the right page up for 14 questions and down for 6. That is too few questions to be sure, and says nothing about the answers themselves.

## Where it runs

An agent that searches by meaning keeps its pages and vectors in LanceDB, in its own folder, and has no keyword index. One that searches by both has the two. There is nothing to install or start for it, on Docker or Kubernetes. Two kinds of machine cannot use it:

- **A processor without AVX2**, which are Intel and AMD ones from before about 2013, and some virtual machines that hide it. The agent says so. Search by words works.
- **A Mac with an Intel processor**, if you run [one agent without Docker](../get-started/one-agent.md). In Docker it works.

## See what it learned

Open the agent, choose **Monitor and improve**, then **What it learned**, and look inside its vector database. On the control plane there is also a link under **Documents**.

- **Try a search** shows the pieces that come closest to a question, without an answer. If the page with the answer is not among them, the agent can miss it
  too. Each search is one call to the embedding model, and one to the reranker if there is one.
- **Pieces by document** has every piece of text that was stored, and says which pages had no text, such as scans.

These pieces are text from the documents, so people see only those of the datasources that they [may ask about](access.md). That goes for operators and administrators too.
An agent that searches by words has no pieces, and no such page.

## Changing it later

It is a setting like the others, under **How it answers → Change** on the agent's page, or [`search`](../agents/settings.md#search-how-it-finds-pages) in `agent.yaml`. After a change to
search by meaning, to another embedding model or to another way of cutting up pages, the agent goes through all documents again at its next restart. Until the first are done it answers no questions. After that, it says which
documents it could not search yet.

Another embedding model, or another way of cutting, deletes the vectors of before, so going back embeds everything once more. The web page warns you, and changes
nothing if you cancel. The old vectors go once the new model has made its first ones, so a model that does not work deletes nothing.

An agent made with an earlier version of Search Monkey has to be [upgraded](../deploy/maintenance.md) before it can search by meaning. Otherwise it stops with
`Unknown key: search`, or `Unknown key under search: rerank`.
