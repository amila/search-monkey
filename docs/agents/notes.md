# Notes on its subject

An agent writes itself short notes on its subject: which words its documents use for what people say, the names and periods in them, and which document covers what.
For example: *People say "holiday"; the handbook says "annual leave".* They go with every question, so it understands questions better and searches with the right words
sooner.

## What it learns from

- **What you say it is for**: the box *What should it know about?* when you make a monkey, or `description` in [`agent.yaml`](settings.md#the-agent). One sentence helps, with who asks and about what.
- **Its documents.** It writes the notes once it has learned them, and again when documents change or you say something else about its purpose. That takes one call to its own model for
  each datasource. With `ingest.summaries: false` it writes none, and you can still add your own.

It does not learn from the questions that people ask.

## Read and change them

**Subject notes**, on the agent's own page, has all of them, each with the page that it is from.

- **Edit** one that is wrong. It is yours from then on, and never overwritten.
- **Delete** one that does not help. The agent is told not to write it again.
- **Add a note** with what only people know, such as "The big client is Acme". A note can have 300 characters.

Only those who run the agent and may ask about all its documents see this page. Notes are kept with the [checks and questions](../reference/agent-api.md) in `history.db`, so
they are in every backup.

## See whether they help

**Test the notes** asks all [check questions](checks.md) without the notes and with them, and shows how many were right. It needs 20 check questions or more. An answer from
the last check is used again if nothing changed since. If the notes do not give more right answers, the agent stops using them. **Use the notes when answering** turns them on or off yourself.

The log below it shows each question as it is asked, with whether the answer was right, and was right without the notes. It stays until the next test.

Until you test them, they are used.

## What they cannot do

- **They are not a source.** The agent still has to read a page before it can cite it. If a page says otherwise, the page is right.
- **They tell nobody more than they may know.** The notes on a datasource are written from its documents alone, and a question goes only with the notes of the datasources that its
  asker may use. What you write yourself goes to everyone who may ask about the datasource you choose for it.
- **They stay short**: up to 15 for each datasource, and no more than an eighth of what the model can take in at once. If there is not room for all, yours come first.
