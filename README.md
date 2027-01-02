<p align="center">
  <img src="assets/logo/logo-lens.png" width="220" alt="A cartoon monkey in a detective hat, seen through a magnifying glass">
</p>

# Search Monkey: the simple way to build knowledge agents

Search Monkey is a knowledge platform that lets anyone build a knowledge agent from their own documents in a few clicks.

Turn what you know into agents that anyone can ask. Give an agent a name, add your documents, choose how it searches, and
it is ready. Ask it in plain English: it shows the pages each answer came from, and tells you when the documents don't have
the answer. Share it with others, and each person gets answers only from the documents they may use.

Connect your agents to Claude Code and other AI tools that support MCP, and those can ask them too.

Documents can be PDF, Word, PowerPoint, web pages, Markdown and text. The model runs on your own machine or is a hosted one.

**How it answers:** a language model searches your documents, reads the promising pages, searches again if needed, then answers. Each agent searches
[by words, by meaning or both](docs/use/search.md): with a keyword index ([Tantivy](https://github.com/quickwit-oss/tantivy)), and with embeddings in [LanceDB](https://github.com/lancedb/lancedb).

<p align="center">
  <img src="docs/media/demo.gif" width="860" alt="Recording: a knowledge agent is built on the web page in four short steps, documents are uploaded and learned, a question and a follow-up are answered with the pages they came from, another gets the reply that the documents do not have the answer, and the page shows how to connect Claude Code">
</p>
<p align="center"><sub>A real run on five documents of an invented company, with Qwen3.5 9B on four CPU cores. Waiting time is cut. <a href="docs/media/demo.mp4">Watch it as a video</a>.</sub></p>

## Install

You need Docker, or a Kubernetes cluster and `kubectl`.

```bash
git clone https://github.com/amila/search-monkey.git && cd search-monkey
```

On this machine, with Docker:

```bash
./monkey up
```

Or on your cluster:

```bash
./monkey up kubernetes
```

Then `./monkey sign-in` prints a link that signs you in. There you build a knowledge agent, called a monkey on the page: name it, upload your documents and ask.
It needs a model: [Ollama](https://ollama.com) on your machine, `--with-ollama` to have one started for you, or a key from Google Gemini,
OpenAI, Anthropic or another service. [Install](docs/get-started/install.md) goes through it step by step.

**On your own Mac or Windows computer, for you alone**, there is [an app](docs/get-started/this-computer.md): no Docker, accounts or terminal. It helps you choose where the model runs.

**Without containers**, `search-monkey serve` runs [one agent by itself](docs/get-started/one-agent.md). It needs only Python.

## What you get

- **Knowledge agents in a few clicks**: a web page asks for a name, the documents and how to search, one step at a time.
- **Answers with page citations**, on the web page or over REST. Click a citation to [see the page it names](docs/agents/formats.md#opening-a-cited-document), or ask a follow-up question.
- **Agents that get to know their subject**: each writes [short notes](docs/agents/notes.md) on the words your documents use. People can correct them, and [say when an answer was wrong](docs/agents/feedback.md).
- **Agents that learn how to do things**: a good answer or a correction becomes a [skill](docs/agents/skills.md), a short how-to, once a person approves it.
- **A connection to your AI tools**: Claude Code and others that support MCP [can ask your agents](docs/get-started/first-monkey.md#ask-from-claude-code-and-other-ai-tools).
- **Many agents in one place**, each shut in a container of its own, without internet access or your model provider's key.
- **Access for each person and group**: documents that someone may not use are left out before the model searches.
- **Accounts built in**, with a page to manage people, and sign-in with Microsoft, Google and others. Agents can be given to the [groups of your company](docs/deploy/sign-in.md#groups-from-microsoft) at Microsoft.
- **Documents from where they are**: uploads, S3 buckets, [SharePoint, Google Drive, Slack and other services](docs/use/documents.md#services), and with Docker also SMB and NFS shares and folders of the server. Most services have not been tried with a real account yet.
- **Jobs**: work that you do again and again, such as checking a contract against your rules, [done step by step](docs/agents/recipes.md). Describe one in words, and it is drawn for you.
- **Connectors** that [collect documents from websites and services](docs/use/connectors.md) and keep them up to date. Draw one, or describe it in words.
- **Add-ons**: agents can also [look things up in Jira, Notion and other services](docs/use/add-ons.md) while they answer. Most have not been tried with a real account yet.
- **Monitor and improve**, with test questions that an agent can draft from its own documents for you to approve, to show whether it still answers well. With enough of them, it can [look for ways to improve](docs/agents/checks.md#improving), and apply them by itself if you let it.
- **Daily token limits, and alerts** to a webhook.

| | |
|---|---|
| ![The first of four steps to build a monkey: its name, and what it should know about](docs/media/new-monkey.png) | ![An answer with the page cited and each step the agent took](docs/media/answer.png) |
| Building an agent asks one thing at a time | Every answer shows its cited pages and steps |

## Documentation

| | |
|---|---|
| [Install](docs/get-started/install.md), [on your own computer](docs/get-started/this-computer.md), [your first monkey](docs/get-started/first-monkey.md) | From nothing to an answer |
| [With Docker](docs/deploy/docker.md), [on Kubernetes](docs/deploy/kubernetes.md), [accounts and sign-in](docs/deploy/sign-in.md), [upgrades and backups](docs/deploy/maintenance.md) | Running it |
| [Access](docs/use/access.md), [models](docs/use/models.md), [how it searches](docs/use/search.md), [connectors](docs/use/connectors.md), [add-ons](docs/use/add-ons.md), [document stores](docs/use/documents.md) | Using it |
| [Agent settings](docs/agents/settings.md), [who may use what](docs/agents/access.md) | Agents that run by themselves |
| [Checks](docs/agents/checks.md), [Monkey's Notes](docs/agents/notes.md), [skills](docs/agents/skills.md), [right or wrong answers](docs/agents/feedback.md), [jobs](docs/agents/recipes.md) | Keeping an agent good, and giving it work |
| [monkey](docs/reference/monkey.md), [search-monkey](docs/reference/cli.md), [control plane API](docs/reference/control-api.md), [agent API](docs/reference/agent-api.md) | Reference |
| [Architecture](docs/how/architecture.md), [methodology](docs/how/methodology.md), [results](docs/how/results.md) | How it works |
| [Design system](docs/design-system.md) | How it looks and speaks |
| [Contributing](CONTRIBUTING.md), [the code](docs/contributing/index.md), and [AGENTS.md](AGENTS.md) for coding agents | Reporting a problem, or changing something |

The same pages make up a site with a menu and search. [How to build it](docs/contributing/docs.md#see-the-site).

## How well it works

Searching by words, on 164 questions about 84 company filings (12,013 pages). Search by meaning, and by both, has not been measured yet. For the 156 that have an answer:

| Model | Text and index | Correct | Correct, with borderline ones |
|---|---|---|---|
| Local `qwen3.5:9b`, 32k context | PDF text, Tantivy (first version) | 115 (74%) | 123 (79%) |
| Local `qwen3.5:9b`, 32k context | Docling, SQLite FTS5 (earlier) | 112 (72%) | 119 (76%) |
| `gemini-3.5-flash-lite`, with extra search keywords | Docling, SQLite FTS5 (earlier) | 134 (86%) | 141 (90%) |

All three correctly declined the 8 questions with no answer. The two Qwen runs are too close to
call either better. The Gemini run differs from the others in more than the model, and the answers
were reviewed by an AI coding assistant, not by a person. The local model took about two minutes a
question on a 16 GB Apple M1 Pro.

[Evaluation](docs/how/evaluation.md) has what changed since, and how to run it yourself.

## Licence

The code and documentation are licensed under the [Apache License 2.0](LICENSE).

The exception is the material from FinanceBench in `eval/` (its questions and answers,
including where they are combined or listed for review). That remains under
[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/), for non-commercial use,
and the Apache licence does not apply to it.
