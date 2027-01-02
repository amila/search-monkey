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
| `AGENT_SUBNETS` | `10.222.0.0/16` | Where the agents' private networks are. Change it if you use these addresses yourself. The web page does not open from there |
| `CONVERTER` | none | `yes` with `--with-converter`: each `up` also builds what [converts to Markdown](../use/connectors.md#convert-to-markdown) |
| `COMPOSE_PROFILES` | `accounts` | Also `ollama`, with `--with-ollama` |

`compose.yaml` and `control.yaml` set `VAULT_URL`, where [the vault](../how/security.md#passwords-and-keys) is, and `VAULT_PASSWORD_FILE`, the file with its password. There is
nothing to change in them.

## Secrets

| With Docker | On Kubernetes, in the secret `control` | What it is |
|---|---|---|
| `deploy/secrets/master_key` | `master_key` | Opens the vault with stored passwords and keys, and encrypts sessions. **Never replace it, and keep a copy** |
| `deploy/secrets/vault_key`, `vault_password` | `vault_key`, `vault_password` | What the vault is encrypted with, and the control plane's password for it. `up` makes both from the master key, so there is no need to keep them |
| `deploy/secrets/keycloak_client_secret` | `keycloak_client_secret` | With this the control plane proves to Keycloak who it is |
| `deploy/secrets/keycloak_admin`, `keycloak_db` | In the namespace `search-monkey-accounts`, secret `keycloak` | The passwords of Keycloak's administrator and of its database. They count from the first start on, so do not replace them |

On Kubernetes, the first `up` leaves a copy of the key in `deploy/secrets/kubernetes-<cluster>-master_key`.

For the settings of the `search-monkey` command without a control plane, see [its page](cli.md#all-env-settings).
