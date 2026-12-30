# On your own computer

Search Monkey can run on your Mac for you alone, without Docker, accounts or a server. Your monkeys, documents and answers stay on your computer.

To share monkeys with other people, [install it on a server](install.md) instead.

!!! note
    This is an early version, for people who are at home in a terminal. An app that you download and open is planned to follow.

## What you need

- A Mac with an Apple processor and macOS 13 or later. Linux works too. Windows does not yet.
- [Python](https://www.python.org/downloads/) 3.11 or later.
- A model that answers: [Ollama](https://ollama.com) with a model such as `qwen3.5:9b`, or a key from Google Gemini, OpenAI or Anthropic.

## Install it

```bash
git clone https://github.com/amila/search-monkey.git && cd search-monkey
```
```bash
python3 -m venv .venv && .venv/bin/python -m pip install '.[control]'
```

## Open it

```bash
.venv/bin/search-monkey app
```

Your browser opens the page, and you are signed in. Then [create your first monkey](first-monkey.md): give it a name, choose how it searches, and add your documents.

If your model runs in Ollama, there is nothing more to set up. For a hosted model, add its key under **Model providers** first. Questions, and the pages that monkeys read, are then sent to that company.

Leave the terminal open while you use it. **Ctrl-C closes Search Monkey** and its monkeys. The next time, all is as you left it.
If you closed only the page, run the same command again to get it back.

## What is different from a server

- **You are the only one.** There are no people, groups or access to set up, and nobody else on your network can reach it.
- **Monkeys read what you upload.** Connectors and document stores need a server.
- **Monkeys are ordinary programs**, and not shut in. [What that means](../how/security.md#on-your-own-computer).
- **AI tools on this computer can ask your monkeys** while it is open, such as [Claude Code](first-monkey.md#ask-from-claude-code-and-other-ai-tools).

## Where everything is

In the folder `Library/Application Support/Search Monkey` of your home folder, or on Linux in `~/.local/share/search-monkey`. `--folder DIR` chooses another one.

The key that protects your saved passwords is in your Mac's keychain, under the name Search Monkey. A copy of the folder on another computer has your monkeys and
documents, but not that key, so Search Monkey does not open it there.

To remove everything, delete that folder, and the entry Search Monkey in the app Keychain Access.
