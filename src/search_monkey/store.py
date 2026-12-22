"""SQLite schema and writes. All values are bound as parameters."""

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import MEMORY_DB

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  doc_id      INTEGER PRIMARY KEY,
  path        TEXT UNIQUE NOT NULL,
  sha256      TEXT NOT NULL,
  title       TEXT,
  doc_type    TEXT,
  doc_date    TEXT,
  summary     TEXT,
  page_count  INTEGER NOT NULL,
  ingested_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS pages USING fts5(
  doc_id UNINDEXED,
  page UNINDEXED,
  content,
  tokenize = 'porter unicode61'
);

-- Every file seen in the source folders, so the same content is never ingested twice.
CREATE TABLE IF NOT EXISTS files (
  path         TEXT PRIMARY KEY,
  sha256       TEXT NOT NULL,
  size         INTEGER NOT NULL,
  mtime_ns     INTEGER NOT NULL,
  status       TEXT NOT NULL,  -- ingested, duplicate or failed
  duplicate_of TEXT,
  first_seen   TEXT NOT NULL,
  updated_at   TEXT NOT NULL,
  error        TEXT
);
CREATE INDEX IF NOT EXISTS files_sha256 ON files (sha256);
"""


class FTS5Missing(RuntimeError):
    pass


@dataclass(frozen=True)
class Document:
    path: str  # relative to the document folder
    sha256: str
    title: str
    doc_type: str | None = None
    doc_date: str | None = None
    summary: str | None = None


def check_fts5() -> None:
    conn = sqlite3.connect(MEMORY_DB)
    try:
        conn.execute("CREATE VIRTUAL TABLE fts5_check USING fts5(x)")
    except sqlite3.OperationalError as exc:
        raise FTS5Missing(
            f"This Python's SQLite ({sqlite3.sqlite_version}) was built without FTS5. "
            "Use a Python whose SQLite includes it, such as the python.org or Homebrew build."
        ) from exc
    finally:
        conn.close()


def connect(db_path: str) -> sqlite3.Connection:
    if db_path != MEMORY_DB:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def snapshot(db_path: str) -> sqlite3.Connection:
    """A read-only connection that keeps seeing the index as it is now.

    Ingestion can replace documents, and so their ids, while a question is being answered.
    Needs write-ahead logging (see use_wal), or the reader would block the writer.
    """
    conn = connect(db_path)
    conn.execute("PRAGMA query_only = ON")
    conn.execute("BEGIN")
    conn.execute("SELECT count(*) FROM documents").fetchone()  # the snapshot starts here
    return conn


def use_wal(db_path: str) -> None:
    """Let questions read while files are being ingested. The setting stays with the file."""
    conn = connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    finally:
        conn.close()


def list_documents(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT doc_id, path, title, doc_type, doc_date, summary, page_count "
        "FROM documents ORDER BY doc_id"
    ).fetchall()


def get_document(conn: sqlite3.Connection, doc_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT doc_id, title, page_count FROM documents WHERE doc_id = ?", (doc_id,)
    ).fetchone()


def search_pages(
    conn: sqlite3.Connection, match: str, doc_id: int | None, limit: int
) -> list[sqlite3.Row]:
    """BM25-ranked pages. Raises sqlite3.OperationalError if FTS5 cannot parse match."""
    return conn.execute(
        "SELECT pages.doc_id, d.title, pages.page, "
        "       snippet(pages, 2, '[', ']', ' … ', 32) AS snippet "
        "FROM pages JOIN documents d ON d.doc_id = pages.doc_id "
        "WHERE pages MATCH ? AND (? IS NULL OR pages.doc_id = ?) "
        "ORDER BY bm25(pages), pages.doc_id, pages.page LIMIT ?",
        (match, doc_id, doc_id, limit),
    ).fetchall()


def iter_pages(conn: sqlite3.Connection, doc_id: int | None) -> sqlite3.Cursor:
    return conn.execute(
        "SELECT pages.doc_id, d.title, pages.page, pages.content "
        "FROM pages JOIN documents d ON d.doc_id = pages.doc_id "
        "WHERE (? IS NULL OR pages.doc_id = ?) "
        "ORDER BY pages.doc_id, pages.page",
        (doc_id, doc_id),
    )


def page_range(conn: sqlite3.Connection, doc_id: int, start: int, end: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT page, content FROM pages WHERE doc_id = ? AND page BETWEEN ? AND ? ORDER BY page",
        (doc_id, start, end),
    ).fetchall()


def set_catalogue(conn: sqlite3.Connection, doc: Document) -> None:
    with conn:
        conn.execute(
            "UPDATE documents SET title = ?, doc_type = ?, doc_date = ?, summary = ? "
            "WHERE path = ?",
            (doc.title, doc.doc_type, doc.doc_date, doc.summary, doc.path),
        )


def document_hashes(conn: sqlite3.Connection) -> dict[str, str]:
    return {row["path"]: row["sha256"] for row in conn.execute("SELECT path, sha256 FROM documents")}


def file_records(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    return {row["path"]: row for row in conn.execute("SELECT * FROM files ORDER BY path")}


FILE_ORDERS = {
    "newest": "coalesce(d.ingested_at, f.updated_at) DESC, d.doc_id DESC, f.path",
    "name": "f.path COLLATE NOCASE",
    "pages": "d.page_count DESC, f.path",
    "size": "f.size DESC, f.path",
}


def find_files(
    conn: sqlite3.Connection,
    text: str = "",
    status: str = "",
    order: str = "newest",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[sqlite3.Row], dict[str, int]]:
    """One page of files, and how many match text by status.

    Every word of text must appear in the path, title, type, date or summary.
    """
    words = [
        "%" + re.sub(r"([\\\\%_])", r"\\\1", word) + "%" for word in text.split()
    ]
    source = "FROM files f LEFT JOIN documents d ON d.path = f.path WHERE 1"
    source += (
        " AND f.path || ' ' || coalesce(d.title, '') || ' ' || coalesce(d.doc_type, '')"
        " || ' ' || coalesce(d.doc_date, '') || ' ' || coalesce(d.summary, '') LIKE ? ESCAPE '\\'"
    ) * len(words)
    counts = {
        row["status"]: row["n"]
        for row in conn.execute(f"SELECT f.status, count(*) AS n {source} GROUP BY f.status", words)
    }
    rows = conn.execute(
        "SELECT f.path, f.status, f.size, f.sha256, f.duplicate_of, f.error, f.first_seen, "
        "coalesce(d.ingested_at, f.updated_at) AS updated_at, d.doc_id, d.title, d.doc_type, "
        f"d.doc_date, d.summary, d.page_count {source} AND (? = '' OR f.status = ?) "
        f"ORDER BY {FILE_ORDERS[order]} LIMIT ? OFFSET ?",
        (*words, status, status, limit, offset),
    ).fetchall()
    return rows, counts


def record_file(
    conn: sqlite3.Connection,
    path: str,
    sha256: str,
    size: int,
    mtime_ns: int,
    status: str,
    duplicate_of: str | None = None,
    error: str | None = None,
) -> None:
    """Insert or update a file's entry. An entry that has not changed is left alone."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    values = (sha256, size, mtime_ns, status, duplicate_of, error)
    with conn:
        conn.execute(
            "INSERT INTO files (path, sha256, size, mtime_ns, status, duplicate_of, error, "
            "first_seen, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (path) DO UPDATE SET sha256 = excluded.sha256, size = excluded.size, "
            "mtime_ns = excluded.mtime_ns, status = excluded.status, "
            "duplicate_of = excluded.duplicate_of, error = excluded.error, "
            "updated_at = excluded.updated_at "
            "WHERE (sha256, size, mtime_ns, status, duplicate_of, error) IS NOT (?, ?, ?, ?, ?, ?)",
            (path, *values, now, now, *values),
        )


