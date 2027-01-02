# On your own computer

Search Monkey can run on your Mac or Windows computer for you alone, without Docker, accounts or a server. Your monkeys, documents and answers stay on your computer.

To share monkeys with other people, [install it on a server](install.md) instead.

!!! note
    This is an early version. The apps are not signed yet, so your computer asks before it opens them the first time.

## The Mac app

For a Mac with an Apple processor and macOS 13 or later. It needs no terminal.

1. Download [Search-Monkey.dmg](https://github.com/amila/search-monkey/releases/download/mac-latest/Search-Monkey.dmg). It is the newest build from `main`.
2. Open it, and drag Search Monkey into **Applications**.
3. Open it. macOS says that it cannot check the app. Choose **Done**, then open **System Settings, Privacy & Security**, scroll down and choose **Open Anyway**.
   This is asked once for each new version.

## The Windows app

For Windows 10 or 11 with an Intel or AMD processor. It needs no terminal and no administrator.

1. Download [Search-Monkey-Setup.exe](https://github.com/amila/search-monkey/releases/download/windows-latest/Search-Monkey-Setup.exe). It is the newest build from `main`.
2. Open it. When Windows says that it protected your PC, choose **More info** and then **Run anyway**.
3. Follow the installer. Search Monkey is then in the Start menu.

## Using and updating the app

Search Monkey has its own window, and closing it stops everything.

When there is a newer version, a window says so, once. Press **Update now**, or **Later**, and a bar at the top of the page keeps the offer. The new version is downloaded, and Search Monkey closes and opens again.
Your monkeys and documents stay. To find newer versions, the app asks GitHub for the releases of Search Monkey a few times a day. It sends nothing about you or your documents.

The version you have is at the bottom of the menu. **Check for updates** there looks at once.

The next three parts are for running it from the source instead.

## What you need

- A Mac with an Apple processor and macOS 13 or later. Linux and Windows work too; on Windows, write `.venv\Scripts\` where this page has `.venv/bin/`.
- [Python](https://www.python.org/downloads/) 3.11 or later.
- 8 GB of memory or more to run the AI model on the computer itself. With less, a free or paid key from an online service.
- On Linux, to run the model yourself: [Ollama](https://ollama.com). On a Mac and on Windows, Search Monkey fetches it.

## Install it

```bash
git clone https://github.com/amila/search-monkey.git && cd search-monkey
```
```bash
python3 -m venv .venv && .venv/bin/python -m pip install '.[app]'
```

### A newer version, from the source

**Check for updates**, at the bottom of the menu, says whether there is one, and shows the command to get it. Close Search Monkey, and run this in its folder:

```bash
git pull && .venv/bin/python -m pip install '.[app]'
```

Then open it again. Your monkeys and documents stay.

## Open it

```bash
.venv/bin/search-monkey app
```

Your browser opens the page, and you are signed in. The first time, it takes you through these steps:

1. **Get the AI.** On this computer it is free, and nothing leaves it. The model is downloaded once: 6.6 GB with 16 GB of memory or more,
   3.3 GB with less. The smaller one makes more mistakes, so check its
   answers against the page they name. You can pause the download, and it goes on the next time.
   An Ollama that you have already is used, if it has a model. Or press **Choose another** for [a company that runs the model online](../use/models.md#add-a-provider): the page shows how to get a key, which you paste there.
   With too little memory or free space, the page leads you there.
   With an online service, your questions and the pages that monkeys read are sent to that company.
   Free plans may let it use them, so do not use one for private documents. Cohere's free key is for trying out: 1,000 calls a month.
2. **Make your first monkey.** Give it a name and drop in your documents, take the example documents, or point it at a folder. You can do this while the model downloads.
3. **Ask it.** A question that you ask early is sent as soon as the model is there.

**Getting started** in the menu shows these steps again.

You can add the others later, under **Model providers**, **Add a provider**: [Ollama is installed there with one button](../use/models.md#add-a-provider).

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

In the folder `Library/Application Support/Search Monkey` of your home folder, on Linux in `~/.local/share/search-monkey`, or on Windows in `%LOCALAPPDATA%\search-monkey`. `--folder DIR` chooses another one.

The key that protects your saved passwords is in your Mac's keychain, under the name Search Monkey; on Windows it is a file that only your account can open. A copy of the folder on another computer has your monkeys and
documents, but not that key, so Search Monkey does not open it there.

To remove everything, delete that folder, and the entry Search Monkey in the app Keychain Access.
