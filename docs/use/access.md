# Who may ask what

**Access** shows every group and person with the agents and datasources they may ask about, on two tabs, *Groups*
and *People*. Click one to change what it may ask: before you save, the page says what would be added and taken away. **Give access** is for a group
or person not in the list yet: it asks who, then what they may ask, and shows both before anything changes. **Undo**, after a save, puts back what was there. On an agent's own page, **Change** beside **Who can ask** has the same for that agent alone.

**Operators and administrators need an entry too.** Their role lets them run every agent: change it, upload documents, see whether files were read and give access. It does not let
them ask it, or read questions and answers.

| Someone who runs agents and has access to | Can |
|---|---|
| None of its datasources | Run it. They see the names of files, and why one could not be read, but no titles, summaries, questions or answers |
| Some of them | Also ask about those, and see their own questions |
| All of them | Also open everything on the agent's page: files, checks and what everyone asked |

An agent keeps old questions and answers when a datasource is taken out of it. So "all of them" counts the datasources that it had before, with the access
they had last. Someone who was not given one of those sees only their own questions, and **Who can ask** says so. Adding the datasource again, with access for them, changes that.

They can give themselves access, with **Give me access** on the agent or under **Access**. That is not hidden: it is in the audit log, every other administrator sees it at the top of the web page
until they choose *Seen*, and it is sent to the [webhooks](limits.md). The same happens when someone resets another person's password or two-step verification, since they could then sign in as them.
What this cannot stop is in [How agents are kept apart](../how/security.md#who-can-get-at-the-documents).

Without accounts (`--no-accounts`) there is one person, who runs the machine, and they can use everything.

After an upgrade from a version where operators and administrators could ask every agent, they have no access until someone gives it.

To see what one person may ask, and through which group, open them under **People** and choose *May ask*.

- **Groups and people are chosen from one list**, which administrators keep under [People](../deploy/sign-in.md#groups). New ones cannot be made while giving access, so a typing mistake never opens an agent to a name that someone gets later. An entry whose group or account is gone says so, and can be removed. Groups [from Microsoft](../deploy/sign-in.md#groups-from-microsoft) are in it once an administrator has chosen them, and so are the people in them, also before they first come.
- Groups are written by name: `HR`. One inside another has the outer one first: `Staff/Night shift`. A slash before or after the name is left out.
- A person is written as their user name, in small letters. Someone gets what their groups may ask, and what they may themselves.
- Everyone still needs a [role](../deploy/sign-in.md#roles) to sign in. Viewer is enough.
- **Access goes with the name.** When you rename a group or remove someone under **People**, their entries here follow. If you do that in Keycloak itself, they do not,
  and someone new with the same name would get what the other had.
