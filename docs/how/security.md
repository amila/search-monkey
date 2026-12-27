# How agents are kept apart

Each agent runs without root or any special rights, on a read-only system, with limits on memory, CPU and
processes. It can write only to its own state folder, and not change its documents. Its private network leads to the control
plane alone: not to the internet, this machine or other agents. There it can do three things: report how it
is, ask its own model, and fetch files from the buckets it was given.

On Kubernetes, network policies do this instead of private networks, and `./monkey up kubernetes` tests that they work.

Accounts are apart from agents too. Agents cannot reach Keycloak or its database; only the control plane reaches Keycloak, and only Keycloak its
database. Passwords are typed on Keycloak's pages, which the control plane passes on, so they go through it on their way, but it does not keep them. The
service account that the control plane has at Keycloak can manage people, so whoever takes over the control plane controls the accounts.

What this does not stop: an agent that a document has taken over can still send text to its own model
provider, and containers share the machine's kernel. Whoever can use Docker on the machine controls everything.
