# If something is wrong

`./monkey status` says what runs and whether models can be reached. `./monkey logs` has the control plane's output.

| What you see | What to do |
|---|---|
| "Sign-in is not set up yet", or "This link was used already" | `./monkey sign-in` makes a new link |
| "no Ollama answers at ..." | Start Ollama there. On Linux, also set `OLLAMA_HOST=0.0.0.0` for it. Or change the address, or add a hosted model, under **Model providers** |
| A port is taken | `./monkey up --url http://localhost:8500`, or another free one |
| "this folder does not have its key" | You started it from another folder before. Use that one, or copy its `deploy/.env` and `deploy/secrets` |
| "does not enforce network policies" | See [the test of the network](kubernetes.md#the-test-of-the-network) |
| "The image registry does not start", or "It could not be built", on Kubernetes | [Use a registry of your own](kubernetes.md#where-the-image-comes-from), with `--push` |
| "has used its ... tokens for today" | Raise *Tokens in a day* in its settings; it applies at once |
| "The new version of search-monkey did not work here" | The reason follows it. The agent runs its earlier version |
| "The launcher does not answer" | `./monkey logs launcher` |
| An agent is "crashed" | Its `error` says why. It was tried again five times; `start` tries anew |
| "not responding" | It runs but has not reported for 35 seconds. Read its logs, then restart it |
| "No place for attached folders is set" | Set `SERVER_FOLDERS` in `deploy/.env`, and run `./monkey up` |
| "The share cannot be mounted" | The reason follows it. Test the store under **Document stores** |
| "The storage refused: ..." | Compare key, region and bucket. Garage calls a wrong secret "access denied" |
| "Cannot reach ollama" | Ollama must run at the address under **Model providers**, at first this machine. On Linux it must also listen on Docker's bridge: set `OLLAMA_HOST` |
| "OIDC_ISSUER is not exactly the address" | Copy `issuer` again, with or without its last `/` |
| "have no role here" | Give the user, or the script's service account, one of the three realm roles |
| "The token is not for this agent" | The client in Keycloak has no *audience* mapper for `search-monkey-api`. [Import it](sign-in.md) from the file in the project |
