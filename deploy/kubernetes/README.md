# Search Monkey on Kubernetes

The same control plane as in [deploy/README.md](../README.md), with a pod instead of a container for each agent.
Written for one small server with k3s. Everything here is run from your own computer, with `kubectl`.

| File | What it makes |
|---|---|
| `registry.yaml` | A private image registry that only the server itself and the control plane can reach |
| `build.sh` | The image, built on the cluster from the files that are here now |
| `storage.yaml` | The namespace `search-monkey`, and room for documents and the database |
| `control.yaml` | The control plane, its launcher, and the network policies that keep agents apart |
| `address.yaml`, `certificate.sh` | If wanted: https at the server's own address |

## Start it

You need `kubectl`, and a cluster that enforces network policies, as k3s does. The files expect a single server, since it fetches the
image from its own `localhost:5000`. `KUBECONFIG` names the file that `kubectl` uses to reach your cluster:

```bash
export KUBECONFIG=~/.kube/basement.yaml
```
```bash
kubectl apply -f deploy/kubernetes/registry.yaml -f deploy/kubernetes/storage.yaml && kubectl -n registry rollout status deploy/registry
```
```bash
deploy/kubernetes/build.sh
```

Then the settings and secrets, once. `deploy/setup.sh` makes the files. For sign-in, first follow
[Sign-in with Cloud-IAM](../README.md#sign-in-with-cloud-iam) up to step 7, but put the issuer in the second command below, not in `deploy/.env`.
To try it without sign-in, leave out `OIDC_ISSUER`.

```bash
deploy/setup.sh
```

```bash
kubectl -n search-monkey create secret generic control --from-file=master_key=deploy/secrets/master_key --from-file=oidc_client_secret=deploy/secrets/oidc_client_secret
```
```bash
kubectl -n search-monkey create configmap control --from-literal=PUBLIC_URL=http://localhost:8400 --from-literal=OIDC_ISSUER=https://... --from-literal=OIDC_CLIENT_ID=search-monkey
```

```bash
kubectl apply -f deploy/kubernetes/control.yaml
```

**Keep a copy of `deploy/secrets/master_key` somewhere safe.** Without it, stored provider keys are lost.

For [sign-in from tools](../README.md#sign-in-from-tools-and-scripts), once its client is in Keycloak:

```bash
kubectl -n search-monkey patch configmap control -p '{"data":{"OIDC_TOOLS_CLIENT_ID":"search-monkey-tools"}}' && kubectl -n search-monkey rollout restart deploy/control
```

## Open it

```bash
kubectl -n search-monkey port-forward svc/control 8400:8000
```

It is at http://localhost:8400 for as long as that runs. The port must be that of `PUBLIC_URL`.

To use it before sign-in is set up, make a token for one day:

```bash
kubectl -n search-monkey exec deploy/control -c control -- python -m search_monkey.control.make_token first --role admin
```

### Give it a model

The provider `ollama` that is there at first points to the machine that runs Docker, and leads nowhere here. An administrator changes its address under
**Model providers**, to an Ollama that the server can reach, such as `http://192.168.1.60:11434`, or adds a hosted
model. For an Ollama in the same cluster, it is like `http://ollama.ollama.svc.cluster.local:11434`.

### At the server's own address

For everyone in your network, without a tunnel. There is one address at a time, so the one above stops working.

```bash
deploy/kubernetes/certificate.sh 192.168.1.50 && kubectl apply -f deploy/kubernetes/address.yaml
```
```bash
kubectl -n search-monkey patch configmap control -p '{"data":{"PUBLIC_URL":"https://192.168.1.50"}}' && kubectl -n search-monkey rollout restart deploy/control
```

In the sign-in service, add `https://192.168.1.50/auth/callback` to the client's valid redirect URIs, and `https://192.168.1.50/`
to those for after signing out. Browsers warn about the certificate until it is trusted on that computer; it is
in `deploy/secrets/192.168.1.50.crt`. Do not forward ports of your router to it: the certificate is not one that others can check.

## A new version

```bash
deploy/kubernetes/build.sh && kubectl -n search-monkey rollout restart deploy/control
```

Agents run on with the version they have, until you use **Upgrade**.

## What is different from Docker

- SMB and NFS shares, and folders of the server, cannot be attached yet. Uploads and S3 buckets work.
- A stopped agent's logs are kept until the launcher restarts, and may lack its very last lines.
- There is no limit on processes for each agent, unless k3s is given `--kubelet-arg=pod-max-pids=256`.
- `backup.sh` and `restore.sh` are for Docker only. There is no backup script for Kubernetes yet.
