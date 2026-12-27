# Control plane settings

`./monkey up` writes these for you. With Docker they are in `deploy/.env`; on Kubernetes, in the config map `control`. After changing one by
hand, run `./monkey up --no-build`.

| Setting | Default | What it is |
|---|---|---|
| `PUBLIC_URL` | `http://localhost:8400` | The address that people open. The control plane answers at no other. It must be `https`, or on localhost |
| `OIDC_ISSUER` | none | The [sign-in service](../deploy/sign-in.md). Without one, only links and API tokens let people in |
| `OIDC_CLIENT_ID` | `search-monkey` | The control plane's client there |
| `OIDC_TOOLS_CLIENT_ID` | none | The client with which AI tools sign people in |
| `OIDC_TOKEN_AUDIENCE` | `search-monkey-api` | What an access token must be for, to count here |
| `OIDC_USER_CLAIM` | `preferred_username` | Which claim names the person |
| `OLLAMA_URL` | `http://host.docker.internal:11434` | Where Ollama is, seen from the control plane. Read at the very first start only |

With Docker only:

| Setting | Default | What it is |
|---|---|---|
| `SERVER_FOLDERS` | none | The folder of this machine that [document stores](../use/documents.md#folders-on-this-server) may be in |
| `LISTEN_ON`, `HTTP_PORT`, `HTTPS_PORT` | from the address | Set by `--url` |
| `AGENT_SUBNETS` | `10.222.0.0/16` | Where the agents' private networks are. Change it if you use these addresses yourself |
| `COMPOSE_PROFILES` | none | `ollama`, set by `--with-ollama` |

## Secrets

| With Docker | On Kubernetes, in the secret `control` | What it is |
|---|---|---|
| `deploy/secrets/master_key` | `master_key` | Encrypts stored passwords and keys. **Never replace it, and keep a copy** |
| `deploy/secrets/oidc_client_secret` | `oidc_client_secret` | The client's secret from the sign-in service |

On Kubernetes, the first `up` leaves a copy of the key in `deploy/secrets/kubernetes-<cluster>-master_key`.

For the settings of the `search-monkey` command without a control plane, see [its page](cli.md#all-env-settings).
