"""What was read from the files: pages, documents and file records, with who may see them.

An agent that searches by words keeps them in a Tantivy index, which is below. One that searches by meaning keeps
them in LanceDB, which is in lance.py, and has no Tantivy index. In both, the three kinds of record are together, so
that a single commit replaces a document and its pages. Both can always be rebuilt from the original files.
"""

import contextlib
import json
import re
import shutil
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import tantivy
from tantivy import Filter, Occur, Query

from . import filelock
from .config import LANCEDB, MEMORY_INDEX

WRITER_BYTES = 50_000_000
SNIPPET_CHARS = 200
SNIPPET_CONTEXT = 80  # characters on each side of an exact match
MATCHES_PER_PAGE = 3
ANALYZER = "pages"
EXACT_ANALYZER = "exact"
# Word forms of languages other than English: a page that reads as one of them is also indexed by its stems. Each is
# known by its most common words.
LANGUAGES = {
    "german": "der die das und ist nicht mit den von zu ein eine auf für",
    "french": "le la les des est et une pour dans que qui sur pas au",
    "spanish": "el los las que por para con una del es se al como",
    "italian": "il che per una del sono della non gli nel di con",
    "portuguese": "os das que para com uma não dos é em ao pelo",
    "dutch": "het een van voor niet zijn op dat met de en wordt",
}
ENGLISH = "the and of to is in that for with are on be as this"
NEAR = 10  # words of a query this close together count for more


def _schema(about: bool = True) -> tantivy.Schema:
    """Without about, that of earlier versions, whose indexes are converted."""
    builder = (
        tantivy.SchemaBuilder()
        .add_text_field("kind", tokenizer_name="raw", index_option="basic")
        .add_text_field("path", tokenizer_name="raw", index_option="basic")
        .add_integer_field("doc_id", stored=True, indexed=True, fast=True)
        .add_integer_field("page", stored=True, indexed=True, fast=True)
        .add_text_field("content", stored=True, tokenizer_name=ANALYZER)
        .add_text_field("exact", tokenizer_name=EXACT_ANALYZER)  # the same text, as written
        .add_bytes_field("data", stored=True)  # JSON of a document or file record
    )
    if about:  # what its document is called and about: searched with the page, never shown as part of it
        builder.add_text_field("about", tokenizer_name=ANALYZER)
        for language in LANGUAGES:
            builder.add_text_field(f"in_{language}", tokenizer_name=f"{ANALYZER}_{language}")
    return builder.build()


# A word found only in what the document is about counts for less than one on the page.
ABOUT_WEIGHT = 0.3


def _about(document: dict) -> str:
    """The title and summary. A title that is only the file's name is left out: a copy of the file in another
    datasource has another name, and someone who may see only that one must not find pages by this one."""
    title = document.get("title") or ""
    if title == PurePosixPath(document["path"]).stem:
        title = ""
    return " ".join(part for part in (title, document.get("summary")) if part)


def language_of(text: str) -> str:
    """Of LANGUAGES, the one that the text is in, or nothing for English and what cannot be told."""
    words = re.findall(r"\w+", text[:4000].lower())
    hits = {name: sum(word in common for word in words) for name, common in _COMMON.items()}
    best = max(hits, key=hits.get)
    return "" if best == "english" or hits[best] < 3 else best


_COMMON = {"english": frozenset(ENGLISH.split())} | {name: frozenset(words.split()) for name, words in LANGUAGES.items()}


def _analyzer(language: str = "english") -> tantivy.TextAnalyzer:
    """Split at punctuation, ignore case and accents, and match word forms."""
    return (
        tantivy.TextAnalyzerBuilder(tantivy.Tokenizer.simple())
        .filter(Filter.remove_long(255))
        .filter(Filter.lowercase())
        .filter(Filter.ascii_fold())
        .filter(Filter.stemmer(language))
        .build()
    )


