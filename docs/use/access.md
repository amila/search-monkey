# Who may ask what

**Access** shows every group and person with the agents and datasources they may ask about, and changes them. An agent's
own *Access* tab has the same for that agent alone. Operators and administrators can use every agent, so they need no entry.

- Groups are written with their path: `/HR`, or `/Staff/Night shift`. Groups and people that have an account are offered as you type.
- A person is written as their user name, in small letters. Someone gets what their groups may ask, and what they may themselves.
- Everyone still needs a [role](../deploy/sign-in.md#roles) to sign in. Viewer is enough.
- **Access goes with the name.** When you rename a group or remove someone under **People**, their entries here follow. If you do that in Keycloak itself, they do not,
  and someone new with the same name would get what the other had.
