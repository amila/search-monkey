# On Kubernetes

[Install](../get-started/install.md#a-kubernetes-cluster) has the short version: `./monkey up kubernetes`. The control plane is the same as
with Docker, with a pod instead of a container for each agent. Everything is run from your own computer.

## What it makes

| Namespace | What is in it |
|---|---|
| `search-monkey` | The control plane with its launcher and [vault](../how/security.md#passwords-and-keys), a pod for each agent, two volumes, and the network policies that keep agents apart |
| `search-monkey-accounts` | Keycloak and its database, for [accounts](sign-in.md). Not with `--no-accounts` |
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

[Connectors](../use/connectors.md) have an image of their own, of about 1 GB, which is always beside the other: for `registry.example.com/search-monkey:1`, that is
`registry.example.com/search-monkey-connectors:1`. `--push` makes both. For `--image`, your pipeline also builds `deploy/connectors/Dockerfile`, from the
project's folder. Without it all else works, and connectors say what is missing.
With `--with-converter` there is a third, `registry.example.com/search-monkey-converter:1`, from `deploy/converter/Dockerfile`. It has a few GB.

The images of the vault, `openbao/openbao`, and of Keycloak come from their own public registries.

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

Sign-in follows a new address by itself. Only if you connected [Microsoft, Google or another service](sign-in.md#microsoft-google-and-others), give it the
new return address, which is on the page **People**.

## Your computer and the cluster

`./monkey` runs on your own computer, in the project's folder, and manages the cluster from there. Search Monkey itself, with its accounts and documents, is
only in the cluster, and runs on when your computer is off.

**How it finds the cluster.** `kubectl` has a file with the cluster's address and the credentials to manage it: `~/.kube/config`, or the one that
`KUBECONFIG` names. `./monkey up kubernetes` uses the cluster chosen there, and remembers it and the file in `deploy/.target`. So later commands go
to the same cluster, also after you switch `kubectl` to another one. `./monkey status` begins by saying which it is.

**Keep the credentials file as safe as a password.** Whoever has it, and can reach the cluster, controls everything in it.

**For a k3s server of your own**, get the file like this, with your server's address and your name there:

```bash
ssh -t you@192.168.1.50 "sudo cat /etc/rancher/k3s/k3s.yaml" > ~/.kube/my-server.yaml
```

Open it, delete anything above `apiVersion`, such as a question for a password, and change `127.0.0.1` in the line `server:` to the server's address.
Then let only yourself read it, and use it:

```bash
chmod 600 ~/.kube/my-server.yaml
```
```bash
KUBECONFIG=~/.kube/my-server.yaml ./monkey up kubernetes
```

### From another computer

You need the same version of the project there, `kubectl`, the credentials file, and `deploy/secrets` from the first computer, copied in a safe way. Name the file
for each command, since `deploy/.target` does not exist there yet:

```bash
KUBECONFIG=~/.kube/my-server.yaml ./monkey sign-in kubernetes
```

After an `up` from there, it is remembered. Without `deploy/secrets`, `up` makes a new certificate for an IP address, which everyone then has to trust again.

### If the address changes

There are two addresses, and either can change alone:

| Address | Where to change it |
|---|---|
| The one that people open | `./monkey up kubernetes --no-build --url https://192.168.1.60`, with the other options for [an address](#an-address-for-everyone) that you use |
| The one by which `kubectl` reaches the cluster | The line `server:` in the credentials file |

For a server at home or in an office, reserve its IP address in the router, so that this does not happen.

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

A [connector](../use/connectors.md) gets a pod while it collects, `monkey-connector-...`. Its policy, `connectors`, lets it reach the internet and the cluster's DNS in `kube-system`, and no
private address. If your DNS is in another namespace, allow that there. The pod that [converts to Markdown](../use/connectors.md#convert-to-markdown) has the same name, and the policy `converters`, which allows
nothing.

If an administrator says that [a service](../use/connectors.md#collect-from-a-service) is in your own network, the pods that collect from it also have the policy `connectors-near`. It opens the usual ports for SFTP, web addresses and S3
to private addresses. For a server at another port, add the port to that policy in `deploy/kubernetes/control.yaml`.

## What is different from Docker

- SMB and NFS shares, and folders of the server, cannot be attached yet. Uploads, S3 buckets, [services](../use/documents.md#services) such as SharePoint, and connectors work.
- A stopped agent's logs are kept until the launcher restarts, and may lack its very last lines.
- There is no limit on processes for each agent, unless k3s is given `--kubelet-arg=pod-max-pids=256`.
