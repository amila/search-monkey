# Who may ask what

**Access** shows every group and person with the agents and datasources they may ask about, and changes them. An agent's
own *Access* tab has the same for that agent alone. Operators and administrators can use every agent, so they need no entry.

- Groups are written with their path, as Keycloak gives them: `/HR`, or `/Staff/Night shift`. Groups and people that have
  signed in are offered as you type.
- A person is written as the user name in Keycloak, in small letters. Someone gets what their groups may ask, and what they may themselves.
- Everyone still needs a role to sign in; `monkey-viewer` is enough.
- **Access for a person goes with the user name.** Leave *Edit username* off in Keycloak (**Realm settings → Login**), or someone
  could take the name of another. When someone leaves, remove their entry too, since a new user might get the same name.
