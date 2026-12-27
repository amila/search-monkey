"""Search by meaning: pages cut into pieces, their vectors, and the pages closest to a query.

The vectors are in LanceDB (lance.py), beside the pages. They are kept by the hash of a document, with a table for each
model. So a renamed file costs no calls, and a change of model keeps the earlier vectors until the new ones are
complete. Which documents may be searched is always up to the store, which also has the text.

There is no index of the vectors: every search compares all that it may see, which is exact, and takes about
a tenth of a second for 36,000.
"""

import hashlib
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from . import store
from .config import LANCEDB, Settings
from .lance import LIBRARY, Folder
from .lance import text as _text
from .llm import Embedder, LLMError, build_embedder

PIECE_CHARS = 1200  # about a third of a full page
OVERLAP_CHARS = 200
PAGE_TOKENS = 1800  # the most of a page in one piece; small models read 2,048 tokens and leave out the rest unasked
CUTS = {  # part of what the vectors are kept by, so give a way of cutting another name when it changes
    "passages": f"{PIECE_CHARS}-{OVERLAP_CHARS}", "sentences": f"sentences-{PIECE_CHARS}", "pages": f"pages-{PAGE_TOKENS}",
}
BATCH = 32  # pieces for each call
TIDY_AFTER = 50  # calls; each leaves a small file and a version of the table
SNIPPET_CHARS = 300
GIVE_UP_AFTER = 2  # documents in a row: the model server is down, or lacks the model


class NotReady(LLMError):
    """Nothing can be searched yet. It ends the question: an answer of "Not found" would be wrong."""


def model_id(settings: Settings) -> str:
    """Vectors can only be compared if they were made in the same way."""
    return f"{settings.embedding_provider}/{settings.embedding_model}/{CUTS[settings.chunks]}"


def _among(documents: list[dict]) -> str:
    return f"document IN ({', '.join(_text(doc['sha256']) for doc in documents)})"


class _Vectors:
    """The table of one model. A row is a piece of a page. A page without text has one row without a vector,
    which says that it was seen."""

    def __init__(self, settings: Settings):
        self._name = "m" + hashlib.sha256(model_id(settings).encode()).hexdigest()[:20]
        self._table = None
        with self._errors():
            self._folder = Folder(Path(settings.index_path.removeprefix(LANCEDB)))
            self._table = self._folder.table(self._name)

    @contextmanager
    def _errors(self) -> Iterator[None]:
        """As an error that ends a question. The model would take it for "Not found"."""
        try:
            yield
        except store.IndexUnusable as exc:
            raise LLMError(str(exc)) from exc

    @contextmanager
    def _using(self) -> Iterator[None]:
        with self._errors(), self._folder.using():
            if self._table is not None:
                self._table.checkout_latest()  # the version of a moment ago may have been tidied away
            yield

    def seen(self, documents: list[dict] | None = None) -> dict[str, dict[int, str]]:
        """By document, the hash of the text of each page that is here."""
        found: dict[str, dict[int, str]] = {}
        if self._table is None or documents == []:
            return found
        with self._using():
            query = self._table.search().select(["document", "page", "text_hash"])
            rows = (query.where(_among(documents)) if documents else query).to_arrow()
        for document, page, text_hash in zip(*(rows[name].to_pylist() for name in ("document", "page", "text_hash"))):
            found.setdefault(document, {})[page] = text_hash
        return found

    def _fits(self, vector: list[float]) -> None:
        if self._table is not None and self._table.schema.field("vector").type.list_size != len(vector):
            raise LLMError("The embedding model gives vectors of another length than before. "
                           f"Stop the agent, delete {self._folder.path} and start it again")

    def put(self, document: str, stale: list[int], rows: list[dict], length: int) -> None:
        import pyarrow as pa

        for vector in (row["vector"] for row in rows if row["vector"]):
            self._fits(vector)
        with self._using():
            if self._table is None:
                self._table = self._folder.db.create_table(self._name, schema=pa.schema([
                    ("document", pa.string()),  # the hash of the file
                    ("page", pa.int32()),
                    ("text_hash", pa.string()),  # a page can gain text that is read from its pictures
                    ("start", pa.int32()), ("stop", pa.int32()),
                    ("vector", pa.list_(pa.float32(), length)),
                ]))
            if stale:
                self._table.delete(f"document = {_text(document)} AND page IN ({', '.join(map(str, stale))})")
            self._table.add([{"document": document} | row for row in rows])

    def tidy(self) -> None:
        """Joins the small files, and removes what was deleted from the disk too."""
        if self._table is not None:
            with self._using():
                self._table.optimize(cleanup_older_than=timedelta(milliseconds=1), delete_unverified=True)

    def keep(self, documents: list[dict], complete: bool) -> None:
        """Forgets every other document, for every model. complete: the other models are not needed any more."""
        with self._using():
            for name in self._folder.db.list_tables():
                if name == LIBRARY:
                    continue
                if name != self._name and complete:  # until then, going back to that model costs nothing
                    self._folder.db.drop_table(name)
                    continue
                table = self._folder.db.open_table(name)
                gone = f"NOT ({_among(documents)})" if documents else "true"
                if table.count_rows(gone):
                    table.delete(gone)
                    table.optimize(cleanup_older_than=timedelta(milliseconds=1), delete_unverified=True)

    def closest(self, vector: list[float], documents: list[dict], limit: int) -> list[dict]:
        """The best piece of each of the closest pages, best first."""
        self._fits(vector)
        many = limit * 4
        while True:
            with self._using():
                rows = (
                    self._table.search(vector).distance_type("cosine").where(_among(documents), prefilter=True)
                    .limit(many).select(["document", "page", "start", "stop", "_distance"]).to_list()
                )
            rows.sort(key=lambda row: (row["_distance"], row["document"], row["page"]))
            best: dict[tuple[str, int], dict] = {}
            for row in rows:
                best.setdefault((row["document"], row["page"]), row)
            if len(best) >= limit or len(rows) < many:
                return list(best.values())[:limit]
            many *= 4


