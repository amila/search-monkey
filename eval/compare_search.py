"""Compare the Tantivy index with the old SQLite FTS5 one, without calling a model.

Run from the project folder, with pdfs/ and the old data/docs.db (made by the main branch):

    python eval/compare_search.py [index folder]

It indexes the PDFs into the folder (default data/index-compare) unless that is already
there, then checks how often a page that holds the answer is in the top 10. The old index is
opened read-only.
"""

import json
import re
import sqlite3
import statistics
import sys
import time
from pathlib import Path

from search_monkey import store, tools
from search_monkey.extract import extract
from search_monkey.keywords import any_word_query

OLD_INDEX = Path("data/docs.db")
FULL_INDEX_SINCE = "2026-12-22T04"  # before this, not all filings were indexed
GREPS = ["Balance Shee t", "147(5)", "no such text anywhere"]


def build(folder: Path, paths: list[str]) -> None:
    index = store.connect(str(folder))
    read = 0.0
    started = time.perf_counter()
    for path in paths:
        before = time.perf_counter()
        pages = extract(Path("pdfs") / path)
        read += time.perf_counter() - before
        store.replace_document(index, store.Document(path, path, Path(path).stem), pages)
    index.close()
    total = time.perf_counter() - started
    print(f"built the index in {total:.0f} s, of which reading PDFs {read:.0f} s")


class Old:
    """The search and grep of the main branch."""

    def __init__(self):
        self.db = sqlite3.connect(f"file:{OLD_INDEX}?mode=ro", uri=True)
        self.ids = dict(self.db.execute("SELECT path, doc_id FROM documents"))
        self.paths = {doc_id: path for path, doc_id in self.ids.items()}

    def search(self, query: str, path: str | None) -> list[tuple[str, int]]:
        sql = (
            "SELECT doc_id, page, snippet(pages, 2, '[', ']', ' … ', 32) FROM pages "
            "WHERE pages MATCH ? AND (? IS NULL OR doc_id = ?) "
            "ORDER BY bm25(pages), doc_id, page LIMIT 10"
        )
        doc_id = self.ids[path] if path else None
        try:
            rows = self.db.execute(sql, (query, doc_id, doc_id)).fetchall()
        except sqlite3.OperationalError:
            quoted = " OR ".join('"' + word.replace('"', '""') + '"' for word in query.split())
            rows = self.db.execute(sql, (quoted, doc_id, doc_id)).fetchall()
        return [(self.paths[doc_id], page) for doc_id, page, _ in rows]

    def grep(self, text: str) -> None:
        regex = re.compile(re.escape(text), re.I)
        rows = self.db.execute("SELECT content FROM pages ORDER BY doc_id, page")
        sum(1 for (content,) in rows if regex.search(content))


class New:
    def __init__(self, folder: Path):
        self.index = store.snapshot(str(folder))
        self.paths = {d["doc_id"]: d["path"] for d in store.list_documents(self.index)}
        self.ids = {path: doc_id for doc_id, path in self.paths.items()}

    def search(self, query: str, path: str | None) -> list[tuple[str, int]]:
        hits = tools.search(self.index, query, self.ids[path] if path else None)
        return [(self.paths[hit.doc_id], hit.page) for hit in hits]

    def grep(self, text: str) -> None:
        regex = re.compile(re.escape(text), re.I)
        sum(1 for page in store.iter_pages(self.index, None) if regex.search(page["content"]))


def logged_searches(old: Old, expected: dict[str, set]) -> list[tuple[str, str | None, set]]:
    """Searches that models really made while answering the test questions."""
    found = {}
    for line in Path("data/logs/questions.jsonl").open(encoding="utf-8"):
        entry = json.loads(line)
        pages = expected.get(entry["question"])
        if not pages or entry["time"] < FULL_INDEX_SINCE:
            continue
        for call in entry["tool_calls"]:
            query, doc_id = call["args"].get("query"), call["args"].get("doc_id")
            if call["name"] != "search" or not isinstance(query, str) or not query.strip():
                continue
            path = old.paths.get(int(doc_id)) if str(doc_id or "").isdigit() else None
            if doc_id is None or path:
                found[entry["question"], query, path] = (query, path, pages)
    return list(found.values())


def main() -> None:
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "data/index-compare")
    old = Old()
    if not folder.exists():
        build(folder, [path for path, _ in sorted(old.ids.items(), key=lambda item: item[1])])
    new = New(folder)
    size = sum(file.stat().st_size for file in folder.rglob("*") if file.is_file())
    print(f"index size: {size / 1e6:.0f} MB, old {OLD_INDEX.stat().st_size / 1e6:.0f} MB")

    expected = {}
    for line in Path("eval/questions.jsonl").open(encoding="utf-8"):
        question = json.loads(line)
        pages = {(s["path"], page) for s in question["sources"] for page in s["pages"]}
        if pages:
            expected[question["question"]] = pages
    searches = logged_searches(old, expected)

    for name, engine in (("SQLite FTS5", old), ("Tantivy", new)):
        times = []

        def search(query: str, path: str | None) -> set:
            started = time.perf_counter()
            hits = engine.search(query, path)
            times.append((time.perf_counter() - started) * 1000)
            return set(hits)

        anywhere = within = 0
        for question, pages in expected.items():
            query = any_word_query(question, [])
            anywhere += bool(search(query, None) & pages)
            within += any(search(query, path) & pages for path in {path for path, _ in pages})
        results = [(search(query, path), pages) for query, path, pages in searches]
        useful = sum(bool(hits & pages) for hits, pages in results)
        empty = sum(not hits for hits, _ in results)
        started = time.perf_counter()
        for text in GREPS:
            engine.grep(text)
        grep = (time.perf_counter() - started) / len(GREPS)
        print(
            f"\n{name}\n"
            f"  question words, all filings:       {anywhere} of {len(expected)}\n"
            f"  question words, the right filing:  {within} of {len(expected)}\n"
            f"  searches models made:              {useful} of {len(searches)} found a page, "
            f"{empty} returned nothing\n"
            f"  time per search:                   {statistics.median(times):.1f} ms median, "
            f"{max(times):.0f} ms slowest\n"
            f"  grep of every page:                {grep:.2f} s"
        )


if __name__ == "__main__":
    main()
