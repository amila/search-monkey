# How agents are kept apart

Each agent runs without root or any special rights, on a read-only system, with limits on memory, CPU and
processes. It can write only to its own state folder, and not change its documents. Its private network leads to the control
plane alone: not to the internet, this machine or other agents. There it can do four things: report how it
is, ask its own model, fetch files from the buckets, services and connectors it was given, and ask the [add-ons](#add-ons) it was given. The control plane passes on a question to the model only if it
is made of text, pictures and the agent's own tools, so an agent cannot make the provider fetch a page or use tools of its own.

On Kubernetes, network policies do this instead of private networks, and `./monkey up kubernetes` tests that they work.

Accounts are apart from agents too. Agents cannot reach Keycloak or its database; only the control plane reaches Keycloak, and only Keycloak its
database. Passwords are typed on Keycloak's pages, which the control plane passes on, so they go through it on their way, but it does not keep them. The
service account that the control plane has at Keycloak can manage people, so whoever takes over the control plane controls the accounts.

## On your own computer

[Search Monkey for one person](../get-started/this-computer.md), `search-monkey app`, has no containers, and so less protection:

- **An agent may do what you may.** A harmful document that took one over could read your files and use the internet. Give it only documents that you would open yourself.
- A connector still connects only to public addresses, and to a server of your own that you allowed. Its parsers are not shut in either.
- The page and the agents answer only to this computer, at `127.0.0.1`. The page needs a sign-in, which opening Search Monkey gives, and lasts a year. Agents answer only to the
  control plane, with a secret that is new at each start.
- Agents still do not get a provider's key, nor the settings of the program that starts them.
- Saved passwords are in one encrypted file. Its key is in the Mac's keychain; on Windows in a file that
  Windows seals to your account; and on Linux in a file that only you can read. It protects copies and backups of the folder, but not from
  other programs that you run.
- The app replaces itself with the newest release on GitHub when you press **Update now**. It checks the download against the checksum that GitHub has for it.
  The apps are not signed, so whoever can publish a release of Search Monkey can put a program on your computer.

The rest of this page is about servers.

## Passwords and keys

The keys of model providers, the passwords of document stores, the client secret with which the groups of a company are read and the addresses of webhooks are in a vault: [OpenBao](https://openbao.org), an open source program made for this. It is
part of Search Monkey, sets itself up, and there is nothing to do for it. The control plane's database has only the name under which each one is kept.

- The vault encrypts all it writes, and opens itself at each start with a key made from the master key. So the master key is the one thing to keep.
- Only the control plane reaches it: with Docker over a network that the two have to themselves, on Kubernetes inside the control plane's own pod. Agents, connectors and the launcher
  have no way to it and no password for it.
- The control plane asks for a password when it first needs it, and then remembers it until it ends. So agents go on answering if the vault is away for a while.
- The vault writes down who asked for what, without the passwords: `./monkey logs vault`.
- When an administrator adds a model provider, its key is tried before it is saved: the control plane asks that company, and nobody else, for its list of models. What the company says is
  shown without the key.
- What is replaced or deleted is deleted from the vault too. It stays in earlier backups, encrypted.

Sessions, and what the launcher needs to start an agent, are in the control plane's database, encrypted with the master key. People's passwords are in Keycloak, hashed.

It cannot protect from whoever controls the machine, who can read the master key as well. Another vault, such as that of a cloud, cannot be connected yet.
[A small part of the code](../contributing/recipes.md#keep-passwords-in-another-vault) is all that knows which vault is used.

## Connectors

A [connector](../use/connectors.md) reads web pages that anyone may have written, and has the internet, which agents do not. So it runs in a container of its own, as locked down as an agent's,
and gets a list of addresses and an empty folder. It has no documents but those it fetches, and it cannot reach an agent or the control plane.

- It asks only public addresses. It looks up a name itself, refuses it if any answer is private, and connects to the very address it checked. The same goes for each redirect.
- On Kubernetes a network policy also keeps it from private addresses. With Docker nothing outside the program does, so someone who took the program over could reach your network from there.
- The control plane trusts nothing it leaves: it checks names, sizes and contents, follows no links, and only then puts the files in their place. It alone has the key of the bucket.

To collect from [a service](../use/connectors.md#collect-from-a-service), such as SharePoint, a connector needs its key. The same container works for [agents that read a service](../use/documents.md#services): it fetches for them,
and the control plane passes the documents on. So an agent never gets the key, and never reaches the service. This is the one password that leaves the control plane:

- Only an administrator adds a service, and says which groups may use it. That is checked when an agent or a connector is set up or changed. Those that use it already go on, as with buckets, until an administrator stops them.
- The container gets the keys of the services in its flow, and no others. The control plane reads them from the vault at the start of the run, into a file that is deleted as soon as it is read. They are not in its
  environment, its command, its log or its result.
- **The code that reads the service is a large library**, and has that key while it works. So take a key that may only read, and only what monkeys should know.
- What the library says when something fails can hold a key, so it is never shown. People see words of our own instead.
- The address of a service cannot be changed without its password. Otherwise someone could have the password sent to a server of their own.
- An SFTP server is known again by its key. A server that shows another one gets no password.
- Connections to private addresses are refused inside the container. If an administrator says that a service is in your own network, its own server is let through, and no other. On
  Kubernetes the policy `connectors-near` then opens a few ports of private addresses to that pod.

A connector can have [an address that starts it](../use/connectors.md#let-another-system-start-it), which works without signing in. It ends in 32 random bytes, of which the database has only the hash.
It takes only POST requests, reads nothing that is sent along, says nothing about the connector, and starts it at most about once a minute. Someone whom the connector is no longer shared with may still know it: make a new one then.

[Converting to Markdown](../use/connectors.md#convert-to-markdown) opens documents that anyone may have written with a large library. That container has no network at all, may only read what was fetched,
and is locked down like the rest. The control plane checks what it leaves in the same way. On Kubernetes the policy `converters` cuts it off.

A model can [draw a connector](../use/connectors.md#say-what-you-want) from a description. The control plane asks it, with the provider's key, and sends only the description, the flow that is being changed (its steps and what they are set to, such as web addresses) and the names of
storage and services that the person may use. Its reply is checked like anything that people send, starts nothing, and cannot bring in an address that the person did not write or that was not in the flow already. The audit log has who asked,
the model and its tokens, not the description.

Operators can set up a connector for any public site. Who did is in the audit log, without the addresses: those are for the owner and [whom it is shared with](../use/connectors.md#who-can-use-a-connector).
An administrator who opens someone's connector is logged, and the other administrators are told. In a bucket, the folders of connectors are kept from agents that read the bucket itself.

## Add-ons

[Add-ons](../use/add-ons.md) are services on the internet that agents look things up in. The control plane signs in there and makes the calls, so an agent gets no key, sign-in or address.

- An agent can use only what an administrator turned on, and only if it was chosen for that agent. The control plane looks this up for each call.
- What a service says changes something there is never passed on. This relies on the service telling the truth about itself.
- Keys and sign-ins are in the vault. Only the browser that began a sign-in can finish it.
- The service gets the words that the model searches for. A document that misleads the model could have it send text from other documents there, so choose services that you would trust with them.
- What comes back is cut to a size and treated as data. It can still mislead the model, as a document can.

## Skills

A [skill](../agents/skills.md) is text in the prompt of an agent, and is never run. It can hold something of the documents it was made from, so it is given only to people who may use all of them, looked up for each question.
A document or a question can mislead the model that drafts it. So a draft is not used before someone who manages the agent, and may see all its documents, has approved its text. The exception is an agent set to [**Improve by itself**](../agents/checks.md#improving): it uses a skill once test questions prove
it, with nobody reading it first. Leave that off if people whom you do not trust can add documents. A harmful
skill that someone approved could still make answers worse or mislead people. It gives the agent no rights that it did not have.

## Who can get at the documents

An agent's index, by words or by meaning, is files in its own state folder. There is no database server, so there is no address to connect to and no password to guess: LanceDB and
Tantivy run inside the agent. No other agent has the folder, and questions only come in through the control plane, which says who asks. Datasources that someone may not use are left
out before anything is searched or ranked.

[Opening a cited document](../agents/formats.md#opening-a-cited-document) goes the same way: the agent looks up who asks at every click, and shows only a document of a datasource that they
may use. The link holds no right of its own. A PDF is drawn by the agent, a page at a time. A Word file is sent to the reader's browser, which draws it under a policy that lets
nothing in it run or load anything from elsewhere. Those who only look after an agent cannot open its documents.

Operators and administrators [need access like anyone else](../use/access.md). The control plane tells an agent that someone manages it only if they were given all of its datasources, those it had before too. It is a rule
with witnesses, not a wall. Someone who runs agents can still:

- give themselves access, or reset a password and sign in as someone else. The other administrators are told of both.
- make an account in a group that has access, or connect a sign-in service that vouches for whom they like. These are in the audit log.
- point a model provider to an address of their own, which then gets the text that agents send to it. This is in the audit log too.
- change groups in Keycloak itself, which is not in our log.

**Whoever controls the machine can read everything.** Root, or the right to use Docker or to administer the cluster, is enough to open the files of any agent, the documents and the database, and to change the logs. Search Monkey does not
encrypt the indexes: an agent has to read them to answer, so whoever controls the machine could take the key as well. What helps:

- Give few people that right, and not those who are administrators here.
- Encrypt the disk and the [backups](../deploy/maintenance.md#backups). That is for a disk or backup that gets lost, and not against someone with rights on the running machine.
- Set a [webhook](../use/limits.md) to a place that administrators here do not control. Removing it is in the audit log.

## Addresses in answers

Programs that show an answer may load its pictures and turn its addresses into links. So an answer never has a picture, and it has a web address only if a page that
the agent read, an add-on, the question or the agent's settings have it too. Other addresses become "(address left out)". The links to cited documents are made by the agent's
program, and not by the model.

## What this does not stop

An agent that a document has taken over can still send text to its own model
provider and to its add-ons, and containers share the machine's kernel. Whoever can use Docker on the machine controls everything.
