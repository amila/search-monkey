# monkey command

`./monkey`, in the project's folder, installs and runs the control plane. For the command that runs a single agent, see
[search-monkey](cli.md).

| Command | What it does |
|---|---|
| `./monkey setup` | Asks a few questions, one at a time, then does `up` with your answers. The easiest way to start |
| `./monkey up` | Installs or updates it, with Docker on this machine |
| `./monkey up kubernetes` | The same, on a cluster |
| `./monkey sign-in` | Prints a link that signs you in once, as an administrator. For a cluster without an address, it also opens a tunnel |
| `./monkey status` | What runs, and whether models can be reached |
| `./monkey logs` | The control plane's output. `./monkey logs launcher`, `vault` or `keycloak` has that of the others |
| `./monkey backup FOLDER` | Makes [a backup](../deploy/maintenance.md#backups) in a new folder there |
| `./monkey restore BACKUP` | Puts one back, in place of all that is there. It asks first |
| `./monkey keycloak` | Opens the [admin console of Keycloak](../deploy/sign-in.md#keycloak-itself), on this computer alone |
| `./monkey down` | Stops everything, and deletes nothing |
| `./monkey uninstall` | Deletes everything, documents too. It asks first |

`up` can be run again at any time. It changes what you give options for, and keeps the rest. Other commands go to where `up` went last;
`--docker` or `--context NAME` chooses another place. For a cluster, [Your computer and the cluster](../deploy/kubernetes.md#your-computer-and-the-cluster)
says how it is found, and how to manage it from another computer.

## Options of up

| Option | What it does |
|---|---|
| `--url URL` | The address that people open: `https://` and a name, or `http://localhost:PORT` |
| `--with-ollama` | Also runs Ollama there, and fetches a model |
| `--model NAME` | Which one. `qwen3.5:9b` unless you say otherwise |
| `--ollama-url URL` | An Ollama that you have. It counts at the very first start; after that, change it under **Model providers** |
| `--with-converter` | Adds what the step [Convert to Markdown](../use/connectors.md#convert-to-markdown) needs. It stays, and is renewed with each `up`. `--no-converter` removes it |
| `--no-accounts` | Runs [without accounts](../deploy/sign-in.md#without-accounts): only links and API tokens let people in |
| `--accounts` | Adds them again |
| `--no-build` | Uses the version that was built last |
| `--yes` | Answers yes to questions, except those about deleting |

## Options for Kubernetes only

| Option | What it does |
|---|---|
| `--context NAME` | The cluster, as `kubectl` calls it |
| `--push NAME:TAG` | Builds the image on this computer and pushes it to your registry, the one for connectors as `NAME-connectors:TAG`, and with `--with-converter` also `NAME-converter:TAG` |
| `--image NAME:TAG` | Uses an image that is in a registry already, `NAME-connectors:TAG` for connectors, and with `--with-converter` `NAME-converter:TAG` |
| `--pull-secret NAME` | The secret in the namespace `search-monkey` for a private registry |
| `--storage-class NAME`, `--data-size SIZE` | Where volumes come from, and room for documents. Only at the first start |
| `--ingress-class NAME` | Which ingress controller serves `--url` |
| `--ingress-namespace NAME` | Where its pods run: `kube-system` unless you say otherwise, or `any` |
| `--tls-secret NAME` | The certificate for `--url` |
| `--cluster-issuer NAME` | Has cert-manager get it |
| `--skip-isolation-check` | Leaves out [the test of the network](../deploy/kubernetes.md#the-test-of-the-network) |
