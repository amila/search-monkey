# Monkey's Notes

Monkey's Notes are in **What it knows**, on the agent's own page, beside its [skills](skills.md). They are the memory of an agent, and its understanding of the subject. It writes them itself, as short notes: which words its documents use for what people say, the names and periods in them, and which document covers what.
For example: *People say "holiday"; the handbook says "annual leave".* They go with every question, so it understands questions better and searches with the right words
sooner.

## What it learns from

- **What you say it is for**: the box *What should it know about?* when you make a monkey, or `description` in [`agent.yaml`](settings.md#the-agent). One sentence helps, with who asks and about what.
- **Its documents.** It writes the notes once it has learned them, and again when documents change or you say something else about its purpose. That takes one call to its own model for
  each datasource. With `ingest.summaries: false` it writes none, and you can still add your own.
- **What people ask, if you agree.** See below.

## Suggestions from questions

People often use other words than the documents. If a question took the agent a detour, such as a search that found nothing, it may suggest a note that would have helped. You see each suggestion
under **Waiting for you**, which shows only when something waits, with the question and the page that had the answer. The number beside **What it knows** in the menu says how many wait, skills included.

- **Nothing is used before someone approves it.** Everyone who may see this page can, and the note then says who did. Approve it as it is, or **Edit** it first.
- **Dismiss** one that is wrong. It is not suggested again.
- **Check that it holds nothing private**, since a note helps with the questions of everyone who may ask about these documents.

An answer that the person who asked [marks as wrong](feedback.md) is looked at too, even if it is the only one. The agent looks after three or more questions with a detour, when it has nothing else to do. That takes one call to its own model for each datasource they are about. It
leaves out questions without an answer, and those answered from more than one datasource. With 10 suggestions waiting it makes no more. It also makes none while the notes are
turned off, or with `ingest.summaries: false`.

## Read and change them

**What it knows**, under **Facts about the subject**, has all of them, each with the page that it is from.

- **Edit** one that is wrong. It is yours from then on, and never overwritten.
- **Delete** one that does not help. The agent is told not to write it again.
- **Add a note** with what only people know, such as "The big client is Acme". A note can have 300 characters.

Only those who run the agent and may ask about all its documents see this page. Notes are kept with the [checks and questions](../reference/agent-api.md) in `history.db`, so
they are in every backup.

## See whether they help

**Test skills and notes** asks all [test questions](checks.md) without the notes and [skills](skills.md) and with them, and shows how many were right. It needs 20 test questions or more. An answer from
the last check is used again if nothing changed since. If they do not give more right answers, the agent stops using both. **Use skills and notes when answering** turns them on or off yourself.

The log below it shows each question as it is asked, with whether the answer was right, and was right without them. It stays until the next test.

Until you test them, they are used.

## What they cannot do

- **They are not a source.** The agent still has to read a page before it can cite it. If a page says otherwise, the page is right.
- **They tell nobody more than they may know.** The notes on a datasource are written from its documents alone, and a question goes only with the notes of the datasources that its
  asker may use. What you write yourself goes to everyone who may ask about the datasource you choose for it.
- **They stay short**: up to 15 for each datasource, and no more than an eighth of what the model can take in at once. If there is not room for all, yours come first.
