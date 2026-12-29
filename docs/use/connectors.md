# Connectors

A connector brings documents in from somewhere else and keeps them up to date, so that nobody has to download and upload them. Operators and
administrators set them up under **Connectors**, without writing code.

1. Choose **New connector**. *Every week* and *Search Monkey* are on the board already.
2. Drag **Website** or **List of links** onto the board, or click it, and enter the address.
3. **See what is there** shows what it would collect, and collects nothing yet.
4. Tick that you may use the documents, and choose **Start collecting**. You can leave the page.
5. **Create a monkey from these** opens the form for a new monkey with the connector chosen.

An agent that exists can use one too: choose it as a datasource under **Settings → Edit → Documents**.

## The parts

| Part | What it does |
|---|---|
| **Website** | Starts at the address and follows links. It collects the pages below that address, and the documents that they lead to on the same site |
| **List of links** | Collects exactly these pages and files, up to 500 |
| **Every day**, **Every week**, **Only when I ask** | When it looks for new, changed and deleted documents |
| **Search Monkey** | Keeps the documents on the server |
| **Bucket** | Puts them in an S3 bucket, in a folder of their own. An administrator [opens a bucket for this](documents.md#let-connectors-put-documents-in-a-bucket) first |

One connector can have up to 20 places to get documents from. Where the documents are kept cannot be changed later.

Web pages are saved as they are, with their address and the time they were fetched in front. A page counts as changed only if its text has.
Which kinds of file it collects is the same as [what agents can read](../agents/formats.md); the page says how many others it left out.

## When something goes wrong

A connector that **Needs a look** says why on its page, and [alerts](limits.md) tell it to a webhook. The last good copy stays:

- If a site does not answer, nothing is removed, and it tries again after an hour.
- If more than half of the documents are gone from the site, or all of them, they are kept until you choose **Remove the … that are gone** on the connector's page.
- If only some of a site could be read, what is new is added and nothing is removed.

## What it does not do

- **Pages that show their text only in a browser**, because a script makes it, are left out, and the page says how many.
- **Sites with a sign-in**, FTP and cloud drives cannot be used yet.
- **Sites in your own network** are refused. A connector reaches only public addresses.
- It follows a site's `robots.txt`, and waits at least half a second between two requests.
- A file can have up to 200 MB, a connector up to 50,000 documents, and a run up to six hours.

You need the right to use what you collect. A site being public does not give it.
