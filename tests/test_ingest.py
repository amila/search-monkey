import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from search_monkey import store
from search_monkey.ingest import (
    find_documents,
    format_report,
    ingest,
    read_catalogue,
    summarise,
    write_catalogue,
)
from search_monkey.llm import Reply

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
    paths = {doc["doc_id"]: doc["path"] for doc in store.list_documents(conn)}
    pages = store.iter_pages(conn, None)
    return sorted((paths[p["doc_id"]], p["page"], p["content"]) for p in pages)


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


def test_changed_and_deleted_files(settings, index_path):
    settings = replace(settings, index_path=index_path)
    conn = store.connect(index_path)
    write(settings, "a.pdf", "old one " + LONG, "old two " + LONG)
    write(settings, "b.pdf", LONG)
    ingest(conn, settings, FakeExtractor())

    write(settings, "a.pdf", "new " + LONG)
    (settings.pdf_dir / "b.pdf").unlink()
    report = ingest(conn, settings, FakeExtractor())

    assert statuses(report) == {"a.pdf": "updated"}
    assert report.removed == ["b.pdf"]
    assert rows(conn) == [("a.pdf", 1, "new " + LONG)]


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
        raise RuntimeError("reader unavailable")

    report = ingest(conn, settings, fail, force=True)

    assert "a.pdf" in report.failed
    assert len(rows(conn)) == 1


def test_low_text_pages_are_reported(conn, settings):
    write(settings, "a.pdf", LONG, "- \n -", "7")
    report = ingest(conn, settings, FakeExtractor())

    assert report.documents[0].low_text_pages == [2, 3]
    assert "pages 2, 3" in format_report(report)


ENTRY = {"title": "Acme report", "doc_type": "10-K", "doc_date": "2020", "summary": "About."}


class Describer:
    """Writes catalogue entries, and counts the calls."""

    model = "fake"

    def __init__(self):
        self.calls = 0

    def chat(self, messages, tools=None, schema=None):
        self.calls += 1
        return Reply(json.dumps(ENTRY))


def titles(conn) -> dict[str, str]:
    return {doc["path"]: doc["title"] for doc in store.list_documents(conn)}


def test_summaries_outlive_the_index(conn, settings):
    write(settings, "a.pdf", "first " + LONG)
    ingest(conn, settings, FakeExtractor())
    llm = Describer()
    assert summarise(conn, settings, llm) == {}
    assert summarise(conn, settings, llm) == {} and llm.calls == 1  # nothing left to do
    assert titles(conn) == {"a.pdf": "Acme report"}

    empty = store.connect(settings.index_path)
    assert statuses(ingest(empty, settings, FakeExtractor())) == {"a.pdf": "added"}
    assert titles(empty) == {"a.pdf": "Acme report"}
    assert summarise(empty, settings, llm) == {} and llm.calls == 1


def test_summaries_follow_the_content(conn, settings):
    write(settings, "a.pdf", LONG)
    ingest(conn, settings, FakeExtractor())
    summarise(conn, settings, Describer())

    (settings.pdf_dir / "a.pdf").rename(settings.pdf_dir / "moved.pdf")
    ingest(conn, settings, FakeExtractor())
    assert titles(conn) == {"moved.pdf": "Acme report"}
    ingest(conn, settings, FakeExtractor(), force=True)
    assert titles(conn) == {"moved.pdf": "Acme report"}

    write(settings, "moved.pdf", "new " + LONG)
    ingest(conn, settings, FakeExtractor())
    assert titles(conn) == {"moved.pdf": "moved"}
    assert read_catalogue(settings.catalogue_path) == {}  # the old content is gone


def test_entries_added_by_hand_reach_an_existing_index(conn, settings):
    write(settings, "a.pdf", LONG)
    ingest(conn, settings, FakeExtractor())
    sha256 = store.document_hashes(conn)["a.pdf"]
    write_catalogue(settings.catalogue_path, {sha256: ENTRY})
    assert statuses(ingest(conn, settings, FakeExtractor())) == {"a.pdf": "unchanged"}
    assert titles(conn) == {"a.pdf": "Acme report"}


def test_a_damaged_catalogue_is_never_overwritten(conn, settings):
    write(settings, "a.pdf", LONG)
    settings.catalogue_path.write_text("{broken")
    with pytest.raises(store.IndexUnusable, match="not valid JSON"):
        ingest(conn, settings, FakeExtractor())
    assert settings.catalogue_path.read_text() == "{broken"


def test_other_kinds_of_file_are_listed(conn, settings):
    for name in ("a.PDF", "b.doc", "~$b.docx", ".hidden.pdf", "c.zip"):
        write(settings, name, LONG)
    assert list(find_documents(settings.pdf_dir)) == ["a.PDF"]
    report = ingest(conn, settings, FakeExtractor())
    assert report.unsupported == ["b.doc", "c.zip"]
    assert "Not read: b.doc, c.zip. Only these kinds of file are: PDF, Word" in format_report(report)


def test_a_busy_index_stops_the_run(settings, index_path):
    settings = replace(settings, index_path=index_path)
    write(settings, "a.pdf", LONG)
    first, second = store.connect(settings.index_path), store.connect(settings.index_path)
    store.replace_document(first, store.Document("x.pdf", "1", "x"), ["text"])
    with pytest.raises(store.IndexBusy):
        ingest(second, settings, FakeExtractor())
    first.close()


def test_index_folder_persists(settings, index_path):
    settings = replace(settings, index_path=index_path)
    write(settings, "a.pdf", LONG)
    first = store.connect(settings.index_path)
    ingest(first, settings, FakeExtractor())
    first.close()

    second = store.connect(settings.index_path)
    assert statuses(ingest(second, settings, FakeExtractor())) == {"a.pdf": "unchanged"}
    second.close()


def test_failed_replace_rolls_back(index_path):
    conn = store.connect(index_path)
    store.replace_document(conn, store.Document("a.pdf", "1", "a"), ["original"])
    with pytest.raises(TypeError):
        store.replace_document(conn, store.Document("a.pdf", "2", "a"), ["new", object()])

    assert rows(conn) == [("a.pdf", 1, "original")]


def test_missing_pdf_folder_changes_nothing(conn, settings):
    write(settings, "a.pdf", LONG)
    ingest(conn, settings, FakeExtractor())
    shutil.rmtree(settings.pdf_dir)

    with pytest.raises(FileNotFoundError):
        ingest(conn, settings, FakeExtractor())
    assert len(rows(conn)) == 1
