# Running the control plane

The control plane creates agents, runs each in a locked-down container of its own, and is the only way
to reach them. It has a web page, and everything on it can also be done through the API.

**On the page, an agent is called a monkey.** This guide, the API, commands and `agent.yaml` say agent, and mean the same.

This guide uses Docker on one machine. [On Kubernetes](kubernetes/README.md), starting it and upgrading it are different, and
shares, server folders and the backup scripts do not work yet. The rest applies there too.

## Start it

You need Docker 28 or later with Compose. On a Mac, `colima start --cpu 4 --memory 4` gives you one.

```bash
deploy/setup.sh
```

```bash
docker compose -f deploy/compose.yaml up -d --build
```

It is now at http://localhost:8400. To try it before sign-in is set up, make a token for one day:

```bash
docker exec monkey-control python -m search_monkey.control.make_token first --role admin
```

On a server, run `deploy/setup.sh https://monkeys.example.com` instead. The name must lead to the
server, with ports 80 and 443 open, and Caddy gets the certificate.

**Keep a copy of `deploy/secrets/master_key` somewhere safe.** Without it, stored provider keys are lost.

## Sign-in with Cloud-IAM

Cloud-IAM is Keycloak, run for you. Any other Keycloak works the same way.

1. Make an account at cloud-iam.com and a deployment on the free plan. Open its Keycloak console.
2. **Clients → Import client**: choose [keycloak-client.json](keycloak-client.json) and save. For another
   address than `http://localhost:8400`, change both addresses in the file first.
3. **Realm roles → Create role**, three times: `monkey-viewer`, `monkey-operator`, `monkey-admin`.
4. **Groups**: make those that will decide who may use which agent, such as `HR`.
5. **Users**: add yourself, set a password under *Credentials*, and give yourself `monkey-admin` under
   *Role mapping*. (Choose *Filter by realm roles* if you do not see it.)
6. **Realm settings → OpenID Endpoint Configuration**: copy the value of `issuer` into `deploy/.env`,
   as `OIDC_ISSUER`.
7. **Clients → search-monkey → Credentials**: copy the client secret into the file
   `deploy/secrets/oidc_client_secret`.
8. Start the control plane again, and open its address:

```bash
docker compose -f deploy/compose.yaml up -d --force-recreate control
```

## Sign-in from tools and scripts

API tokens work without any of this. With it, people and scripts use Cloud-IAM instead: nobody copies a token, a blocked
account stops working within minutes, and groups are always those of now.

**Claude Code and other AI tools** open a browser, where each person signs in as themselves:

1. **Clients → Import client**: choose [keycloak-tools-client.json](keycloak-tools-client.json) and save.
2. Set `OIDC_TOOLS_CLIENT_ID=search-monkey-tools` in `deploy/.env`, and start the control plane again as above.
3. Run the command *Claude Code, signing in* from an agent's *Overview*, and then `claude mcp login` with the agent's name.

If the control plane has a certificate that you made yourself, start Claude Code with
`NODE_EXTRA_CA_CERTS=/path/to/the.crt`, since it does not use those that the system trusts.

**A script** has its own ID and secret, and gets a token for a few minutes at a time:

1. **Clients → Import client**: choose [keycloak-script-client.json](keycloak-script-client.json), give it a *Client ID* of its own, and save.
2. On its **Service accounts roles** tab, assign the realm role `monkey-viewer`, or `monkey-operator` if it manages agents.
3. **Credentials** has its secret. Under **Access**, it is the person `service-account-` and its client ID.

```bash
curl -s "$OIDC_ISSUER/protocol/openid-connect/token" -d grant_type=client_credentials -d client_id=my-script --data-urlencode "client_secret=$SECRET"
```

The `access_token` in the reply goes where an API token would. Such tokens count for as long as Keycloak says, usually five
minutes, also after an account is blocked. They never count as administrator: for that, use the page, or an API token with that role.

## A first agent

1. **New monkey**: give it a name, and the model it uses. Leave *Start it right away* ticked.
2. **Documents → Upload PDFs**, or drop them on the box. It reads them at once. A file can have up to 200 MB.
3. **Ask**. The answer says which pages it is from.
4. **Access**: choose a group or a person, and tick what they may ask about. They then see the agent, and get
   answers only from those datasources.

