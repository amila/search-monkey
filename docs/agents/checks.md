# Checks and health

Give the agent questions whose answers you know, and it asks them on a schedule, scores itself and
shows its health.

**Why keep testing?** An agent that answers well today can answer badly next month, and nothing looks broken: a wrong answer sounds as sure as a
right one. What it depends on keeps changing:

- **Documents.** New, replaced or deleted files can hide an answer that it used to find, or contradict it.
- **The model.** Another model, or a new version from its maker, can read the same page differently.
- **Settings.** A change that helps one question can spoil others.

A falling score warns you before somebody relies on a wrong answer, and shows which questions went wrong. Once an agent
has check questions, it is tested at 02:00 on nights after something changed. Its page can change that to every night, every week or off. Choose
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
| `only_after_changes` | `true` without `every`, else `false` | `true` leaves out a check at its time if the documents, model, prompt, settings, check questions and Search Monkey itself are as in the last finished check. It cannot notice when a provider changes a model without giving it a new name. |
| `healthy` | 80 | This percentage of correct answers or more is healthy. |
| `deteriorating` | 60 | This percentage or more, up to `healthy`, is deteriorating. Below it, the health is poor. |
| `tell_users` | `when_not_healthy` | `never`, `when_not_healthy` or `always`. REST answers get a `health` object, and MCP answers also a line of text. The answer itself stays the same. |
| `keep_runs` | `all` | How long checks are kept: `all`, or a time such as `365d`. The last finished check always stays. Users' questions are not affected. |
| `questions` | none | Each needs `question`, and either `expected` or `not_in_documents: true`, when the right reply is "Not found". `sources` is optional: it helps explain a wrong answer, and does not change the score. `origin` is optional too: `user` for a question that somebody really asked, `drafted` for one that a model wrote. The page sets it. |

Put an answer such as `Yes`, `No` or `4.20` in quotes, or YAML changes it.

**On the web page**

- **Overview** shows the health, a square for each check question, the score over time, and the
  wrong answers first.
- **Runs** lists every check with its score, speed and tokens. Open one for each answer and the
  reason it was marked right or wrong, what changed since the check before, and its setup: the model,
  prompt, settings and documents it used. You can give a run a name and a note.
- **Compare runs**, on the Runs view, puts two beside each other: which answers went from right to
  wrong or back, what was different, down to the words of the prompt, and the speed and tokens. Only
  questions in both, with the same expected answer, count.
- **Check questions** lists them. Click one to edit or delete it. *When and how* changes the schedule and `tell_users`.
- **A question's own page** has two tabs: *How it went* in every check, and *Edit*. An answer or its result leads there too.
- **Draft questions**, from *Check questions*, has the model write them for you; see below.
- **Try a change** asks the check questions with another model or prompt; see below.
- **Users' questions** has every question asked, with a search. "Add to check questions" copies one
  over; you write the expected answer, since the agent's own may be wrong.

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

Writing check questions is the slow part, so the agent's model can draft them. Open **Check questions**, then **Draft questions**, and
choose how many. Each draft is shown beside its page, with the words that prove the answer marked:

- **Good** makes it a check question.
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
  many of your check questions are from users, so prefer those when you have them.

**How a check runs**

- One question at a time, and only while no user is waiting for an answer and no file is being read.
  A very busy agent can delay a check.
- A check missed because the agent was off runs once after the next start.
- A question that fails, such as when the model does not respond, is asked once more, then counts as
  wrong. If three in a row fail, or all of them, the check did not finish and the health stays as it was.
- Check questions do not appear among the users' questions.

**Trying a change**

A trial asks the check questions with another model, another `meta_prompt`, or both, and leaves the live
agent as it is. Trials are marked as such under Runs, and do not count in the health, the score chart, a
question's own page or the schedule. Open a finished one to compare it with the last check of the live
agent and to copy the lines for `agent.yaml`. The page never edits that file.

- The provider and all other settings stay those of the agent.
- The live agent's model marks the answers, so both are judged alike.
- Users' questions go first, as with any check. A trial can be stopped; the question being asked is finished.
- A trial costs what a check costs. With Ollama the model must be installed already, and two models taking
  turns on one machine slow down answers to users.
- Anyone who may edit the check questions (`page_edits`) may start one.

**Before relying on the score**

- The agent's own model does the marking. A small one is often too strict: in one test it gave
  itself 71% where a person gave 79%. Read some of the results before you settle the thresholds.
- The same agent asked twice does not always answer the same. When two runs differ by so little that
  this could explain it, the comparison says "This could be chance". It takes at least six answers
  changing, all the same way, to rule that out (a sign test at 5%).
- With 5 questions, one answer moves the score by 20 points. Aim for 20 or more.
- With a hosted model, each question costs several calls from the same quota as users' questions.
- Anyone with the agent's token can read the expected answers on its page. With `roles`, only managers can.
