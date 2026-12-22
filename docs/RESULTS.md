# Keyword expansion and Gemini results (2026-12-22)

This follows the baseline in [METHODOLOGY.md](METHODOLOGY.md) and the miss analysis in
[SEARCH_ANALYSIS.md](SEARCH_ANALYSIS.md). It covers two changes: generating extra
search terms, and running the same questions on `gemini-3.5-flash-lite`.

The test set is 164 questions: 156 with an answer and 8 without. Most come from
[FinanceBench](https://github.com/patronus-ai/financebench) (CC BY-NC 4.0).

## Summary

| Run | Questions hand-checked | Clearly correct | Borderline | Wrong |
|---|---|---|---|---|
| Qwen 3.5 9B, baseline | 156 | 112 (72%) | 7 | 37 |
| Gemini Flash-lite, extra keywords | 156 | 134 (86%) | 7 | 15 |

The percentages are of the 156 questions that have an answer. Both runs refused all
8 questions that have none. The Qwen run with extra keywords was still going when
this was written, so it is only compared on the 142 questions checked so far:

| Same 142 questions | Clearly correct | Borderline | Wrong |
|---|---|---|---|
| Qwen, baseline | 102 (72%) | 6 | 34 |
| Qwen, extra keywords | 107 (75%) | 8 | 27 |
| Gemini, extra keywords | 122 (86%) | 7 | 13 |

The targets were a correct answer 85% of the time and the right page found 90% of
the time. The Gemini run is just over the first and short of the second: it read the
expected page for 125 of 156 questions (80%). The Qwen baseline read it for 89 (57%).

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

**End to end with Qwen**, hand-checked:

| | Questions | Correct before | Correct after | Gained | Lost |
|---|---|---|---|---|---|
| 57 chosen questions (27 misses, 30 others) | 56 | 25 | 33 | 10 | 2 |
| Other questions, so far | 86 | 77 | 74 | 2 | 5 |

The gain is concentrated in the questions search had missed. On the others there is
none. Questions also took about 30% longer. Some gains and losses may be ordinary
variation between runs, since each setup ran only once.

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

Of Qwen's 27 wrong answers among the 142, six already contained the right information:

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
- One Qwen request timed out in the keyword run. That question is excluded until rerun.
- The keyword code is not yet committed. The working tree also had other uncommitted
  changes on the day, so the exact code behind these runs is not tied to a commit.

## To try next

1. Ask the model to calculate or judge from the figures when a report does not state
   the answer.
2. Run Gemini without extra keywords, to measure what they add.
3. Give the model a calculator, so it does not do sums itself.
