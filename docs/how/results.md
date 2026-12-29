# Results (2026-12-23)

This follows the baseline in [METHODOLOGY.md](methodology.md) and the miss analysis in
[SEARCH_ANALYSIS.md](search-analysis.md), in the order the changes were made:

1. [Extra keywords](#extra-keywords) and [Gemini](#gemini-flash-lite), measured on the first version,
   which used Docling and SQLite FTS5.
2. [Text straight from the PDF, searched with Tantivy](#pdf-text-and-tantivy-against-docling-and-fts5),
   which replaced both.
3. [Reading pictures](#reading-pictures-with-a-vision-model).
4. [Exact search](#exact-search).

The present version has all of these. It has not been run on all 164 questions.

The test set is 164 questions: 156 with an answer and 8 without. Most come from
[FinanceBench](https://github.com/patronus-ai/financebench) (CC BY-NC 4.0).

## Summary

Full runs, all on the first version except the last. Hand-checked, on the 156 questions that have an answer:

| Run | Clearly correct | Borderline | Wrong | Expected page read |
|---|---|---|---|---|
| Qwen 3.5 9B, baseline | 112 (72%) | 7 | 37 | 89 (57%) |
| Qwen 3.5 9B, extra keywords | 115 (74%) | 9 | 32 | 94 (60%) |
| Gemini Flash-lite, extra keywords | 134 (86%) | 7 | 15 | 125 (80%) |
| Qwen 3.5 9B, PDF text and Tantivy | 115 (74%) | 8 | 33 | 90 (58%) |

The targets were a correct answer 85% of the time and the right page found 90% of the
time. The Gemini run is just over the first and short of the second.

Of the 8 questions with no answer, all runs but one handled all 8 correctly.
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

## PDF text and Tantivy against Docling and FTS5

Added 2026-12-23. The same questions were run on the version that reads text straight from the
PDF and searches it with Tantivy. The model (local Qwen 3.5 9B), prompt, limits, documents and
document summaries were the same as in the baseline. Only the page text and the index changed.

**The answers are about as good, and most table mistakes were fixed by lining up the columns.**
The two tables below are for the first version, before that fix. [What changed after
it](#lining-up-the-columns) follows.

Hand-checked, on questions that have an answer:

| Question set | Setup | Clearly correct | Borderline | Wrong | Expected page read |
|---|---|---|---|---|---|
| 156 on filings | Docling, FTS5 | 112 (72%) | 7 | 37 | 89 (57%) |
| | PDF text, Tantivy | 115 (74%) | 8 | 33 | 90 (58%) |
| 47 on invented documents | Docling, FTS5 | 35 (74%) | 1 | 11 | 31 (66%) |
| | PDF text, Tantivy | 33 (70%) | 1 | 13 | 30 (64%) |

Both setups handled all 8 filings questions with no answer, and 8 of the 9 invented ones.

How each answer changed, by hand and by Qwen's own grading, with all questions counted:

| Old to new | Filings, by hand | Filings, automatic | Invented, by hand | Invented, automatic |
|---|---|---|---|---|
| Right to right | 108 | 99 | 39 | 35 |
| Right to wrong | 9 | 14 | 4 | 5 |
| Wrong to right | 13 | 14 | 2 | 3 |
| Wrong to wrong | 23 | 37 | 10 | 13 |
| Borderline in either run | 11 | - | 1 | - |

Each setup ran once, so differences of a few questions may be ordinary variation. Time per
question was about the same: 115 seconds against 126 on the filings.

**What was lost.** None of the 9 filings answers lost is a clear column mistake. The model gave up
too early (07966, 06741), took figures from the wrong table (06272), slipped on units or
a sum (07661, 00882), or drew the wrong conclusion (01865, 10130, 00669, 02416). Of the 4 invented
ones, three never opened a document they needed (f21, f24, f32) and one is a column mistake (f39).

**What was gained.** Mostly calculations where the model now found the right statement, for example
fixed asset turnover (02987), cash conversion cycle (04103) and inventory turnover (04080).

### Search without a model

On the 84 evaluation filings (12,013 pages), without calling a model:

| | Docling and SQLite FTS5 | PDF text and Tantivy |
|---|---|---|
| Expected page in the top 10, searching all filings | 33 of 156 | 32 of 156 |
| Expected page in the top 10, searching the right filing | 79 of 156 | 87 of 156 |
| Searches models made earlier that find an expected page | 261 of 720 | 260 of 720 |
| Median time per search | 2.9 ms | 1.9 ms |
| Index size | 84 MB | 33 MB |
| Reading and indexing everything | about 3.6 hours | under a minute |

The first two rows search for any word of the question. The index has since gained a second word list
for [exact search](#exact-search), which adds about 14 MB and brings indexing to about a minute.
`eval/compare_search.py` repeats the comparison, if you still have an index made by the first version.

### Tables

Plain text keeps each row on one line but loses the column borders. That caused clear mistakes:

- **f39:** a row has three figures, one for each product. The model gave the first instead of the
  third.
- **3M capital expenditure, 2022 (00499, n03):** the table has the years 2022, 2021 and 2020 twice,
  for depreciation and then for capital expenditure. The model gave depreciation, $1,831 million,
  instead of $1,749 million. Neither answer counts as wrong above, because the conclusion was right.

To measure this alone, Qwen was given one page at a time and asked for a single figure by row and
column: 45 figures from 15 filings, once from the Docling markdown and once from the plain text.

| Page text | Right figure |
|---|---|
| Docling markdown | 41 of 45 |
| Plain PDF text | 36 of 45 |

All 5 that differ went against plain text. The questions used the column names in the markdown,
and skipped the first column, so the test favours markdown and is harder than usual.

### Lining up the columns

The PDF reader now uses the position of each character to space out table columns, and those spaces
reach the model. They made pages longer, so the limit on one read (18,000 characters) returned fewer
pages, and the first six filings questions run that way had no clearly right answer. A run of spaces
now counts as three characters at most: padding can double a page's length but added only 1 to 17%
to Qwen's tokens on the eight pages measured.

| Page text | Same 45 figures | 45 new figures |
|---|---|---|
| Docling markdown | 41 | 45 |
| PDF text, first version | 36 | - |
| PDF text, columns lined up | 39 | 43 |

Two of the 6 misses in the first set are unfair, because the row is on the page twice, and in a third
the expected figure is not a percentage although the question asks for one.

The affected questions were asked again. By hand, against Docling and FTS5:

| Docling to columns lined up | 22 filings questions where the earlier two differed | 16 filings questions both had right | 56 invented |
|---|---|---|---|
| Right to right | 6 | 14 | 40 |
| Right to wrong | 3 | 1 | 2 |
| Wrong to right | 8 | - | 2 |
| Wrong to wrong | 4 | - | 10 |
| Borderline in either run | 1 | 1 | 2 |
| **Clearly right, Docling** | 9 | 16 | 43 |
| **Clearly right, first version** | 13 | 16 | 41 |
| **Clearly right, columns lined up** | 14 | 14 | 42 |

The 22 are not a fair sample, since Docling had only 9 of them right to begin with. The 16 were drawn
at random. The other 126 filings questions were not asked again, so there is no new total for all 164.
The invented set ran before the read limit was changed, but none of its reads came near the limit.

- **Fixed:** f39, and 3M's 2022 capital expenditure in 00499.
- **Not fixed:** n03 still gives depreciation for capital expenditure, and f52 still gives a figure for
  a station that is not in the table.
- **Lost against Docling, filings:** 07966 and 06741 never opened a statement they needed, 00669 gives
  no reasons, and 00299 leaves out a segment although it read its figure correctly. None is a misread
  column.
- **Borderline:** 00521 says "not found" but also that acquisitions were zero.

### Pictures and charts

This was measured before [pictures were read](#reading-pictures-with-a-vision-model), when only text
stored in the PDF was. A scan of the 85 PDFs in the folder (12,199 pages, 18 seconds)
found 182 pages with a picture over at least 5% of the page. 31 of them are scanned
pages with no text at all (Walmart 2019, American Water 2021), and 41 are pages whose text can be
read anyway (Amcor 2020). The other 110 include charts, such as the AES 2022 dashboards, whose
figures were lost.

Qwen can read images. In a small test it copied all 77 values printed on 12 bar and ring charts. On
one line chart with no printed values its estimates were within 4 points, but it reversed one trend.
It got most arrows of a flow diagram wrong. Of the 77 values, 67 were already next to their labels in
the PDF text.

### Conclusion

Answers are level with Docling, table reading is close to markdown, and reading and indexing
takes about a minute instead of hours. The small differences either way may be ordinary variation.

Three things were given up: Word, PowerPoint, Excel and web files; OCR of scanned pages, which was off
by default and which the vision model below replaces; and Docling's explicit table borders.

### Notes on this comparison

- The hand check was done by Claude, not blind, with the same standard as the baseline review. Answers
  where Qwen's grade was the same as before were only skimmed when both were right.
- One question in each set failed because Qwen's grading reply was unusable, and was run again.
- Gemini has not been run on this version, or on any later one.
- The last filings run was slower, 168 seconds a question in the control set, because the computer was
  short of memory.

## Reading pictures with a vision model

`qwen3.5:9b` read the 154 picture pages of the 85 filings in 48 minutes on an M1 Pro, without a
failure. The same questions were then asked with that text in the index and without it, using the
same code and the same model to answer. Grades are checked by hand.

| Pictures off to on | 10 picture questions | 30-question sample |
|---|---|---|
| Right to right | 1 | 24 |
| Right to wrong | 0 | 1 |
| Wrong to right | 5 | 0 |
| Wrong to wrong | 4 | 5 |
| **Right, off to on** | **1 to 6** | **25 to 24** |

The picture questions are in `eval/picture-questions.jsonl`.

- **Wrong to right:** v04, v06, v07, v08, v09.
- **Wrong to wrong:** v01, v02 and v03 are about AES pages whose large heading was left out of the
  reading and is not in the PDF text, so search could not find them (fixed since, see below). In v05 a printed 28% was read
  as 26%.
- **Right both times:** v10 turned out to be answerable from a table, so it does not test pictures.
- **Right to wrong:** 10420, AES return on assets. The page used without pictures was at the same
  place in the search results with them, but the model opened others. It also varied in earlier runs.
- **Sample, wrong both times:** 00080, 00606, 04784, x05, x06.
- **Grades changed by hand:** x02 and n04 to right in both runs, 10420 to right with pictures off.
  The model's own grades of the sample were 22 right in both runs.

**Quality of the readings.** Nine charts and diagrams were compared with their pictures: every
figure copied was right, but one page lacked two boxes. Of the 36 readings with estimated values, 20
have the same figures printed nearby. Two readings were invented, a series climbing in equal steps;
such readings are now rejected, but were in the index for this test. Without the invented one among
those 20, 279 of 310 estimates were within 5% and 296 within 10%. The largest errors came from
mixing up lines that run close together.

**Titles, added after this test.** On pages with little text of their own (8 of the 154), the model is
now also asked for the large title, as a separate question. The four AES overview pages gained the
right title and the other four were left as they were. One more rule in the main instruction did
this too, but changed a correct 58% to 56% and made the model invent a list of countries, so it was
dropped. v01 to v03 were then asked again, with the other readings unchanged, on a version
that also had exact search: 1 of 3 right without the titles (v01), 3 of 3 with them. The other
questions were not asked again.

**Limits.** The test is small, and its picture questions were written from pages already used to
choose the model. They show that the feature works, not how often it will on other documents.

## Exact search

The index also keeps every word unstemmed, with punctuation, and `search` takes `exact` for figures,
codes and section numbers. This replaced a separate tool that scanned every page for a text or
pattern. The 40 questions that had used that tool were asked again with `qwen3.5:9b`, and the answers
checked by hand against the same baseline.

| First version to exact search | Questions |
|---|---|
| Right to right | 24 |
| Right to wrong | 2 |
| Wrong to right | 3 |
| Wrong to wrong | 6 |
| Borderline in either version | 5 |
| **Right, before to after** | **27 to 29** |

- **Right to wrong:** 06655 used the wrong inventory change. 05915 searched for words the filing does
  not use and ran out of tool calls; the scanning tool had missed them too in the earlier run.
- **Wrong to right:** 02987, 00956, x02.
- **Borderline:** 01319 right to borderline, 00494 and 00302 borderline to right, 01290 borderline
  both times, 00566 wrong to borderline (it says yes, then corrects itself to no).
- **Possible cost:** 00476 was right in the plain-text run with the scanning tool, which found the phrase, and
  is wrong here, as it was with Docling. That run had 28 of the 40 right.

**Limits.** The other 124 questions were not run again. The model seldom used `exact`, so this shows
that the scanning tool was not missed much, not that exact search does the same job. Patterns such as
`revenue.*2022` are no longer possible.

## How to read these numbers

- The hand check was done by Claude against the reference answers, not by a person or
  a second grader, and it was not blind to which model wrote each answer.
- Automatic grades are by the model being tested, so they are not compared here.
- Reference answers judged wrong or unclear in the baseline check were treated the same
  way for every run.
- One Qwen request timed out in the keyword run and was run again later.
- The runs used a working tree with uncommitted changes, while other features were being
  added to it. The code behind each run is therefore not tied to a commit.

## To try next

1. Ask the model to calculate or judge from the figures when a report does not state
   the answer.
2. Run all 164 questions, and Gemini, on the present version.
3. Run Gemini without extra keywords, to measure what they add.
4. Give the model a calculator, so it does not do sums itself.

## Reading other kinds of file

Run on 2026-12-28. The first two tests are of the readers of Word, PowerPoint and web pages alone, with no model: they say whether the text arrives. The last one asks
an agent.

**Web pages: text kept and menus left out.** The 1,018 pages of
[Trafilatura's evaluation](https://trafilatura.readthedocs.io/en/latest/evaluation.html) have short pieces of text that a reader should keep, and others that it
should leave out. The rules were changed while looking at one half, and the other half was only scored.

| | Text that belongs, kept | Clutter kept | F-score |
|---|---|---|---|
| First version, all pages | 98.6% | 75% | 0.73 |
| Now, the half that was looked at | 98.3% | 39% | 0.84 |
| Now, the other half | 97.4% | 37% | 0.84 |

Trafilatura itself, which is made for news and blogs, reports 0.93 on 990 pages. More of the clutter could go, but then more of the text would too, and an answer
that is missing is worse than a longer page.

**Word, PowerPoint and web pages: is the evidence there?** [BizDocBench](https://github.com/DocSlicer/BizDocBench) has questions about business documents, with the words
that answer them. Six of the files that could be fetched have questions, 66 in all: 3 presentations, 2 Word documents and 1 web page.

| | Questions |
|---|---|
| The evidence is whole in the text that was read | 66 of 66 |
| A page or part with it is in the first 5 results for the question's words, in that document alone | 63 of 66 |

The web pages that the set links to at other sites were not fetched. Its own scores use another search, so these cannot be compared with them.

**Are the answers right?** One agent that searches by words was given 24 files of the set, the six among them, and asked the same questions. The model was Qwen3.5
4B (`Q4_K_M`, without thinking), on 4 processor cores. It also graded the answers, and then every answer was checked by hand.

| | Questions | A page with the evidence was read | Right, by hand | Right, by the model |
|---|---|---|---|---|
| The question names its document | 66 | 65 | 64 | 63 |
| The question does not | 20 | 19 | 19 | 19 |

- The set asks about one document at a time ("Who wrote this?"), so the document's name was put before each question. The 20 are questions that can be understood without it.
- In two of the three misses the search had listed the right page, and the model read others or stopped. In the third it gave half of the answer.
- An answer took 70 seconds on average, and 2.6 searches and readings.
- All the questions have an answer in the files, so this does not say how often an agent makes one up. Search by meaning was not tried.
