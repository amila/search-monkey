import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from search_monkey import store
from search_monkey.ingest import format_report, ingest, load_from_markdown, markdown_folder

LONG = "This page holds enough ordinary text to count as a page with real content on it."


class FakeExtractor:
    """Treats the file as text with form feeds between pages."""

    def __init__(self):
        self.calls: list[str] = []

    def __call__(self, path: Path) -> list[str]:
        self.calls.append(path.name)
        text = path.read_text()
        if text.startswith("BROKEN"):
            raise ValueError("cannot read this file")
        return text.split("\f")


def write(settings, name: str, *pages: str) -> None:
    path = settings.pdf_dir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\f".join(pages))


def rows(conn) -> list[tuple]:
    query = (
        "SELECT d.path, p.page, p.content FROM pages p JOIN documents d USING (doc_id) "
        "ORDER BY d.path, p.page"
    )
    return [tuple(row) for row in conn.execute(query)]


def statuses(report) -> dict[str, str]:
    return {doc.path: doc.status for doc in report.documents}


def test_one_row_per_page_and_second_run_skips(conn, settings):
    write(settings, "a.pdf", "first " + LONG, "second " + LONG)
    write(settings, "sub/a.pdf", LONG)  # same file name, different folder
    extract = FakeExtractor()

    first = ingest(conn, settings, extract)
    assert statuses(first) == {"a.pdf": "added", "sub/a.pdf": "added"}
    assert [(path, page) for path, page, _ in rows(conn)] == [
        ("a.pdf", 1),
        ("a.pdf", 2),
        ("sub/a.pdf", 1),
    ]

    second = ingest(conn, settings, extract)
    assert statuses(second) == {"a.pdf": "unchanged", "sub/a.pdf": "unchanged"}
    assert len(extract.calls) == 2


def test_changed_and_deleted_files(conn, settings):
    write(settings, "a.pdf", "old one " + LONG, "old two " + LONG)
    write(settings, "b.pdf", LONG)
    ingest(conn, settings, FakeExtractor())

    write(settings, "a.pdf", "new " + LONG)
    (settings.pdf_dir / "b.pdf").unlink()
    report = ingest(conn, settings, FakeExtractor())

    assert statuses(report) == {"a.pdf": "updated"}
    assert report.removed == ["b.pdf"]
    assert rows(conn) == [("a.pdf", 1, "new " + LONG)]
    assert not markdown_folder(settings.markdown_dir, "b.pdf").exists()


def test_bad_pdf_is_reported_and_others_continue(conn, settings):
    write(settings, "a.pdf", "BROKEN")
    write(settings, "b.pdf", LONG)
    report = ingest(conn, settings, FakeExtractor())

    assert "cannot read this file" in report.failed["a.pdf"]
    assert statuses(report) == {"b.pdf": "added"}
    assert "FAILED" in format_report(report)


def test_stale_text_is_removed_when_new_version_fails(conn, settings):
    write(settings, "a.pdf", LONG)
    ingest(conn, settings, FakeExtractor())
    write(settings, "a.pdf", "BROKEN")
    ingest(conn, settings, FakeExtractor())

    assert rows(conn) == []


def test_failed_force_run_keeps_unchanged_document(conn, settings):
    write(settings, "a.pdf", LONG)
    ingest(conn, settings, FakeExtractor())

    def fail(path):
        raise RuntimeError("converter unavailable")

    report = ingest(conn, settings, fail, force=True)

    assert "a.pdf" in report.failed
    assert len(rows(conn)) == 1
    assert markdown_folder(settings.markdown_dir, "a.pdf").exists()


def test_low_text_pages_are_reported(conn, settings):
    write(settings, "a.pdf", LONG, "<!-- image -->", "7")
    report = ingest(conn, settings, FakeExtractor())

    assert report.documents[0].low_text_pages == [2, 3]
    assert "pages 2, 3" in format_report(report)


def test_database_rebuilds_from_markdown_without_converting(conn, settings):
    write(settings, "a.pdf", "first " + LONG, "second " + LONG)
    ingest(conn, settings, FakeExtractor())
    before = rows(conn)

    fresh = store.connect(settings.db_path)
    assert load_from_markdown(fresh, settings.markdown_dir) == 1
    assert rows(fresh) == before

    empty = store.connect(settings.db_path)
    extract = FakeExtractor()
    assert statuses(ingest(empty, settings, extract)) == {"a.pdf": "reindexed"}
    assert extract.calls == []


def test_file_database_persists(settings, tmp_path):
    settings = replace(settings, db_path=str(tmp_path / "data" / "docs.db"))
    write(settings, "a.pdf", LONG)
    first = store.connect(settings.db_path)
    ingest(first, settings, FakeExtractor())
    first.close()

    second = store.connect(settings.db_path)
    assert statuses(ingest(second, settings, FakeExtractor())) == {"a.pdf": "unchanged"}
    second.close()


def test_failed_replace_rolls_back(conn):
    store.replace_document(conn, store.Document("a.pdf", "1", "a"), ["original"])
    with pytest.raises(sqlite3.Error):
        store.replace_document(conn, store.Document("a.pdf", "2", "a"), ["new", object()])

    assert rows(conn) == [("a.pdf", 1, "original")]


def test_missing_pdf_folder_changes_nothing(conn, settings):
    write(settings, "a.pdf", LONG)
    ingest(conn, settings, FakeExtractor())
    shutil.rmtree(settings.pdf_dir)

    with pytest.raises(FileNotFoundError):
        ingest(conn, settings, FakeExtractor())
    assert len(rows(conn)) == 1
