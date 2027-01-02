# Control plane API

Send `Authorization: Bearer <token>` with each request.

| Request | What it does |
|---|---|
| `GET /api/agents`, `GET /api/agents/{id}` | The agents and their state. `may_ask` has the datasources that you may ask about, and `not_yours` those it has or had that you may not. `report.ingest` says how far a running one is with its documents, and `learning` how far one was that was stopped before it was done |
| `POST /api/agents` | Create one; it needs only a `name` |
| `PUT /api/agents/{id}` | Change settings. Send the `version` you are changing. Applies at the next restart |
| `PUT /api/agents/{id}/access` | Who may use which datasource: `access` for groups, `people` for single people. What you leave out stays. A new name must be a group or account that is there. Applies at once. `may_ask` in an agent says which datasources you were given: an operator or administrator needs access too, to ask it |
| `GET /api/known-names` | The groups and people that access can be given to: those kept under **People**, and those in the groups of the company. `company` names the groups that come from there. Without accounts, those that have signed in or have access |
| `POST /api/agents/{id}/start`, `stop`, `restart`, `kill` | `stop` lets it finish cleanly, `kill` does not (*Force stop* on the page) |
| `POST /api/agents/{id}/upgrade`, `POST /api/upgrade` | Use the newest search-monkey, for one agent or all |
| `GET /api/agents/{id}/logs?lines=200`, `/versions`, `/usage` | Its output, its earlier settings, and its tokens by day |
| `POST /api/agents/{id}/versions/{version}/restore` | Bring earlier settings back. Send the `version` of now |
| `GET /api/agents/{id}/documents` | Its datasources and the uploaded documents |
| `PUT /api/agents/{id}/documents/{datasource}/{name}` | Upload a [document](../agents/formats.md); the file is the body. `?replace=true` puts it in place of an earlier one |
| `DELETE /api/agents/{id}/documents/{datasource}/{name}` | Delete an uploaded document |
| `GET /api/agents/{id}/search-model` | For one that searches by meaning: whether an Ollama has its model (`missing`, `unreachable`), and how far a `download` is |
| `POST /api/agents/{id}/search-model` | Have the Ollama download that model. Monkeys that wait for it restart when it is there |
| `DELETE /api/agents/{id}` | Delete it with its documents and history, once stopped. Cannot be undone |
| `GET /api/providers`, `PUT` and `DELETE /api/providers/{name}` | Where models are, which agents use them (`used_by`), the usual model of each kind (`usual_models`), those that people may choose to write answers (`answer_models`, the default first; `PUT` takes a new list), for search by meaning (`embedding_models`, the same) and to re-sort results (`rerank_models`, the same), and whether a key is kept. Keys are never shown |
| `PUT /api/own-model` | The model for [Search Monkey's own work](../use/models.md#the-model-for-search-monkeys-own-work): `provider` and `model`, or both `null` for the usual one. `GET /api/providers` has it as `own_model`: what was `chosen`, or `null`, and the `usual` one |
| `POST /api/providers/{name}/test` | Asks it one short question. `model` says which model; without it, the first in its list. With `"for": "search"` it tries an embedding model, and with `"for": "rerank"` a reranking one |
| `POST /api/provider-check` | Whether a key works, before anything is saved. Send `kind`, `key` and, if it is not the usual one, `base_url`. Gives `works`, what the provider `said`, and its `models`, each with what it is `for`. `lists` is false for a server that does not say which it has. `suited` has the models that suit a monkey, for companies that speak OpenAI's language |
| `GET /api/ollama` | Whether an Ollama was `found`, where and with which models, whether Search Monkey `installs` one here, the models it `offers`, and how far a download is (`doing`) |
| `POST /api/ollama` | Adds the Ollama at `base_url`, with `model` as its default, and downloads that model if it is missing. In the app, without `base_url`, it installs Ollama first |
| `GET /api/providers/{name}/installed` | The models that an Ollama has, each with what it is `for`: `answers` or `search` |
| `GET /api/folders`, `PUT` and `DELETE /api/folders/{name}` | Folders on the server that agents may be given |
| `GET /api/stores`, `PUT` and `DELETE /api/stores/{name}`, `POST /api/stores/{name}/test` | Buckets and shares. Their keys and passwords are never shown. A bucket with `write_key_id` and `write_secret_key` is open for connectors, of all operators or of the groups in `connector_groups` (`null`: all; left out: as before). `attaches` says whether agents here can be given shares and folders of the server |
| `POST /api/trials` | Looks into a place before it is added, and saves nothing. Send `store` or `service` with what `PUT` takes, or `folder` with a path. You get `found`: `count` and the `first` names, or for a share how many files and folders are at its `top`. A service answers with an `id` instead. Ask `GET /api/looks/{id}` with it |
| `GET /api/services`, `PUT` and `DELETE /api/services/{name}` | [Services](../use/connectors.md#collect-from-a-service) that agents and connectors read. Send `kind`, `groups` (`null`: everyone who sets up agents or connectors), `near` (`true`: in your own network) and the fields of that kind, which are in `kinds` of the reply to an administrator, with the `steps` to get them. Passwords are never shown; left out, they stay. `problem` says why an agent could not read it at the last try. Others than administrators get the names of those they may use |
| `GET /api/add-ons`, `PUT` and `DELETE /api/add-ons/{name}` | [Add-ons](../use/add-ons.md). `PUT` with nothing turns one on, or looks again at what it offers. Send `key` for one that `need`s a key, or `tools`, the names of what agents may use. To give add-ons to an agent, list their names in its `add_ons`. Others than administrators get those that are on |
| `POST /api/add-ons/{name}/sign-in` | For one that `need`s an `account`: where to `go` to sign in. Only for the web page, as the service sends that browser back |
| `GET`, `POST /api/connectors`, `PUT` and `DELETE /api/connectors/{name}` | [Connectors](../use/connectors.md) and how they are doing. Send `flow`, [as below](#a-flow), and `title` if you like. Use its `name` in an agent's `folders`. With accounts you get those that are [yours or shared with you](../use/connectors.md#who-can-use-a-connector). Administrators also get the others, with `"open": false` and only their name, title, owner and state |
| `POST /api/connectors/{name}/address` | Makes the `address` that [starts the connector](../use/connectors.md#let-another-system-start-it), if its start is `called`. It is shown only here, and the one before no longer works |
| `POST /start/{secret}` | That address. It needs no token and no body, and answers 202, or 404 if there is no such address, or 409 if the connector is stopped |
| `PUT /api/connectors/{name}/access` | `groups` and `people` that may use it, `editor_groups` and `editor_people` that may also change it. For its owner, and administrators who can open it |
| `POST /api/connectors/{name}/open` | An administrator gives themselves access. The other administrators are told |
| `PUT /api/connectors/{name}/stopped` | `"stopped": true` or `false`. If an administrator stopped it, only an administrator can start it again |
| `POST /api/connectors/{name}/collect` | Collect now. With `"remove": true`, also remove documents if most of them are gone from the site |
| `GET`, `POST /api/drawings` | A model draws a flow. `GET` says which one would. Send `description` and, if you like, `zone` for its times and `provider`, to use the first model of that one instead. You get `flow`, `title` and `cannot`, which says what it left out. An address that is not in the description is empty, so the flow may need more before it can be saved |
| `POST /api/looks`, `GET /api/looks/{id}` | What is there, without collecting it: send `flow`, and `source` for only that step of it, then ask until `found` is not `null` |
| `POST /api/update` | Only in the app on one's own computer: gets the newer version, then the app closes and opens again. `GET /api/me` has it as `update` |
| `POST /api/update/look` | Asks GitHub now whether there is a newer version. You get this `version`, the `newer` one or `null`, and whether it is `ready` to be had: an app has to wait until its file is there. After that `GET /api/me` has it as `update` for administrators. Everyone gets `version` there |
| `PUT /api/notices` | `upto`: this administrator has seen the notices up to that id. They are in `GET /api/me`: who gave themselves access to a monkey or a connector, or reset someone's password. For administrators it also has `problem`, if saved passwords cannot be reached |
| `GET /api/webhooks`, `PUT` and `DELETE /api/webhooks/{name}`, `POST .../test` | Where alerts go; `PUT` needs a `url` |
| `GET`, `POST /api/people`, `PUT` and `DELETE /api/people/{id}` | Accounts: `user`, `name`, `role` and `groups`. `POST` gives a temporary password |
| `POST /api/people/{id}/new-password`, `forget-two-step`, `block`, `unblock` | As on the page **People** |
| `PUT /api/groups/{id}/members` | Who is in a group: `add` and `remove`, each a list of the ids of people. Not yourself |
| `POST /api/groups`, `PUT` and `DELETE /api/groups/{id}` | Groups, by `name`. Access follows a new name. A group is written without a slash in front, as `HR` or `Staff/Night shift`; with one, it is taken off |
| `GET /api/sign-in-services`, `PUT` and `DELETE /api/sign-in-services/{name}` | Microsoft, Google and other services to sign in with. For the [groups of a company](../deploy/sign-in.md#groups-from-microsoft), send `company_groups` with their IDs instead of `groups` and `role`, and if needed `enter` (whether everyone in them may come in) and `ends` (the day on which the secret ends). `directory` in the reply says who is in them |
| `POST /api/sign-in-services/{name}/test`, `find` | Try a connection to Microsoft, and `find` groups by a part of their name. Send what `PUT` takes; without `client_secret`, the one that is kept is used |
| `POST /api/sign-in-services/{name}/look`, `turn` | Read the groups of the company now. Turn the service `on` or off |
| `GET`, `POST /api/tokens`, `DELETE /api/tokens/{id}` | API tokens. One made with `agents`, a list of their IDs, opens only `/api/me`, `/api/agents` and what begins with `/api/agents/{id}` or `/agents/{id}` for those |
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
The kinds are `ollama`, `gemini`, `openai`, `anthropic` and `cohere`. Mistral, OpenRouter, DeepSeek, Grok and Azure are of the kind `openai`, with their `base_url`.

Upload a document like this:

```bash
curl -T leave.pdf http://localhost:8400/api/agents/$AGENT/documents/handbook/ -H "Authorization: Bearer $TOKEN"
```

To use a document store or a service for a datasource, name it in `folders`: `"folders": {"contracts": "legal"}`.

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
| `called`, `asked` | Nothing |
| `website`, `links` | `address`, or a list `addresses` |
| `service` | `service`: the name of one from `services`. `folder`: a folder in it, or empty |
| `keep`, `sort` | `kinds`, of `pdf`, `word`, `slides`, `pages` and `text`, and `words`, with commas between them. The two lines from a `sort` have `"way": "fits"` and `"way": "others"` |
| `markdown` | Nothing. Only if `converts` in the reply of `GET /api/connectors` is `true` |
| `storage` | `store`: a bucket from `places`, or empty for the server. `pattern`: [how files are named](../use/connectors.md#how-files-are-named). `same`: `number`, `pattern` (with `second`), `replace`, `skip` or `stop` |

`x` and `y` say where a step stands on the canvas.
