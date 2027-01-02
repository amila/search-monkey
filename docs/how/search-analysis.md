# Why search missed the expected pages

Analysis of the full baseline with local `qwen3.5:9b-32k` (164 questions, 84 filings,
12,013 pages). Of the 37 answers judged wrong by hand review, **27 never read the expected
page**. This looks at those 27.

The baseline is the first version, which used Docling and SQLite FTS5. The text reader and the index
have been replaced since ([results](results.md)). `search` now also lists pages with only some of the words, below those with all of them,
and looks for other words once when no page has them all. What that changed has not been measured. The suggestions below are as they were written at the time.

## Summary

| Main cause | Questions |
|---|---|
| Read a different filing from the expected one | 9 |
| The filing words it differently from the question | 7 |
| The expected page appeared in results but was not opened | 6 |
| Right filing, but a query needing every word found nothing useful | 3 |
| Read through pages, or repeated a search, without finding it | 2 |

Each question has one main cause, assigned by judgement. Several have more than one.

Overall, the expected page appeared in the results of the model's own searches in **7 of
the 27** and never in the other **20**.

## What happens

**1. The wrong filing (9).** A company often has several filings: annual reports for
different years, a quarterly report and an earnings release. The model read the 10-K when
the expected page was in the Q4 earnings release, or another year's report. In one case the
question names no company at all. Another filing can hold the same fact, so not all of these
are failures of search alone. Labels also disagree: Ulta Beauty's earnings release is
catalogued as "Q4 FY2022" and the annual report for the same year end as "2023".

**2. Different words (7).** The question asks for something the filing never calls that.

- The model searched "property plant equipment"; Activision's balance sheet says
  "Property and equipment, net".
- "Quick ratio", "free cash flow conversion", "gross margin" and "Adjusted EBIT" are
  measures an analyst computes. The filing has the inputs, not the name.
- "Capital expenditure" appears in PepsiCo's discussion, while the cash flow statement says
  "Capital spending".

**3. Seen but not opened (6).** The page was in the search results, at rank 1 in four of the
six, and the model opened other pages. A result shows one short snippet, which may not show
why the page matters.

**4. Every word required (3).** `search` requires all words on one page. All three ask which
debt securities are exchange-listed, answered on the cover page. The model searched for
"debt securities registered national securities exchange"; 3M's cover page does not contain
"debt" or "national", so the search returned nothing.

**5. Browsing and repeating (2).** One question used its calls reading a filing in blocks;
another ran the same "accounts payable" search over and over.

## Measurements

Searches that returned nothing:

| | Search calls | Returned nothing |
|---|---|---|
| The 27 misses | 114 | 28 (25%) |
| The other 129 questions with an answer | 312 | 40 (13%) |

Identical repeated calls were 26 of 222 (12%) in the misses and 11 of 641 (2%) elsewhere.
The misses also used more calls (8.2 against 5.0 a question). Repeats may follow old tool
results being blanked to save context; that has not been checked.

Replaying each question as one "any of these words" query and checking the top 10:

| Query built from | All documents | Within the expected filing |
|---|---|---|
| The words the model searched with, 27 misses | 3 | 19 |
| The words of the question, 27 misses | 6 | 15 |
| The words the model searched with, all 156 | 21 (13%) | 111 (71%) |
| The words of the question, all 156 | 35 (22%) | 84 (54%) |

Of the 28 empty searches in the misses, falling back to "any word" would have shown the
expected page in the top 10 for 13, across 6 questions.

**Read these as upper limits.** "Within the expected filing" uses knowledge the model does
not have, the pooled query combines every search it made for a question, and a page that
appears is not necessarily opened, or answered from correctly.

The clearest lesson is that **choosing the filing matters most**: ranking across all 12,013
pages rarely puts the right page in the top 10.

## What to try

One at a time, each measured on the same questions, keeping those that help.

