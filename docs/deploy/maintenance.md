# Upgrades and backups

## New versions of search-monkey

The version you have is at the bottom of the menu. There an administrator can press **Check for updates**, which asks GitHub whether a newer one is out.
A server asks only then, and sends nothing about you or your documents. It does not update itself, and only says so below the button, so that you can plan it. To install the new version, run this in the folder of Search Monkey:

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

The same commands work for Docker and Kubernetes:

```bash
./monkey backup /path/to/backups
```

It makes a new folder there with the agents, their documents and history, all settings, the vault with passwords and keys, and the accounts. Everything stops for a moment while it copies
states, and runs again while it copies the documents. A backup holds documents, answers and hashed passwords, and is not encrypted. The vault in it is, and opens only with the master key.

**Secrets are not in it. Keep these too, but somewhere else:**

| | What to keep |
|---|---|
| With Docker | `deploy/secrets` and `deploy/.env` |
| On Kubernetes | `deploy/secrets/kubernetes-<cluster>-master_key`, on the computer from which you installed it |

Without the master key, provider keys, webhooks, and keys and passwords of document stores must be entered again.

```bash
./monkey restore /path/to/backups/monkeys-2026-01-31-120000
```

It **deletes all that is here now**, after you type that you want this. On a new machine, first put back `deploy/secrets` and `deploy/.env`, and run
`./monkey up`. On a new cluster, make the namespace and the secret from the key you kept, before `./monkey up kubernetes`:

```bash
kubectl create namespace search-monkey
```
```bash
kubectl -n search-monkey create secret generic control --from-file=master_key=deploy/secrets/kubernetes-CLUSTER-master_key
```

People, API tokens and access that were taken away after the backup are back as well, so look through them. Everyone has to sign in again. What is in
document stores is not in a backup.

## Stop and delete

To delete one agent, an administrator presses **Delete monkey…** under **Danger zone**, at the bottom of its page. A running one is stopped first. Its uploaded documents, index or vectors, questions and answers, checks, settings and
access go, after a warning that lists them. Files in document stores stay, and so does what is in earlier backups.

`./monkey down` stops everything and keeps it. `./monkey uninstall` deletes all agents, documents, settings, accounts and tokens, after asking. Make a
backup first.
