# Model providers

**Model providers** lists where models are. There is one to begin with, `ollama`, the Ollama
of the machine that runs the containers. `./monkey up --ollama-url URL` names another at the first start. Administrators add others there.

Only administrators see this page. Operators choose among its models when they set up a monkey.

## Add a provider

**Add a provider** takes three steps: pick who runs the AI, set it up, and it is ready. Nobody has to know the name of a model or an address.

| Who | What it costs | What you need |
|---|---|---|
| Ollama | Free, and your documents stay with you | A computer with 8 GB of memory or more, better 16 GB |
| Google Gemini | Some models are free, up to a limit | A Google account |
| Cohere | A free key for trying out: 1,000 requests a month, and not for business use | An account |
| Claude, OpenAI | You pay for what you use | An account with money on it |
| Mistral, OpenRouter | Free to try, up to a limit | An account, for Mistral also a phone number |
| DeepSeek, Grok | You pay for what you use | An account with money on it |
| Azure OpenAI | Your company pays | The address, key and name of the model, from your IT team |
| Something else | | The address of a server that speaks OpenAI's language, and its key if it has one |

**For a company**, the page shows each step: what to open, which button to look for, and where to paste the key. It checks the key as soon as you paste it, and says what is wrong
if it does not work. **Add** then saves it and asks the model a short question. On free plans, Google, Mistral and the companies behind OpenRouter's free models may use what you send, so
do not use one for private documents. Companies change their pages and plans: if something looks different, their page is right.

**For Ollama**, the page first looks whether it is there: at the addresses that you have, on the machine that runs the containers, and where `--with-ollama` puts it.

- **It is there**: choose which of its models answers, or have one downloaded.
- **It is not there, and you use [the app on your own computer](../get-started/this-computer.md)**: **Install Ollama** gets it, starts it and downloads a model that suits the computer.
  The page says first whether there is enough memory and free space. You can pause the download, leave the page, and are told when it is done. From then on Ollama starts with the app.
- **It is not there, and Search Monkey runs on a server**: a container cannot install programs on the machine. The page shows three steps to do it yourself, notices when Ollama runs, and goes on.
  Whoever looks after the server can run `./monkey up --with-ollama` instead.
- **It is on another computer**: enter its address at the bottom of the page.

## The list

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
description](connectors.md#say-what-you-want). It happens rarely, so a stronger model than your monkeys have is worth it.

- If nobody chooses, it is the default model of the provider that was added first, and Ollama's only if no other provider has a model that answers.
- **Save and test** saves your choice and asks that model a short question. A model that is chosen here cannot be removed, nor its provider, until you choose another.
- It never reads an agent's documents. Answers, [test questions](../agents/checks.md), their drafts, tuning and finding the best way to cut pages all use the agent's own model. So this
  choice sends no documents to another provider, and the scores are of the agent that people use.

## On Kubernetes

Without `--ollama-url` or `--with-ollama` at the first start, the provider `ollama` leads nowhere. **Add a provider**, **Ollama** finds the one of `--with-ollama` by itself. For another, an administrator enters its address there, of an
Ollama that the cluster can reach, such as `http://192.168.1.60:11434`, or adds a hosted model. For an Ollama in the same cluster, it is
like `http://ollama.ollama.svc.cluster.local:11434`; the one of `--with-ollama` is at `http://ollama.search-monkey-ollama.svc.cluster.local:11434`,
and with Docker at `http://ollama:11434`.