def pieces(text: str, chunks: str = "passages") -> list[tuple[int, int]]:
    """Where each piece starts and stops. chunks: one of CHUNKS."""
    # Without the spaces that line up columns, or a table would make many nearly empty pieces.
    words = [found.span() for found in re.finditer(r"\S{1,100}", text)]
    if chunks == "sentences":
        return _by_sentence(text, words)
    if chunks == "pages" and sum(_tokens(text[start:stop]) for start, stop in words) <= PAGE_TOKENS:
        return [(words[0][0], words[-1][1])] if words else []
    if chunks == "pages":
        return _packed(words, [_tokens(text[start:stop]) for start, stop in words], PAGE_TOKENS, PAGE_TOKENS // 8)
    return _packed(words, [stop - start + 1 for start, stop in words], PIECE_CHARS, OVERLAP_CHARS)


def _packed(spans: list[tuple[int, int]], sizes: list[int], most: int, overlap: int) -> list[tuple[int, int]]:
    """As many as fit in each piece. The next one repeats at least overlap, so that nothing is only ever cut."""
    found, first = [], 0
    while first < len(spans):
        size, last = 0, first
        while last < len(spans) and size < most:
            size += sizes[last]
            last += 1
        found.append((spans[first][0], spans[last - 1][1]))
        if last == len(spans):
            break
        back, first = 0, last
        while back < overlap:
            first -= 1
            back += sizes[first]
    return found


def _tokens(word: str) -> int:
    """A careful guess. Figures and signs, and letters of other scripts, can take one each."""
    letters = len(re.findall("[A-Za-z]", word))
    return len(word) - letters + (letters + 3) // 4


# After a full stop and the like, or at the end of a table row, which has wide gaps and seldom a full stop.
SENTENCE_END = re.compile(r"""[.!?]["'”’)\]]*(?=\s)|[。！？]|\S {2,}\S.*$|\n(?=[ \t]*\n)""", re.MULTILINE)


def _by_sentence(text: str, words: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Whole sentences up to the size of a passage. The next piece repeats the last one, unless it is long."""
    sentences: list[list[tuple[int, int]]] = [[]]
    ends = [found.end() for found in SENTENCE_END.finditer(text)]
    for word in words:
        while ends and ends[0] <= word[0]:
            ends.pop(0)
            if sentences[-1]:
                sentences.append([])
        sentences[-1].append(word)
    found: list[tuple[int, int]] = []
    held: list[tuple[int, int, int]] = []  # start, stop and size of the sentences of the next piece
    fresh = False  # whether any of them is not in an earlier piece
    for sentence in filter(None, sentences):
        size = sum(stop - start + 1 for start, stop in sentence)
        if fresh and sum(one[2] for one in held) + size > PIECE_CHARS:
            found.append((held[0][0], held[-1][1]))
            held, fresh = [held[-1]] if held[-1][2] <= 2 * OVERLAP_CHARS else [], False
        if size > PIECE_CHARS:  # or it may be no sentence at all
            found += _packed(sentence, [stop - start + 1 for start, stop in sentence], PIECE_CHARS, OVERLAP_CHARS)
            held, fresh = [], False
            continue
        held.append((sentence[0][0], sentence[-1][1], size))
        fresh = True
    if fresh:
        found.append((held[0][0], held[-1][1]))
    return found


def _plain(text: str) -> str:
    return re.sub(r"[^\S\n]{2,}", "  ", text)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _checked(vectors: list[list[float]]) -> list[list[float]]:
    if not all(any(vector) for vector in vectors):
        raise LLMError("The embedding model gave an empty vector")
    return vectors


def _embed_pages(vectors: _Vectors, embedder: Embedder, document: str, pages: list[tuple[int, str, list]],
                 stale: list[int]) -> None:
    """All of these pages at once, so that a page is there whole or not at all."""
    # If all are blank, a word still tells how long the vectors of this model are.
    texts = [_plain(text[start:stop]) for _, text, spans in pages for start, stop in spans] or ["page"]
    made: list[list[float]] = []
    for at in range(0, len(texts), BATCH):
        made += _checked(embedder.embed(texts[at : at + BATCH]))
    left = iter(made)
    rows = [
        {"page": number, "text_hash": _hash(text), "start": start, "stop": stop, "vector": next(left) if stop else None}
        for number, text, spans in pages for start, stop in spans or [(0, 0)]
    ]
    vectors.put(document, stale, rows, len(made[0]))


def _batches(pages: list[tuple[int, str]], chunks: str) -> Iterator[list[tuple[int, str, list]]]:
    """Pages and their pieces, enough for one call at a time, so that little is lost when it is cut short."""
    batch, size = [], 0
    for number, text in pages:
        batch.append((number, text, pieces(text, chunks)))
        size += len(batch[-1][2])
        if size >= BATCH:
            yield batch
            batch, size = [], 0
    if batch:
        yield batch


def prepare(
    conn: store.Store,
    settings: Settings,
    embedder: Embedder,
    progress: Callable[[str], None] = lambda message: None,
    events: Callable[[dict], None] = lambda event: None,
) -> dict[str, str]:
    """Make the vectors that are missing, and drop those no longer needed. Returns failures by path."""
    failed, in_a_row, calls = {}, 0, 0
    documents = sorted(store.list_documents(conn), key=lambda doc: doc["path"])
    vectors = _Vectors(settings)
    seen = vectors.seen()
    for position, doc in enumerate(documents, start=1):
        done = seen.get(doc["sha256"], {})
        todo = [
            (page["page"], page["content"]) for page in store.iter_pages(conn, doc["doc_id"])
            if done.get(page["page"]) != _hash(page["content"])
        ]
        if not todo:
            continue
        progress(f"embedding {doc['path']}")
        events({"event": "embedding", "path": doc["path"], "position": position, "total": len(documents)})
        try:
            for batch in _batches(todo, settings.chunks):
                _embed_pages(vectors, embedder, doc["sha256"], batch, [number for number, *_ in batch if number in done])
                calls += 1
                if calls % TIDY_AFTER == 0:
                    vectors.tidy()
        except LLMError as exc:
            failed[doc["path"]] = str(exc)
            in_a_row += 1
            if in_a_row == GIVE_UP_AFTER:
                break
            continue
        in_a_row = 0
    if calls:
        vectors.tidy()
    vectors.keep(documents, complete=not failed)
    return failed


class Search:
    """The pages closest in meaning to a query."""

    def __init__(self, settings: Settings, embedder: Embedder | None = None):
        self._settings = settings
        self._embedder = embedder or build_embedder(settings)

    def pages(self, conn: store.Store, query: str, doc_id: int | None, limit: int) -> tuple[list[dict], list[int]]:
        """The best pages, and the ids of documents that could not be searched in full yet.

        conn says which documents there are for whoever asks, and no others are looked at.
        """
        documents = store.list_documents(conn)
        if not documents:
            return [], []
        vectors = _Vectors(self._settings)
        seen = vectors.seen(documents)
        if not seen:
            raise NotReady("The documents are still being prepared for search by meaning. Try again in a while. "
                           "If it stays like this, look at the state of the files for a problem.")
        documents = [doc for doc in documents if doc_id in (None, doc["doc_id"])]
        waiting = [
            doc["doc_id"] for doc in documents
            if sum(page <= doc["page_count"] for page in seen.get(doc["sha256"], ())) < doc["page_count"]
        ]
        by_hash = {doc["sha256"]: doc for doc in documents}
        rows = []
        for found in vectors.closest(_checked(self._embedder.embed([query], query=True))[0], documents, limit):
            doc = by_hash[found["document"]]
            for page in store.page_range(conn, doc["doc_id"], found["page"], found["page"]):
                snippet = _plain(page["content"][found["start"] : found["stop"]])[:SNIPPET_CHARS]
                rows.append({"doc_id": doc["doc_id"], "title": doc["title"], "page": page["page"], "snippet": snippet})
        return rows, waiting


def build_search(settings: Settings) -> Search | None:
    """None for an agent that searches by words."""
    return Search(settings) if settings.search == "meaning" else None
