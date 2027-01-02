# Skills

A skill is a short how-to that an agent follows when a question fits: when to use it, and the steps. For example, *Work out leave for part-time staff*: find the full leave,
find the rule for part-time staff, work out the share, and show the sum. Skills are in **What it knows**, on the agent's own page, together with
[Monkey's Notes](notes.md). Notes are facts about the subject. Skills say how to do something.

## Where skills come from

- **A good answer.** Someone who marks their answer as right can choose **Suggest as a skill**. The agent's model then writes down how it was done.
- **A wrong answer.** If the person [says what it should have been](feedback.md), the model may draft a skill that would have led there.
- **You.** Choose **Teach it a skill**, and write the steps as you would for a new colleague.

A draft comes about a minute later, when the agent has nothing else to do. It takes one call to the agent's own model. With 10 drafts waiting, the others wait their turn.
If the model could not write a skill that someone suggested, you can write it yourself from the question, or dismiss it.

## Review a draft

**What it knows** shows how many drafts wait. **Review** has the draft, with the question and the answer that it came from. Change what you like, check that it holds nothing private, and **Approve**.
**No draft is used before someone approves it**, unless you chose [**Improve by itself**](checks.md#improving), which uses a skill once the test questions prove it. The skill then says who did, and who changed it last. **Dismiss** one that is wrong.

## Who can do what

| | Who |
|---|---|
| Suggest a skill | Anyone who may ask the agent, from their own answers |
| See the list and the drafts, approve, write, change, delete, test | Those who run the agent and may ask about all its documents |
| Get help from a skill | Those who may ask about **all** the datasources that were read for the answer it came from. For one you write, those that you choose |

- This is looked at for each question, also those from Claude Code and other tools. The model of someone who may not use a skill never gets it, and they never see its name.
- A skill from a follow-up question also counts what was read for the questions before it. If nothing was read, it is only for those who may use everything.
- The question and the answer are not kept in the skill. It remembers which question it came from, for its test.
- While one of its datasources is not in the agent, a skill is not used.

An answer says which skill it followed, if the model says so.

## Test a skill

After you approve or write a skill, the page offers to test it. You can also do it later: choose **Draft test questions** under the skill, or open it.

1. **The agent drafts questions** that the skill is for, each with the answer that the documents give. If the skill came from an answer, that question comes first, with what somebody said was
   right. It reads only the documents that the skill is about.
2. **You decide on each**, beside its page: *Good*, *Fix* or *Drop*, as with [other drafts](checks.md). Do the sum yourself if there is one. You can also add your own.
3. **They are asked with the other test questions**, on the [same schedule](checks.md), and count in the health. A changed skill counts as a change. *Run now* asks them all at once.

Results say which skill a question tests, whether the answer was right, and whether the agent said that it followed the skill. A run has **Skills tested**, with the score of each. The list of skills and the page of
a skill show the last score, and **Overview** has all of them. If a skill is often not followed, say more clearly when to use it. If it is followed and the answers are wrong, look at its steps.

With a handful of questions, one answer changes the score a lot. Questions stay when you delete their skill, and then test the agent like any other.

## See whether they help

The score of a skill does not say whether the agent would have been right without it. This does.
**Test skills and notes** works as for [notes](notes.md#see-whether-they-help), and covers both at once. If more answers are not right with them, the agent stops using both. **Use skills and notes when answering**
turns them on again.

## What they cannot do

- **Run anything.** A skill is text. It gives the agent no program, document or [add-on](../use/add-ons.md) that it did not have. Steps that ask for more do nothing.
- **Be a source.** The agent still reads the pages each time, and cites them.
- **Be many or long.** There can be 30, and together they get an eighth of what the model can take in at once. One that does not fit says so, and is not used.

With `ingest.summaries: false` in [the settings](settings.md) the agent drafts no skills, and nobody can suggest one. You can still write your own.
