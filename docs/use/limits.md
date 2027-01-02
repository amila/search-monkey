# Limits, alerts and earlier settings

- **Tokens in a day**, in an agent's settings, is the most that its model may read and write. After that it cannot
  ask its model until 00:00 UTC. A call that is under way is finished, so a day can end a little above it.
- **Alerts** (administrators) sends a message to a webhook when an agent fails, does not respond or drops in health, when an agent finds or applies an [improvement](../agents/checks.md#improving), when the groups of your company cannot be read or its client secret ends soon,
  and when it is well again. Slack, Mattermost and Discord addresses work as they are. There are at most 12 an
  hour for each agent, with its name and what happened, and nothing from documents or questions.
  It also says when someone who runs agents [gives themselves access](access.md), or resets another person's password or two-step verification. There is no limit on these.
  And it says when a [connector](connectors.md#when-something-goes-wrong) needs a look, and when it is well again.
- **History and logs** on an agent's page shows each earlier version of an agent's settings and what it changed. *Bring back* makes a new version
  with those settings. Who may ask stays as it is now.