def _exact_analyzer() -> tantivy.TextAnalyzer:
    """Keep words as written, and every punctuation mark as a word of its own.

    So 147(5) is found in 147(5)(a), but not in 147.5. Case and accents are still ignored.
    """
    return (
        tantivy.TextAnalyzerBuilder(tantivy.Tokenizer.regex(r"\w+|[^\w\s]"))
        .filter(Filter.remove_long(255))
        .filter(Filter.lowercase())
        .filter(Filter.ascii_fold())
        .build()
    )


SCHEMA = _schema()
EXACT = _exact_analyzer()


def _register(index: tantivy.Index) -> None:
    index.register_tokenizer(ANALYZER, _analyzer())
    for language in LANGUAGES:
        index.register_tokenizer(f"{ANALYZER}_{language}", _analyzer(language))
    index.register_tokenizer(EXACT_ANALYZER, EXACT)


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
    address: str | None = None  # where a saved web page is from


class Store:
    """One handle on what was read. It sees every commit, unless it is a snapshot."""

    def __init__(self, snapshot: bool, sources: Collection[str] | None):
        self._fixed = self._latest() if snapshot else None
        self._snapshot = snapshot
        # With sources, the documents of only those datasources, as they are to be shown. This
        # is what keeps the rest from whoever asks, so every read below has to go by it.
        self.shown: dict[int, dict] | None = None
        if sources is not None:
            assert snapshot, "only a snapshot can be limited"
            self.shown = _shown(self, self._fixed, sources)

    @property
    def view(self):
        """All there is at one moment."""
        return self._fixed if self._snapshot else self._latest()

    def _latest(self):
        raise NotImplementedError

    def records(self, view, kind: str, path: str | None = None) -> list[dict]:
        """The documents or the files, by path, whoever may see them."""
        raise NotImplementedError

    def pages(self, view, doc_id: int | None, start: int | None = None, end: int | None = None) -> Iterator[tuple]:
        """doc_id, page and text of the pages that may be seen, in this order."""
        raise NotImplementedError

    def put(
        self,
        path: str,
        kinds: Collection[str],
        page: int | None = None,
        pages: Sequence[tuple[int, int, str]] = (),
        records: Sequence[tuple[str, dict]] = (),
    ) -> None:
        """Replace what there is of these kinds for a path, or only one page, in one commit or not at all."""
        if self._snapshot:
            raise RuntimeError("A snapshot is read-only.")
        self._put(path, kinds, page, pages, records)

    def _put(self, path, kinds, page, pages, records) -> None:
        raise NotImplementedError

    def tidy(self) -> None:
        """Called now and then, for what is no longer needed on the disk."""

    def close(self) -> None:
        raise NotImplementedError


