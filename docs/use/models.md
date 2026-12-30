# Model providers

**Model providers** lists where models are. There is one to begin with, `ollama`, the Ollama
of the machine that runs the containers. `./monkey up --ollama-url URL` names another at the first start. Administrators add others there: Gemini, OpenAI, Anthropic, Cohere,
another Ollama, or any server that speaks OpenAI's language, each with its address and key.

Only administrators see this page. Operators choose among its models when they set up a monkey.

**Add a provider** asks one thing at a time: who runs the models, then the key or address. The last step sums it up, with the usual models already chosen.
**Add and test** saves it and asks the first model a short question.

- Keys are kept in [a vault](../how/security.md#passwords-and-keys), encrypted, and never shown again. Agents do not get them: the control plane adds the key to their calls.
- **Models** says which of its models people can choose from when they set up a monkey, by what they do:
    - **Answers questions**: reads the pages that were found and writes the answer. Also called an LLM. Every monkey needs one.
    - **Finds pages by meaning**: an [embedding model](search.md#the-embedding-model), for monkeys that search by meaning.
    - **Puts the best pages first**: a [reranking model](search.md#re-sorting-the-results), which is optional. Ollama, Gemini and Anthropic have none. A provider of the kind OpenAI can have some if it has an address
      of its own, such as one of vLLM, llama.cpp or OpenRouter.
- A new monkey gets the **default**, unless someone picks another. **Make default** saves at once and asks the model a short question. It changes new
  monkeys only: those that are there keep their model.
- An Ollama is asked what is installed on it. Click a name to add it to the list. A model in the list that is not installed is marked, with the command that installs it. **List only what is installed** tidies the list, and keeps what monkeys use.
- **Test** asks one model a short question. **Save and test**, on the page of a provider, saves and asks the first default.
- Beside that button it says whether your changes are *Not saved yet*, or *Saved* and still being tested. Once they are saved you can leave the page, or go on changing things, without waiting for the answer.
- A model that a monkey uses cannot be removed. One that a monkey brought along, when it was [moved in](import.md), is in the list by itself.
- Click a provider to change it. An empty key keeps the present one, but with another address it has to be entered again.
- Its tab *Monkeys* shows which agents use it, with their models, whether these write answers, read pictures, [search by meaning](search.md) or re-sort results, and the agents' states.
- A provider that agents answer or search with cannot be deleted.

## The model for Search Monkey's own work

Below the list, **Model for Search Monkey's own work** says which model Search Monkey uses when it builds something for you. Today that is [drawing a connector from a
description](connectors.md#describe-it-instead). It happens rarely, so a stronger model than your monkeys have is worth it.

- If nobody chooses, it is the default model of the provider that was added first, and Ollama's only if no other provider has a model that answers.
- **Save and test** saves your choice and asks that model a short question. A model that is chosen here cannot be removed, nor its provider, until you choose another.
- It never reads an agent's documents. Answers, [check questions](../agents/checks.md), their drafts, tuning and finding the best way to cut pages all use the agent's own model. So this
  choice sends no documents to another provider, and the scores are of the agent that people use.

## On Kubernetes

Without `--ollama-url` or `--with-ollama` at the first start, the provider `ollama` leads nowhere. An administrator changes its address, to an
Ollama that the cluster can reach, such as `http://192.168.1.60:11434`, or adds a hosted model. For an Ollama in the same cluster, it is
like `http://ollama.ollama.svc.cluster.local:11434`; the one of `--with-ollama` is at `http://ollama.search-monkey-ollama.svc.cluster.local:11434`,
and with Docker at `http://ollama:11434`.
