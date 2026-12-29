# Running the control plane

`./monkey` in the project's root does it all; run it without anything to see how. The guides:

- [Install](../docs/get-started/install.md)
- [On one machine, with Docker](../docs/deploy/docker.md)
- [On Kubernetes](../docs/deploy/kubernetes.md)
- [Accounts and sign-in](../docs/deploy/sign-in.md)
- [Upgrades and backups](../docs/deploy/maintenance.md)
- [If something is wrong](../docs/deploy/troubleshooting.md)

| File | What it is |
|---|---|
| `docker.sh`, `kubernetes/cluster.sh` | The commands of `./monkey` |
| `setup.sh` | Makes `.env` and the secrets |
| `vault/`, `keys.sh` | How the vault for passwords starts, and its secrets, made from the master key |
| `compose.yaml`, `Dockerfile`, `Caddyfile` | The containers |
| `connectors/` | The image of connectors, which collect documents |
| `kubernetes/` | The same for a cluster |
| `backup.sh`, `restore.sh` | `./monkey backup` and `restore`, with Docker |
| `accounts.sh` | Puts accounts back, for both |
| `keycloak/theme/` | How the sign-in pages look |
| `keycloak-script-client.json` | A script's client, to import into Keycloak |
| `.env`, `secrets/` | Yours, and not in Git. Keep a copy of them |
