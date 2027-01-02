# One agent, without containers

For building one knowledge agent from your own documents, and running it by itself. It needs Python, and neither Docker nor Kubernetes. For several agents, several people or a server, [install the control plane](install.md) instead.

The commands are for macOS and Linux.

## 1. Install search-monkey

You need Git and Python 3.11 or later (tested on 3.13).

```bash
git clone https://github.com/amila/search-monkey.git
```

```bash
cd search-monkey
```

```bash
python3 -m venv .venv
```

```bash
.venv/bin/python -m pip install -r requirements.txt
```

Run the commands below from this folder too.

## 2. Choose a model

**On your own machine, free and private.** Install [Ollama](https://ollama.com), then get a model:

```bash
ollama pull qwen3.5:9b
```

This one needs about 8 GB of free memory. Any Ollama model that supports tool calling works.

**Or a hosted model, faster and with nothing to install.** Get an API key from Google Gemini,
OpenAI, Anthropic or Cohere. Your questions and the pages the agent reads are sent to that company.

## 3. Create an agent

```bash
.venv/bin/search-monkey new my-agent
```

This creates an agent called `my-agent`, in a folder of the same name. You can add:

| Option | What it does | Without it |
|---|---|---|
| `--folder ~/agents/hr` | Creates the agent in this folder. | A folder with the agent's name, where you are |
| `--documents ~/reports` | Reads the documents you already have there. | An empty `documents` folder to fill |
| `--provider gemini` | Uses a hosted model: `gemini`, `openai`, `anthropic` or `cohere`. | `ollama`, on your machine |
| `--search words` | How it [finds pages](../use/search.md): `words`, `meaning` or `both`. | It asks you |

For example, `search-monkey new "HR policies" --folder ~/agents/hr --documents ~/reports --provider gemini`.

The new folder has everything in it:

```
my-agent/
  agent.yaml    the agent's settings, ready to edit
  checks.yaml   questions with known answers, to keep an eye on the agent (optional)
  documents/    put your files here
  .env          API keys, if the model needs one
  .gitignore    keeps your keys and the workspace out of Git
```

Make as many agents as you like. To start one, give `serve` its folder, not its name.

## 4. Add your documents

Copy documents into `my-agent/documents/`. Subfolders are fine. They can be PDF, Word, PowerPoint, web pages, Markdown and text.
Other kinds of file are listed on the web page but not read ([details](../agents/formats.md)). Reading is quick, at over a hundred pages a
second. The summaries take longer, at one model call for each document, once. To have scanned pages
and charts read too, set a [vision model](../agents/formats.md).

## 5. Describe the agent

Open `my-agent/agent.yaml` in a text editor. It runs as it is, but two lines are worth changing:

```yaml
description: Answers questions about our HR policies and staff handbook

meta_prompt: |
  Answer in two or three sentences. Say which policy applies.
```

`description` tells other AI tools when to ask this agent. `meta_prompt` tells it how to answer.

**For a hosted model,** also open `my-agent/.env` and put your key after the `=`:

```
GEMINI_API_KEY=your-key
```

**For `openai`,** set `model` in `agent.yaml` too, because there is no default.

## 6. Start it

Point `serve` at the agent's folder. It expects the `agent.yaml` to be in there.

```bash
.venv/bin/search-monkey serve my-agent
```

It prints its addresses. The number at the end differs each time, unless you set `port`:

```
my-agent is running (Ctrl-C to stop)
  Web   http://127.0.0.1:8437/
  REST  http://127.0.0.1:8437/api/ask
  MCP   http://127.0.0.1:8437/mcp
```

Open the **Web** address. The **Files** panel shows the progress as your files are read. When it
says **Up to date**, the agent is ready.

## 7. Ask it something

On the web page, press **Ask a question**, type a question and press Enter. You see each search it
makes, then the answer with the pages it came from.

From a terminal or your own program, use the **REST** address:

```bash
curl -s http://127.0.0.1:8437/api/ask -H 'Content-Type: application/json' -d '{"question": "How many days of leave do we get?"}'
```

From an AI tool such as Claude Code, add the **MCP** address. Set `port` in `agent.yaml` first, so
that the address stays the same:

```bash
claude mcp add --transport http my-agent http://127.0.0.1:8437/mcp
```

## 8. Keep it going

- **New or changed files** are picked up every five minutes, or at once with **Re-scan folders**.
- **After editing `agent.yaml`,** stop the agent with Ctrl-C and start it again. Files are not read again.
- **Sharing it?** Give each person [their own access](../agents/access.md).
- **Another agent** is another `search-monkey new`. Agents can run side by side. To run many for others,
  use the [control plane](install.md).
- **Something wrong?** See [the list of common problems](../agents/tasks.md#if-something-is-wrong).
