# Add-ons

An add-on lets an agent look something up in another service while it answers, such as a task in Jira or a page in Notion. The agent still searches its documents first.
In technical words, an add-on is an MCP server that the company behind the service runs. Nothing has to be installed.

## Turn one on

For administrators:

1. Open **Add-ons** in the menu, and press *Turn on* on one.
2. Read what it may see and what leaves Search Monkey. Some ask you to sign in on their own page, and some want a key.
3. It is on. Its page shows what agents may look up there.

Then choose it in an agent: open the agent, press *Change* beside **Add-ons**, and tick it. This counts from the next question on, without a restart. An agent made by an
earlier version of Search Monkey needs *Upgrade* first.

An answer names the add-on it used, and *What the monkey did* shows what was asked there. An agent that cites an add-on which gave it nothing is asked to correct its answer.

## Before you choose one

- **There is one account for everyone.** All who may ask the agent can get answers from everything that the account or key sees. Sign in with an account that sees only what they may see.
  The [access to single datasources](access.md) does not apply to add-ons.
- **Words leave Search Monkey.** What the agent searches for goes to the service, and can come from the question or from a document. Use no add-on with an agent whose documents must not leave.
- **Agents only look things up.** What a service says changes something there cannot be ticked. If it does not say, that is off until an administrator ticks it. We rely on what the service says of itself,
  so where you can, use an account or key that may only read.
- **What is new stays off.** *Look for new ones* on the add-on's page asks the service what it offers now.

Turning an add-on off stops all agents from using it at once, and deletes its key or sign-in.

## Which there are

The list comes with Search Monkey. It was chosen from the [catalog of ToolHive](https://github.com/stacklok/toolhive-catalog), which has servers that the companies themselves run.
Most have not been tried with a real account yet, and the page says so for those.

- Services that let in only programs they know are missing, among them Slack and HubSpot.
- Add-ons that open any web page are missing too, since a document could make an agent send text to a stranger's page.
- You cannot add one by its address yet.

## When something goes wrong

| What you see | What to do |
|---|---|
| *Services that need an account there can only be turned on when Search Monkey has an address that begins with https* | Give Search Monkey [a name with https](../deploy/docker.md). Services send the browser back to no other address, except on your own computer |
| *no longer accepts the sign-in*, or *did not accept the key* | On the add-on's page, press *Sign in again* or *Enter another key* |
| *lets in only programs that it knows* | The service has to let Search Monkey in first. There is no way around it yet |
| The agent never uses it | Ask about something that only the service knows. A small model may not think of it, or has room for only some of what an add-on offers. Untick what you do not need |

Automatic checks and jobs use the documents alone.
