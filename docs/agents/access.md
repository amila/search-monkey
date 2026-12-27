# Who may use what

Three separate layers decide what a question can be answered from:

| Layer | Question it answers | Where |
|---|---|---|
| **Providers** | Who is this? | `access.yaml` |
| **Bindings** | Which roles do they get? | `access.yaml` |
| **Roles** | Which datasources may a role use? | `agent.yaml` |

The agent knows only its own role names. You can change how people sign in, or use several ways at
once, without touching the roles.

**1. Define roles** in `agent.yaml`, in your own words, and restart:

```yaml
datasources:
  - {name: hr, path: ./hr}
  - {name: contracts, path: ./contracts}
  - {name: handbook, path: ./handbook}

roles:
  people-team: {datasources: [hr, handbook]}
  deal-makers: {datasources: [contracts, handbook]}
  keepers:     {datasources: all, manage: true}
```

**2. Say who has them** in `access.yaml` beside it (`hr.yaml` uses `hr.access.yaml`). Start from
[examples/access.yaml](https://github.com/amila/search-monkey/blob/main/examples/access.yaml). Changes to it, and to tokens in the `.env`, apply at once.

*A token for each person.* Good for a few people. Make each with `openssl rand -hex 32` and put it in
the `.env`:

```yaml
providers:
  local:
    type: tokens
    users:
      sam: {token_env: SAM_TOKEN}
bindings:
  - {role: deal-makers, provider: local, users: [sam]}
```

*Signed tokens (JWT) from OAuth or OpenID Connect.* For clients that sign people in with Okta, Entra,
Auth0, Keycloak or similar, and send the token they get as `Authorization: Bearer <token>`:

```yaml
providers:
  company:
    type: oidc
    issuer: https://example.okta.com/oauth2/default
    audience: search-monkey
    groups: groups
bindings:
  - {role: people-team, provider: company, groups: [HR-Staff]}
```

| Setting | Default | What it is |
|---|---|---|
| `issuer` | required | Exactly the `iss` of the tokens, including any `/` at the end. The signing keys are found from it. |
| `audience` | required | The `aud` of tokens meant for this agent, or a list of them. Tokens for other apps are refused. |
| `user` | `sub` | The claim that names the user. `sub` never changes; an email address can pass to someone else. |
| `groups` | none | The claim that holds groups or roles, such as `groups`, `roles` (Entra app roles) or `realm_access.roles` (Keycloak). Without it, bind users. |
| `jwks_url` | found from the issuer | Where the signing keys are, if the issuer does not publish `/.well-known/openid-configuration`. |

The agent checks the signature, issuer, audience and expiry of every token. The issuer has to be set up to
put the groups in it, which many do not do by default. Entra leaves the groups out for people in very many; app roles
avoid that. A token keeps its groups until it expires, so keep its life short. To shut someone out
sooner, block them at the issuer and wait for the token to expire, or remove the binding, which applies at once.

The web page takes such a token in its sign-in field, but does not sign people in with the issuer itself, and
neither does `/mcp`. For that, use a proxy:

*A company sign-in through a proxy.* Put a proxy that signs people in, such as oauth2-proxy, in front of the agent. It
can work with Okta, Entra, Google and others. The groups are those of your directory:

```yaml
providers:
  okta: {type: header, secret_env: PROXY_SECRET, user: X-User, groups: X-Groups}
bindings:
  - {role: people-team, provider: okta, groups: [Okta-HR-Staff]}
```

The proxy must send the secret, and must **replace** these headers, never pass on the user's own. In
nginx, with `$user` and `$groups` set from its sign-in check:

```nginx
proxy_set_header Authorization "Bearer the-value-of-PROXY_SECRET";
proxy_set_header X-User $user;
proxy_set_header X-Groups $groups;
```

Also set `server.public_url` in `agent.yaml` to the address people open.

*Your own app.* It uses the same `header` provider: with each request it sends the secret, and the user
and groups it is asking for.

## How it works

- **Nothing is allowed unless a role allows it.** Someone without a role is refused. Several roles add up.
- **The model never sees the rest.** Documents out of bounds are left out of the catalogue, searches and
  reading, so no wording of a question, or instruction hidden in a document, can bring them back.
- **Names belong to their provider.** `sam` in one is not `sam` in another. User and group names must match exactly.
- **People see their own questions,** only as long as they may use every datasource they could use when
  they asked. Those who `manage` the agent see all questions and who asked.
- **A file in two datasources** can be used by whoever may use either, under the name it has there.
- **A mistake in `access.yaml`,** or its removal, stops the start. While the agent runs, the last good
  version stays in force and managers see the problem on the web page. **To remove someone's access, check
  that no such problem is shown.**
- **`logs/access.jsonl`** in the workspace records each question's id, who asked, their roles and
  datasources, as well as refusals and changes. It has neither tokens nor the questions themselves.

## Try signed tokens on your own machine

[Keycloak](https://www.keycloak.org) is a free sign-in server. These steps create two people in it: `sam`, who
is in `HR-Staff`, and `kim`, who is not. The passwords are for trying it out only.

**1. Start Keycloak**, and wait until http://localhost:8080 opens:

```bash
docker run -d --name keycloak -p 127.0.0.1:8080:8080 \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD=admin \
  quay.io/keycloak/keycloak:26.8.4 start-dev
```

**2. Create the people, the role and the client.** The last command also puts `search-monkey` in the tokens
as their audience:

```bash
kc() { docker exec keycloak /opt/keycloak/bin/kcadm.sh "$@"; }
kc config credentials --server http://localhost:8080 --realm master --user admin --password admin
kc create realms -s realm=monkey -s enabled=true
kc create roles -r monkey -s name=HR-Staff
for name in sam kim; do
  kc create users -r monkey -s username=$name -s enabled=true -s email=$name@example.com \
    -s emailVerified=true -s firstName=$name -s lastName=Test
  kc set-password -r monkey --username $name --new-password test
done
kc add-roles -r monkey --uusername sam --rolename HR-Staff
kc create clients -r monkey -s clientId=search-monkey -s publicClient=true -s directAccessGrantsEnabled=true \
  -s 'protocolMappers=[{"name":"aud","protocol":"openid-connect","protocolMapper":"oidc-audience-mapper","config":{"included.client.audience":"search-monkey","access.token.claim":"true"}}]'
```

**3. Set up the agent.** In `agent.yaml`, set `server.port: 8420`, and give a role one of your datasources, here
`documents`:

```yaml
roles:
  people-team: {datasources: [documents]}
```

Put this in `access.yaml` beside it, then start the agent:

```yaml
providers:
  keycloak:
    type: oidc
    issuer: http://localhost:8080/realms/monkey   # http is accepted for this machine only
    audience: search-monkey
    user: preferred_username
    groups: realm_access.roles
bindings:
  - {role: people-team, provider: keycloak, groups: [HR-Staff]}
```

**4. Get a token for each, and use it:**

```bash
token() { curl -s http://localhost:8080/realms/monkey/protocol/openid-connect/token \
  -d grant_type=password -d client_id=search-monkey -d username=$1 -d password=test \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])'; }

curl -H "Authorization: Bearer $(token sam)" http://127.0.0.1:8420/api/documents   # the documents
curl -H "Authorization: Bearer $(token kim)" http://127.0.0.1:8420/api/documents   # refused: no role
```

For the web page, paste what `token sam` prints into the sign-in field. These tokens last five
minutes. When you are done, `docker rm -f keycloak` removes it all.

## What it does not cover

- A datasource is the smallest unit. To protect some files differently, give them a datasource of their own.
- The `ask`, `search` and `docs` commands are not limited: whoever can run them can read the index itself.
- Whoever has the secret of a `header` provider can claim to be any of its users.
- `name`, `description` and `meta_prompt` are the same for every role, so keep secrets out of them.
- With `summaries`, the title of a file that is in two datasources is written once, from its text and the
  name of one copy.
- Group names can be reused. If your directory has permanent group ids, as Entra has, bind those.
- Group changes reach the agent with the next signed token, or when your proxy next asks the directory.
- Taking `roles` out of `agent.yaml` opens everything again, everyone's earlier questions included.
