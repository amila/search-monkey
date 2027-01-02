# Accounts and sign-in

Search Monkey has accounts from the start. `./monkey up` brings [Keycloak](https://www.keycloak.org), which keeps accounts and signs people in, and
administrators look after people on the page **People**. Nobody has to open Keycloak for that.

## The first account

1. Run `./monkey sign-in`, and open the link that it prints. It signs you in once, as an administrator.
2. Under **People**, add yourself as an administrator. Copy the temporary password.
3. Sign out, and sign in with your new account. Choose your own password there.

`./monkey sign-in` goes on working for whoever runs the machine, so nobody is locked out for good.

## People

| To | Do |
|---|---|
| Let someone in | **Add someone**, with a role and groups. Give them the temporary password in a safe way; it is shown once |
| Change what they may do | Click them in the list, and choose another role or other groups. It counts at their next request, and **Undo** takes it back |
| See what they may ask | Their tab *May ask*, which also says through which group |
| Help with a lost password or phone | On their tab *Account*: **New password**, or **Reset** beside two-step verification |
| Keep someone out | **Block**, on the same tab. It ends their sessions and revokes their API tokens at once. Unblocking does not bring the tokens back. Blocking someone in Keycloak itself does the same within five minutes |
| Delete an account | **Remove**, on the same tab. Their personal access goes too, so that someone new with the same name does not get it |

You cannot change, block or remove yourself. That takes another administrator.

A user name cannot be changed, because access goes with it. The tab *Without an account* lists names that have access or tokens but no account.

People change their password, and set up two-step verification, at `/keycloak/realms/search-monkey/account/` of your address. Passwords have
at least 12 characters. Everyone is signed out after two hours without use, and after eight in any case.

## Groups

A group is a set of people, such as a team, that gets access all at once. All groups are on the tab *Groups* of **People**, and [access](../use/access.md) can only be given to those.

| To | Do |
|---|---|
| Add a group | **Add a group**, and give it a name. Its page opens |
| Add or take out people | Click the group, tick who belongs to it, and **Save**. It counts at their next request, and **Undo** takes it back. A person's own page has the same, for all their groups |
| See or change what it may ask | Its tab *May ask* |
| Rename or delete it | Its tab *Rename or delete*. Access follows a new name. Deleting a group takes its access away |

You cannot add yourself to a group, or take yourself out.

**If your company keeps its groups at Microsoft**, choose there which ones to use here, under [Company sign-in](#groups-from-microsoft). They are marked in the list. Microsoft then
decides who is in them, so nobody can be added here.

## Roles

| Role | May |
|---|---|
| Viewer | See and ask the agents that they or one of their groups [have access to](../use/access.md) |
| Operator | Also create, change, start, stop, force to stop, restart and upgrade any agent, upload and delete documents, and give access. Asking an agent takes [access](../use/access.md), as for anyone |
| Administrator | Also manage people, delete agents, upgrade all of them, set provider keys, add document stores, set webhooks, revoke anyone's tokens and read the audit log |

Keycloak calls them `monkey-viewer`, `monkey-operator` and `monkey-admin`.

## Microsoft, Google and others

People can sign in with an account that they have already. This is optional, and accounts with a password go on working beside it. Under
**Company sign-in**, which only administrators see, choose **Connect a service** and the kind. The next step shows a
*return address*, which the other service needs. It must be `https`, unless you only try this on your own machine.

=== "Microsoft Entra ID"

    The form leads through these steps at Microsoft, and tries the connection before it goes on.

    1. In the Entra admin center, under **App registrations**, make a new one for this organisation only. Add the return address as a redirect URI of
       the kind *Web*.
    2. Copy the *Directory (tenant) ID* and the *Application (client) ID* into the form.
    3. Under **Certificates & secrets**, make a client secret, and copy its *Value*. If you say when it ends, administrators are reminded 30 days before: nobody can sign in this way after that.
    4. To use your company's groups: under **API permissions**, add `GroupMember.Read.All` and `User.ReadBasic.All` of Microsoft Graph as *application* permissions, and
       press **Grant admin consent**. That takes a Global Administrator or a Privileged Role Administrator.
    5. In the form, tick the [groups to use here](#groups-from-microsoft), and turn it on. Then try it in a private window: a wrong return address shows only there.

=== "Google"

    1. In the Google Cloud console, make an OAuth client of the kind *Web application*, with the return address as an authorized redirect URI.
    2. Copy its ID and secret into the form, and name your domain, such as `example.com`.

    Google does not say which groups someone is in, so give those under **People**.

=== "Another, with OpenID Connect"

    Okta, Auth0, another Keycloak and most others. Make a confidential client there for the authorization code flow, with the return address.
    The issuer is the address before `/.well-known/openid-configuration`.

    User names from there begin with the name that you give the service: `ana` becomes `company.ana`. Otherwise someone there could
    choose the name of someone here.

### Groups from Microsoft

Tick the groups that you will give agents to. Only those can be chosen under **Access**, and the page **People** shows who is in them, also before someone comes for the first time.

- **Microsoft decides who is in them**, also through groups inside them. Search Monkey looks when someone signs in, and every 15 minutes for everyone. **Check now** does it at once.
- **Everyone in these groups may come in**, as viewers, unless you take that tick away. Whoever leaves the last of them can no longer come in, and loses their API tokens. A role that you gave someone yourself stays.
- If a group here has the name already, the new one is called `Finance (Microsoft)`. The one from here, its people and its access stay apart.
- If Microsoft cannot be reached, the last known groups count for 24 hours. After that they are empty until it answers. Administrators see it on every page, and it is sent to the [webhooks](../use/limits.md).
- Taking a group off the list deletes it here, with its access. Nothing changes at Microsoft.
- Groups whose members Microsoft hides cannot be chosen. A guest from another company comes in like anyone else, but is not on the list of people before.
- Someone who first comes from [Claude Code or another AI tool](#sign-in-from-tools-and-scripts), before they ever opened the web page, can have to wait up to 15 minutes until they are let in.

**Turn off** keeps accounts, groups and access, but signs out everyone who came in that way and revokes their API tokens. **Remove** also takes them out of the groups.

With the permissions above, Search Monkey can read the names of all groups and people at your company and who is in which group. It cannot read mail or files, or change anything.
It cannot see who is blocked at Microsoft either: they get no further than their present session, and out at once if you block them here too.

If you connected Microsoft in an earlier version, it goes on as it was, with groups by their object ID. To choose them by name instead, open it, tick *Also use the groups of your company*, and type in the client secret once more.

### For every service

Without those groups, *New people begin as* decides what happens at someone's first sign-in. As a viewer, they come in, but see only what their groups may ask. Without
a role, they are told to ask an administrator, and are in the list for you.

- Groups that you connect by hand are looked at again at each sign-in. Someone who left a group there leaves it here.
- Someone blocked *there* can go on here until their session ends, after eight hours at most. To end it at once, block them here too.
- An account is never joined with another because the email address is the same. If the name is taken, the person must know the password of
  that account.

SAML, LDAP and more than this form offers can be set up in [Keycloak itself](#keycloak-itself).

## Sign-in from tools and scripts

API tokens, from the page **Connect AI tools**, work for both. These ways have the advantage that nobody copies a token.

**Claude Code and other AI tools** open a browser, where each person signs in as themselves. Run the command *Claude Code, signing in* from an
agent's page, under **Connect**, and then `claude mcp login` with the agent's name. If your address has a certificate that you made yourself, start Claude Code
with `NODE_EXTRA_CA_CERTS=/path/to/the.crt`, since it does not use those that the system trusts.

**A script** can have an ID and a secret, and get a token for five minutes at a time:

1. Open [Keycloak itself](#keycloak-itself), and choose the realm `search-monkey`.
2. **Clients → Import client**: choose [keycloak-script-client.json](https://github.com/amila/search-monkey/blob/main/deploy/keycloak-script-client.json), give it a *Client ID* of its own, and save.
3. On its **Service accounts roles** tab, assign the realm role `monkey-viewer`, or `monkey-operator` if it manages agents. To ask them, it needs access too, by its user name.
4. **Credentials** has its secret. Under **Access**, it is the person `service-account-` and its client ID.

```bash
curl -s "$ADDRESS/keycloak/realms/search-monkey/protocol/openid-connect/token" -d grant_type=client_credentials -d client_id=my-script --data-urlencode "client_secret=$SECRET"
```

The `access_token` in the reply goes where an API token would. Such tokens never count as administrator.

## Keycloak itself

For rare settings, this opens its admin console on your computer alone, and says where the password is:

```bash
./monkey keycloak
```

Search Monkey's accounts are in the realm `search-monkey`. Leave its clients `search-monkey` and `search-monkey-tools`, the three roles and
*Edit username* as they are. Renaming or deleting someone there does not change **Access** here, so do that under **People**.

## Without accounts

Keycloak and its database need about 850 MB of memory, and may use up to 2 GB. If you use Search Monkey alone, you can leave them out:

```bash
./monkey up --no-accounts
```

Links from `./monkey sign-in` and API tokens are then the only ways in. `./monkey up --accounts` adds them, with the accounts that were there before.

## From an earlier version with another sign-in service

Earlier versions used a Keycloak elsewhere, such as Cloud-IAM. `./monkey up` now asks before it changes to accounts of its own.

1. [Make a backup](maintenance.md#backups), then get the new version and run `./monkey up`.
2. Sign in with `./monkey sign-in`. Under **People**, **Without an account** lists the groups and people that have access or API tokens.
3. Add the groups first, then the people, **with the same user names**. They get what they had: access and API tokens go with the name.
4. Everyone gets a new password from you. Passwords do not come along.

If your people have accounts at a company service, connect it as above instead. Names must then match what it gives. For another service than Microsoft
or Google they begin with its name, so give access again.
