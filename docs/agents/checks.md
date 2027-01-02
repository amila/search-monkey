# Monitor and improve

Give the agent questions whose answers you know, and it asks them on a schedule, scores itself and
shows its health.

**Why keep testing?** An agent that answers well today can answer badly next month, and nothing looks broken: a wrong answer sounds as sure as a
right one. What it depends on keeps changing:

- **Documents.** New, replaced or deleted files can hide an answer that it used to find, or contradict it.
- **The model.** Another model, or a new version from its maker, can read the same page differently.
- **Settings.** A change that helps one question can spoil others.

A falling score warns you before somebody relies on a wrong answer, and shows which questions went wrong. Once an agent
has test questions, it is tested at 02:00 on nights after something changed. Its page can change that to every night, every week or off. Choose
*Run now* when you cannot wait. An agent whose `checks.yaml` says `every: off` stays off.

The questions and the schedule are in `checks.yaml`, beside `agent.yaml`. (An agent file with another name,
`hr.yaml`, uses `hr.checks.yaml`.) **Changes apply without a restart.**

```yaml
every: day
at: "02:00"
healthy: 80
deteriorating: 60
tell_users: when_not_healthy
keep_runs: all

questions:
  - question: How many days of annual leave do staff get?
    expected: 23 days
    sources: [{path: documents/leave.pdf, pages: [1]}]
  - question: What is the dental allowance?
    not_in_documents: true
```

