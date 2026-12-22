"""Check that each question's cited pages hold the annotated evidence.

Reads the PDFs' own text, so it does not depend on the ingest. It only helps the
person reviewing: it cannot tell whether an answer is correct.
"""

import json
import re
import sys
from functools import cache
from pathlib import Path

import pypdfium2

EVIDENCE = Path("data/financebench/financebench_open_source.jsonl")
QUESTIONS = Path("eval/questions.jsonl")
# Share of the evidence's words and numbers that must appear on the cited page.
THRESHOLD = 0.8


def tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}|\d[\d,.]*\d|\d", text.lower()))


@cache
def page_tokens(path: str) -> tuple[frozenset[str], ...]:
    pdf = pypdfium2.PdfDocument(Path("pdfs") / path)
    return tuple(frozenset(tokens(page.get_textpage().get_text_bounded())) for page in pdf)


def check() -> list[dict]:
    """One result per piece of evidence, using the page numbers in questions.jsonl."""
    cited = {}
    with QUESTIONS.open(encoding="utf-8") as lines:
        for q in map(json.loads, lines):
            cited[q["id"]] = {s["path"]: s["pages"] for s in q["sources"]}

    results = []
    with EVIDENCE.open(encoding="utf-8") as lines:
        for item in map(json.loads, lines):
            for evidence in item["evidence"]:
                path = f"{evidence['doc_name']}.pdf"
                page = evidence["evidence_page_num"] + 1
                wanted = tokens(evidence["evidence_text"])
                scores = [len(wanted & found) / max(len(wanted), 1) for found in page_tokens(path)]
                score = scores[page - 1] if page <= len(scores) else 0.0
                best = max(range(len(scores)), key=scores.__getitem__) + 1
                results.append(
                    {
                        "id": item["financebench_id"],
                        "path": path,
                        "page": page,
                        "score": score,
                        "best_page": best,
                        "best_score": scores[best - 1],
                        "ok": page in cited[item["financebench_id"]][path]
                        and score >= THRESHOLD
                        and scores[best - 1] - score <= 0.15,
                    }
                )
    return results


def main() -> int:
    results = check()
    bad = [r for r in results if not r["ok"]]
    print(f"{len(results) - len(bad)} of {len(results)} cited pages match their evidence")
    for r in bad:
        print(
            f"{r['id']}  {r['path']} p.{r['page']} score {r['score']:.2f}; "
            f"best p.{r['best_page']} {r['best_score']:.2f}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
