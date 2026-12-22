# Keyword expansion and Gemini results (2026-12-22)

This follows the baseline in [METHODOLOGY.md](METHODOLOGY.md) and the miss analysis in
[SEARCH_ANALYSIS.md](SEARCH_ANALYSIS.md). It covers two changes: generating extra
search terms, and running the same questions on `gemini-3.5-flash-lite`.

The test set is 164 questions: 156 with an answer and 8 without. Most come from
[FinanceBench](https://github.com/patronus-ai/financebench) (CC BY-NC 4.0).

## Summary

Hand-checked, on the 156 questions that have an answer:

| Run | Clearly correct | Borderline | Wrong | Expected page read |
|---|---|---|---|---|
| Qwen 3.5 9B, baseline | 112 (72%) | 7 | 37 | 89 (57%) |
| Qwen 3.5 9B, extra keywords | 115 (74%) | 9 | 32 | 94 (60%) |
| Gemini Flash-lite, extra keywords | 134 (86%) | 7 | 15 | 125 (80%) |

The targets were a correct answer 85% of the time and the right page found 90% of the
time. The Gemini run is just over the first and short of the second.

Of the 8 questions with no answer, the baseline and Gemini runs handled all 8 correctly.
The Qwen keyword run handled 7: asked for Pfizer's 2023 revenue, it gave the forecast
without saying that the actual figure was not available.

## Extra keywords

**Problem.** When a search found nothing, the model usually retried with words it had
already used. It rarely thought of the term a filing would use.

**Change.** With `SEARCH_MONKEY_KEYWORDS=1`, the model is asked once per question for
up to 12 related terms. The first search of each document also returns pages matching
any of those terms. It is off by default.

**Retrieval test** on 57 questions, asking whether the expected page was in the top
10 results within the right filing:

| Query | 27 questions search had missed | 30 other questions |
|---|---|---|
| Words of the question | 15 | 11 |
| Words Qwen searched for | 19 | 18 |
| Question plus generated terms | 23 | 27 |

Searching across all filings, the extra terms made little difference.

**End to end with Qwen**, hand-checked, on the questions that have an answer:

| | Questions | Correct before | Correct after | Gained | Lost | Seconds per question |
|---|---|---|---|---|---|---|
| 57 chosen questions (27 misses, 30 others) | 57 | 25 | 33 | 10 | 2 | 167 to 180 |
| All other questions | 99 | 87 | 82 | 3 | 8 | 106 to 132 |
| **All** | **156** | **112** | **115** | **13** | **10** | **128 to 150** |

The gain comes from the questions search had missed. On the others the run did worse,
so the net gain is 3 questions, for about 17% more time on average. Each setup ran only
once, so a difference this small may be ordinary variation between runs. The feature
stays off by default.

There is no Gemini run without extra keywords, so these results do not show how much
of Gemini's score comes from them.

## Gemini Flash-lite

The 164 questions ran in three parallel batches in about 40 minutes, each on a free
tier key from a separate Google Cloud project. Limits are per project: 500 requests
a day and 15 a minute. Two questions failed on "high demand" (503) errors and were
run again.

The 15 wrong answers:

- **Gave up too early.** The most common kind. It said "Not found" although it had the
  figures or could have judged from them, for example 3M capital intensity (00499),
  Adobe free cash flow conversion (00591) and Ulta Beauty wages (00606).
- **Year labels.** Ulta Beauty calls the year ending January 2023 "fiscal 2022", the
  question calls it 2023, and the model decided the data was missing (00605, 00606).
- **Wrong company.** A question that names no company was answered from another
  company's filing (00601).

## Qwen errors

These are from a first pass over 142 of the answers. Of the 27 wrong ones found then,
six already contained the right information:

| Question | What went wrong |
|---|---|
| PepsiCo total borrowing (00882) | Listed two $4.2B agreements and did not add them |
| PepsiCo credit increase (00705) | $4.2B minus $3.8B given as $600M |
| Boeing revenue categories (00517) | Listed a 26.4% segment as under 20% |
| Adobe operating margin (00438) | Showed a fall from 36.8% to 34.6% and called it improving |
| Ulta Beauty wages (00606) | Quoted the note that showed an increase, answered "decrease" |
| Ulta Beauty buybacks (00605) | Had the Q4 figure and rejected it over the year label |

Another four seem to use the wrong figure or definition (04458, 03473, 04784, 02981).

## How to read these numbers

- The hand check was done by Claude against the reference answers, not by a person or
  a second grader, and it was not blind to which model wrote each answer.
- Automatic grades are by the model being tested, so they are not compared here.
- Reference answers judged wrong or unclear in the baseline check were treated the same
  way for both models.
- One Qwen request timed out in the keyword run and was run again later.
- The runs used a working tree with uncommitted changes, while other features were being
  added to it. The code behind each run is therefore not tied to a commit.

## To try next

1. Ask the model to calculate or judge from the figures when a report does not state
   the answer.
2. Run Gemini without extra keywords, to measure what they add.
3. Give the model a calculator, so it does not do sums itself.