| Setting | Default | What it does |
|---|---|---|
| `every` | `day` | `day`, a weekday such as `monday`, an interval such as `30m`, `6h` or `2d`, or `off`. "Run now" on the page works with any of them. |
| `at` | `"02:00"` | The time of day on this machine. Not used with an interval. |
| `only_after_changes` | `true` without `every`, else `false` | `true` leaves out a check at its time if the documents, model, prompt, settings, test questions and Search Monkey itself are as in the last finished check. It cannot notice when a provider changes a model without giving it a new name. |
| `healthy` | 80 | This percentage of correct answers or more is healthy. |
| `deteriorating` | 60 | This percentage or more, up to `healthy`, is deteriorating. Below it, the health is poor. |
| `tell_users` | `when_not_healthy` | `never`, `when_not_healthy` or `always`. REST answers get a `health` object, and MCP answers also a line of text. The answer itself stays the same. |
| `keep_runs` | `all` | How long checks are kept: `all`, or a time such as `365d`. The last finished check always stays. Users' questions are not affected. |
| `questions` | none | Each needs `question`, and either `expected` or `not_in_documents: true`, when the right reply is "Not found". `sources` is optional: it helps explain a wrong answer, and does not change the score. `origin` is optional too: `user` for a question that somebody really asked, `drafted` for one that a model wrote, `agent` for one that the agent [added by itself](#improving). `skill` is the id of the [skill](skills.md#test-a-skill) that it tests. The page sets both. Earlier versions refuse a file with `agent` or `skill`. |

Put an answer such as `Yes`, `No` or `4.20` in quotes, or YAML changes it.

**On the web page**

- **Overview** shows the health, a square for each test question, the score over time, and the
  wrong answers first.
- **Runs** lists every check with its score, speed and tokens. Open one for each answer and the
  reason it was marked right or wrong, what changed since the check before, and its setup: the model,
  prompt, settings and documents it used. You can give a run a name and a note.
- **Compare runs**, on the Runs view, puts two beside each other: which answers went from right to
  wrong or back, what was different, down to the words of the prompt, and the speed and tokens. Only
  questions in both, with the same expected answer, count.
- **Monitor and improve** lists them. Click one to edit or delete it. *When and how* changes the schedule and `tell_users`.
- **A question's own page** has two tabs: *How it went* in every check, and *Edit*. An answer or its result leads there too.
- **Draft questions**, from *Monitor and improve*, has the model write them for you; see below.
- **Try a change** asks the test questions with another model or prompt; see below.
- **Improvements**, in *Monitor and improve*, has the agent look for ways to do better; see [below](#improving).
- **Users' questions** has every question asked, with a search, and those whose answer someone [marked as wrong](feedback.md). "Add to test questions" copies one
  over; you write the expected answer, since the agent's own may be wrong. Follow-up
  questions have no such button, because test questions are asked alone.

Each answer lists what the agent did: every search with the pages it found, every page read, and when.
If the question has `sources`, it also says whether the page that holds the answer was found and
read. Checks from before this was recorded show less.

A run also says for how many questions searching found a page that holds the answer, and how often as the first result. This counts only
questions with `sources`, and needs no opinion of a model.

A setup has a number, which changes with the model, prompt, settings or documents. The chart marks
where that happened.

Saving from the page keeps all settings but drops your comments, and leaves the file as it was
in `checks.yaml.bak`.

**Drafting questions**

Writing test questions is the slow part, so the agent's model can draft them. Open **Monitor and improve**, then **Draft questions**, and
choose how many. Each draft is shown beside its page, with the words that prove the answer marked:

- **Good** makes it a test question.
- **Fix** lets you correct the question, the answer or the pages first.
- **Drop** throws it away. It is not offered again.

You can decide while more are being written. Drafts stay until you decide, also after a restart.

- **What users asked comes first**, for up to half of the drafts. The expected answer is taken from the pages that the agent cited, and what it
  answered then is shown too.
- **The rest comes from pages picked by chance**, from each document in turn. About one in ten compares two
  documents. About one in five has no answer: it asks about a time 15 years before what a page is about, to see whether the agent gives the figure of
  another year instead of saying that it is not there. Where neither works, a question about one page takes its place.
- **A draft is only shown if it holds up.** The words it quotes must be on the page, and the model must give the same answer again
  without being told the first one. That does not make it right, so look at the marked words before you choose *Good*.
- **A question without an answer needs the most care.** It is shown beside the pages that come closest, but the answer may be on another.
- An agent that searches by meaning looks for related pages by meaning here too, which costs a few calls to its embedding model.
- Users' questions, new files and checks go first. With a hosted model, a draft costs about four calls from its quota.
- Drafted questions tend to use the words of the documents, which makes them easier to search for than what people really ask. The page shows how
  many of your test questions are from users, so prefer those when you have them.

**Testing skills**

A question can test one of the agent's [skills](skills.md#test-a-skill). The results are then marked with it, and a run shows how each skill did.

**How a check runs**

- One question at a time, and only while no user is waiting for an answer and no file is being read.
  A very busy agent can delay a check.
- A check missed because the agent was off runs once after the next start.
- A question that fails, such as when the model does not respond, is asked once more, then counts as
  wrong. If three in a row fail, or all of them, the check did not finish and the health stays as it was.
- Test questions do not appear among the users' questions.

**Trying a change**

A trial asks the test questions with another model, another `meta_prompt`, or both, and leaves the live
agent as it is. Trials are marked as such under Runs, and do not count in the health, the score chart, a
question's own page or the schedule. Open a finished one to compare it with the last check of the live
agent and to copy the lines for `agent.yaml`. The page never edits that file.

- The provider and all other settings stay those of the agent. With the control plane, the model must be in the list of the provider, under **Model providers**.
- The live agent's model marks the answers, so both are judged alike.
- Users' questions go first, as with any check. A trial can be stopped; the question being asked is finished.
- A trial costs what a check costs. With Ollama the model must be installed already, and two models taking
  turns on one machine slow down answers to users.
- Anyone who may edit the test questions (`page_edits`) may start one.

## Improving

The agent can look for ways to do better and prove them on your test questions. Open **Monitor and improve**, then **Improvements**. There are three steps, and each
needs the one before:

1. **Questions.** Approve at least 20, so that it is known what a right answer is. The agent can draft them, as above.
2. **Measure.** All questions are asked once. Without this, nobody can tell whether a change helped. The first score stays on the page, with why answers were wrong.
   A check that the schedule made counts too.
3. **Improve.** Choose what the agent may do, or **Look for improvements now**.

| Choice | What happens |
|---|---|
| **Off** | It looks only when someone presses the button. This is how every agent begins. |
| **Ask me first** | It looks at night. What it finds waits under **Waits for you**, and nothing changes before you choose **Apply**. |
| **Improve by itself** | What is proven is used at once, and **nobody reads the new skills and questions first**. What could be chance still waits for you. |

**When it looks.** Once a night, after the check on the schedule, and only if there is a reason: an answer was marked as wrong, the score fell, or documents, the model or the test
questions changed. Users' questions and new files go first. The page says what a look may take at most, and it ends when it takes much more.

**What it may change, and what counts as proof**

| Change | It is offered or used only if |
|---|---|
| How it [searches](#tuning) | More of the questions that were held back are right. To be used by itself, this must be more than chance explains |
| A new [skill](skills.md), from a draft that waits or from a test question that went wrong | All test questions are asked with it twice. Some get better both times, none gets worse both times, and there are never fewer right answers than before |
| New test questions, up to five in a look, when there are new documents or the present ones are used up | With *Ask me first*, you read each beside its page. By itself, the quoted words must be on the page and the model must give the same answer twice |

Documents, the model, the prompt and who may ask are never changed.

- **The proof of a skill is weaker** than that of a way of searching: it was made from one of the questions. The page says so.
- **Questions that the agent added by itself count apart** (`origin: agent`), up to 60 of them. The page shows both scores. A way of searching that makes more of the questions that people approved go wrong
  is never used, whatever it does for the others. Saving such a question on its page makes it one of yours.
- **It is looked at again.** The next look compares the score with the one before the change. If more answers went wrong and the agent had applied it by itself, it goes back and does not try the same
  again until documents or the model change. A change that a person applied stays, and the page shows how it did.
- **Go back** undoes any change that is in use. For ways of searching, this is the last one.
- **A question held back can prove five changes.** After that it is used for practice, and new ones take its place. If there are too few, the page asks for more.
- **What is missing** lists what people asked in the last 90 days that the agent found no answer to, grouped by the model. Add a document, then choose **Dealt with**.
- **History** has everything that was tried, also what failed. Open one for its reason, the exact change, every question before and after, the tokens and time, who decided, and the
  whole log. It is kept as long as the checks (`keep_runs`).
- [Alerts](../use/limits.md) tell people when something waits, was applied or was taken back, at most once a night for each agent.
- Only those who run the agent and may ask about all its documents see this page.

### Tuning

This is how it looks for a better way of searching. It needs at least 20 test questions, of which 10 say which pages hold the answer. Drafted questions do.

1. **It starts from the last check**, or does one if something changed since. The wrong answers are sorted by cause: page never found, found but not
   opened, or read but misunderstood.
2. **It repeats the searches of that check in other ways** and counts how often the right page is found. This takes no answers from a model.
   An agent that searches by meaning makes a call to its embedding model for each search, and one to its reranker if it has one.
3. **The best two answer the questions in full**, if they found more pages than the present way, or found them higher up.
4. **The winner has to prove itself** on the half of the questions that were held back. They play no part in choosing it. If the winner does not get more of these right, nothing is offered.

| What it tries | Search by words | Search by meaning |
|---|---|---|
| More results for each search | 20, instead of 10 | 20 or 30 |
| Pages with only some of the words | Never, or only when no page has them all, instead of always | – |
| Size of the pieces of a page | – | Smaller (600 characters) or larger (2,400) than the usual 1,200 |

For an agent that searches by words and meaning, it tries 20 or 30 results, and the sizes of the pieces.

- **Trying sizes reads the meaning of every page twice more**, which takes time, and money with an online embedding model. It is done
  only for agents that cut pages into passages, with up to 3,000 pages.
- **The log shows what is happening**, while it runs and afterwards: each step, each way of searching with how often it finds the page, each question with
  whether the answer was right and was right before, and why something was chosen or left.
- **"No improvement found" is a normal result.** The page then says what most of the wrong answers have in common, and what may help with that.
- **"May be better" means that it could be chance**, by the same test as for two runs. With 10 questions held back, at least 6 must go
  from wrong to right, and none the other way, to rule that out. So 40 test questions or more make the result surer.
- **It stops by itself** once it has used twice the tokens that it should have, and *Stop* ends it after the question being asked.
- If files change while it runs, the results cannot be compared, and it ends without one.
- The answers are under **Runs**, as trials named *Tuning*. They do not count in the health.
- What was applied is in `history.db`, not in `agent.yaml`. It does not apply if you change `search.by`.

