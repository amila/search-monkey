# Model providers

**Model providers** lists where models are. There is one to begin with, `ollama`, the Ollama
of the machine that runs the containers. `./monkey up --ollama-url URL` names another at the first start. Administrators add others there: Gemini, OpenAI, Anthropic, Cohere,
another Ollama, or any server that speaks OpenAI's language, each with its address and key.

- Keys are stored encrypted and never shown again. Agents do not get them: the control plane adds the key to their calls.
- **Save and test** asks the provider one short question and says whether it answered. Name the model to ask, or leave the usual one. For the
  kind `openai` there is no usual one: without a name, the provider is saved and not tested.
- **Embedding models** is the list that people choose from for a monkey that [searches by meaning](search.md#the-embedding-model). It is filled in from the start. Add or remove
  models, and **Test** each one. The first is chosen unless they pick another. A model that a monkey searches with cannot be removed.
- **Reranking models** is the same kind of list, for a second model that [re-sorts the results](search.md#re-sorting-the-results). Cohere has models for both lists, and none that answer. A provider of the kind OpenAI can have some if it has an address
  of its own, such as one of vLLM, llama.cpp or OpenRouter.
- Click a provider to change it. An empty key keeps the present one, but with another address it has to be entered again.
- Its tab *Monkeys* shows which agents use it, with their models, whether these write answers, read pictures, [search by meaning](search.md) or re-sort results, and the agents' states.
- A provider that agents answer or search with cannot be deleted.

## On Kubernetes

Without `--ollama-url` or `--with-ollama` at the first start, the provider `ollama` leads nowhere. An administrator changes its address, to an
Ollama that the cluster can reach, such as `http://192.168.1.60:11434`, or adds a hosted model. For an Ollama in the same cluster, it is
like `http://ollama.ollama.svc.cluster.local:11434`; the one of `--with-ollama` is at `http://ollama.search-monkey-ollama.svc.cluster.local:11434`,
and with Docker at `http://ollama:11434`.