def forget_file(conn: sqlite3.Connection, path: str) -> None:
    with conn:
        conn.execute("DELETE FROM files WHERE path = ?", (path,))


def _delete_rows(conn: sqlite3.Connection, path: str) -> None:
    conn.execute(
        "DELETE FROM pages WHERE doc_id IN (SELECT doc_id FROM documents WHERE path = ?)", (path,)
    )
    conn.execute("DELETE FROM documents WHERE path = ?", (path,))


def replace_document(conn: sqlite3.Connection, doc: Document, pages: Sequence[str]) -> None:
    """Insert a document and one row per page, replacing any earlier version atomically."""
    with conn:  # one transaction: commit on success, roll back on any error
        _delete_rows(conn, doc.path)
        cursor = conn.execute(
            "INSERT INTO documents (path, sha256, title, doc_type, doc_date, summary, "
            "page_count, ingested_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                doc.path,
                doc.sha256,
                doc.title,
                doc.doc_type,
                doc.doc_date,
                doc.summary,
                len(pages),
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )
        conn.executemany(
            "INSERT INTO pages (doc_id, page, content) VALUES (?, ?, ?)",
            ((cursor.lastrowid, number, content) for number, content in enumerate(pages, start=1)),
        )


def delete_document(conn: sqlite3.Connection, path: str) -> None:
    with conn:
        _delete_rows(conn, path)
