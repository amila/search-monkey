# Control plane API

Send `Authorization: Bearer <token>` with each request.

| Request | What it does |
|---|---|
| `GET /api/agents`, `GET /api/agents/{id}` | The agents and their state. `report.ingest` says how far a running one is with its documents, and `learning` how far one was that was stopped before it was done |
| `POST /api/agents` | Create one; it needs only a `name` |
| `PUT /api/agents/{id}` | Change settings. Send the `version` you are changing. Applies at the next restart |
| `PUT /api/agents/{id}/access` | Who may use which datasource: `access` for groups, `people` for single people. What you leave out stays. A new name must be a group or account that is there. Applies at once. `may_ask` in an agent says which datasources you were given: an operator or administrator needs access too, to ask it |
| `GET /api/known-names` | The groups and people that access can be given to: those kept under **People**. Without accounts, those that have signed in or have access |
| `POST /api/agents/{id}/start`, `stop`, `restart`, `kill` | `stop` lets it finish cleanly, `kill` does not (*Force stop* on the page) |
| `POST /api/agents/{id}/upgrade`, `POST /api/upgrade` | Use the newest search-monkey, for one agent or all |
| `GET /api/agents/{id}/logs?lines=200`, `/versions`, `/usage` | Its output, its earlier settings, and its tokens by day |
| `POST /api/agents/{id}/versions/{version}/restore` | Bring earlier settings back. Send the `version` of now |
| `GET /api/agents/{id}/documents` | Its datasources and the uploaded documents |
| `PUT /api/agents/{id}/documents/{datasource}/{name}` | Upload a [document](../agents/formats.md); the file is the body. `?replace=true` puts it in place of an earlier one |
| `DELETE /api/agents/{id}/documents/{datasource}/{name}` | Delete an uploaded document |
| `DELETE /api/agents/{id}` | Delete it with its documents and history, once stopped. Cannot be undone |
| `GET /api/providers`, `PUT` and `DELETE /api/providers/{name}` | Where models are, which agents use them (`used_by`), the usual model of each kind (`usual_models`), those that people may choose to write answers (`answer_models`, the default first; `PUT` takes a new list), for search by meaning (`embedding_models`, the same) and to re-sort results (`rerank_models`, the same), and whether a key is kept. Keys are never shown |
| `PUT /api/own-model` | The model for [Search Monkey's own work](../use/models.md#the-model-for-search-monkeys-own-work): `provider` and `model`, or both `null` for the usual one. `GET /api/providers` has it as `own_model`: what was `chosen`, or `null`, and the `usual` one |
| `POST /api/providers/{name}/test` | Asks it one short question. `model` says which model; without it, the first in its list. With `"for": "search"` it tries an embedding model, and with `"for": "rerank"` a reranking one |
| `GET /api/providers/{name}/installed` | The models that an Ollama has, each with what it is `for`: `answers` or `search` |
| `GET /api/folders`, `PUT` and `DELETE /api/folders/{name}` | Folders on the server that agents may be given |
| `GET /api/stores`, `PUT` and `DELETE /api/stores/{name}`, `POST /api/stores/{name}/test` | Buckets and shares. Their keys and passwords are never shown. A bucket with `write_key_id` and `write_secret_key` is open for connectors, of all operators or of the groups in `connector_groups` (`null`: all; left out: as before). The kind is `s3`, `azure` (`account`, `bucket`), `google` (`bucket`), `smb` or `nfs`. For `azure` and `google`, `secret_key` is the key, SAS token or text of the key file, and `"connectors": "yes"` with a `write_secret_key` opens it for connectors |
| `GET`, `POST /api/connectors`, `PUT` and `DELETE /api/connectors/{name}` | [Connectors](../use/connectors.md) and how they are doing. Send `flow`, [as below](#a-flow), `title` if you like, and `passwords` for sources that need one: by the id of the step, a password, a private key, the key of a bucket, the client secret of an app at Microsoft, or the text of Google's key file. They are never shown; `sign_ins` says whom each saved one is for. Use its `name` in an agent's `folders`. With accounts you get those that are [yours or shared with you](../use/connectors.md#who-can-use-a-connector). Administrators also get the others, with `"open": false` and only their name, title, owner and state |
| `POST /api/connectors/{name}/address` | Makes the `address` that [starts the connector](../use/connectors.md#let-another-system-start-it), if its start is `called`. It is shown only here, and the one before no longer works |
| `POST /start/{secret}` | That address. It needs no token and no body, and answers 202, or 404 if there is no such address, or 409 if the connector is stopped |
| `PUT /api/connectors/{name}/access` | `groups` and `people` that it is shared with. For its owner, and administrators who can open it |
| `POST /api/connectors/{name}/open` | An administrator gives themselves access. The other administrators are told |
| `PUT /api/connectors/{name}/stopped` | `"stopped": true` or `false`. If an administrator stopped it, only an administrator can start it again |
| `POST /api/connectors/{name}/collect` | Collect now. With `"remove": true`, also remove documents if most of them are gone from the site |
| `GET`, `POST /api/drawings` | A model draws a flow. `GET` says which one would. Send `description` and, if you like, `zone` for its times and `provider`, to use the first model of that one instead. You get `flow`, `title` and `cannot`, which says what it left out. An address that is not in the description is empty, so the flow may need more before it can be saved |
| `POST /api/looks`, `GET /api/looks/{id}` | What is there, without collecting it: send `flow`, `source` for only that step of it, and `passwords` or the name of a `connector` whose saved ones to use. Then ask until `found` is not `null` |
| `PUT /api/near-servers` | `servers`: a list of the SFTP servers and S3 storage in your own network that connectors may collect from. For administrators, who see it as `near_servers` in `GET /api/connectors` |
| `PUT /api/notices` | `upto`: this administrator has seen the notices up to that id. They are in `GET /api/me`: who gave themselves access to a monkey or a connector, or reset someone's password. For administrators it also has `problem`, if saved passwords cannot be reached |
| `GET /api/webhooks`, `PUT` and `DELETE /api/webhooks/{name}`, `POST .../test` | Where alerts go; `PUT` needs a `url` |
| `GET`, `POST /api/people`, `PUT` and `DELETE /api/people/{id}` | Accounts: `user`, `name`, `role` and `groups`. `POST` gives a temporary password |
| `POST /api/people/{id}/new-password`, `forget-two-step`, `block`, `unblock` | As on the page **People** |
| `PUT /api/groups/{id}/members` | Who is in a group: `add` and `remove`, each a list of the ids of people. Not yourself |
| `POST /api/groups`, `PUT` and `DELETE /api/groups/{id}` | Groups, by `name`. Access follows a new name. A group is written without a slash in front, as `HR` or `Staff/Night shift`; with one, it is taken off |
| `GET /api/sign-in-services`, `PUT` and `DELETE /api/sign-in-services/{name}` | Microsoft, Google and other services to sign in with |
| `GET`, `POST /api/tokens`, `DELETE /api/tokens/{id}` | API tokens |
| `GET /api/audit` | Who did what |
| `POST /agents/{id}/api/ask`, `/agents/{id}/mcp` | Ask an agent, by REST or MCP |

People, groups and sign-in services can only be managed by an administrator who signed in with a browser. Tokens are refused there, so that one that leaks
cannot make accounts.

```bash
curl -s http://localhost:8400/api/agents -H "Authorization: Bearer $TOKEN" -d '{
  "name": "HR", "model": "qwen3.5:9b",
  "datasources": ["handbook", "contracts"],
  "access": {"/HR": ["handbook", "contracts"], "/Staff": ["handbook"]},
  "people": {"ana": ["handbook"]}}'
```

A hosted model needs its provider first. The key goes to [the vault](../how/security.md#passwords-and-keys), and agents never get it:
`PUT /api/providers/gemini` with `{"kind": "gemini", "key": "..."}`, then `"provider": "gemini"` in the agent. Without a `model`, it gets the first in the provider's `answer_models`. A name that is not in that list works too, and is then shown in it. For [search by meaning](../use/search.md), an agent has `"search": "meaning"`, with
`embedding_provider` and, unless it is the usual one, `embedding_model`, which must be in the list of that provider. `chunks` is `passages`, `sentences`, `pages` or `custom`. For `custom`, `GET /agents/ID/api/chunking` says what was worked out, and `POST` has it done again.
`rerank_provider`, and unless it is the usual one `rerank_model`, name a model that [re-sorts the results](../use/search.md#re-sorting-the-results); empty means none.
The kinds are `ollama`, `gemini`, `openai`, `anthropic` and `cohere`, which finds and re-sorts but does not answer.

Upload a document like this:

```bash
curl -T leave.pdf http://localhost:8400/api/agents/$AGENT/documents/handbook/ -H "Authorization: Bearer $TOKEN"
```

To use a document store for a datasource, name it in `folders`: `"folders": {"contracts": "legal"}`.

## A flow

What a [connector](../use/connectors.md) does is a list of steps and the lines between them. One start, sources, any steps on the way, and storage:

```json
{"steps": [
   {"id": "start", "kind": "timed", "every": "week", "at": "03:00", "day": 0, "zone": "America/Toronto"},
   {"id": "town", "kind": "website", "address": "https://www.example.com/planning"},
   {"id": "store", "kind": "storage", "store": "", "pattern": "{site}/{folder}/{name}", "same": "number"}],
 "lines": [{"from": "start", "to": "town"}, {"from": "town", "to": "store"}]}
```

| `kind` | What else it has |
|---|---|
| `timed` | `every`: `hour`, `day`, `week` or `month`. `at`: a time, or empty for so long after the last run. `day`: 0 (Monday) to 6 for a week, 1 to 28 for a month. `zone`: a time zone |
| `appears`, `called`, `asked` | Nothing. With `appears`, all sources are `sftp`, `bucket` or `drive` |
| `website`, `links` | `address`, or a list `addresses` |
| `sftp` | `address`, with `:port` if it is not 22, `user` and `folder`. The password is not part of the flow |
| `bucket` | `service`: `amazon`, `azure`, `google` or `other`. `bucket`: also a container of Azure. `address`: the storage account for `azure`, and the address for `other`. `key_id` for `amazon` and `other`, and `folder` if you like. `open`: `true` if it needs no key. The key is not part of the flow |
| `drive` | `service`: `google` or `microsoft`. `address`: the link to the folder. `user`: the e-mail address of the service account, or the application ID. `tenant`: the tenant ID or a domain of the organisation, for `microsoft`. The key file or client secret is not part of the flow |
| `keep`, `sort` | `kinds`, of `pdf`, `word`, `slides`, `pages` and `text`, and `words`, with commas between them. The two lines from a `sort` have `"way": "fits"` and `"way": "others"` |
| `markdown` | Nothing. Only if `converts` in the reply of `GET /api/connectors` is `true` |
| `storage` | `store`: a bucket from `places`, or empty for the server. `pattern`: [how files are named](../use/connectors.md#how-files-are-named). `same`: `number`, `pattern` (with `second`), `replace`, `skip` or `stop` |

`x` and `y` say where a step stands on the canvas.
