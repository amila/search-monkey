# Your first monkey

A monkey is a knowledge agent: it knows one set of documents and answers questions from them. Building one takes a few clicks.

You have [installed Search Monkey](install.md) and opened the link from `./monkey sign-in`.

## The first time

With nothing set up yet, Search Monkey opens with a guide. It says what is missing, and takes you to your first answer in three steps:

1. **Choose an AI.** A monkey needs an AI model, from a [model provider](../use/models.md). If an Ollama with a model runs already, the guide offers it with one button.
   Otherwise it shows how to get Ollama, or a key from a company.
2. **Make a monkey.** Give it a name and drop in your documents. If you have none at hand, take the two example documents. You can ask the monkey at once, without giving yourself access.
3. **Ask it.** A question that you ask early is sent as soon as the monkey has read your documents.

**Look around first** leaves the guide. The page **Monkeys** then shows the same steps until there is a monkey. **Getting started** in the menu shows them at any time, with how far you are.
Only administrators can choose an AI. Others see what is missing, and a message to copy for an administrator.

## Another one

1. **New monkey** asks one thing at a time: its name and what it should know about, where its documents are, and how it should search: [by words, by meaning or both](../use/search.md). If you are not sure, keep *By words*.
   The last step shows what you chose. Check the **Model that answers** there. For Ollama, it must be named exactly as `./monkey status` shows it.
   Leave *Start it right away* ticked, and choose **Create monkey**.

    ![The first of four steps to build a monkey: its name, and what it should know about](../media/new-monkey.png)

2. The new monkey opens at **Documents**. Press **Upload documents**, or drop them on the box. They can be [PDF, Word, PowerPoint, web pages, Markdown and text](../agents/formats.md). A file can have up to 200 MB.
   It learns them at once: its **Home** shows **Learning** and how far it is, and you can ask it before it is done. If you stop it meanwhile, it keeps what it has learned and carries on at the next start.

    ![A monkey that is learning its documents, with a bar that shows how far it is](../media/learning.png)

3. **Give me access**, and then **Ask** a question. Creating a monkey does not open its documents to you: [everyone needs access](../use/access.md). The answer says which pages it is from. Click one to see it.
   Below the answer, you can [say whether it was right](../agents/feedback.md), and what it should have said.

    ![An answer with the page cited and each step the monkey took](../media/answer.png)

4. **Ask more** in the same box. The monkey remembers the conversation, so "And the year before?" is enough. For something else, choose **New conversation**.
   Earlier ones stay on the page, for you alone, and you can go on with them.

A hosted model answers in seconds. A model on your own machine can take minutes.

## When something takes a while

You can leave the page while a monkey learns, answers, runs a job or a test, or while a connector collects. When something that you started is done, a notice at the
bottom right says so on whatever page you are, and **Show me** leads back to it. It stays until you follow or close it, also if you close the browser meanwhile.

## Let others ask

On the monkey's page, open **Who can ask**, choose a group or a person, and tick what they may ask about. They then see the monkey, and get answers only
from those datasources. They need an account first: add it under [**People**](../deploy/sign-in.md#people).

## Ask from Claude Code and other AI tools

For Claude Code, open **Connect AI tools** in the monkey's menu and run the command that is there. Other tools that support MCP over HTTP take the MCP address from there. It takes a token from **Make an API token** there, where the role viewer is
enough for asking. If you [set that up](../deploy/sign-in.md#sign-in-from-tools-and-scripts), it signs in through the browser instead.

## Change it later

While it learns, the monkey writes down what it understands about the subject, as its memory. Read its [notes](../agents/notes.md) under **What it knows** on its own page, fix what is wrong and add what only people know.

**Open** the monkey from the list. Its home lists everything about it, in the same order as the menu: its documents, how it answers, who can ask and how it is doing. Choose a line to see more or to change it. Operators and administrators see these. Settings that you change apply when the monkey is restarted; the page says so. Access applies at once.

To delete a monkey, administrators use **Delete monkey…** under **Danger zone**, at the bottom of its page, and type its name. A running monkey is stopped first.
