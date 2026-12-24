"""The search index: a Tantivy folder holding pages, documents and file records.

The three kinds of record share one index so that a single commit replaces a document and
its pages together. The index can always be rebuilt from the original files.
"""

import json
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import tantivy
from tantivy import Filter, Occur, Query

from .config import MEMORY_INDEX

WRITER_BYTES = 50_000_000
SNIPPET_CHARS = 200
ANALYZER = "pages"


def _schema() -> tantivy.Schema:
    return (
        tantivy.SchemaBuilder()
        .add_text_field("kind", tokenizer_name="raw", index_option="basic")
        .add_text_field("path", tokenizer_name="raw", index_option="basic")
        .add_integer_field("doc_id", stored=True, indexed=True, fast=True)
        .add_integer_field("page", stored=True, indexed=True, fast=True)
        .add_text_field("content", stored=True, tokenizer_name=ANALYZER)
        .add_bytes_field("data", stored=True)  # JSON of a document or file record
        .build()
    )


def _analyzer() -> tantivy.TextAnalyzer:
    """Split at punctuation, ignore case and accents, and match word forms."""
    return (
        tantivy.TextAnalyzerBuilder(tantivy.Tokenizer.simple())
        .filter(Filter.remove_long(255))
        .filter(Filter.lowercase())
        .filter(Filter.ascii_fold())
        .filter(Filter.stemmer("english"))
        .build()
    )


SCHEMA = _schema()


class IndexUnusable(RuntimeError):
    pass


class IndexBusy(RuntimeError):
    pass


class BadQuery(ValueError):
    """The query syntax could not be understood."""


@dataclass(frozen=True)
class Document:
    path: str  # relative to the document folder
    sha256: str
    title: str
    doc_type: str | None = None
    doc_date: str | None = None
    summary: str | None = None


class Store:
    """One handle on an index. It sees every commit, unless it is a snapshot.

    Tantivy allows one writer at a time, across processes. The writer is opened at the first
    write and let go by close().
    """

    def __init__(self, path: str, snapshot: bool = False):
        try:
            if path != MEMORY_INDEX:
                Path(path).mkdir(parents=True, exist_ok=True)
            self._index = tantivy.Index(SCHEMA, path=None if path == MEMORY_INDEX else path)
        except (ValueError, OSError) as exc:
            raise IndexUnusable(
                f"Cannot open the index in {path} ({exc}). If another version made it, "
                "delete that folder and ingest again."
            ) from exc
        self._index.register_tokenizer(ANALYZER, _analyzer())
        self._writer: tantivy.IndexWriter | None = None
        self._fixed = self._index.searcher() if snapshot else None

    @property
    def searcher(self) -> tantivy.Searcher:
        if self._fixed is not None:
            return self._fixed
        self._index.reload()
        return self._index.searcher()

    def parse(self, text: str) -> Query:
        try:
            return self._index.parse_query(text, ["content"], conjunction_by_default=True)
        except ValueError as exc:
            raise BadQuery(str(exc)) from exc

    def write(self, change: Callable[[tantivy.IndexWriter], None]) -> None:
        """Apply a change as one commit, or not at all."""
        if self._fixed is not None:
            raise RuntimeError("A snapshot is read-only.")
        if self._writer is None:
            try:
                self._writer = self._index.writer(WRITER_BYTES, num_threads=1)
            except ValueError as exc:
                raise IndexBusy("Another process is writing to the index; try again later.") from exc
        try:
            change(self._writer)
            self._writer.commit()
        except BaseException:
            self._writer.rollback()
            raise

    def close(self) -> None:
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.wait_merging_threads()  # this also releases the lock


def connect(index_path: str) -> Store:
    return Store(index_path)


def snapshot(index_path: str) -> Store:
    """A read-only handle that keeps seeing the index as it is now.

    Ingestion can replace documents, and so their ids, while a question is being answered.
    """
    return Store(index_path, snapshot=True)


def _term(field: str, value: str | int) -> Query:
    return Query.term_query(SCHEMA, field, value)


def _all(*queries: Query) -> Query:
    return Query.boolean_query([(Occur.Must, query) for query in queries])


def _fetch(searcher: tantivy.Searcher, query: Query) -> Iterator[tantivy.Document]:
    """Every match, in no particular order."""
    found = searcher.search(query, limit=max(1, searcher.num_docs), count=False)
    return (searcher.doc(address) for _, address in found.hits)


