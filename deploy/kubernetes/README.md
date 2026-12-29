# Search Monkey on Kubernetes

[The guide](../../docs/deploy/kubernetes.md) explains how to use this: `./monkey up kubernetes`, from the project's root.

| File | What it makes |
|---|---|
| `cluster.sh` | The commands of `./monkey`. It fills in the image, storage and address in the files below |
| `storage.yaml` | The namespace `search-monkey`, and room for documents and the database |
| `control.yaml` | The control plane, its launcher and vault, and the network policies that keep agents apart |
| `keycloak.yaml` | Keycloak and its database, for accounts. Not with `--no-accounts` |
| `registry.yaml`, `build.sh` | A private image registry, and the two images, built on the cluster. Not with `--push` or `--image` |
| `address.yaml`, `certificate.sh` | https at an IP address, with the Traefik of k3s |
| `ollama.yaml` | Only with `--with-ollama` |
