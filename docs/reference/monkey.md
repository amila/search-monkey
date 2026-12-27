# monkey command

`./monkey`, in the project's folder, installs and runs the control plane. For the command that runs a single agent, see
[search-monkey](cli.md).

| Command | What it does |
|---|---|
| `./monkey up` | Installs or updates it, with Docker on this machine |
| `./monkey up kubernetes` | The same, on a cluster |
| `./monkey sign-in` | Prints a link that signs you in once, as an administrator. For a cluster without an address, it also opens a tunnel |
| `./monkey status` | What runs, and whether models can be reached |
| `./monkey logs` | The control plane's output. `./monkey logs launcher` has that of the launcher |
| `./monkey down` | Stops everything, and deletes nothing |
| `./monkey uninstall` | Deletes everything, documents too. It asks first |

`up` can be run again at any time. It changes what you give options for, and keeps the rest. Other commands go to where `up` went last;
`--docker` or `--context NAME` chooses another place.

## Options of up

| Option | What it does |
|---|---|
| `--url URL` | The address that people open: `https://` and a name, or `http://localhost:PORT` |
| `--with-ollama` | Also runs Ollama there, and fetches a model |
| `--model NAME` | Which one. `qwen3.5:9b` unless you say otherwise |
| `--ollama-url URL` | An Ollama that you have. It counts at the very first start; after that, change it under **Model providers** |
| `--oidc-issuer URL`, `--oidc-secret-file FILE` | Your [sign-in service](../deploy/sign-in.md), and a file with the client's secret |
| `--oidc-client-id ID` | The client, if it is not called `search-monkey` |
| `--oidc-tools-client-id ID` | The client for [AI tools](../deploy/sign-in.md#sign-in-from-tools-and-scripts) |
| `--no-build` | Uses the version that was built last |
| `--yes` | Answers yes to questions, except those about deleting |

## Options for Kubernetes only

| Option | What it does |
|---|---|
| `--context NAME` | The cluster, as `kubectl` calls it |
| `--push NAME:TAG` | Builds the image on this computer and pushes it to your registry |
| `--image NAME:TAG` | Uses an image that is in a registry already |
| `--pull-secret NAME` | The secret in the namespace `search-monkey` for a private registry |
| `--storage-class NAME`, `--data-size SIZE` | Where volumes come from, and room for documents. Only at the first start |
| `--ingress-class NAME` | Which ingress controller serves `--url` |
| `--ingress-namespace NAME` | Where its pods run: `kube-system` unless you say otherwise, or `any` |
| `--tls-secret NAME` | The certificate for `--url` |
| `--cluster-issuer NAME` | Has cert-manager get it |
| `--skip-isolation-check` | Leaves out [the test of the network](../deploy/kubernetes.md#the-test-of-the-network) |
