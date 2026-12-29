# Connectors

A connector brings documents in from somewhere else and keeps them up to date, so that nobody has to download and upload them. Operators and
administrators set them up under **Connectors**, without writing code.

1. Choose **New connector**. The canvas has a start, *every Monday at 03:00*, and a storage, *Search Monkey*, already.
2. Click **Website**, **List of links**, **SFTP server**, **Cloud bucket** or **Cloud drive**, or drag it onto the canvas, and say where it is. The lines to and from it draw themselves.
3. **See what is there** shows what it would collect and how it would name it, and collects nothing yet.
4. Tick that you may use the documents, and choose **Start collecting**. You can leave the page.
5. **Create a monkey from these** opens the form for a new monkey with the connector chosen.

An agent that exists can use one too: choose it as a datasource under **Settings → Edit → Documents**.

## The steps

What you draw is a flow. Documents travel along its lines, from left to right. Four steps do for most connectors, and one can have up to 60.

| Step | What it does |
|---|---|
| **On a schedule** | Looks for new, changed and deleted documents every hour, day, week or month, at the time you choose |
| **When a file appears** | Looks every five minutes for new, changed and deleted files. For SFTP servers, cloud buckets and cloud drives, not for websites |
| **When another system calls** | [Gives you a private address](#let-another-system-start-it) that a script or an automation tool calls when there is something new |
| **When I ask** | Collects once, and again when you choose **Collect now** |
| **Website** | Starts at the address and follows links. It collects the pages below that address, and the documents that they lead to on the same site |
| **List of links** | Collects exactly these pages and files, up to 500 |
| **SFTP server** | [Signs in to a server for files](#sftp-servers), and collects the documents in a folder and in the folders below it |
| **Cloud bucket** | Collects the documents in [a bucket or container](#cloud-buckets) at Amazon, Azure, Google or another storage |
| **Cloud drive** | Collects the documents in [a folder of Google Drive, OneDrive or SharePoint](#cloud-drives), and in the folders below it |
| **Keep only some** | Lets only documents of some kinds through, or with some words in their name, title or folder |
| **Choose a path** | Sends the documents that fit one way, and all others another way, such as each to its own bucket |
| **Convert to Markdown** | [Turns documents into Markdown](#convert-to-markdown), a simple kind of text, also scanned ones |
| **Search Monkey** | Keeps the documents on the server |
| **Bucket** | Puts them in a bucket at S3, Azure or Google, in a folder of their own. An administrator [opens a bucket for this](documents.md#let-connectors-put-documents-in-a-bucket) first, and chooses who may use it |

- **Set up a step**: click it. Its settings open below the canvas.
- **Put a step between two others**: drag it onto their line.
- **Draw a line**: pull it from the dot of a step to the next one. **Goes on to** in a step's settings does the same without a mouse.
- **Remove a line**: click it, then the **×** on it.

A flow has one start, and up to 20 sources. The line below the canvas says what is still missing.

Web pages are saved as they are, with their address and the time they were fetched in front. A page counts as changed only if its text has.
Which kinds of file it collects is the same as [what agents can read](../agents/formats.md); the page says how many others it left out.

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

## SFTP servers

SFTP is how many organisations exchange files. Whoever gave you access can tell you the address, the user name and the password. If you got a key file in place of
a password, choose **Use a key file instead**. A key with a passphrase cannot be used.

- **The password is kept safely.** It goes into the [vault](../how/security.md#passwords-and-keys), and nobody sees it again, neither you nor those you share the connector with. They can
  collect other folders with it, but not use it for another server or user. It is deleted with the step or the connector.
- **It always is the same server.** The first time, Search Monkey notes the server's fingerprint. If another one shows later, it stops before it signs in, and says so on the
  connector's page. If the server was really replaced, enter the password again.
- Only new and changed files are fetched. Hidden files, and links to other folders, are left out.
- A document that has gone from the server goes here too.

**A server in your own network** needs an administrator's permission, since connectors otherwise reach only the internet. Administrators name it under
**Connectors → Servers in your own network**, just as it is written in the step. On Kubernetes this opens the ports 22 and 443; [for another port](../deploy/kubernetes.md#the-test-of-the-network), change the policy.

## Cloud buckets

This collects from a bucket that someone else fills. Ask whoever runs it for a key that may only list and read.

| Where it is | What you enter |
|---|---|
| **Amazon S3** | The bucket, an access key ID and its secret. The region is found by itself |
| **Azure Blob Storage** | The storage account, the container, and an access key or a SAS token. If you got one long address, paste it as the storage account, and the rest is filled in |
| **Google Cloud Storage** | The bucket, and the key file of a service account, whose name ends in `.json` |
| **Another storage that speaks S3** | Its address, such as `https://s3.example.com`, the bucket, an access key ID and its secret. MinIO, Garage, Cloudflare R2 and others do |

If the bucket is open to everyone, tick that, and no key is needed. The key is kept as safely as [a password](#sftp-servers), and only for this storage. Only new and changed files
are fetched. Storage in your own network needs an administrator's permission, like a server there.

You do not need this for a bucket that is a [document store](documents.md) already: agents read that directly. It is of use if the documents are to be sorted, named anew or
converted first.

## Cloud drives

This collects from a folder in Google Drive, OneDrive or SharePoint, also one that belongs to a team in Microsoft Teams. Open the folder in your browser, copy its
address, and paste it as **Link to the folder**. Search Monkey can only read there.

It signs in with an account of its own and not as a person, so nobody's password is needed, and it goes on when someone leaves. Setting up that account takes a few minutes, once.

- Only new and changed files are fetched. Hidden files are left out, and in Google Drive also shortcuts.
- A document that has gone from the folder goes here too.
- The key is kept as safely as [a password](#sftp-servers). It works for this folder in Google Drive, or this site at Microsoft. To collect from another one, enter it again:
  the account may see folders of other people, which those you share the connector with should not get at.

### Google Drive

1. Sign in to [Google Cloud](https://console.cloud.google.com), make a project, and switch on the **Google Drive API** in it.
2. Under **IAM & Admin → Service Accounts**, create a service account. It needs no role.
3. Open it, and choose **Keys → Add key → Create new key → JSON**. Your browser saves the key file. Some organisations have switched this off, and an administrator has to allow it.
4. In the step, choose this file. It shows the e-mail address of the account.
5. In Google Drive, share the folder with that address, as a viewer.

What is written in Google Docs and Slides comes as a PDF, so that answers can name the page. Google does this for up to 10 MB. Sheets are left out.

### OneDrive and SharePoint

An administrator of your Microsoft 365 registers Search Monkey once:

1. Sign in to [Microsoft Entra](https://entra.microsoft.com), and choose **App registrations → New registration**. Any name will do.
2. Its overview shows the **Application (client) ID** and the **Directory (tenant) ID**.
3. Under **Certificates & secrets**, make a client secret, and copy its **value**, not its ID. It ends after some time, two years at most, and then the connector says that it needs a new one.
4. Under **API permissions**, add **Microsoft Graph → Application permissions → Sites.Read.All**, and choose **Grant admin consent**.

`Sites.Read.All` lets the app read every site and every OneDrive of the organisation. Give its secret only to people who may do that. `Sites.Selected` is the narrower choice: the app then
reads only the sites that an administrator [names to Microsoft](https://learn.microsoft.com/en-us/graph/permissions-selected-overview), and no link that was made with **Share**.

A private OneDrive, whose links begin with `onedrive.live.com` or `1drv.ms`, cannot be used.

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

## Describe it instead

On the page of a new connector, **Describe it** draws the flow for you. Say what to collect, when, and where to keep it:

> Every night, get the PDFs from www.example.com/planning. Put those about housing in the bucket Homes, and the rest here.

- It is a draft. Check each step, since models make mistakes, small ones more often. Nothing is saved or collected until you start it.
- An address that you did not write is left empty for you to enter, and never guessed.
- If you ask for something that connectors cannot do yet, it usually says so and draws the rest.
- Do not write passwords into it. You enter them in the step itself.
- **Put back what was there** undoes it.

The model is the one for [Search Monkey's own work](models.md#the-model-for-search-monkeys-own-work), which an administrator can change. It gets your description and the names of the storage you may use, and nothing else. With a hosted
model, that leaves your server. The box is not there if no provider has a model that answers.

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
under **Who else can use it** on its page.

| Who | Can do |
|---|---|
| Owner | Everything |
| Those it is shared with, if they are operators | Change it, start and stop it, and build agents on its documents. Not share or delete it |
| Administrators | See its name, owner and state, and stop it. **Give me access** opens it for them. This is logged, and the other administrators are told |

- Only an administrator can start a connector again that an administrator stopped. While it is stopped, agents can still answer from what it has collected.
- An agent that uses a connector keeps it if someone else changes the agent. Who may ask that agent is a matter of [its own access](access.md).
- If the owner's account is removed, the connector goes on. An administrator can give themselves access and then share it or delete it.
- After an update from a version without owners, each connector belongs to whoever made it.
- Without accounts there is nobody to keep out, and everyone who can sign in can use every connector.

## When something goes wrong

A connector that **Needs a look** says why on its page, and [alerts](limits.md) tell it to a webhook. The last good copy stays:

- If a site does not answer, nothing is removed, and it tries again after an hour.
- One that starts **when a file appears** tries again after five minutes, then after an hour, and then every six hours, so that no server locks it out for a wrong password.
- If more than half of the documents are gone from the site, or all of them, they are kept until you choose **Remove the … that are gone** on the connector's page.
- If only some of a site could be read, what is new is added and nothing is removed.

## What it does not do

- **Pages that show their text only in a browser**, because a script makes it, are left out, and the page says how many.
- **Websites with a sign-in**, plain FTP, Dropbox and Box cannot be used yet.
- **Websites in your own network** are refused, and so are [servers and storage there](#sftp-servers) that no administrator allowed.
- It follows a site's `robots.txt`, and waits at least half a second between two requests.
- A file can have up to 200 MB, a connector up to 50,000 documents, and a run up to six hours, before converting.

You need the right to use what you collect. A site being public does not give it.