| Change | Aimed at | Cost or risk |
|---|---|---|
| When a search finds nothing, retry with any of the words and say so | cause 4, some of 2 | Small change. Results get noisier. |
| Label each filing with company, type and fiscal period, and prompt the model to check the company's other filings | cause 1 | Longer catalogue, so more tokens. |
| Tell the model which statement holds the inputs of common measures, and common alternative wordings | cause 2 | Risk of tuning the prompt to this test set. |
| Show more than one snippet, or the page's headings, in results | cause 3 | More tokens per search. |
| Answer a repeated identical search with the next results or a note | cause 5 | Small change. |

None of these needs embeddings. How many questions each would fix is not known until tried.

## Method and limits

Each logged search, by words or for exact text, was run again against the same index, and the expected
pages were looked for in what it returned. One run of one model, on one machine. The 27 come
from a hand review by an AI coding assistant that no person has verified. Correct answers
reached from other pages were not examined.

## The 27 questions

"Rank" is the best position of an expected page in the model's own search results.

| Question id | Main cause | Expected | Rank |
|---|---|---|---|
| `financebench_id_00651` | Wrong filing | JOHNSON_JOHNSON_2022Q4_EARNINGS p.1 | never |
| `financebench_id_01484` | Wrong filing | JOHNSON_JOHNSON_2022Q4_EARNINGS p.2 | never |
| `financebench_id_03849` | Wrong filing | MGMRESORTS_2020_10K p.65, MGMRESORTS_2020_10K p.67 | never |
| `financebench_id_01911` | Wrong filing | MGMRESORTS_2022Q4_EARNINGS p.14 | never |
| `financebench_id_00283` | Wrong filing | Pfizer_2023Q2_10Q p.41 | never |
| `financebench_id_00601` | Wrong filing | ULTABEAUTY_2023Q4_EARNINGS p.2 | 5 |
| `financebench_id_00605` | Wrong filing | ULTABEAUTY_2023Q4_EARNINGS p.3 | never |
| `financebench_id_00606` | Wrong filing | ULTABEAUTY_2023Q4_EARNINGS p.2 | never |
| `financebench_id_00566` | Wrong filing | VERIZON_2022_10K p.77 | never |
| `financebench_id_02987` | Filing's words differ | ACTIVISIONBLIZZARD_2019_10K p.69, ACTIVISIONBLIZZARD_2019_10K p.70 | never |
| `financebench_id_00591` | Filing's words differ | ADOBE_2022_10K p.57 | never |
| `financebench_id_00222` | Filing's words differ | AMD_2022_10K p.56 | never |
| `financebench_id_00723` | Filing's words differ | AMERICANEXPRESS_2022_10K p.96 | never |
| `financebench_id_00678` | Filing's words differ | BOEING_2022_10K p.55 | never |
| `financebench_id_00790` | Filing's words differ | CVSHEALTH_2022_10K p.108, CVSHEALTH_2022_10K p.110 | never |
| `x02` | Filing's words differ | 3M_2018_10K p.60, PEPSICO_2021_10K p.63 | never |
| `financebench_id_01226` | Surfaced, not opened | 3M_2022_10K p.27 | 10 |
| `financebench_id_00685` | Surfaced, not opened | BESTBUY_2023_10K p.40 | 4 |
| `financebench_id_01091` | Surfaced, not opened | BOEING_2022_10K p.113 | 1 |
| `financebench_id_02981` | Surfaced, not opened | CORNING_2021_10K p.65 | 1 |
| `financebench_id_00956` | Surfaced, not opened | JOHNSON_JOHNSON_2022_10K p.28 | 1 |
| `x05` | Surfaced, not opened | AMAZON_2017_10K p.38, AMAZON_2017_10K p.40, WALMART_2018_10K p.57, WALMART_2018_10K p.59 | 1 |
| `financebench_id_00941` | All-words query found nothing | 3M_2023Q2_10Q p.1 | never |
| `financebench_id_00476` | All-words query found nothing | AMERICANEXPRESS_2022_10K p.1 | never |
| `financebench_id_00746` | All-words query found nothing | ULTABEAUTY_2023_10K p.1 | never |
| `financebench_id_04103` | Browsed or repeated | GENERALMILLS_2019_10K p.53, GENERALMILLS_2019_10K p.55 | never |
| `financebench_id_06247` | Browsed or repeated | WALMART_2018_10K p.57, WALMART_2018_10K p.59 | never |
