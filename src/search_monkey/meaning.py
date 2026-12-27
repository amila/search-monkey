"""Search by meaning: pages cut into pieces, their vectors, and the pages closest to a query.

The vectors are kept apart from the index, by the hash of a document and the model that made them.
So a renamed file or a rebuilt index costs no calls, and a change of model keeps the earlier
vectors until the new ones are complete. Which documents may be searched is always up to the
index, which also has the text.

SQLite and a plain loop are enough here: 36,000 vectors take about half a second, which is little
beside the model that answers.
"""

import hashlib
import math
import operator
import re
import sqlite3
from array import array
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from pathlib import Path

from . import store
from .config import Settings
from .llm import Embedder, LLMError, build_embedder

VECTORS = "vectors.db"
PIECE_CHARS = 1200  # about a third of a full page; small models read at most 2,048 tokens
OVERLAP_CHARS = 200
CUT = f"{PIECE_CHARS}-{OVERLAP_CHARS}"  # part of what the vectors are kept by
BATCH = 32  # pieces for each call
SNIPPET_CHARS = 300
GIVE_UP_AFTER = 2  # documents in a row: the model server is down, or lacks the model

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY,
    model TEXT NOT NULL,
    document TEXT NOT NULL,  -- the hash of the file
    page INTEGER NOT NULL,
    text_hash TEXT NOT NULL, -- a page can gain text that is read from its pictures
    UNIQUE (model, document, page)
);
CREATE TABLE IF NOT EXISTS pieces (
    page INTEGER NOT NULL REFERENCES pages (id) ON DELETE CASCADE,
    start INTEGER NOT NULL,
    stop INTEGER NOT NULL,
    vector BLOB NOT NULL     -- 32-bit floats, of length 1
);
CREATE INDEX IF NOT EXISTS pieces_of_page ON pieces (page);
"""


class NotReady(LLMError):
    """Nothing can be searched yet. It ends the question: an answer of "Not found" would be wrong."""


def _dot_before_3_12(one, other) -> float:
    return sum(map(operator.mul, one, other))


_dot = getattr(math, "sumprod", _dot_before_3_12)


def vectors_path(settings: Settings) -> Path:
    return settings.catalogue_path.with_name(VECTORS)


def _open(settings: Settings) -> sqlite3.Connection:
    path = vectors_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.execute("PRAGMA journal_mode = WAL")  # questions are answered while vectors are added
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    return db


def model_id(settings: Settings) -> str:
    """Vectors can only be compared if they were made in the same way."""
    return f"{settings.embedding_provider}/{settings.embedding_model}/{CUT}"


def pieces(text: str) -> list[tuple[int, int]]:
    """Where each piece starts and stops. Neighbours overlap, so that no sentence is only ever cut."""
    # Without the spaces that line up columns, or a table would make many nearly empty pieces.
    words = [found.span() for found in re.finditer(r"\S{1,100}", text)]
    found, first = [], 0
    while first < len(words):
        size, last = 0, first
        while last < len(words) and size < PIECE_CHARS:
            size += words[last][1] - words[last][0] + 1
            last += 1
        found.append((words[first][0], words[last - 1][1]))
        if last == len(words):
            break
        back, first = 0, last
        while back < OVERLAP_CHARS:
            first -= 1
            back += words[first][1] - words[first][0] + 1
    return found


def _packed(vector: Sequence[float]) -> bytes:
    length = math.sqrt(_dot(vector, vector))
    if not length:
        raise LLMError("The embedding model gave an empty vector")
    return array("f", (value / length for value in vector)).tobytes()


def _plain(text: str) -> str:
    return re.sub(r"[^\S\n]{2,}", "  ", text)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _embed_pages(db: sqlite3.Connection, embedder: Embedder, model: str, document: str,
                 pages: list[tuple[int, str]]) -> None:
    """All of these pages in one transaction, so that a page is there whole or not at all."""
    cut = [(number, text, pieces(text)) for number, text in pages]
    texts = [_plain(text[start:stop]) for _, text, spans in cut for start, stop in spans]
    vectors: list[bytes] = []
    for at in range(0, len(texts), BATCH):
        vectors += map(_packed, embedder.embed(texts[at : at + BATCH]))
    made = iter(vectors)
    with db:
        for number, text, spans in cut:
            db.execute("DELETE FROM pages WHERE model = ? AND document = ? AND page = ?", (model, document, number))
            row = db.execute("INSERT INTO pages (model, document, page, text_hash) VALUES (?, ?, ?, ?)",
                             (model, document, number, _hash(text))).lastrowid
            db.executemany("INSERT INTO pieces VALUES (?, ?, ?, ?)",
                           [(row, start, stop, next(made)) for start, stop in spans])


def _batches(pages: list[tuple[int, str]]) -> Iterator[list[tuple[int, str]]]:
    """Enough pages for one call at a time, so that little is lost when it is cut short."""
    batch, size = [], 0
    for number, text in pages:
        batch.append((number, text))
        size += len(pieces(text))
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
    model, failed, in_a_row = model_id(settings), {}, 0
    documents = sorted(store.list_documents(conn), key=lambda doc: doc["path"])
    with closing(_open(settings)) as db:
        for position, doc in enumerate(documents, start=1):
            done = dict(db.execute(
                "SELECT page, text_hash FROM pages WHERE model = ? AND document = ?", (model, doc["sha256"])))
            todo = [
                (page["page"], page["content"]) for page in store.iter_pages(conn, doc["doc_id"])
                if done.get(page["page"]) != _hash(page["content"])
            ]
            if not todo:
                continue
            progress(f"embedding {doc['path']}")
            events({"event": "embedding", "path": doc["path"], "position": position, "total": len(documents)})
            try:
                for batch in _batches(todo):
                    _embed_pages(db, embedder, model, doc["sha256"], batch)
            except LLMError as exc:
                failed[doc["path"]] = str(exc)
                in_a_row += 1
                if in_a_row == GIVE_UP_AFTER:
                    break
                continue
            in_a_row = 0
        with db:
            kept = {doc["sha256"] for doc in documents}
            for (document,) in db.execute("SELECT DISTINCT document FROM pages").fetchall():
                if document not in kept:
                    db.execute("DELETE FROM pages WHERE document = ?", (document,))
            if not failed:  # until then, going back to the earlier model costs nothing
                db.execute("DELETE FROM pages WHERE model != ?", (model,))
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
        model = model_id(self._settings)
        with closing(_open(self._settings)) as db:
            ready = {doc["doc_id"]: db.execute(
                "SELECT count(*) FROM pages WHERE model = ? AND document = ? AND page <= ?",
                (model, doc["sha256"], doc["page_count"])).fetchone()[0] for doc in documents}
            if documents and not any(ready.values()):
                raise NotReady("The documents are still being prepared for search by meaning. Try again in a while. "
                               "If it stays like this, look at the state of the files for a problem.")
            documents = [doc for doc in documents if doc_id in (None, doc["doc_id"])]
            wanted = array("f", _packed_query(self._embedder, query)).tolist()
            best: dict[tuple[int, int], tuple[float, int, int]] = {}
            for doc in documents:
                for page, start, stop, vector in db.execute(
                    "SELECT pages.page, start, stop, vector FROM pages JOIN pieces ON pieces.page = pages.id "
                    "WHERE model = ? AND document = ?", (model, doc["sha256"])
                ):
                    piece = array("f", vector)
                    if len(piece) != len(wanted):
                        raise LLMError("The embedding model gives vectors of another length than before. "
                                       f"Stop the agent, delete {VECTORS} in its workspace and start it again")
                    score, place = _dot(piece, wanted), (doc["doc_id"], page)
                    if place not in best or score > best[place][0]:
                        best[place] = (score, start, stop)
        titles = {doc["doc_id"]: doc["title"] for doc in documents}
        rows = []
        for (number, page), (_, start, stop) in sorted(best.items(), key=lambda one: (-one[1][0], one[0]))[:limit]:
            for found in store.page_range(conn, number, page, page):
                snippet = _plain(found["content"][start:stop])[:SNIPPET_CHARS]
                rows.append({"doc_id": number, "title": titles[number], "page": page, "snippet": snippet})
        return rows, [doc["doc_id"] for doc in documents if ready[doc["doc_id"]] < doc["page_count"]]


def _packed_query(embedder: Embedder, query: str) -> bytes:
    return _packed(embedder.embed([query], query=True)[0])


def build_search(settings: Settings) -> Search | None:
    """None for an agent that searches by words."""
    return Search(settings) if settings.search == "meaning" else None
