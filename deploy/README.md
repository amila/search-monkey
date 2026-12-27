# Running the control plane

`./monkey` in the project's root does it all; run it without anything to see how. The guides:

- [Install](../docs/get-started/install.md)
- [On one machine, with Docker](../docs/deploy/docker.md)
- [On Kubernetes](../docs/deploy/kubernetes.md)
- [Sign-in](../docs/deploy/sign-in.md)
- [Upgrades and backups](../docs/deploy/maintenance.md)
- [If something is wrong](../docs/deploy/troubleshooting.md)

| File | What it is |
|---|---|
| `docker.sh`, `kubernetes/cluster.sh` | The commands of `./monkey` |
| `setup.sh` | Makes `.env` and the master key |
| `compose.yaml`, `Dockerfile`, `Caddyfile` | The containers |
| `kubernetes/` | The same for a cluster |
| `backup.sh`, `restore.sh` | Copies, with Docker |
| `keycloak-*.json` | Clients to import into Keycloak |
| `.env`, `secrets/` | Yours, and not in Git. Keep a copy of them |