def _records(searcher: tantivy.Searcher, kind: str, path: str | None = None) -> list[dict]:
    query = _term("kind", kind)
    if path is not None:
        query = _all(query, _term("path", path))
    records = [json.loads(found.get_first("data")) for found in _fetch(searcher, query)]
    return sorted(records, key=lambda record: record["path"])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _add_record(writer: tantivy.IndexWriter, kind: str, record: dict) -> None:
    entry = tantivy.Document()
    entry.add_text("kind", kind)
    entry.add_text("path", record["path"])
    entry.add_bytes("data", json.dumps(record).encode())
    writer.add_document(entry)


def _delete(writer: tantivy.IndexWriter, path: str, *kinds: str) -> None:
    for kind in kinds:
        writer.delete_documents_by_query(_all(_term("kind", kind), _term("path", path)))


def list_documents(store: Store) -> list[dict]:
    return sorted(_records(store.searcher, "document"), key=lambda record: record["doc_id"])


def get_document(store: Store, doc_id: int) -> dict | None:
    return next((doc for doc in list_documents(store) if doc["doc_id"] == doc_id), None)


def search_pages(store: Store, text: str, doc_id: int | None, limit: int) -> list[dict]:
    """BM25-ranked pages. Raises BadQuery if the query syntax cannot be parsed."""
    query = store.parse(text)
    # Which pages may match must not change how they are ranked, so these score nothing.
    filters = [_term("kind", "page")]
    if doc_id is not None:
        filters.append(_term("doc_id", doc_id))
    matching = _all(query, *(Query.const_score_query(f, 0.0) for f in filters))

    searcher = store.searcher
    titles = {doc["doc_id"]: doc["title"] for doc in _records(searcher, "document")}
    snippets = tantivy.SnippetGenerator.create(searcher, query, SCHEMA, "content")
    snippets.set_max_num_chars(SNIPPET_CHARS)
    rows = []
    for score, address in searcher.search(matching, limit=limit, count=False).hits:
        if score <= 0:  # a query such as * matches every page and says nothing
            continue
        page = searcher.doc(address)
        number = page.get_first("doc_id")
        rows.append((-score, {
            "doc_id": number,
            "title": titles[number],
            "page": page.get_first("page"),
            "snippet": _mark(snippets.snippet_from_doc(page)),
        }))
    rows.sort(key=lambda row: (row[0], row[1]["doc_id"], row[1]["page"]))
    return [row for _, row in rows]


def _mark(snippet: tantivy.Snippet) -> str:
    """The snippet with each matching word in square brackets."""
    text = snippet.fragment().encode()  # positions are counted in bytes
    parts, done = [], 0
    for found in snippet.highlighted():
        parts += [text[done : found.start], b"[", text[found.start : found.end], b"]"]
        done = found.end
    return b"".join([*parts, text[done:]]).decode()


def iter_pages(store: Store, doc_id: int | None) -> Iterator[dict]:
    """Pages with their text, in document and page order."""
    searcher = store.searcher
    titles = {doc["doc_id"]: doc["title"] for doc in _records(searcher, "document")}
    query = _term("kind", "page")
    if doc_id is not None:
        query = _all(query, _term("doc_id", doc_id))
    found = searcher.search(query, limit=max(1, searcher.num_docs), count=False)
    addresses = [address for _, address in found.hits]
    places = zip(
        searcher.fast_field_values("doc_id", addresses),
        searcher.fast_field_values("page", addresses),
        addresses,
    )
    for number, page, address in sorted(places, key=lambda place: place[:2]):
        yield {
            "doc_id": number,
            "title": titles[number],
            "page": page,
            "content": searcher.doc(address).get_first("content"),
        }


def page_range(store: Store, doc_id: int, start: int, end: int) -> list[dict]:
    within = Query.range_query(SCHEMA, "page", tantivy.FieldType.Integer, start, end)
    pages = [
        {"page": page.get_first("page"), "content": page.get_first("content")}
        for page in _fetch(store.searcher, _all(_term("doc_id", doc_id), within))
    ]
    return sorted(pages, key=lambda page: page["page"])


def set_catalogue(store: Store, doc: Document) -> None:
    old = _records(store.searcher, "document", doc.path)
    if not old:
        return
    entry = {name: getattr(doc, name) for name in ("title", "doc_type", "doc_date", "summary")}

    def change(writer: tantivy.IndexWriter) -> None:
        _delete(writer, doc.path, "document")
        _add_record(writer, "document", old[0] | entry)

    store.write(change)


