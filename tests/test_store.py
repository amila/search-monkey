"""The Tantivy index: query syntax, snapshots, several handles, and failed writes."""

import pytest

from search_monkey import store, tools
from search_monkey.store import Document

PAGES = [
    "The café’s purchases of property — naïve résumé allowance under section 147(5).",
    "Form T4-A must be lodged. The travel allowance is paid monthly.",
    "Spending on R&D rose. Allowance for travel is separate.",
]


def add(conn, path="a.pdf", pages=PAGES, sha256="1"):
    store.replace_document(conn, Document(path, sha256, path.removesuffix(".pdf")), pages)


def found(conn, query, **options):
    return sorted(hit.page for hit in tools.search(conn, query, **options))


@pytest.fixture
def index_path(tmp_path):
    return str(tmp_path / "index")


@pytest.mark.parametrize(
    "query, pages",
    [
        ("travel allowance", [2, 3]),
        ('"travel allowance"', [2]),
        ("lodged OR spending", [2, 3]),
        ("allowance NOT travel", [1]),
        ("purchase", [1]),  # word forms
        ("CAFE resume", [1]),  # case and accents
        ("T4-A", [2]),
        ("R&D", [3]),
        ("147(5)", [1]),
        ('lodged "', [2]),
        ("back\\slash lodged (", [2]),
        ("content:lodged", []),  # our field names are not search syntax
        ("lodged, spending & more", [2, 3]),  # punctuation: any of the words
        ('"R&D" spending', [3]),  # but not inside a phrase
        ("*", []),
        ("...", []),
        ("title:travel lodged", [2]),  # not a field, so any of the words
        ("lodged spending", []),  # every word on one page
    ],
)
def test_query_syntax(conn, query, pages):
    add(conn)
    assert found(conn, query) == pages


def test_snippet_marks_words_after_accents(conn):
    add(conn)
    assert "naïve [résumé] [allowance]" in tools.search(conn, "resume allowance")[0].snippet


def test_limiting_to_a_document_keeps_the_scores_order(conn):
    add(conn, "a.pdf", ["fee", "fee fee fee", "fee and much other text about something else"])
    add(conn, "b.pdf", ["fee fee"])
    everywhere = [h.page for h in tools.search(conn, "fee") if h.doc_id == 1]
    assert [h.page for h in tools.search(conn, "fee", doc_id=1)] == everywhere
    assert everywhere[0] == 2


def test_the_index_is_kept_on_disk(index_path):
    conn = store.connect(index_path)
    add(conn)
    conn.close()
    again = store.connect(index_path)
    assert found(again, "lodged") == [2]
    assert store.page_range(again, 1, 2, 9) == [
        {"page": 2, "content": PAGES[1]},
        {"page": 3, "content": PAGES[2]},
    ]


def test_a_snapshot_does_not_change_but_other_handles_do(index_path):
    writer, other = store.connect(index_path), store.connect(index_path)
    add(writer, pages=["old text"])
    assert found(other, "old") == [1]
    reader = store.snapshot(index_path)

    store.delete_document(writer, "a.pdf")
    add(writer, "b.pdf", ["new text"])  # reuses id 1
    for n in range(12):  # enough commits for old segments to be merged and deleted
        add(writer, "c.pdf", [f"more {n}"])
    writer.close()

    assert found(reader, "old") == [1] and found(reader, "new") == []
    assert store.page_range(reader, 1, 1, 1)[0]["content"] == "old text"
    assert [d["path"] for d in store.list_documents(reader)] == ["a.pdf"]
    assert found(other, "old") == [] and found(other, "new") == [1]
    with pytest.raises(RuntimeError):
        add(reader)


def test_a_failed_write_changes_nothing(conn):
    add(conn, pages=["old text"])
    with pytest.raises(TypeError):
        add(conn, pages=["new text", None])
    assert found(conn, "old") == [1] and found(conn, "new") == []
    add(conn, pages=["newer text"])
    assert found(conn, "newer") == [1] and found(conn, "old") == []
    assert len(store.list_documents(conn)) == 1


def test_closing_lets_another_handle_write(index_path):
    first, second = store.connect(index_path), store.connect(index_path)
    add(first)
    with pytest.raises(store.IndexBusy):
        add(second, "b.pdf")
    first.close()
    add(second, "b.pdf")
    assert set(store.document_hashes(first)) == {"a.pdf", "b.pdf"}


def test_an_index_of_another_shape_is_explained(tmp_path):
    import tantivy

    schema = tantivy.SchemaBuilder().add_text_field("other").build()
    tantivy.Index(schema, path=str(tmp_path))
    with pytest.raises(store.IndexUnusable, match="ingest again"):
        store.connect(str(tmp_path))


def test_catalogue_and_file_records(conn):
    add(conn)
    store.set_catalogue(conn, Document("a.pdf", "1", "Leave", "note", "2024", "About 100% leave"))
    store.set_catalogue(conn, Document("gone.pdf", "1", "Gone"))
    assert [(d["title"], d["page_count"]) for d in store.list_documents(conn)] == [("Leave", 3)]

    store.record_file(conn, "a.pdf", "1", 10, 5, "ingested")
    before = store.file_records(conn)["a.pdf"]
    store.record_file(conn, "a.pdf", "1", 10, 5, "ingested")
    assert store.file_records(conn)["a.pdf"] == before
    store.record_file(conn, "b.pdf", "2", 20, 5, "failed", error="broken")

    rows, counts = store.find_files(conn, "LEAVE 100%")
    assert [r["path"] for r in rows] == ["a.pdf"] and counts == {"ingested": 1}
    rows, counts = store.find_files(conn, status="failed", order="size")
    assert [r["path"] for r in rows] == ["b.pdf"] and counts == {"ingested": 1, "failed": 1}
    store.forget_file(conn, "b.pdf")
    assert list(store.file_records(conn)) == ["a.pdf"]
