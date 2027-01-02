# Install

Installing is done once, in a terminal. After that, people build knowledge agents on a web page.

This page is for a server, or for several people. Only for yourself, on a Mac or Windows? [Get the app](this-computer.md), which needs no Docker and no terminal.

One command installs Search Monkey on a single machine, or on a Kubernetes cluster that you have. First get the project:

```bash
git clone https://github.com/amila/search-monkey.git && cd search-monkey
```

The easiest way is to answer a few questions:

```bash
./monkey setup
```

It asks where it should run (Docker or Kubernetes), who will use it and where the AI model should run, shows the command it came to, and runs it.
The rest of this page is for typing that command yourself.

## One machine

You need [Docker](https://docs.docker.com/get-started/get-docker/) 28 or later with Compose, running. On a Mac, Docker Desktop,
OrbStack and Colima all work. Give it at least 4 GB of memory. On Windows, use WSL 2. On Linux without Docker, the command offers to install it.

```bash
./monkey up
```

It builds Search Monkey, starts it, and prints a link. **Open the link to sign in.** It works once, for ten minutes.
For another one:

```bash
./monkey sign-in
```

Under **People**, [add an account for yourself](../deploy/sign-in.md#the-first-account), so that you need no more links. Then
[create your first monkey](first-monkey.md).

### Give it a model

`./monkey up` ends by saying which models it can reach. Choose one of these:

=== "Ollama on this machine"

    Free and private. Install [Ollama](https://ollama.com), then get a model. This one needs about 8 GB of free memory:

    ```bash
    ollama pull qwen3.5:9b
    ```

    On Linux, Ollama must also listen for containers: set `OLLAMA_HOST=0.0.0.0` for its service, and keep port 11434 closed to
    the network with your firewall.

=== "Ollama in a container"

    Nothing else to install. It uses the processor and not the graphics card, so answers take minutes.

    ```bash
    ./monkey up --with-ollama
    ```

    `--model qwen3.5:4b` fetches a smaller model, which answers noticeably worse.

=== "A hosted model"

    Fast, with nothing to run. The web page [asks for one the first time](first-monkey.md#the-first-time). Later, add others under [**Model providers**](../use/models.md#add-a-provider). It shows each step to get a key
    from Google Gemini, OpenAI, Anthropic and others, and checks it. Questions, and the pages that agents read, are sent to that company.

### On a server, for others

```bash
./monkey up --url https://monkeys.example.com
```

The name must lead to the server, with ports 80 and 443 open. The certificate comes by itself. Then [add the others](../deploy/sign-in.md#people) under
**People**, or let them sign in with their [Microsoft or Google account](../deploy/sign-in.md#microsoft-google-and-others).

## A Kubernetes cluster

You need `kubectl` with administrator rights on the cluster, and a cluster whose network enforces network policies. K3s,
Calico and Cilium do. The command tests this, because it is what keeps agents off your network.

```bash
./monkey up kubernetes
```

It uses the cluster that `kubectl` uses now, shows which one that is, and asks first. `--context NAME` chooses another. For a k3s server of your
own, [get its credentials file](../deploy/kubernetes.md#your-computer-and-the-cluster) first.
Then open it:

```bash
./monkey sign-in
```

This makes a tunnel to http://localhost:8400, and prints a link that signs you in once.

That way the image is built inside the cluster and kept in a small registry there. Many managed clusters do not allow that. If
yours does not, [use a registry of your own](../deploy/kubernetes.md#where-the-image-comes-from):

```bash
./monkey up kubernetes --push registry.example.com/search-monkey:1
```

A model is needed here too. Add a hosted one on the page, name an Ollama that you have with `--ollama-url`, or run one in the
cluster with `--with-ollama`.

[On Kubernetes](../deploy/kubernetes.md) covers addresses with HTTPS, storage and the rest.

## Keep the key

Installing makes a key in `deploy/secrets`, and says where. **Keep a copy of it somewhere safe.** It protects the passwords and
model keys that you enter, and without it they are lost.

## What next

| To | Run |
|---|---|
| See what runs, and whether models can be reached | `./monkey status` |
| Get a new version | `git pull`, then `./monkey up` |
| Make a backup | `./monkey backup FOLDER` |
| Stop it, and keep everything | `./monkey down` |
| Delete everything | `./monkey uninstall` |

[All options](../reference/monkey.md)
