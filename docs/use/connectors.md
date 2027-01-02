# Connectors

A connector brings documents in from somewhere else and keeps them up to date, so that nobody has to download and upload them. Operators and
administrators set them up under **Connectors**, without writing code.

1. Choose **New connector**. The canvas has a start, *every Monday at 03:00*, and a storage, *Search Monkey*, already.
2. Click **Website** or **List of links**, or drag it onto the canvas, and enter the address. The lines to and from it draw themselves.
3. **See what is there** shows what it would collect and how it would name it, and collects nothing yet.
4. Make sure you're allowed to use the documents, tick the box to confirm, and choose **Start collecting**. You can leave the page, and a notice tells you when the documents are there.
5. **Create a monkey from these** opens the form for a new monkey with the connector chosen.

**Set up a new connector** in the form for a new monkey keeps what you filled in, and brings you back to it.

An agent that exists can use one too: choose it as a datasource on the agent's page: **What it reads → Change → Add or remove places it reads**.

## The steps

What you draw is a flow. Documents travel along its lines, from left to right. Four steps do for most connectors, and one can have up to 60.

| Step | What it does |
|---|---|
| **On a schedule** | Looks for new, changed and deleted documents every hour, day, week or month, at the time you choose |
| **When another system calls** | [Gives you a private address](#let-another-system-start-it) that a script or an automation tool calls when there is something new |
| **When I ask** | Collects once, and again when you choose **Collect now** |
| **Website** | Starts at the address and follows links. It collects the pages below that address, and the documents that they lead to on the same site |
| **List of links** | Collects exactly these pages and files, up to 500 |
| **A service**, by its name | Collects from [SharePoint, Google Drive, SFTP, Slack and others](#collect-from-a-service) that an administrator has added |
| **Keep only some** | Lets only documents of some kinds through, or with some words in their name, title or folder |
| **Choose a path** | Sends the documents that fit one way, and all others another way, such as each to its own bucket |
| **Convert to Markdown** | [Turns documents into Markdown](#convert-to-markdown), a simple kind of text, also scanned ones |
| **Search Monkey** | Keeps the documents on the server. On the canvas it reads **Saved here** |
| **Leave where they are** | Keeps no copy. Agents [read them at their source](#leave-documents-where-they-are) |
| **Bucket** | Puts them in an S3 bucket, in a folder of their own. An administrator [opens a bucket for this](documents.md#let-connectors-put-documents-in-a-bucket) first, and chooses who may use it |

- **Set up a step**: click it. Its settings open beside the canvas.
- **Put a step between two others**: drag it onto their line.
- **Draw a line**: pull it from the dot of a step to the next one. **Goes on to** in a step's settings does the same without a mouse.
- **Remove a line**: click it, then the **×** on it.

A flow has one start, and up to 20 websites, lists and services. The line below the canvas says what is still missing.

Web pages are saved as they are, with their address and the time they were fetched in front. A page counts as changed only if its text has.
Which kinds of file it collects is the same as [what agents can read](../agents/formats.md); the page says how many others it left out.

## Collect from a service

An administrator adds a service once, and the makers of connectors then find it among the steps, by its name. They never see its password.
An agent can also [read a service directly](documents.md#services), without a connector.

| | Services |
|---|---|
| Files | SharePoint, OneDrive, Google Drive, Dropbox, Box, SFTP server, S3 bucket, Azure Blob Storage, Google Cloud Storage, GitHub, GitLab, Databricks volume |
| Pages and records | Confluence, Notion, Jira, Zendesk, Salesforce, Airtable |
| Messages | Slack, Discord, Outlook email |

**Most are marked “Not tried yet”.** SFTP, S3 and Azure were tried with test servers. The others come from the same library,
[Unstructured Ingest](https://github.com/Unstructured-IO/unstructured-ingest), but nobody has tried them here with a real account.

To add one, as an administrator:

1. On a connector, click **+ SharePoint** or another service beside the sources, or **More services…**. Or, under **Document stores**, choose **Add a store**, then the service.
2. Follow the steps. Each says where to go and what to press there, and has the field for what you find. If someone else looks after the service, **Copy the message** gives you
   these steps to send. Let the account or key only read, and only what monkeys should know.
3. Press **Connect and look inside**. You see how many documents there are and the names of some. Nothing is saved before you press **Add store**.
4. Choose who may use it for monkeys and connectors: everyone who sets these up, or some groups. **Whoever may use it can get all that its key can read.** What uses it already goes on if you change this.

Tick **It is in our own network** in the first step if it is a server of yours that is not on the internet. Connectors are otherwise kept out of your network.

Then put it on the canvas of a connector. For most services that hold files, a folder limits it to a part. **See what is there** says whether it works.

- **Tables, emails and records become text.** CSV files, emails, and what Slack, Jira, Airtable and the like give are saved as Markdown, which agents can read. Files attached to an email are left out.
- An SFTP server is remembered at the first visit. If another one answers at its address later, nothing is collected. If that is right, save the service again with its password.
- If the address of a service changes, its password has to be entered again.
- If some of a service cannot be listed, what is new is added and nothing is removed.
- A service that an agent or a connector uses cannot be deleted. Its password goes when it is.

## Leave documents where they are

End the flow with **Leave where they are** in place of **Search Monkey** or a bucket, and no files are kept. The connector still looks on its schedule, and notes what is there.

- An agent reads each document once to learn it, and keeps the text so that it can search, not the file.
- When someone opens a source, the file is fetched at that moment. If the source is away, the text that the agent read is shown instead.
- With **Choose a path**, one path can keep copies and another leave documents where they are.
- **Convert to Markdown** makes new files, which need a storage. The originals are then not copied either: only the Markdown is kept.
- To find what changed, a look may still read a document, such as a web page, and then delete it.
- An agent from before this needs **Upgrade** first.

## Let another system start it

Choose **When another system calls** as the start if some other program knows best when there is something new, such as the one that exports your reports.

1. Set up the connector. It collects a first time at once.
2. On its page, under **Address that starts it**, choose **Make the address**, and copy it. It is shown only this once.
3. Have the other system send a POST request to it, with nothing in it. Most automation tools call this a webhook. In a script it is one line:

```bash
curl -X POST https://monkeys.example.com/start/THE-SECRET-PART
```

- The answer is `{"started": true}` as soon as the call is understood, not when the documents are there.
- Many calls in a row count as one: it waits until a minute after the last run began or ended. A call while it collects has it collect once more after that.
- **Whoever knows the address can start the connector**, and nothing else: not see it, change it or read a document. If it got into the wrong hands, **Make a new address** ends the old one at once.
- The other system must be able to reach Search Monkey, at the address that you open it with.
- A stopped connector does not start, and the call is answered with an error.

## Back to the original page

A cited document that a connector got from a website or a link can also be opened where it came from: the page that shows it has a link to
the original. So can one from a service that gives each document a web address. Agents pick this up at their next look for changes.

## Convert to Markdown

Put this step before the storage if the documents are scanned, or have complicated tables. Agents read ordinary documents just as well without it.

- It converts PDF, Word, PowerPoint and web pages. Text and Markdown go through as they are.
- **Citations still lead to the right page.** The Markdown says where each page or slide of the original begins, and what address it came from.
- Only the Markdown is kept, not the original. Pictures and charts are left out, but not the text of scanned pages.
- It is slow: count on about ten seconds for each page, on the server's processor. Only new and changed documents are converted.
  After six hours it keeps what is done, and goes on with the rest.
- A document that cannot be converted is listed on the connector's page. If there is an earlier version, that stays.
- The documents do not leave your server.

It needs a few GB of disk and 4 GB of memory while it works, so a server does not have it from the start. Whoever runs it adds it once, with the options of
the last `up` left as they were:

```bash
./monkey up --with-converter
```

For a cluster, `./monkey up kubernetes --with-converter`. `--no-converter` removes it again.

## Say what you want

Beside the flow of a connector, in the tinted box on the right, say what to collect, when, and where to keep it, and press **Send**:

> Every night, get the PDFs from www.example.com/planning. Put those about housing in the bucket Homes, and the rest here.

Then say what to change, such as *Check every day instead*. The model changes the flow that is there.

- It is a draft. Check each box, since models make mistakes, small ones more often. Nothing is saved or collected until you start it, or press **Save**.
- An address that you did not write, and that is not in the flow already, is left empty for you to enter.
- If you ask for something that connectors cannot do yet, it usually says so and draws the rest.
- A new website in the drawing is then checked, as with **See what is there**, so you see whether it works.
- **Undo** takes back the last change.

The model is the one for [Search Monkey's own work](models.md#the-model-for-search-monkeys-own-work), which an administrator can change. It gets what you write, the flow that is there and the names of the storage you may use, and nothing else. With a hosted
model, that leaves your server. The box for it is not there if no provider has a model that answers.

## How files are named

You need not change this. Click the storage step to do so. **How files are named** is a pattern of parts in curly brackets, with your own words between them.
A slash makes a folder. `{year}/{site}/{title}` gives `2026/example.com/Rules for new houses.pdf`.

| Part | What it is |
|---|---|
| `{year}`, `{month}`, `{day}` | The date of the document, or the day it was collected if the site does not say |
| `{site}`, `{folder}`, `{name}` | Where it was: `example.com`, `planning/2026`, and the name of its file |
| `{title}` | The title of a web page. For other files, the name again |
| `{number}` | Counts the documents: `001`, `002` |

`{title|upper}`, `{title|lower}` and `{title|short}` write a part in capitals, in small letters, or in at most 40 letters.

**If two documents get the same name**, you choose what happens:

| Choice | What happens |
|---|---|
| **Add a number, and keep both** | The usual one. The second becomes `Rules-2.pdf` |
| **Use another pattern for the second one** | You enter that pattern too |
| **Keep only the newer one**, **Keep only the first one** | The other is left out. The connector's page says which |
| **Stop, and save nothing** | The connector needs a look, and what it had stays |

A new version of a document is not a second document. It takes the place of the older one, under the same name.

If you change names, storage or the steps on the way, the connector collects everything again, and then removes the documents under their old names.

## Who can use a connector

A connector belongs to whoever made it. Nobody else sees what it collects or can build an agent on its documents, until the owner shares it with groups or people
under **Who else can use it** on its page. For each, the owner chooses whether they only use it, or also change it.

| Who | Can do |
|---|---|
| Owner | Everything |
| Those shared with to **Use and change it**, if they are operators | Change it, start and stop it, collect now, and build agents on its documents. Not share or delete it |
| Those shared with to **Use it**, if they are operators | See it, and build agents on its documents |
| Administrators | See its name, owner and state, and stop it. **Give me access** opens it for them. This is logged, and the other administrators are told |

- The list and the page of a connector say which monkeys use it, to those who can change it.
- Only an administrator can start a connector again that an administrator stopped. While it is stopped, agents can still answer from what it has collected.
- An agent that uses a connector keeps it if someone else changes the agent. Who may ask that agent is a matter of [its own access](access.md).
- If the owner's account is removed, the connector goes on. An administrator can give themselves access and then share it or delete it.
- After an update from a version where everyone it was shared with could change it, they can only use it, until the owner says otherwise.
- After an update from a version without owners, each connector belongs to whoever made it.
- Without accounts there is nobody to keep out, and everyone who can sign in can use every connector.

## When something goes wrong

A connector that **Needs a look** says why on its page, and [alerts](limits.md) tell it to a webhook. The last good copy stays:

- If a site does not answer, nothing is removed, and it tries again after an hour.
- If more than half of the documents are gone from the site, or all of them, they are kept until you choose **Remove the … that are gone** on the connector's page.
- If only some of a site could be read, what is new is added and nothing is removed.

## What it does not do

- **Pages that show their text only in a browser**, because a script makes it, are left out, and the page says how many.
- **Sites with a sign-in**, plain FTP, shared folders and databases cannot be used yet. For SFTP, a sign-in with a key file is not possible.
- **Sites in your own network** are refused. Only [a service](#collect-from-a-service) can be in your network, if an administrator says so.
- It follows a site's `robots.txt`, and waits at least half a second between two requests.
- A file can have up to 200 MB, a connector up to 50,000 documents, and a run up to six hours, before converting.

You need the right to use what you collect. A site being public does not give it.
