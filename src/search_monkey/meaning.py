"""Search by meaning: pages cut into pieces, their vectors, and the pages closest to a query.

The vectors are in LanceDB (lance.py), beside the pages. They are kept by the hash of a document, with a table for each
model. So a renamed file costs no calls. After a change of model the earlier vectors go as soon as the new model has
made its first ones, so that a model that does not work deletes nothing. Which documents may
be searched is always up to the store, which also has the text.

There is no index of the vectors: every search compares all that it may see, which is exact, and takes about
a tenth of a second for 36,000.
"""

import hashlib
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from . import chunks as cutting
from . import store, trouble
from .config import LANCEDB, Settings
from .extract import place
from .lance import LIBRARY, Folder
from .lance import text as _text
from .llm import Embedder, LLMError, Reranker, build_embedder, build_reranker

BATCH = 32  # pieces for each call
TIDY_AFTER = 50  # calls; each leaves a small file and a version of the table
SNIPPET_CHARS = 300
CANDIDATES = 30  # pages that a reranker chooses from
PAGE_CHARS = 2000  # of a page found by its words, for the reranker
RANK_DAMPING = 60  # the usual value for joining two ranked lists
GIVE_UP_AFTER = 2  # documents in a row: the model server is down, or lacks the model


class NotReady(LLMError):
    """Nothing can be searched yet. It ends the question: an answer of "Not found" would be wrong."""

    kind, name, search = "preparing", "", False  # for trouble.explain


def model_id(settings: Settings) -> str:
    """Vectors can only be compared if they were made in the same way."""
    settings = cutting.settled(settings)
    return f"{settings.embedding_provider}/{settings.embedding_model}/{cutting.name(settings.chunks, settings.recipe)}"


def _among(documents: list[dict]) -> str:
    return f"document IN ({', '.join(_text(doc['sha256']) for doc in documents)})"


def _table_name(settings: Settings) -> str:
    return "m" + hashlib.sha256(model_id(settings).encode()).hexdigest()[:20]


def _vector_folder(settings: Settings) -> Path:
    """Where the vectors are. With both kinds of search, the pages are in the word index and the vectors beside it."""
    path = Path(settings.index_path.removeprefix(LANCEDB))
    return path.with_name("lancedb") if settings.search == "both" else path


class _Vectors:
    """The table of one model. A row is a piece of a page. A page without text has one row without a vector,
    which says that it was seen."""

    def __init__(self, settings: Settings):
        self._name = _table_name(settings)
        self._table = None
        with self._errors():
            self._folder = Folder(_vector_folder(settings))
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

    def pieces(self, document: str) -> list[dict]:
        """Where the pieces of one document are, in its order. A page without text has one that stops at 0."""
        if self._table is None:
            return []
        with self._using():
            rows = (self._table.search().where(f"document = {_text(document)}").select(["page", "start", "stop"])
                    .to_arrow().to_pylist())
        return sorted(rows, key=lambda row: (row["page"], row["start"]))

    def count(self, documents: list[dict]) -> dict[str, int]:
        """By document, how many pieces have a vector."""
        if self._table is None or not documents:
            return {}
        with self._using():
            rows = (self._table.search().where(f"{_among(documents)} AND stop > 0").select(["document"])
                    .to_arrow()["document"].to_pylist())
        return Counter(rows)

    @property
    def length(self) -> int | None:
        """How many numbers a vector has."""
        return self._table.schema.field("vector").type.list_size if self._table is not None else None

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

    def keep(self, documents: list[dict]) -> None:
        """Forgets every other document, for every model."""
        with self._using():
            for name in self._folder.db.list_tables():
                if name == LIBRARY:
                    continue
                table = self._folder.db.open_table(name)
                gone = f"NOT ({_among(documents)})" if documents else "true"
                if table.count_rows(gone):
                    table.delete(gone)
                    table.optimize(cleanup_older_than=timedelta(milliseconds=1), delete_unverified=True)

    def drop_others(self, beside: Settings | None) -> None:
        """Deletes the vectors of every other model and way of cutting, except those of beside."""
        kept = {LIBRARY, self._name} | ({_table_name(beside)} if beside else set())
        with self._using():
            for name in self._folder.db.list_tables():
                if name not in kept:
                    self._folder.db.drop_table(name)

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


def _plain(text: str) -> str:
    return re.sub(r"[^\S\n]{2,}", "  ", text)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _checked(vectors: list[list[float]]) -> list[list[float]]:
    if not all(any(vector) for vector in vectors):
        raise LLMError("The embedding model gave an empty vector")
    return vectors


