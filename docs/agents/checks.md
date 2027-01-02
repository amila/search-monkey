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
| `questions` | none | Each needs `question`, and either `expected` or `not_in_documents: true`, when the right reply is "Not found". `sources` is optional: it helps explain a wrong answer, and does not change the score. `origin` is optional too: `user` for a question that somebody really asked, `drafted` for one that a model wrote. `skill` is the id of the [skill](skills.md#test-a-skill) that it tests. The page sets both. |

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
- **Tune this monkey**, from *Overview* and *Monitor and improve*, looks for a better way of searching; see [below](#tuning).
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

## Tuning

The agent can look for a better way of searching its documents by itself. Open **Monitor and improve**, then **Tune this monkey**, and choose
*Start tuning*. At the end it says what it found, such as "14 → 18 of 20 right", and **nothing changes until you choose *Apply***. *Go back*
undoes it. Both count from the next question on, without a restart.

It needs at least 20 test questions, of which 10 say which pages hold the answer. Drafted questions do.

1. **It starts from the last check**, or does one if something changed since. The wrong answers are sorted by cause: page never found, found but not
   opened, or read but misunderstood.
2. **It repeats the searches of that check in other ways** and counts how often the right page is found. This takes no answers from a model.
   An agent that searches by meaning makes a call to its embedding model for each search, and one to its reranker if it has one.
3. **The best two answer the questions in full**, if they found more pages than the present way, or found them higher up.
4. **The winner has to prove itself** on the half of the questions that were held back. They play no part in choosing it, and a question
   stays on its side for good. If the winner does not get more of these right, nothing is offered.

| What it tries | Search by words | Search by meaning |
|---|---|---|
| More results for each search | 20, instead of 10 | 20 or 30 |
| Pages with only some of the words | Never, or only when no page has them all, instead of always | – |
| Size of the pieces of a page | – | Smaller (600 characters) or larger (2,400) than the usual 1,200 |

For an agent that searches by words and meaning, it tries 20 or 30 results, and the sizes of the pieces.

- **Trying sizes reads the meaning of every page twice more**, which takes time, and money with an online embedding model. It is done
  only for agents that cut pages into passages, with up to 3,000 pages.
- **The log shows what is happening**, while it runs and afterwards: each step, each way of searching with how often it finds the page, each question with
  whether the answer was right and was right before, and why something was chosen or left. It stays until the next tuning.
- **"No improvement found" is a normal result.** The page then says what most of the wrong answers have in common, and what may help with that.
- **"May be better" means that it could be chance**, by the same test as for two runs. With 10 questions held back, at least 6 must go
  from wrong to right, and none the other way, to rule that out. So 40 test questions or more make the result surer.
- **What it costs is said before you start**, going by the last check. It stops by itself once it has used twice the tokens that it should have, and *Stop* ends it after the
  question being asked. Users' questions and new files go first.
- **It is not a lasting proof.** Tuning again and again uses the same held-back questions, so each time they prove a little less. Add new test questions now and then.
- It does not change the model, the prompt, the embedding model or the way of cutting pages, and never the test questions.
- If files change while it runs, the results cannot be compared, and it ends without one.
- The answers are under **Runs**, as trials named *Tuning*. They do not count in the health.
- What was applied is in `history.db`, not in `agent.yaml`. It does not apply if you change `search.by`.

## Before relying on the score

- The agent's own model does the marking. A small one is often too strict: in one test it gave
  itself 71% where a person gave 79%. Read some of the results before you settle the thresholds.
- The same agent asked twice does not always answer the same. When two runs differ by so little that
  this could explain it, the comparison says "This could be chance". It takes at least six answers
  changing, all the same way, to rule that out (a sign test at 5%).
- With 5 questions, one answer moves the score by 20 points. Aim for 20 or more.
- With a hosted model, each question costs several calls from the same quota as users' questions.
- Anyone with the agent's token can read the expected answers on its page. With `roles`, only managers can.
