# Control plane settings

`./monkey up` writes these for you. With Docker they are in `deploy/.env`; on Kubernetes, in the config map `control`. After changing one by
hand, run `./monkey up --no-build`.

| Setting | Default | What it is |
|---|---|---|
| `PUBLIC_URL` | `http://localhost:8400` | The address that people open. The control plane answers at no other. It must be `https`, or on localhost |
| `KEYCLOAK_URL` | set by `up` | Where the control plane reaches [Keycloak](../deploy/sign-in.md). Empty with `--no-accounts`: only links and API tokens let people in |
| `OLLAMA_URL` | `http://host.docker.internal:11434` | Where Ollama is, seen from the control plane. Read at the very first start only |

With Docker only:

| Setting | Default | What it is |
|---|---|---|
| `SERVER_FOLDERS` | none | The folder of this machine that [document stores](../use/documents.md#folders-on-this-server) may be in |
| `LISTEN_ON`, `HTTP_PORT`, `HTTPS_PORT` | from the address | Set by `--url` |
| `AGENT_SUBNETS` | `10.222.0.0/16` | Where the agents' private networks are. Change it if you use these addresses yourself |
| `COMPOSE_PROFILES` | `accounts` | Also `ollama`, with `--with-ollama` |

## Secrets

| With Docker | On Kubernetes, in the secret `control` | What it is |
|---|---|---|
| `deploy/secrets/master_key` | `master_key` | Encrypts stored passwords and keys. **Never replace it, and keep a copy** |
| `deploy/secrets/keycloak_client_secret` | `keycloak_client_secret` | With this the control plane proves to Keycloak who it is |
| `deploy/secrets/keycloak_admin`, `keycloak_db` | In the namespace `search-monkey-accounts`, secret `keycloak` | The passwords of Keycloak's administrator and of its database. They count from the first start on, so do not replace them |

On Kubernetes, the first `up` leaves a copy of the key in `deploy/secrets/kubernetes-<cluster>-master_key`.

For the settings of the `search-monkey` command without a control plane, see [its page](cli.md#all-env-settings).