def _embed_pages(vectors: _Vectors, embedder: Embedder, document: str, pages: list[tuple[int, str, str, list]],
                 stale: list[int], made: cutting.Recipe | None, opening: str) -> None:
    """All of these pages at once, so that a page is there whole or not at all."""
    # If all are blank, a word still tells how long the vectors of this model are.
    texts = [
        cutting.before(made, opening, heading) + _plain(text[start:stop])
        for _, text, _, spans in pages for start, stop, heading in spans
    ] or ["page"]
    found: list[list[float]] = []
    for at in range(0, len(texts), BATCH):
        found += _checked(embedder.embed(texts[at : at + BATCH]))
    left = iter(found)
    rows = [
        {"page": number, "text_hash": text_hash, "start": start, "stop": stop, "vector": next(left) if stop else None}
        for number, _, text_hash, spans in pages for start, stop, _ in spans or [(0, 0, "")]
    ]
    vectors.put(document, stale, rows, len(found[0]))


def _batches(pages: list[tuple[int, str, str]], settings: Settings) -> Iterator[list[tuple[int, str, str, list]]]:
    """Pages and their pieces, enough for one call at a time, so that little is lost when it is cut short."""
    batch, size = [], 0
    for number, text, text_hash in pages:
        batch.append((number, text, text_hash, cutting.cut(text, settings.chunks, settings.recipe)))
        size += len(batch[-1][3])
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
    adopt: Callable[[], None] | None = None,
    beside: Settings | None = None,
    drop: bool = True,
) -> dict[str, str]:
    """Make the vectors that are missing, and drop those no longer needed. Returns failures by path.

    Those of any other model or way of cutting go once the first new ones are there. beside: the settings of a way
    whose vectors stay. If adopt is given, it is called when all new ones are there, and those of beside go after it.
    Without drop, all others stay, as the tuner needs for the ways that it compares.
    """
    settings = cutting.settled(settings)
    failed, in_a_row, calls = {}, 0, 0
    documents = sorted(store.list_documents(conn), key=lambda doc: doc["path"])
    vectors = _Vectors(settings)
    seen = vectors.seen()
    for position, doc in enumerate(documents, start=1):
        done = seen.get(doc["sha256"], {})
        pages = [(page["page"], page["content"]) for page in store.iter_pages(conn, doc["doc_id"])]
        opening = pages[0][1] if pages else ""
        context = cutting.before(settings.recipe, opening)  # if it changes, so do the vectors
        hashed = [(number, text, _hash(context + text)) for number, text in pages]
        todo = [page for page in hashed if done.get(page[0]) != page[2]]
        if not todo:
            continue
        progress(f"embedding {doc['path']}")
        events({"event": "embedding", "path": doc["path"], "position": position, "total": len(documents)})
        try:
            for batch in _batches(todo, settings):
                stale = [number for number, *_ in batch if number in done]
                _embed_pages(vectors, embedder, doc["sha256"], batch, stale, settings.recipe, opening)
                calls += 1
                if calls == 1 and drop:  # the model works
                    vectors.drop_others(beside)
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
    if not failed:
        if adopt:
            adopt()
            beside = None
        if drop:
            vectors.drop_others(beside)
    vectors.keep(documents)
    return failed


class Search:
    """The pages that fit a query best: closest in meaning, or with its words and then re-sorted, or both.

    A second model re-sorts what was found, if there is one.
    """

    def __init__(self, settings: Settings, embedder: Embedder | None = None, reranker: Reranker | None = None):
        self._settings = settings
        self.words = settings.search != "meaning"  # whether text can also be looked for as written
        self._embedder = None if settings.search == "words" else embedder or build_embedder(settings)
        self._reranker = reranker or build_reranker(settings)

    def pages(self, conn: store.Store, query: str, doc_id: int | None, limit: int) -> tuple[list[dict], list[int]]:
        """The best pages, and the ids of documents that could not be searched in full yet.

        conn says which documents there are for whoever asks, and no others are looked at.
        """
        documents = store.list_documents(conn)
        if not documents:
            return [], []
        many = max(limit, CANDIDATES) if self._reranker else limit
        rows, waiting = [], []
        if self._embedder:
            rows, waiting = self._closest(conn, documents, query, doc_id, max(many, CANDIDATES) if self.words else many)
        if self.words:
            rows = _fused(_with_words(conn, query, doc_id, max(many, CANDIDATES)), rows)
        rows = rows[:many]
        texts = [f"{row['title']}\n\n{row['piece']}" for row in rows]
        return [rows[place] for place in self._best(query, texts, limit)], waiting

    def _closest(
        self, conn: store.Store, documents: list[dict], query: str, doc_id: int | None, many: int
    ) -> tuple[list[dict], list[int]]:
        vectors = _Vectors(self._settings)
        seen = vectors.seen(documents)
        if not seen:
            raise NotReady("The documents are still being prepared for search by meaning. Try again in a while. "
                           "If it stays like this, look at the state of the files for a problem.")
        documents = [doc for doc in documents if doc_id in (None, doc["doc_id"])]
        waiting = [doc["doc_id"] for doc in documents if _waiting(doc, seen)]
        by_hash = {doc["sha256"]: doc for doc in documents}
        rows = []
        for found in vectors.closest(_checked(self._embedder.embed([query], query=True))[0], documents, many):
            doc = by_hash[found["document"]]
            for page in store.page_range(conn, doc["doc_id"], found["page"], found["page"]):
                piece = _plain(page["content"][found["start"] : found["stop"]])
                rows.append({"doc_id": doc["doc_id"], "title": doc["title"], "page": page["page"],
                             "snippet": piece[:SNIPPET_CHARS], "piece": piece})
        return rows, waiting

    def _best(self, query: str, texts: list[str], limit: int) -> list[int]:
        """The places of the best texts. Without an answer from the reranker they stay in the order they were found."""
        if self._reranker and len(texts) > 1:
            try:
                return self._reranker.best(query, texts, limit)
            except LLMError as exc:
                print(f"The results were not re-sorted: {exc}", file=sys.stderr, flush=True)
                trouble.tell("The pages it found could not be put in order, so it may have read others than usual", str(exc), matters=True)
                self._reranker = None  # for the rest of this question, which would only wait again
        return list(range(len(texts)))[:limit]