For Claude Code, run the command that is on the agent's *Overview*. It signs in through the browser if you
[set that up](#sign-in-from-tools-and-scripts), or takes a token from **API tokens**, where the viewer role is enough for asking.

Settings that you change apply when the agent is restarted; the page says so. Access applies at once.

## Who may ask what

**Access** shows every group and person with the agents and datasources they may ask about, and changes them. An agent's
own *Access* tab has the same for that agent alone. Operators and administrators can use every agent, so they need no entry.

- Groups are written with their path, as Keycloak gives them: `/HR`, or `/Staff/Night shift`. Groups and people that have
  signed in are offered as you type.
- A person is written as the user name in Keycloak, in small letters. Someone gets what their groups may ask, and what they may themselves.
- Everyone still needs a role to sign in; `monkey-viewer` is enough.
- **Access for a person goes with the user name.** Leave *Edit username* off in Keycloak (**Realm settings → Login**), or someone
  could take the name of another. When someone leaves, remove their entry too, since a new user might get the same name.

## Models

**Model providers** lists where models are. There is one to begin with, `ollama`, at the `OLLAMA_URL` in `deploy/.env`: the Ollama
of the machine that runs the containers. Administrators add others there: Gemini, OpenAI, Anthropic,
another Ollama, or any server that speaks OpenAI's language, each with its address and key.

- Keys are stored encrypted and never shown again. Agents do not get them: the control plane adds the key to their calls.
- `OLLAMA_URL` counts only at the very first start. After that, change the address on the page.
- **Used by** counts the agents that use a provider. Click the number to see which, with their models, whether
  these write answers or read pictures, and the agents' states.
- A provider that agents answer with cannot be deleted.

## Documents that are kept elsewhere

Agents can also read documents where they are, without uploading. An administrator adds the place under **Document
stores**, and an operator then chooses it as a datasource of an agent. **Any operator can give an agent any store**, and
so read it. Agents cannot change what is there.

| Kind | How agents read it | What you need |
|---|---|---|
| S3 bucket | Each PDF is fetched, indexed and deleted again. Only its text stays | Address, bucket, and a key that may only read |
| SMB share (Samba, Windows) | Where it is; nothing is copied | Server, share, and a user that may only read |
| NFS share | Where it is; nothing is copied | Server and exported folder. The files must be readable for everyone, or for user 10001 |
| Folder on this server | Where it is; nothing is copied | `SERVER_FOLDERS`, see below |

If a store cannot be reached, its documents stay in the index, the agent's page says so, and it is tried again at every look.

### S3 buckets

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
- PDFs up to 200 MB, and up to 50,000 files. Choose a folder in the bucket if there are more.
- A change to the store applies at once.

### SMB and NFS shares

Docker mounts them, read-only, when the agent starts. So this machine must be able to reach the server, not only your own computer.

- A change to the store applies when the agent is restarted. While the server does not answer, a start is tried again until it does.
- **Whoever can use Docker on this machine can read the password of an SMB share.** Agents cannot. It cannot have a comma or a
  backslash in it.
- If a server hangs, it can take some minutes until the agent notices. It goes on answering meanwhile.
- Some small Linux systems, Colima's among them, cannot read SMB file names in Greek, Cyrillic, Chinese and other scripts
  beyond Western European. On Ubuntu, installing `linux-modules-extra-$(uname -r)` helps. NFS has no such limit.

### Folders on this server

1. Whoever runs the server sets `SERVER_FOLDERS` in `deploy/.env` to one folder that holds all that may be
   offered, such as `/srv/documents`, and runs `docker compose -f deploy/compose.yaml up -d`.
2. An administrator adds a folder inside it under **Document stores**.

Agents can read these folders and not change them. Links that lead out of `SERVER_FOLDERS` are refused, and
this is checked again at every start. Some things to know:

- Whoever can change files in `SERVER_FOLDERS` on the server itself should be someone you trust. They could
  swap a folder for a link in the moment between the check and the start.
- Agents run as user 10001, so the files must be readable for everyone.
- With Colima, the folder must be in your home folder.

## Agents that you have already

An agent that runs on its own can move in, with its documents, check questions and history. What a model wrote
about its documents comes along too, so no model has to read them again. Its folder is only read, and its API key stays there: an
administrator adds the provider first, under **Model providers**. Make an API token with the role operator, then:

```bash
MONKEY_TOKEN=... search-monkey import path/to/agent --to http://localhost:8400
```

It is ready to look over, and not started; `--start` starts it too. To use a document store instead of uploading, add
`--server-folder DATASOURCE=NAME`. Give access again afterwards: who has which role is not brought along.
Stop the old one when the new one works.

## Limits, alerts and earlier settings

- **Tokens in a day**, in an agent's settings, is the most that its model may read and write. After that it cannot
  ask its model until 00:00 UTC. A call that is under way is finished, so a day can end a little above it.
- **Alerts** (administrators) sends a message to a webhook when an agent fails, does not respond or drops in health,
  and when it is well again. Slack, Mattermost and Discord addresses work as they are. There are at most 12 an
  hour for each agent, with its name and what happened, and nothing from documents or questions.
- **Settings → Changes** shows each earlier version of an agent's settings and what it changed. *Bring back* makes a new version
  with those settings. Who may ask stays as it is now.

## New versions of search-monkey

```bash
docker compose -f deploy/compose.yaml up -d --build
```

This replaces the control plane, while the agents run on with the version they have. Then use **Upgrade** on an
agent, or **Upgrade all**. Running agents restart one after another. An agent that ends, or does not report within two
minutes, gets its earlier version back, with what it had written until then, and the rest are left as they are.

## Backups

```bash
deploy/backup.sh /path/to/backups
```

It stops everything for a moment while it copies states, and then copies the documents. **Keep `deploy/secrets` and
`deploy/.env` too, but somewhere else.** Without `secrets/master_key`, provider keys, webhooks, and keys and passwords of document stores must be entered again.
A backup holds documents, questions and answers, and is not encrypted.

```bash
deploy/restore.sh /path/to/backups/monkeys-2026-01-31-120000
```

It asks for `--replace` if there is something here already, and then **deletes all that is here**. On a new machine, put
`deploy/.env` and `deploy/secrets` back first, and build. API tokens and access that were taken away after the backup are
back as well, so look through them. What is in document stores is not in a backup.

## Roles

| Role | May |
|---|---|
| `monkey-viewer` | See and ask the agents that they or one of their groups have access to |
| `monkey-operator` | Also create, change, start, stop, force to stop, restart and upgrade any agent, upload and delete documents, and give access |
| `monkey-admin` | Also delete agents, upgrade all of them, set provider keys, add document stores, set webhooks, revoke anyone's tokens and read the audit log |

Someone who is blocked in Keycloak loses their session within five minutes of use. **Their API tokens
carry on until they expire, with the role and groups of the day they were made.** Revoke them on the page
or with `DELETE /api/tokens/{id}`.

## The API

Send `Authorization: Bearer <token>` with each request.

| Request | What it does |
|---|---|
| `GET /api/agents`, `GET /api/agents/{id}` | The agents and their state |
| `POST /api/agents` | Create one; it needs only a `name` |
| `PUT /api/agents/{id}` | Change settings. Send the `version` you are changing. Applies at the next restart |
| `PUT /api/agents/{id}/access` | Who may use which datasource: `access` for groups, `people` for single people. What you leave out stays. Applies at once |
| `GET /api/known-names` | Groups and people that have signed in or have access |
| `POST /api/agents/{id}/start`, `stop`, `restart`, `kill` | `stop` lets it finish cleanly, `kill` does not (*Force stop* on the page) |
| `POST /api/agents/{id}/upgrade`, `POST /api/upgrade` | Use the newest search-monkey, for one agent or all |
| `GET /api/agents/{id}/logs?lines=200`, `/versions`, `/usage` | Its output, its earlier settings, and its tokens by day |
| `POST /api/agents/{id}/versions/{version}/restore` | Bring earlier settings back. Send the `version` of now |
| `GET /api/agents/{id}/documents` | Its datasources and the uploaded documents |
| `PUT /api/agents/{id}/documents/{datasource}/{name}` | Upload a PDF; the file is the body. `?replace=true` puts it in place of an earlier one |
| `DELETE /api/agents/{id}/documents/{datasource}/{name}` | Delete an uploaded document |
| `DELETE /api/agents/{id}` | Delete it with its documents and history, once stopped. Cannot be undone |
| `GET /api/providers`, `PUT` and `DELETE /api/providers/{name}` | Where models are, which agents use them (`used_by`), and their keys, which are never shown |
| `GET /api/folders`, `PUT` and `DELETE /api/folders/{name}` | Folders on the server that agents may be given |
| `GET /api/stores`, `PUT` and `DELETE /api/stores/{name}`, `POST /api/stores/{name}/test` | Buckets and shares. Their keys and passwords are never shown |
| `GET /api/webhooks`, `PUT` and `DELETE /api/webhooks/{name}`, `POST .../test` | Where alerts go; `PUT` needs a `url` |
| `GET`, `POST /api/tokens`, `DELETE /api/tokens/{id}` | API tokens |
| `GET /api/audit` | Who did what |
| `POST /agents/{id}/api/ask`, `/agents/{id}/mcp` | Ask an agent, by REST or MCP |

```bash
curl -s http://localhost:8400/api/agents -H "Authorization: Bearer $TOKEN" -d '{
  "name": "HR", "model": "qwen3.5:9b",
  "datasources": ["handbook", "contracts"],
  "access": {"/HR": ["handbook", "contracts"], "/Staff": ["handbook"]},
  "people": {"ana": ["handbook"]}}'
```

A hosted model needs its provider first. The key is stored encrypted, and agents never get it:
`PUT /api/providers/gemini` with `{"kind": "gemini", "key": "..."}`, then `"provider": "gemini"` in the agent.
The kinds are `ollama`, `gemini`, `openai` and `anthropic`.

Upload a document like this:

```bash
curl -T leave.pdf http://localhost:8400/api/agents/$AGENT/documents/handbook/ -H "Authorization: Bearer $TOKEN"
```

To use a document store for a datasource, name it in `folders`: `"folders": {"contracts": "legal"}`.

## How agents are kept apart

Each agent runs without root or any special rights, on a read-only system, with limits on memory, CPU and
processes. It can write only to its own state folder, and not change its documents. Its private network leads to the control
plane alone: not to the internet, this machine or other agents. There it can do three things: report how it
is, ask its own model, and fetch files from the buckets it was given.

What this does not stop: an agent that a document has taken over can still send text to its own model
provider, and containers share the machine's kernel. Whoever can use Docker on the machine controls everything.

## If something is wrong

| What you see | What to do |
|---|---|
| "has used its ... tokens for today" | Raise *Tokens in a day* in its settings; it applies at once |
| "The new version of search-monkey did not work here" | The reason follows it. The agent runs its earlier version |
| "The launcher does not answer" | `docker logs monkey-launcher` |
| An agent is "crashed" | Its `error` says why. It was tried again five times; `start` tries anew |
| "not responding" | It runs but has not reported for 35 seconds. Read its logs, then restart it |
| "No place for attached folders is set" | Set `SERVER_FOLDERS` in `deploy/.env`, and run `up -d` again |
| "The share cannot be mounted" | The reason follows it. Test the store under **Document stores** |
| "The storage refused: ..." | Compare key, region and bucket. Garage calls a wrong secret "access denied" |
| "Cannot reach ollama" | Ollama must run at the address under **Model providers**, at first this machine. On Linux it must also listen on Docker's bridge: set `OLLAMA_HOST` |
| "OIDC_ISSUER is not exactly the address" | Copy `issuer` again, with or without its last `/` |
| "have no role here" | Give the user, or the script's service account, one of the three realm roles |
| "The token is not for this agent" | The client in Keycloak has no *audience* mapper for `search-monkey-api`. Import it from the file here |
