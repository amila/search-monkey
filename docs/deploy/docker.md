# On one machine, with Docker

[Install](../get-started/install.md#one-machine) has the short version: `./monkey up`. This page says what that does, and how to change it.

## What runs

| Container | What it does |
|---|---|
| `search-monkey-caddy-1` | Takes requests, and gets the certificate for a public address |
| `monkey-control` | The control plane: web page, API, and the only way to agents and models |
| `monkey-launcher` | Starts and stops agents. It alone can use Docker, and cannot be reached over the network |
| `monkey-vault` | Keeps [passwords and keys](../how/security.md#passwords-and-keys), with OpenBao. It runs by itself, and only the control plane can reach it |
| `monkey-keycloak`, `monkey-keycloak-db` | [Accounts and sign-in](sign-in.md), and their database. Not with `--no-accounts` |
| `monkey-agent-...` | One for each agent |
| `monkey-connector-...` | One for each [connector](../use/connectors.md) that is collecting right now. It is in the network `monkey-connectors`, away from agents. While it converts to Markdown it has no network |
| `monkey-ollama` | Only with `--with-ollama` |

Everything is kept in Docker volumes whose names start with `monkey-`. Settings are in `deploy/.env`, and secrets in `deploy/secrets`.
Neither is in Git.

## Change the address

Run `up` again with another one:

```bash
./monkey up --url https://monkeys.example.com
```

For this machine alone, it must be `http://localhost:PORT`. The default is `http://localhost:8400`.

## Offer folders of the server

To let agents read documents where they are, set `SERVER_FOLDERS` in `deploy/.env`, and run `./monkey up`.
[Document stores](../use/documents.md#folders-on-this-server) explains it.

## Without the script

`./monkey up` runs these, and checks more:

```bash
deploy/setup.sh
```
```bash
docker compose -f deploy/compose.yaml up -d --build
```
```bash
docker exec -i monkey-control python -m search_monkey.control.set_up_accounts < deploy/secrets/keycloak_admin
```

## Limits

- Docker without root is not supported yet.
- Whoever can use Docker on the machine controls everything on it, agents and secrets too.