def _with_words(conn: store.Store, query: str, doc_id: int | None, limit: int) -> list[dict]:
    """Pages by their words: those with all of them first, then those with some."""
    from . import tools  # which imports this module

    hits = tools.search(conn, query, doc_id, limit)
    hits += tools.search_some_words(conn, query, doc_id, limit - len(hits), hits)
    rows = []
    for hit in hits:
        for page in store.page_range(conn, hit.doc_id, hit.page, hit.page):
            rows.append({"doc_id": hit.doc_id, "title": hit.title, "page": hit.page, "snippet": hit.snippet,
                         "piece": _plain(page["content"])[:PAGE_CHARS]})
    return rows


def _fused(first: list[dict], second: list[dict]) -> list[dict]:
    """Two lists as one, by the places in each: a page that both found goes up."""
    score: dict[tuple[int, int], float] = {}
    rows: dict[tuple[int, int], dict] = {}
    for found in (first, second):
        for place, row in enumerate(found):
            key = (row["doc_id"], row["page"])
            score[key] = score.get(key, 0) + 1 / (RANK_DAMPING + place)
            rows.setdefault(key, row)
    return [rows[key] for key in sorted(rows, key=lambda key: -score[key])]


def _waiting(doc: dict, seen: dict[str, dict[int, str]]) -> int:
    """How many pages of a document cannot be searched yet."""
    return doc["page_count"] - sum(page <= doc["page_count"] for page in seen.get(doc["sha256"], ()))


def unlearned(conn: store.Store, settings: Settings) -> set[str]:
    """The paths of the documents that were read, but cannot be searched by meaning in full yet."""
    settings = cutting.settled(settings)
    documents = store.list_documents(conn)
    seen = _Vectors(settings).seen(documents)
    return {doc["path"] for doc in documents if _waiting(doc, seen)}


def pages_learned(conn: store.Store, settings: Settings, doc: dict) -> int:
    """How many pages of one document can be searched by meaning."""
    return doc["page_count"] - _waiting(doc, _Vectors(cutting.settled(settings)).seen([doc]))


def learned(conn: store.Store, settings: Settings) -> dict:
    """What there is to search, for people to look at: only the documents that conn shows."""
    chosen, settings = settings.chunks, cutting.settled(settings)
    vectors, documents = _Vectors(settings), store.list_documents(conn)
    seen, count = vectors.seen(documents), vectors.count(documents)
    found = [{"doc_id": doc["doc_id"], "title": doc["title"], "path": doc["path"], "pages": doc["page_count"],
              "pieces": count.get(doc["sha256"], 0), "waiting": _waiting(doc, seen)}
             for doc in sorted(documents, key=lambda doc: doc["path"])]
    return {"documents": found, "pieces": sum(doc["pieces"] for doc in found), "numbers": vectors.length,
            "model": settings.embedding_model, "provider": settings.embedding_provider, "chunks": chosen}


def learned_from(conn: store.Store, settings: Settings, doc_id: int, limit: int, offset: int) -> dict | None:
    """The pieces of one document, with their text. None if conn does not show it."""
    doc = store.get_document(conn, doc_id)
    if doc is None:
        return None
    rows = [row for row in _Vectors(settings).pieces(doc["sha256"]) if row["page"] <= doc["page_count"]]
    pieces = [row for row in rows if row["stop"]]
    shown = pieces[offset : offset + limit]
    texts = {}
    if shown:
        texts = {page["page"]: page["content"]
                 for page in store.page_range(conn, doc_id, shown[0]["page"], shown[-1]["page"])}
    return {
        "doc_id": doc_id, "title": doc["title"], "path": doc["path"], "total": len(pieces),
        "empty": [row["page"] for row in rows if not row["stop"]],
        "waiting": doc["page_count"] - len({row["page"] for row in rows}),
        "pieces": [{"page": row["page"], "place": place(doc["path"], row["page"], texts.get(row["page"], "")),
                    "text": _plain(texts.get(row["page"], "")[row["start"] : row["stop"]])} for row in shown],
    }


def build_search(settings: Settings) -> Search | None:
    """None for an agent that searches by words and does not re-sort what it finds."""
    return Search(settings) if settings.search != "words" or settings.rerank_provider else None
