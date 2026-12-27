# Upgrades and backups

## New versions of search-monkey

```bash
git pull
```
```bash
./monkey up
```

On Kubernetes with a registry of your own, give the new image again: `./monkey up --push registry.example.com/search-monkey:2`.

This replaces the control plane, while the agents run on with the version they have. Then use **Upgrade** on an
agent, or **Upgrade all**. Running agents restart one after another. An agent that ends, or does not report within two
minutes, gets its earlier version back, with what it had written until then, and the rest are left as they are.

## Backups

These scripts are for Docker. On Kubernetes, use what your cluster has for copies of the volumes `data` and `control` in the namespace
`search-monkey`, and keep the secret `control`.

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

## Stop and delete

`./monkey down` stops everything and keeps it. `./monkey uninstall` deletes all agents, documents, settings and tokens, after asking. Make a
backup first.