class WordIndex(Store):
    """Tantivy. It allows one writer at a time, across processes. The writer is opened at the first
    write and let go by close().
    """

    def __init__(self, path: str, snapshot: bool = False, sources: Collection[str] | None = None):
        try:
            if path != MEMORY_INDEX:
                Path(path).mkdir(parents=True, exist_ok=True)
                _convert(Path(path))
            self._index = tantivy.Index(SCHEMA, path=None if path == MEMORY_INDEX else path)
        except (ValueError, OSError) as exc:
            raise IndexUnusable(
                f"Cannot open the index in {path} ({exc}). If another version made it, "
                "delete that folder and ingest again."
            ) from exc
        _register(self._index)
        self._writer: tantivy.IndexWriter | None = None
        super().__init__(snapshot, sources)

    def _latest(self) -> tantivy.Searcher:
        self._index.reload()
        return self._index.searcher()

    def parse(self, text: str, fuzzy: bool = False) -> Query:
        """fuzzy: words of the page may differ from those asked for by a letter."""
        # Typing mistakes are looked for among the words as written, since a stem can be far from a misspelt word.
        fields = ["exact"] if fuzzy else ["content", "about", *(f"in_{language}" for language in LANGUAGES)]
        try:
            return self._index.parse_query(
                text, fields, field_boosts={} if fuzzy else {"about": ABOUT_WEIGHT}, conjunction_by_default=True,
                fuzzy_fields={name: (False, 1, True) for name in fields} if fuzzy else {})
        except ValueError as exc:
            raise BadQuery(str(exc)) from exc

    def parse_near(self, words: list[str]) -> Query:
        return self._index.parse_query(f'"{" ".join(words)}"~{NEAR}', ["content"])

    def records(self, view: tantivy.Searcher, kind: str, path: str | None = None) -> list[dict]:
        query = _term("kind", kind)
        if path is not None:
            query = _all(query, _term("path", path))
        found = view.search(query, limit=max(1, view.num_docs), count=False)
        records = [json.loads(view.doc(address).get_first("data")) for _, address in found.hits]
        return sorted(records, key=lambda record: record["path"])

    def pages(
        self, view: tantivy.Searcher, doc_id: int | None, start: int | None = None, end: int | None = None
    ) -> Iterator[tuple]:
        queries = _pages(self, doc_id)
        if start is not None:
            queries.append(Query.range_query(SCHEMA, "page", tantivy.FieldType.Integer, start, end))
        found = view.search(_all(*queries), limit=max(1, view.num_docs), count=False)
        addresses = [address for _, address in found.hits]
        places = zip(
            view.fast_field_values("doc_id", addresses),
            view.fast_field_values("page", addresses),
            addresses,
        )
        for number, page, address in sorted(places, key=lambda place: place[:2]):
            yield number, page, view.doc(address).get_first("content")

    def _put(self, path, kinds, page, pages, records) -> None:
        if self._writer is None:
            try:
                self._writer = self._index.writer(WRITER_BYTES, num_threads=1)
            except ValueError as exc:
                raise IndexBusy("Another process is writing to the index; try again later.") from exc
        try:
            only = [] if page is None else [_term("page", page)]
            for kind in kinds:
                self._writer.delete_documents_by_query(_all(_term("kind", kind), _term("path", path), *only))
            about = ""
            if pages:
                given = [record for kind, record in records if kind == "document"]
                about = _about(next(iter(given or self.records(self.view, "document", path)), {"path": path}))
            for doc_id, number, content in pages:
                _add_page(self._writer, path, doc_id, number, content, about)
            for kind, record in records:
                _add_record(self._writer, kind, record)
            self._writer.commit()
        except BaseException:
            self._writer.rollback()
            raise

    def close(self) -> None:
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.wait_merging_threads()  # this also releases the lock


def _convert(path: Path) -> None:
    """Makes the index of an earlier version into one of this version, from what it holds, so that no document
    has to be read again. Anything that is not such an index is left alone."""
    if not (path / "meta.json").is_file():
        return
    with (path.parent / f"{path.name}.lock").open("w") as lock:
        while True:  # another process may be converting it, and this one waits for that
            try:
                filelock.lock(lock)
                break
            except OSError:
                time.sleep(0.1)
        try:
            meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
            if "about" in [field["name"] for field in meta["schema"]]:
                return
            old = tantivy.Index(_schema(about=False), path=str(path))
        except (ValueError, OSError, KeyError, TypeError):
            return  # not ours to convert; opening it says what is wrong
        _register(old)
        view = old.searcher()
        schema = _schema(about=False)

        def stored(kind: str) -> list:
            found = view.search(Query.term_query(schema, "kind", kind), limit=max(1, view.num_docs), count=False)
            return [view.doc(address) for _, address in found.hits]

        made = path.parent / f"{path.name}.new"
        shutil.rmtree(made, ignore_errors=True)
        made.mkdir()
        new = tantivy.Index(SCHEMA, path=str(made))
        _register(new)
        writer = new.writer(WRITER_BYTES, num_threads=1)
        documents = {}
        for kind in ("document", "file"):
            for one in stored(kind):
                record = json.loads(one.get_first("data"))
                if kind == "document":
                    documents[record["doc_id"]] = record
                _add_record(writer, kind, record)
        for page in stored("page"):
            document = documents[page.get_first("doc_id")]
            _add_page(writer, document["path"], document["doc_id"], page.get_first("page"),
                      page.get_first("content"), _about(document))
        writer.commit()
        writer.wait_merging_threads()
        _move_into(made, path)


