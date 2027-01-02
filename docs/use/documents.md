# Document stores

Agents can also read documents where they are, without uploading. An administrator adds the place under **Document
stores**, and an operator then chooses it as a datasource of an agent. **Any operator can give an agent any store**, and
so read it, but for [services](#services), which can be kept to some groups. Agents cannot change what is there.

| Kind | How agents read it | What you need |
|---|---|---|
| S3 storage | Each document is fetched, indexed and deleted again. Only its text stays | Address, bucket, and a key that may only read |
| Windows or NAS share (SMB) | Where it is; nothing is copied | Server, share, and a user that may only read |
| Linux share (NFS) | Where it is; nothing is copied | Server and exported folder. The files must be readable for everyone, or for user 10001 |
| [SharePoint, Google Drive, SFTP and other services](#services) | Each document is fetched, indexed and deleted again. Only its text stays | An account or key that may only read |
| Folder on this server | Where it is; nothing is copied | `SERVER_FOLDERS`, see below |

**Add a store** first asks where the documents are. Pick the place, and it shows step by step what to do there, with each field where its answer is found. **Connect and look
inside** then shows what is there: how many documents, and the names of some. If it does not work, it says why, and nothing you filled in is lost. Nothing is saved before you
press **Add store**. After that, **Make a monkey from it** goes straight on.

Click a store in the list to change it, and choose *Monkeys* there to see
which agents use it.

If a store cannot be reached, its documents stay in the index, the agent's page says so, and it is tried again at every look.

## Services

An agent can read all of a service, such as a SharePoint site, a Google Drive folder or a Slack channel. [Which services there are](connectors.md#collect-from-a-service), and how
to add one, is the same for agents and connectors. Then choose **They are in a shared place** for a new monkey, or the service as a datasource on the agent's page: **Documents → Add or remove places**.

- **Whoever may ask the agent can get answers from all of it**, also people who may not open it in SharePoint themselves. So add only what everyone of them may know.
- It looks for new, changed and deleted documents about once an hour. **Re-scan folders**, under **Documents → Summaries and reading log**, does so at once. The first list of a large service can take a while; the agent's page says so until it is there.
- Tables, emails and records become text, as with [connectors](connectors.md#collect-from-a-service). Pages and messages are called by their title in answers.
- Some services, such as Discord and Airtable, do not say what has changed. Their documents are fetched each time to compare them.
- An agent from before this needs **Upgrade** first.

Use a connector instead to take only a part, to name or sort files, to convert them to Markdown, or to keep a copy.

## S3 buckets

Any storage that speaks S3 will do. For [Garage](https://garagehq.deuxfleurs.fr) on a server of your own, make a key that may only read:

```bash
garage key create search-monkey
```
```bash
garage bucket allow --read documents --key search-monkey
```

The address is then like `http://my-server:3900`, and the region is what `s3_region` says in `garage.toml`, usually `garage`.
Use `https` unless the storage is in your own network, since documents would cross it unencrypted.

- The control plane keeps the key, encrypted, and fetches the files for the agents. Agents never get it.
- A file is fetched again only when it has changed, for *re-scan*, or to read its pictures.
- Files up to 200 MB, and up to 50,000 files. Choose a folder in the bucket if there are more.
- A change to the store applies at once.

### Let connectors put documents in a bucket

[Connectors](connectors.md) can keep what they collect in a bucket, for which they need a second key that may also write. For Garage:

```bash
garage key create search-monkey-connectors
```
```bash
garage bucket allow --read --write documents --key search-monkey-connectors
```

Click the store in the list, and enter it under **For connectors**. This is not asked while you add a store. The bucket is then among the steps of every connector. Each one gets a folder of its own there, named after the
connector, and changes nothing else. Agents still read with the first key.

- With accounts, **Who may put documents here** in the store's settings limits this to some groups. Administrators can always choose the bucket. Connectors that use it already go on.
- An agent on the bucket itself does not get the folders of connectors, since those are only for [whom a connector is shared with](connectors.md#who-can-use-a-connector). Choose the connector
  as its datasource instead. Once a connector is deleted, what it left in the bucket is like any other file there.

## SMB and NFS shares

Docker mounts them, read-only, when the agent starts. So this machine must be able to reach the server, not only your own computer.

- A change to the store applies when the agent is restarted. While the server does not answer, a start is tried again until it does.
- **Whoever can use Docker on this machine can read the password of an SMB share.** Agents cannot. It cannot have a comma or a
  backslash in it.
- If a server hangs, it can take some minutes until the agent notices. It goes on answering meanwhile.
- Some small Linux systems, Colima's among them, cannot read SMB file names in Greek, Cyrillic, Chinese and other scripts
  beyond Western European. On Ubuntu, installing `linux-modules-extra-$(uname -r)` helps. NFS has no such limit.

## Folders on this server

1. Whoever runs the server sets `SERVER_FOLDERS` in `deploy/.env` to one folder that holds all that may be
   offered, such as `/srv/documents`, and runs `./monkey up --no-build`.
2. An administrator adds a folder inside it under **Document stores**.

Agents can read these folders and not change them. Links that lead out of `SERVER_FOLDERS` are refused, and
this is checked again at every start. Some things to know:

- Whoever can change files in `SERVER_FOLDERS` on the server itself should be someone you trust. They could
  swap a folder for a link in the moment between the check and the start.
- Agents run as user 10001, so the files must be readable for everyone.
- With Colima, the folder must be in your home folder.
