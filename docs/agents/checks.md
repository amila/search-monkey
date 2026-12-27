# Checks and health

Give the agent questions whose answers you know, and it asks them on a schedule, scores itself and
shows its health. They go in `checks.yaml`, beside `agent.yaml`. (An agent file with another name,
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
| `every` | `off` | `day`, a weekday such as `monday`, an interval such as `30m`, `6h` or `2d`, or `off`. "Run now" on the page works with any of them. |
| `at` | `"02:00"` | The time of day on this machine. Not used with an interval. |
| `healthy` | 80 | This percentage of correct answers or more is healthy. |
| `deteriorating` | 60 | This percentage or more, up to `healthy`, is deteriorating. Below it, the health is poor. |
| `tell_users` | `when_not_healthy` | `never`, `when_not_healthy` or `always`. REST answers get a `health` object, and MCP answers also a line of text. The answer itself stays the same. |
| `keep_runs` | `all` | How long checks are kept: `all`, or a time such as `365d`. The last finished check always stays. Users' questions are not affected. |
| `questions` | none | Each needs `question`, and either `expected` or `not_in_documents: true`, when the right reply is "Not found". `sources` is optional: it helps explain a wrong answer, and does not change the score. |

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
- **Check questions** lists them. Click one to edit or delete it. *When and how* has the schedule, and changes `tell_users`.
- **A question's own page** has two tabs: *How it went* in every check, and *Edit*. An answer or its result leads there too.
- **Try a change** asks the check questions with another model or prompt; see below.
- **Users' questions** has every question asked, with a search. "Add to check questions" copies one
  over; you write the expected answer, since the agent's own may be wrong.

Each answer lists what the agent did: every search with the pages it found, every page read, and when.
If the question has `sources`, it also says whether the page that holds the answer was found and
read. Checks from before this was recorded show less.

A setup has a number, which changes with the model, prompt, settings or documents. The chart marks
where that happened.

Saving from the page keeps all settings but drops your comments, and leaves the file as it was
in `checks.yaml.bak`.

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
