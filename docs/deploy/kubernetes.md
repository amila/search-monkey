# On Kubernetes

[Install](../get-started/install.md#a-kubernetes-cluster) has the short version: `./monkey up kubernetes`. The control plane is the same as
with Docker, with a pod instead of a container for each agent. Everything is run from your own computer.

## What it makes

| Namespace | What is in it |
|---|---|
| `search-monkey` | The control plane, its launcher, a pod for each agent, two volumes, and the network policies that keep agents apart |
| `registry` | A private image registry. Not with `--push` or `--image` |
| `search-monkey-build` | The builder, which needs special rights. Deleted after each build |
| `search-monkey-ollama` | Only with `--with-ollama` |

The control plane and all agents share one volume, which only one machine at a time can use. So they all run on the same machine of
the cluster, which needs enough memory for them: 1 GB for each agent, unless you change its settings.

## Where the image comes from

| | Command | When |
|---|---|---|
| Built in the cluster | `./monkey up kubernetes` | K3s and other clusters of your own. The builder is a privileged pod, and the machines fetch the image from their own port 5000 |
| Built on your computer | `./monkey up kubernetes --push registry.example.com/search-monkey:1` | Managed clusters. You need Docker here, signed in to the registry |
| Made elsewhere | `./monkey up kubernetes --image registry.example.com/search-monkey:1` | Your own pipeline builds `deploy/Dockerfile` |

Later runs of `up` without these options keep the image that is in use. Keep older versions in your registry for a while: agents go on
using theirs until you upgrade them.

If the registry needs a password, make a secret and name it:

```bash
kubectl create namespace search-monkey
```
```bash
kubectl -n search-monkey create secret docker-registry pull --docker-server=registry.example.com --docker-username=NAME --docker-password=PASSWORD
```
```bash
./monkey up kubernetes --push registry.example.com/search-monkey:1 --pull-secret pull
```

## An address for everyone

Without `--url`, `./monkey sign-in` makes a tunnel for you alone. With it, an ingress controller that the cluster has already
serves the address. There is one address at a time.

=== "With cert-manager"

    ```bash
    ./monkey up kubernetes --url https://monkeys.example.com --ingress-class nginx --ingress-namespace ingress-nginx --cluster-issuer letsencrypt
    ```

=== "With your own certificate"

    Make it a secret in the namespace `search-monkey` first:

    ```bash
    kubectl -n search-monkey create secret tls monkeys --cert=tls.crt --key=tls.key
    ```
    ```bash
    ./monkey up kubernetes --url https://monkeys.example.com --ingress-class nginx --ingress-namespace ingress-nginx --tls-secret monkeys
    ```

=== "An IP address, with k3s"

    ```bash
    ./monkey up kubernetes --url https://192.168.1.50
    ```

    Browsers warn about the certificate until it is trusted on that computer; it is in `deploy/secrets/192.168.1.50.crt`. It lasts
    about two years. Do not forward ports of your router to it: the certificate is not one that others can check.

`--ingress-namespace` is where the pods of your ingress controller run, since only they may reach the control plane. If it runs
outside the cluster, as with some cloud load balancers, use `any`.

If you use [sign-in](sign-in.md), add `/auth/callback` at the new address to the client's valid redirect URIs, and the address with `/`
to those for after signing out.

## Storage

`--storage-class` and `--data-size` count only at the first start, when the volumes are made. The default is 20 GB for documents, on the
cluster's default storage. To enlarge it later, if your storage allows that:

```bash
kubectl -n search-monkey patch pvc data -p '{"spec":{"resources":{"requests":{"storage":"50Gi"}}}}'
```

## The test of the network

Network policies keep agents from the internet and from everything else in the cluster. Some networks accept policies and ignore them.
So `up` starts a pod like an agent's and checks that it cannot get out. If it can, `up` ends with an error: install a network that
enforces policies, or accept the risk with `--skip-isolation-check`.

## What is different from Docker

- SMB and NFS shares, and folders of the server, cannot be attached yet. Uploads and S3 buckets work.
- A stopped agent's logs are kept until the launcher restarts, and may lack its very last lines.
- There is no limit on processes for each agent, unless k3s is given `--kubelet-arg=pod-max-pids=256`.
- `backup.sh` and `restore.sh` are for Docker only. There is no backup script for Kubernetes yet, so use what your cluster has
  for copies of the volumes `data` and `control`.
