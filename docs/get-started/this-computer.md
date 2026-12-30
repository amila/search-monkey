# On your own computer

Search Monkey can run on your Mac for you alone, without Docker, accounts or a server. Your monkeys, documents and answers stay on your computer.

To share monkeys with other people, [install it on a server](install.md) instead.

!!! note
    This is an early version, for people who are at home in a terminal. An app that you download and open is planned to follow.

## What you need

- A Mac with an Apple processor and macOS 13 or later. Linux works too. Windows does not yet.
- [Python](https://www.python.org/downloads/) 3.11 or later.
- 8 GB of memory or more to run the AI model on the computer itself. With less, a free or paid key from an online service.
- On Linux, to run the model yourself: [Ollama](https://ollama.com). On a Mac, Search Monkey fetches it.

## Install it

```bash
git clone https://github.com/amila/search-monkey.git && cd search-monkey
```
```bash
python3 -m venv .venv && .venv/bin/python -m pip install '.[app]'
```

## Open it

```bash
.venv/bin/search-monkey app
```

Your browser opens the page, and you are signed in. The first time, it takes you through these steps:

1. **Where should the AI model run?** On this computer is free, and nothing leaves it. The model is downloaded once: 6.6 GB with 16 GB of memory or more,
   3.3 GB with less. The smaller one makes more mistakes, so check its
   answers against the page they name. You can pause the download, and it goes on the next time.
   Or choose **Google Gemini, free** or **Cohere, free**: the page shows how to get a key, which you paste there. A service you pay for works too.
   With an online service, your questions and the pages that monkeys read are sent to that company.
   Free plans may let it use them, so do not use one for private documents. Cohere's free key is for trying out: 1,000 calls a month.
2. **Make your first monkey.** Give it a name and drop in your documents, or point it at a folder. You can do this while the model downloads.
3. **Ask it.** A question that you ask early is sent as soon as the model is there.

Leave the terminal open while you use it. **Ctrl-C closes Search Monkey** and its monkeys. The next time, all is as you left it.
If you closed only the page, run the same command again to get it back.

## What is different from a server

- **You are the only one.** There are no people, groups or access to set up, and nobody else on your network can reach it.
- **Monkeys read what you upload, or a folder on your computer.** Choose **A folder on this computer** when you make a monkey. It reads the files where they are,
  copies and changes nothing, and picks up new and changed ones every few minutes. On a Mac, allow it if macOS asks whether it may open the folder.
- **[Connectors](../use/connectors.md) and [services](../use/documents.md#services) work as on a server**, to collect from websites, links, SharePoint, Google Drive and the
  like. They collect only while Search Monkey is open. There is no network share, and no Convert to Markdown.
- **Monkeys are ordinary programs**, and not shut in. [What that means](../how/security.md#on-your-own-computer).
- **AI tools on this computer can ask your monkeys** while it is open, such as [Claude Code](first-monkey.md#ask-from-claude-code-and-other-ai-tools).

## Where everything is

In the folder `Library/Application Support/Search Monkey` of your home folder, or on Linux in `~/.local/share/search-monkey`. `--folder DIR` chooses another one.

The key that protects your saved passwords is in your Mac's keychain, under the name Search Monkey. A copy of the folder on another computer has your monkeys and
documents, but not that key, so Search Monkey does not open it there.

To remove everything, delete that folder, and the entry Search Monkey in the app Keychain Access.
