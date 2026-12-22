"""SQLite schema and writes. All values are bound as parameters."""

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
