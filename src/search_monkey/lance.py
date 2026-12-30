"""What was read from the files, for an agent that searches by meaning, and the way to LanceDB.

LanceDB is a library that keeps tables in a folder of the agent's workspace, so there is no server to run or to reach.
One table has the pages, documents and file records, and meaning.py adds one for the vectors of each model. A table is a
series of versions: whoever opened one keeps seeing it, and every write makes the next. A version that is no longer
needed is removed after a day, which is longer than any question or check takes.
"""

import fcntl
import json
import os
import platform
import re
import threading
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from datetime import timedelta
from functools import cache
from pathlib import Path

from .store import IndexBusy, IndexUnusable, Store

LIBRARY = "library"  # the table
KEEP = timedelta(days=1)
TIDY_AFTER = 50  # writes; each leaves a small file and a version of the table

# LanceDB would use the whole machine, and an agent has 1 GB. With these, and one call at a time, the process
# needs about 0.6 GB for 36,000 vectors, instead of up to 1.6.
CACHE = 32 * 1024**2  # bytes; for each of its two caches, which are for the indexes and what describes the files
LIMITS = {
    "LANCE_CPU_THREADS": "2", "LANCE_IO_THREADS": "4", "TOKIO_WORKER_THREADS": "2",
    "LANCE_DEFAULT_BATCH_SIZE": "1024", "LANCE_DEFAULT_IO_BUFFER_SIZE": str(32 * 1024**2),
}
_ONE_AT_A_TIME = threading.RLock()


def _lacks_avx2() -> bool:
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        return False
    try:
        return not re.search(r"\bavx2\b", Path("/proc/cpuinfo").read_text())
    except OSError:
        return False


def _lancedb():
    """Loaded when it is needed, because it is large, and most agents search by words."""
    if _lacks_avx2():  # it would end the whole agent, without a word
        raise IndexUnusable(
            "Search by meaning needs a processor with AVX2, which this one lacks or a virtual machine hides")
    for name, value in LIMITS.items():
        os.environ.setdefault(name, value)
    try:
        import lancedb
    except ImportError as exc:
        raise IndexUnusable("Search by meaning needs LanceDB, which is not installed or not made for this machine "
                            f"({exc}). Install the 'meaning' extra") from exc
    return lancedb


@cache
def _session():
    return _lancedb().Session(CACHE, CACHE)


def text(value: str) -> str:
    """For a condition."""
    return "'" + value.replace("'", "''") + "'"


class Folder:
    """The tables in a folder."""

    def __init__(self, path: Path):
        lancedb = _lancedb()
        self.path = path
        with self.using():
            path.mkdir(parents=True, exist_ok=True)
            self.db = lancedb.connect(path, session=_session())

    @contextmanager
    def using(self) -> Iterator[None]:
        """Around every call, for its limits and its errors."""
        with _ONE_AT_A_TIME:
            try:
                yield
            except (IndexUnusable, IndexBusy):
                raise
            except (OSError, RuntimeError, ValueError) as exc:
                raise IndexUnusable(f"Cannot use {self.path} ({' '.join(str(exc).split())[:300]}). If this stays, stop "
                                    "the agent, delete that folder and start it again.") from exc

    def table(self, name: str):
        """As it is now. None if there is none."""
        with self.using():
            # Its folder is there a moment before the table is, while another process makes it.
            made = any((self.path / f"{name}.lance" / "_versions").glob("*.manifest"))
            return self.db.open_table(name) if made else None


class Library(Store):
    """The pages, documents and file records. As with Tantivy, one handle can write at a time, across processes,
    from its first write until close()."""

    def __init__(self, path: str, snapshot: bool = False, sources: Collection[str] | None = None):
        self._folder = Folder(Path(path))
        self._lock = None
        self._writes = 0
        super().__init__(snapshot, sources)

    def _latest(self):
        return self._folder.table(LIBRARY)

    def _found(self, view, condition: str, columns: list[str]) -> list[dict]:
        if view is None:
            return []
        with self._folder.using():
            return view.search().where(condition).select(columns).to_arrow().to_pylist()

    def records(self, view, kind: str, path: str | None = None) -> list[dict]:
        condition = f"kind = {text(kind)}" + (f" AND path = {text(path)}" if path is not None else "")
        records = [json.loads(row["data"]) for row in self._found(view, condition, ["data"])]
        return sorted(records, key=lambda record: record["path"])

    def pages(self, view, doc_id: int | None, start: int | None = None, end: int | None = None) -> Iterator[tuple]:
        ids = None if self.shown is None else set(self.shown)
        if doc_id is not None:
            ids = {doc_id} if ids is None else ids & {doc_id}
        conditions = ["kind = 'page'"]
        if ids is not None:
            if not ids:
                return iter(())
            conditions.append(f"doc_id IN ({', '.join(str(int(number)) for number in ids)})")
        if start is not None:
            conditions.append(f"page >= {int(start)} AND page <= {int(end)}")
        found = self._found(view, " AND ".join(conditions), ["doc_id", "page", "content"])
        return iter(sorted((row["doc_id"], row["page"], row["content"]) for row in found))

    def _put(self, path, kinds, page, pages, records) -> None:
        import pyarrow as pa

        rows = [
            {"key": json.dumps(["page", path, number]), "kind": "page", "path": path, "doc_id": doc_id, "page": number,
             "content": content} for doc_id, number, content in pages
        ] + [
            {"key": json.dumps([kind, path]), "kind": kind, "path": path, "data": json.dumps(record)}
            for kind, record in records
        ]
        if not all(isinstance(row.get("content", ""), str) for row in rows):
            raise TypeError("The text of a page must be text")
        self._take_lock()
        replaced = f"path = {text(path)} AND kind IN ({', '.join(map(text, kinds))})"
        if page is not None:
            replaced += f" AND page = {int(page)}"
        table = self._latest()
        with self._folder.using():
            schema = pa.schema([
                ("key", pa.string()),  # tells which rows of the earlier version these replace
                ("kind", pa.string()),
                ("path", pa.string()),
                ("doc_id", pa.int64()), ("page", pa.int64()), ("content", pa.large_string()),  # of a page
                ("data", pa.string()),  # JSON of a document or file record
            ])
            new = pa.Table.from_pylist(rows, schema=schema)
            if table is None:
                if rows:
                    self._folder.db.create_table(LIBRARY, new)
            elif not table.count_rows(replaced):
                if rows:
                    table.add(new)
            elif not rows:
                table.delete(replaced)
            else:  # in one commit
                (table.merge_insert("key").when_matched_update_all().when_not_matched_insert_all()
                 .when_not_matched_by_source_delete(replaced).execute(new))
        self._writes += 1
        if self._writes % TIDY_AFTER == 0:
            self.tidy()

    def _take_lock(self) -> None:
        if self._lock is None:
            lock = (self._folder.path / "lock").open("a")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # it goes when the process does
            except OSError as exc:
                lock.close()
                raise IndexBusy("Another process is writing to the index; try again later.") from exc
            self._lock = lock

    def tidy(self) -> None:
        """Joins the small files, and removes what nobody looks at any more."""
        self._take_lock()
        if (table := self._latest()) is not None:
            with self._folder.using():
                table.optimize(cleanup_older_than=KEEP)

    def close(self) -> None:
        if self._lock is not None:
            if self._writes % TIDY_AFTER:
                self.tidy()
            self._lock.close()
            self._lock, self._writes = None, 0
