# Sign-in

Without a sign-in service, `./monkey sign-in` prints a link that signs you in once, as an administrator, for up to eight hours. That is enough to
try it, or to use it alone. For others, connect a service that speaks OpenID Connect, so that each person has an account. The link goes on
working for whoever runs the machine, such as when the service cannot be reached.

## Sign-in with Cloud-IAM

Cloud-IAM is Keycloak, run for you. Any other Keycloak works the same way.

1. Make an account at cloud-iam.com and a deployment on the free plan. Open its Keycloak console.
2. **Clients → Import client**: choose [keycloak-client.json](https://github.com/amila/search-monkey/blob/main/deploy/keycloak-client.json) and save. For another
   address than `http://localhost:8400`, change both addresses in the file first.
3. **Realm roles → Create role**, three times: `monkey-viewer`, `monkey-operator`, `monkey-admin`.
4. **Groups**: make those that will decide who may use which agent, such as `HR`.
5. **Users**: add yourself, set a password under *Credentials*, and give yourself `monkey-admin` under
   *Role mapping*. (Choose *Filter by realm roles* if you do not see it.)
6. **Realm settings → OpenID Endpoint Configuration**: copy the value of `issuer`.
7. **Clients → search-monkey → Credentials**: copy the client secret into a file, such as `secret.txt`.
8. Give both to Search Monkey, delete the file, and open its address:

```bash
./monkey up --no-build --oidc-issuer ISSUER --oidc-secret-file secret.txt
```

## Sign-in from tools and scripts

API tokens work without any of this. With it, people and scripts use Cloud-IAM instead: nobody copies a token, a blocked
account stops working within minutes, and groups are always those of now.

**Claude Code and other AI tools** open a browser, where each person signs in as themselves:

1. **Clients → Import client**: choose [keycloak-tools-client.json](https://github.com/amila/search-monkey/blob/main/deploy/keycloak-tools-client.json) and save.
2. Run `./monkey up --no-build --oidc-tools-client-id search-monkey-tools`.
3. Run the command *Claude Code, signing in* from an agent's *Overview*, and then `claude mcp login` with the agent's name.

If the control plane has a certificate that you made yourself, start Claude Code with
`NODE_EXTRA_CA_CERTS=/path/to/the.crt`, since it does not use those that the system trusts.

**A script** has its own ID and secret, and gets a token for a few minutes at a time:

1. **Clients → Import client**: choose [keycloak-script-client.json](https://github.com/amila/search-monkey/blob/main/deploy/keycloak-script-client.json), give it a *Client ID* of its own, and save.
2. On its **Service accounts roles** tab, assign the realm role `monkey-viewer`, or `monkey-operator` if it manages agents.
3. **Credentials** has its secret. Under **Access**, it is the person `service-account-` and its client ID.

```bash
curl -s "$OIDC_ISSUER/protocol/openid-connect/token" -d grant_type=client_credentials -d client_id=my-script --data-urlencode "client_secret=$SECRET"
```

The `access_token` in the reply goes where an API token would. Such tokens count for as long as Keycloak says, usually five
minutes, also after an account is blocked. They never count as administrator: for that, use the page, or an API token with that role.

## Roles

| Role | May |
|---|---|
| `monkey-viewer` | See and ask the agents that they or one of their groups have access to |
| `monkey-operator` | Also create, change, start, stop, force to stop, restart and upgrade any agent, upload and delete documents, and give access |
| `monkey-admin` | Also delete agents, upgrade all of them, set provider keys, add document stores, set webhooks, revoke anyone's tokens and read the audit log |

Someone who is blocked in Keycloak loses their session within five minutes of use. **Their API tokens
carry on until they expire, with the role and groups of the day they were made.** Revoke them on the page
or with `DELETE /api/tokens/{id}`.
