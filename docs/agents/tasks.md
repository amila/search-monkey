# Common tasks and problems

## Common tasks

**Read everything again.** Stop the agent first:

```bash
.venv/bin/search-monkey ingest --agent my-agent --force
```

**Rebuild the index.** Stop the agent, delete `index/` from the `agent_workspace`, and start it.
For an agent that searches by meaning it is `lancedb/`, and for one that searches by both it is both folders. Then all pages are embedded again, which costs calls.
It reads the documents again, and takes the summaries from `catalogue.json` and the readings of
pictures from `figures.json`. To have the pictures read again, delete `figures.json` too.

**Keep the summaries of the first version.** It kept them in a `markdown/` folder. Before the first
start, copy them. For a workspace in `my-agent/workspace`:

```bash
.venv/bin/python eval/import_catalogue.py my-agent/workspace/markdown my-agent/workspace/catalogue.json
```

**Use it from an MCP client**, such as Claude Code:

```bash
claude mcp add --transport http finance http://127.0.0.1:8420/mcp
```

If the agent needs a token, add `--header "Authorization: Bearer <token>"`. A signed token lasts only
until it expires, so a [token for each person](access.md) suits such clients better.

**Share it on a network.** To give each person their own access, see [Who may use what](access.md).
For one token that everybody shares, put `MONKEY_TOKEN=a-long-random-value` in the `.env`, then:

```yaml
server:
  host: 0.0.0.0
  port: 8420
  auth_token_env: MONKEY_TOKEN
  tls: {cert: cert.pem, key: key.pem}
```

**Run several agents.** Give each its own folder, `agent_workspace` and, if set, `port`. To run many in one
place, isolated from each other and with one sign-in, use the [control plane](../get-started/install.md).

**Move it to a control plane.** `search-monkey import` brings its settings, documents, test questions and history.
See [Agents that you have already](../use/import.md).

**Try it without the service.** `ask`, `search` and `docs` also take `--agent my-agent`.

## If something is wrong

| What you see | Why, and what to do |
|---|---|
| "There is no agent.yaml in ..." | Point at the agent's own folder, and check that the file has exactly that name. |
| "Another process is using ..." | The agent is already running, or an `ingest --agent` is. |
| "No API key for ..." or "GEMINI_API_KEY is empty" | The `.env` is not beside the YAML file, or the variable has another name. |
| "agent_workspace ... and a datasource ... must not contain each other" | Move `agent_workspace` outside the document folder. |
| "Cannot use .../lancedb" | What is kept for search by meaning is damaged. If it stays, stop the agent, delete that folder and start again. All pages are embedded again. |
| "No documents are indexed yet" (status 503) | The first files are still being read. Watch the web page. |
| "Cannot open the index in ..." | Another version made it. Delete that `index/` folder and start again; the summaries and picture readings are kept. |
| "Not read: ... Only these kinds of file are" | [Other formats](formats.md) are not supported yet. Save the file as one of those named, such as PDF. |
| "There is no text in this file" | It has only pictures. Save it as a PDF and set `ingest.vision_model`, which reads pictures in PDFs. |
| "The file is damaged, has a password, or is of an older kind" | Open it in Word or PowerPoint, and save it without a password as `.docx` or `.pptx`. |
| A file is marked "Failed" | Fix or replace it and it is tried again, or press Re-scan. Details are in `logs/worker.log`. |
| "Almost no text ... probably scans" | Those pages are pictures, or blank. Set `ingest.vision_model` and restart, or run them through a text recognition (OCR) program and replace the file. |
| "Pictures not read in ..." | Check that Ollama is running and has the model (`ollama list`), then press Re-scan. Pages already read are kept. |
| "Changes from here are turned off" | The agent is open to a network. Edit `checks.yaml`, or set `server.page_edits: true`. |
| "The checks file has changed since this was opened" | Someone edited it meanwhile. Cancel, open the question again and repeat the change. |
| Status 403 | The request came from another web site, or used a host name other than localhost while `host` is the default. Behind a proxy, set `server.public_url`. With `roles`, it can also mean that only those who `manage` the agent may use that address. |
| "The token has expired" | Get a new one from where you signed in. |
| "You are signed in, but have no role in this agent" | No binding in `access.yaml` fits this user or their groups. `logs/access.jsonl` has the user's name as the agent sees it. |
| "The token is not for this agent" | The token's `aud` is not the `audience` in `access.yaml`. |
| "Send the access token", though a signed one was sent | Its `iss` is not exactly the `issuer` in `access.yaml`. |
| "The keys of ... cannot be fetched" (status 503) | The agent cannot reach the issuer, or `issuer` is wrong. Open `<issuer>/.well-known/openid-configuration` from the agent's machine. |
| "The last good version stays in force" | `access.yaml` has a mistake or is gone, so recent changes to it do not apply yet. |