def _move_into(made: Path, path: Path) -> None:
    """Puts the index in made in place of the one in path. File by file, as Windows does not rename a folder in which
    a file is open. meta.json, which says what the index holds, goes last, so that it is whole at every moment."""
    before = {file.name for file in path.iterdir() if file.is_file()}
    new = sorted((file for file in made.iterdir() if not file.name.endswith(".lock")), key=lambda f: f.name == "meta.json")
    for file in new:
        file.replace(path / file.name)
    for name in before - {file.name for file in new}:
        if not name.endswith(".lock"):
            with contextlib.suppress(OSError):  # still open somewhere; it takes room and does no harm
                (path / name).unlink()
    shutil.rmtree(made, ignore_errors=True)


def _open(index_path: str, **options) -> Store:
    if index_path.startswith(LANCEDB):
        from . import lance  # large, and only needed here

        return lance.Library(index_path.removeprefix(LANCEDB), **options)
    return WordIndex(index_path, **options)


def connect(index_path: str) -> Store:
    return _open(index_path)


def snapshot(index_path: str, sources: Collection[str] | None = None) -> Store:
    """A read-only handle that keeps seeing the index as it is now.

    Ingestion can replace documents, and so their ids, while a question is being answered.
    With sources, everything outside those datasources might as well not exist.
    """
    return _open(index_path, snapshot=True, sources=sources)


def _term(field: str, value: str | int) -> Query:
    return Query.term_query(SCHEMA, field, value)


def _all(*queries: Query) -> Query:
    return Query.boolean_query([(Occur.Must, query) for query in queries])


def _source(path: str) -> str:
    """The datasource of a document, which its path starts with."""
    return path.split("/", 1)[0] if "/" in path else ""


def _shown(store: Store, view, sources: Collection[str]) -> dict[int, dict]:
    """The documents with a copy in one of the datasources, by id.

    Files with the same content are indexed once, under the path of one of them. If that one is
    out of bounds, the document goes by a copy that is not.
    """
    copies: dict[str, str] = {}
    for record in store.records(view, "file"):  # by path, so the first is always the same one
        if record["status"] == "duplicate" and _source(record["path"]) in sources:
            copies.setdefault(record["duplicate_of"], record["path"])
    shown = {}
    for doc in store.records(view, "document"):
        if _source(doc["path"]) not in sources:
            if doc["path"] not in copies:
                continue
            path = copies[doc["path"]]
            if doc["title"] == PurePosixPath(doc["path"]).stem:  # only the other file's name
                doc["title"] = PurePosixPath(path).stem
            doc["path"] = path
        shown[doc["doc_id"]] = doc
    return shown


def _documents(store: Store, view, path: str | None = None) -> list[dict]:
    if store.shown is None:
        return store.records(view, "document", path)
    documents = [dict(doc) for doc in store.shown.values() if path in (None, doc["path"])]
    return sorted(documents, key=lambda doc: doc["path"])


def _files(store: Store, view, path: str | None = None) -> list[dict]:
    if store.shown is not None:  # these name the copies elsewhere
        raise RuntimeError("Files cannot be listed for only some datasources.")
    return store.records(view, "file", path)


def _pages(store: WordIndex, doc_id: int | None = None) -> list[Query]:
    """What every search for pages must include: only pages, and only those that may be seen."""
    queries = [_term("kind", "page")]
    if doc_id is not None:
        queries.append(_term("doc_id", doc_id))
    if store.shown is not None:
        ids = list(store.shown)
        queries.append(Query.term_set_query(SCHEMA, "doc_id", ids) if ids else Query.empty_query())
    return queries


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _add_record(writer: tantivy.IndexWriter, kind: str, record: dict) -> None:
    entry = tantivy.Document()
    entry.add_text("kind", kind)
    entry.add_text("path", record["path"])
    entry.add_bytes("data", json.dumps(record).encode())
    writer.add_document(entry)


def list_documents(store: Store) -> list[dict]:
    return sorted(_documents(store, store.view), key=lambda record: record["doc_id"])


def get_document(store: Store, doc_id: int) -> dict | None:
    return next((doc for doc in list_documents(store) if doc["doc_id"] == doc_id), None)


