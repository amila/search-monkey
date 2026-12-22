"""Build eval/questions.jsonl from FinanceBench's human-annotated questions.

Questions and answers are copied unchanged. FinanceBench counts pages from 0,
so every page number is raised by 1 to match the PDF page numbers used here.
Refuses to overwrite an existing questions.jsonl.
"""

import json
import sys
from pathlib import Path

SOURCE = Path("data/financebench/financebench_open_source.jsonl")
TARGET = Path("eval/questions.jsonl")


def convert(item: dict) -> dict:
    pages: dict[str, set[int]] = {}
    for evidence in item["evidence"]:
        path = f"{evidence['doc_name']}.pdf"
        pages.setdefault(path, set()).add(evidence["evidence_page_num"] + 1)
    return {
        "id": item["financebench_id"],
        "question": item["question"],
        "expected_answer": item["answer"],
        "sources": [{"path": path, "pages": sorted(numbers)} for path, numbers in pages.items()],
        "type": item["question_type"],
        "origin": "financebench",
    }


def main() -> int:
    if TARGET.exists():
        print(f"{TARGET} already exists; not overwriting it.", file=sys.stderr)
        return 1
    with SOURCE.open(encoding="utf-8") as lines:
        questions = [convert(json.loads(line)) for line in lines]
    TARGET.write_text(
        "".join(json.dumps(q, ensure_ascii=False) + "\n" for q in questions), encoding="utf-8"
    )
    print(f"wrote {len(questions)} questions to {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
