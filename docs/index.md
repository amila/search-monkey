# Introduction

**The simple way to build knowledge agents.** Search Monkey is a knowledge platform that lets anyone build a knowledge agent
from their own documents in a few clicks.

Turn what you know into agents that anyone can ask. Give an agent a name, add your documents, choose how it searches, and
it is ready. Ask it in plain English: it shows the pages each answer came from, and tells you when the documents don't have
the answer. Share it with others, and each person gets answers only from the documents they may use.

Connect your agents to Claude Code and other AI tools that support MCP, and those [can ask them too](get-started/first-monkey.md#ask-from-claude-code-and-other-ai-tools).

Documents can be [PDF, Word, PowerPoint, web pages, Markdown and text](agents/formats.md). Upload them, let agents read them [where they are](use/documents.md), such as in
SharePoint or a bucket, or have a [connector](use/connectors.md) collect them from a website.

![Recording: a knowledge agent is built on the web page in four short steps, documents are uploaded and learned, a question and a follow-up are answered with the pages they came from, another gets the reply that the documents do not have the answer, and the page shows how to connect Claude Code](media/demo.gif)

A real run on five documents of an invented company, on a model without a graphics card. Waiting time is cut.

## How it answers

A language model searches your documents, [by words, by meaning or both](use/search.md), reads the promising pages, searches
again if needed, then answers. Click a citation to [see the page](agents/formats.md#opening-a-cited-document), ask a follow-up question, and [say when an answer was wrong](agents/feedback.md). The model can run on your own machine or be a hosted one.

![An answer with the page cited and each step the agent took](media/answer.png)

## Choose how to run it

| | What you get | You need |
|---|---|---|
| [Install on one machine](get-started/install.md#one-machine) | The control plane: a web page to build and run many knowledge agents, each shut in a container of its own | Docker |
| [Install on Kubernetes](get-started/install.md#a-kubernetes-cluster) | The same, on a cluster that you have | `kubectl` |
| [On your own computer](get-started/this-computer.md) | The same web page for you alone, without accounts or sharing | A Mac or Windows for the app; or Linux and Python |
| [One agent, without containers](get-started/one-agent.md) | A single knowledge agent with its own web page, set up in a file | Python |

If you are not sure, install it on one machine. It takes one command. If nobody else will use it, your own computer is enough.

## What a knowledge agent is

A **knowledge agent** knows one set of documents, such as your HR policies or your contracts, and answers questions from them.
On the web page it is called a **monkey**. These docs, the API and the commands say agent for short.

## Find your way around

- **Get started** installs it and takes you to a first answer.
- **Run it** covers addresses, sign-in, upgrades, backups and problems.
- **Use it** covers access, models, ways of searching, connectors, add-ons, document stores, limits and alerts.
- **One agent by itself** explains every line of `agent.yaml`, for agents that you run without the control plane. Its pages on checks, notes, skills, wrong answers, file formats and jobs are for all agents.
- **Reference** lists commands, APIs and settings.
- **How it works** explains the design, and how well it does on 164 questions about company filings.
- **For coding agents** is for whoever changes the code, people included.