def _ranked(
    store: WordIndex, query: Query, doc_id: int | None, limit: int
) -> Iterator[tuple[float, dict, tantivy.Document]]:
    """Score, result and stored page of the best matches."""
    # Which pages may match must not change how they are ranked, so these score nothing.
    filters = _pages(store, doc_id)
    matching = _all(query, *(Query.const_score_query(f, 0.0) for f in filters))

    searcher = store.view
    titles = {doc["doc_id"]: doc["title"] for doc in _documents(store, searcher)}
    for score, address in searcher.search(matching, limit=limit, count=False).hits:
        page = searcher.doc(address)
        number = page.get_first("doc_id")
        yield score, {
            "doc_id": number, "title": titles[number], "page": page.get_first("page")
        }, page


def _in_order(rows: list[tuple[float, dict]]) -> list[dict]:
    rows.sort(key=lambda row: (-row[0], row[1]["doc_id"], row[1]["page"]))
    return [row for _, row in rows]


def search_pages(store: WordIndex, text: str, doc_id: int | None, limit: int, fuzzy: bool = False) -> list[dict]:
    """BM25-ranked pages. Raises BadQuery if the query syntax cannot be parsed."""
    query = store.parse(text, fuzzy)
    snippets = tantivy.SnippetGenerator.create(store.view, query, SCHEMA, "content")
    snippets.set_max_num_chars(SNIPPET_CHARS)
    words = re.findall(r"\w+", text)
    if len(words) > 1 and text.split() == words and not {"AND", "OR", "NOT"} & set(words):
        # Pages with the words close together come before pages where they are scattered.
        near = store.parse_near(words)
        query = Query.boolean_query([(tantivy.Occur.Must, query), (tantivy.Occur.Should, near)])
    rows = []
    for score, row, page in _ranked(store, query, doc_id, limit):
        if score > 0:  # a query such as * matches every page and says nothing
            rows.append((score, row | {"snippet": _mark(snippets.snippet_from_doc(page))}))
    return _in_order(rows)


def search_exact(store: WordIndex, text: str, doc_id: int | None, limit: int) -> list[dict]:
    """Pages with this text as written, best first. In a word, * stands for any letters.

    Spaces and line breaks do not count. Raises BadQuery if there is nothing to look for, or
    if * fits too many words.
    """
    terms = _exact_terms(text)
    if not terms:
        raise BadQuery("there is nothing to look for")
    patterns = [".*".join(re.escape(part) for part in term) for term in terms]
    if all(len(term) == 1 for term in terms):
        words = [term[0] for term in terms]
        query = _term("exact", words[0])
        if len(words) > 1:
            query = Query.phrase_query(SCHEMA, "exact", words)
    elif len(terms) == 1:
        query = Query.regex_query(SCHEMA, "exact", patterns[0])
    else:
        query = Query.regex_phrase_query(SCHEMA, "exact", patterns)
    match = _exact_pattern(terms)
    try:
        return _in_order([
            (score, row | {"snippet": _around(match, page.get_first("content"))})
            for score, row, page in _ranked(store, query, doc_id, limit)
        ])
    except ValueError as exc:
        raise BadQuery(str(exc)) from exc


def _exact_terms(text: str) -> list[list[str]]:
    """Each word as the index holds it, split where a * stands for any letters."""
    terms = []
    for term in re.findall(r"[\w*]*\w[\w*]*|[^\w\s]", text):
        if term == "*":
            terms.append(["*"])
            continue
        terms.append(["".join(EXACT.analyze(part)) for part in term.split("*")])
    return terms


def _exact_pattern(terms: list[list[str]]) -> re.Pattern:
    """The same match on the text of a page, to show where it is."""
    parts = []
    for term in terms:
        body = r"\w*".join(re.escape(part) for part in term)
        word = any(re.search(r"\w", part) for part in term)
        parts.append(rf"(?<!\w){body}(?!\w)" if word else body)
    return re.compile(r"\s*".join(parts), re.IGNORECASE)


def _fold(text: str) -> str:
    """Without accents, and with plain quotes and hyphens. The length stays the same."""
    if text.isascii():
        return text
    plain = {"‘": "'", "’": "'", "“": '"', "”": '"', **dict.fromkeys("‐‑‒–—", "-")}
    return "".join(plain.get(c) or unicodedata.normalize("NFKD", c)[0] for c in text)


