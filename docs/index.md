# Introduction

Search Monkey answers questions about your PDFs in plain English. Every answer cites the pages it came from, and if
the documents do not hold the answer, it says so.

A language model searches a keyword index, reads the promising pages, searches again if needed, then answers. There
are no embeddings and no vector database. The model can run on your own machine or be a hosted one.

![An answer with the page cited and each search the agent made](media/answer.png)

## Choose how to run it

| | What you get | You need |
|---|---|---|
| [Install on one machine](get-started/install.md#one-machine) | The control plane: a web page to create and run many agents, each shut in a container of its own | Docker |
| [Install on Kubernetes](get-started/install.md#a-kubernetes-cluster) | The same, on a cluster that you have | `kubectl` |
| [One agent, without containers](get-started/one-agent.md) | A single agent with its own web page | Python |

If you are not sure, install it on one machine. It takes one command.

## Two words for one thing

An **agent** answers questions about one set of documents. On the web page it is called a **monkey**. These docs, the
API and the commands say agent.

## Find your way around

- **Get started** installs it and takes you to a first answer.
- **Run it** covers addresses, sign-in, upgrades, backups and problems.
- **Use it** covers access, models, documents, limits and alerts.
- **One agent by itself** explains every line of `agent.yaml`, for agents that you run without the control plane.
- **Reference** lists commands, APIs and settings.
- **How it works** explains the design, and how well it does on 164 questions about company filings.
- **For coding agents** is for whoever changes the code, people included.