def document_hashes(store: Store) -> dict[str, str]:
    return {doc["path"]: doc["sha256"] for doc in _records(store.searcher, "document")}


def file_records(store: Store) -> dict[str, dict]:
    return {record["path"]: record for record in _records(store.searcher, "file")}


# Applied after sorting by path, so files that tie stay in path order.
FILE_ORDERS: dict[str, tuple[Callable[[dict], object], bool]] = {
    "newest": (lambda file: (file["updated_at"], file["doc_id"] or 0), True),
    "name": (lambda file: file["path"].casefold(), False),
    "pages": (lambda file: file["page_count"] or 0, True),
    "size": (lambda file: file["size"], True),
}
SEARCHED = ("path", "title", "doc_type", "doc_date", "summary")
CATALOGUED = ("doc_id", "title", "doc_type", "doc_date", "summary", "page_count")


def find_files(
    store: Store,
    text: str = "",
    status: str = "",
    order: str = "newest",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict], dict[str, int]]:
    """One page of files, and how many match text by status.

    Every word of text must appear in the path, title, type, date or summary.
    """
    searcher = store.searcher
    documents = {doc["path"]: doc for doc in _records(searcher, "document")}
    words = text.casefold().split()
    files = []
    for record in _records(searcher, "file"):
        doc = documents.get(record["path"], {})
        file = record | {name: doc.get(name) for name in CATALOGUED}
        file["updated_at"] = doc.get("ingested_at") or record["updated_at"]
        described = " ".join(file[name] or "" for name in SEARCHED).casefold()
        if all(word in described for word in words):
            files.append(file)
    counts = dict(Counter(file["status"] for file in files))
    key, descending = FILE_ORDERS[order]
    chosen = sorted(
        (file for file in files if not status or file["status"] == status),
        key=key,
        reverse=descending,
    )
    return chosen[offset : offset + limit], counts


def record_file(
    store: Store,
    path: str,
    sha256: str,
    size: int,
    mtime_ns: int,
    status: str,
    duplicate_of: str | None = None,
    error: str | None = None,
) -> None:
    """Insert or update a file's entry. An entry that has not changed is left alone."""
    values = {
        "path": path,
        "sha256": sha256,
        "size": size,
        "mtime_ns": mtime_ns,
        "status": status,  # ingested, duplicate or failed
        "duplicate_of": duplicate_of,
        "error": error,
    }
    found = _records(store.searcher, "file", path)
    old = found[0] if found else {}
    if old and old | values == old:
        return
    now = _now()
    record = values | {"first_seen": old.get("first_seen", now), "updated_at": now}

    def change(writer: tantivy.IndexWriter) -> None:
        _delete(writer, path, "file")
        _add_record(writer, "file", record)

    store.write(change)


def forget_file(store: Store, path: str) -> None:
    store.write(lambda writer: _delete(writer, path, "file"))


def _add_page(writer: tantivy.IndexWriter, path: str, doc_id: int, number: int, content: str) -> None:
    page = tantivy.Document()
    page.add_text("kind", "page")
    page.add_text("path", path)
    page.add_integer("doc_id", doc_id)
    page.add_integer("page", number)
    page.add_text("content", content)
    writer.add_document(page)


def set_page(store: Store, doc_id: int, number: int, content: str) -> None:
    """Replace the text of one page. The document keeps its id."""
    document = get_document(store, doc_id)
    if document is None:
        return

    def change(writer: tantivy.IndexWriter) -> None:
        writer.delete_documents_by_query(
            _all(_term("kind", "page"), _term("doc_id", doc_id), _term("page", number))
        )
        _add_page(writer, document["path"], doc_id, number, content)

    store.write(change)


def replace_document(store: Store, doc: Document, pages: Sequence[str]) -> None:
    """Insert a document and one entry per page, replacing any earlier version atomically."""
    doc_id = max((old["doc_id"] for old in list_documents(store)), default=0) + 1
    record = asdict(doc) | {"doc_id": doc_id, "page_count": len(pages), "ingested_at": _now()}

    def change(writer: tantivy.IndexWriter) -> None:
        _delete(writer, doc.path, "page", "document")
        for number, content in enumerate(pages, start=1):
            _add_page(writer, doc.path, doc_id, number, content)
        _add_record(writer, "document", record)

    store.write(change)


def delete_document(store: Store, path: str) -> None:
    store.write(lambda writer: _delete(writer, path, "page", "document"))