def _around(match: re.Pattern, content: str) -> str:
    """The first few places where the text stands on the page, in square brackets."""
    excerpts = []
    for found in match.finditer(_fold(content)):
        start, end = found.span()
        before = content[max(0, start - SNIPPET_CONTEXT) : start]
        after = content[end : end + SNIPPET_CONTEXT]
        excerpts.append(f"{before}[{content[start:end]}]{after}")
        if len(excerpts) == MATCHES_PER_PAGE:
            break
    return " … ".join(excerpts) or content[:SNIPPET_CHARS]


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
    view = store.view
    titles = {doc["doc_id"]: doc["title"] for doc in _documents(store, view)}
    for number, page, content in store.pages(view, doc_id):
        yield {"doc_id": number, "title": titles[number], "page": page, "content": content}


def page_range(store: Store, doc_id: int, start: int, end: int) -> list[dict]:
    found = store.pages(store.view, doc_id, start, end)
    return [{"page": page, "content": content} for _, page, content in found]


def set_catalogue(store: Store, doc: Document) -> None:
    old = _documents(store, store.view, doc.path)
    if not old:
        return
    entry = {name: getattr(doc, name) for name in ("title", "doc_type", "doc_date", "summary")}
    record = old[0] | entry
    # Search by words keeps the title and summary with each page, so the pages are written again.
    pages = [(record["doc_id"], number, content) for _, number, content in store.pages(store.view, record["doc_id"])] \
        if isinstance(store, WordIndex) else []
    store.put(doc.path, ["page", "document"] if pages else ["document"], pages=pages, records=[("document", record)])


def set_address(store: Store, doc_id: int, address: str) -> None:
    """The web page that a document is on."""
    if old := get_document(store, doc_id):
        store.put(old["path"], ["document"], records=[("document", old | {"address": address})])


def document_hashes(store: Store) -> dict[str, str]:
    return {doc["path"]: doc["sha256"] for doc in _documents(store, store.view)}


def file_records(store: Store) -> dict[str, dict]:
    return {record["path"]: record for record in _files(store, store.view)}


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
    searcher = store.view
    documents = {doc["path"]: doc for doc in _documents(store, searcher)}
    words = text.casefold().split()
    files = []
    for record in _files(store, searcher):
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
    found = _files(store, store.view, path)
    old = found[0] if found else {}
    if old and old | values == old:
        return
    now = _now()
    record = values | {"first_seen": old.get("first_seen", now), "updated_at": now}
    store.put(path, ["file"], records=[("file", record)])


def forget_file(store: Store, path: str) -> None:
    store.put(path, ["file"])


def _add_page(writer: tantivy.IndexWriter, path: str, doc_id: int, number: int, content: str, about: str) -> None:
    page = tantivy.Document()
    page.add_text("kind", "page")
    page.add_text("path", path)
    page.add_integer("doc_id", doc_id)
    page.add_integer("page", number)
    page.add_text("content", content)
    page.add_text("exact", content)
    page.add_text("about", about)
    if language := language_of(content):
        page.add_text(f"in_{language}", content)
    writer.add_document(page)


def set_page(store: Store, doc_id: int, number: int, content: str) -> None:
    """Replace the text of one page. The document keeps its id."""
    document = get_document(store, doc_id)
    if document is not None:
        store.put(document["path"], ["page"], page=number, pages=[(doc_id, number, content)])


def replace_document(store: Store, doc: Document, pages: Sequence[str]) -> None:
    """Insert a document and one entry per page, replacing any earlier version atomically."""
    doc_id = max((old["doc_id"] for old in list_documents(store)), default=0) + 1
    record = asdict(doc) | {"doc_id": doc_id, "page_count": len(pages), "ingested_at": _now()}
    numbered = [(doc_id, number, content) for number, content in enumerate(pages, start=1)]
    store.put(doc.path, ["page", "document"], pages=numbered, records=[("document", record)])


def delete_document(store: Store, path: str) -> None:
    store.put(path, ["page", "document"])
