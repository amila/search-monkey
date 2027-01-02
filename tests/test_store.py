"""What was read, in Tantivy and in LanceDB: snapshots, several handles and failed writes. And Tantivy's query syntax."""

from pathlib import Path

import pytest
import tantivy

from search_monkey import lance, store, tools
from search_monkey.store import Document

PAGES = [
    "The café’s purchases of property — naïve résumé allowance under section 147(5).",
    "Form T4-A must be lodged. The travel allowance is paid monthly.",
    "Spending on R&D rose. Allowance for travel is separate.",
]


def add(conn, path="a.pdf", pages=PAGES, sha256="1"):
    store.replace_document(conn, Document(path, sha256, path.removesuffix(".pdf")), pages)


def found(conn, query, **options):
    if not isinstance(conn, store.WordIndex):
        return sorted(page["page"] for page in store.iter_pages(conn, None) if query in page["content"])
    return sorted(hit.page for hit in tools.search(conn, query, **options))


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


EXACT_PAGES = [
    "Under section 147(5) of the Act",
    "under 147(5)(a), as amended",
    "147.5 million, or 147   5 in two columns, or 1475",
    "Depreciated value of $ 1,749 and capital\n      expenditures (T4-A)",
    "Depreciation and amortization of R&D at Nestlé’s long‑term plant * restated",
]


@pytest.mark.parametrize(
    "text, pages",
    [
        ("147(5)", [1, 2]),
        ("147(5)(a)", [2]),
        ("147.5", [3]),
        ("depreciated", [4]),
        ("DEPRECIATION", [5]),
        ("deprec*", [4, 5]),
        ("*preciat*", [4, 5]),
        ("deprec* and amort*", [5]),
        ("capital expenditures", [4]),  # over a line break
        ("$1,749", [4]),  # tables put a space after the sign
        ("749", [4]),
        ("49", []),  # part of a number is not the number
        ("T4-A", [4]),
        ("r&d", [5]),
        ("nestle's", [5]),  # accents and curly quotes
        ("long-term", [5]),
        ("* restated", [5]),  # on its own, * is a character like any other
        ("expenditures capital", []),
        ('"capital', []),
        ("content:capital", []),
    ],
)
def test_exact_search(conn, text, pages):
    add(conn, pages=EXACT_PAGES)
    assert found(conn, text, exact=True) == pages


def test_exact_snippet_shows_each_place(conn):
    add(conn, pages=["naïve résumé 1,749 " + "x " * 200 + "Resume 1,749"])
    (hit,) = tools.search(conn, "resume 1,749", exact=True)
    assert "naïve [résumé 1,749]" in hit.snippet and "[Resume 1,749]" in hit.snippet


def test_exact_search_with_too_wide_a_pattern_is_an_error_not_a_crash(conn):
    add(conn, pages=[" ".join(f"word{n}" for n in range(3000))])
    result = tools.run_tool(conn, "search", {"query": "w* w* w*", "exact": True})
    assert result.text.startswith(("Error: Search failed", "doc "))


def test_index_from_before_exact_search_says_what_to_do(tmp_path):
    index_path = str(tmp_path / "index")
    old = tantivy.SchemaBuilder().add_text_field("content", stored=True).build()
    Path(index_path).mkdir()
    tantivy.Index(old, path=index_path)
    with pytest.raises(store.IndexUnusable, match="ingest again"):
        store.connect(index_path)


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


def test_a_snapshot_does_not_change_but_other_handles_do(index_path, monkeypatch):
    monkeypatch.setattr(lance, "TIDY_AFTER", 5)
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


def test_a_failed_write_changes_nothing(index_path):
    conn = store.connect(index_path)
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


def test_one_page_and_one_path_are_replaced_and_no_others(index_path):
    conn = store.connect(index_path)
    for path in ("it's.pdf", "its.pdf", "ITS.pdf"):
        add(conn, path)
        store.record_file(conn, path, "1", 10, 5, "ingested")
    ids = {doc["path"]: doc["doc_id"] for doc in store.list_documents(conn)}
    store.set_page(conn, ids["it's.pdf"], 2, "Read from a picture.")
    add(conn, "its.pdf", ["Only one."])
    store.delete_document(conn, "ITS.pdf")
    ids = {doc["path"]: doc["doc_id"] for doc in store.list_documents(conn)}
    assert list(ids) == ["it's.pdf", "its.pdf"] and len(store.file_records(conn)) == 3
    texts = [[page["content"] for page in store.iter_pages(conn, number)] for number in ids.values()]
    assert texts == [[PAGES[0], "Read from a picture.", PAGES[2]], ["Only one."]]


def test_catalogue_and_file_records(index_path):
    conn = store.connect(index_path)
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


def test_a_page_is_found_by_what_its_document_is_about(tmp_path):
    conn = store.connect(str(tmp_path / "i"))
    store.replace_document(conn, store.Document("10k.pdf", "1", "10k"), ["Revenue rose.", "Costs fell."])
    assert store.search_pages(conn, "Netflix revenue", None, 10) == []
    assert store.search_pages(conn, "10k", None, 10) == []  # a file's name alone is not indexed
    store.set_catalogue(conn, store.Document("10k.pdf", "1", "Netflix annual report"))
    assert [one["page"] for one in store.search_pages(conn, "Netflix revenue", None, 10)] == [1]
    store.set_page(conn, 1, 1, "Revenue rose again.")
    assert [one["page"] for one in store.search_pages(conn, "Netflix again", None, 10)] == [1]
    assert [page["content"] for page in store.iter_pages(conn, 1)] == ["Revenue rose again.", "Costs fell."]


def test_the_index_of_an_earlier_version_is_converted(tmp_path, monkeypatch):
    path = str(tmp_path / "index")
    monkeypatch.setattr(store, "SCHEMA", store._schema(about=False))
    add = store._add_page
    monkeypatch.setattr(store, "_add_page", lambda writer, *page: add_old(writer, *page))

    def add_old(writer, file, doc_id, number, content, about):
        page = store.tantivy.Document()
        for name, value in (("kind", "page"), ("path", file), ("content", content), ("exact", content)):
            page.add_text(name, value)
        page.add_integer("doc_id", doc_id)
        page.add_integer("page", number)
        writer.add_document(page)

    monkeypatch.setattr(store.WordIndex, "parse", lambda self, text: None)
    conn = store.connect(path)
    store.replace_document(conn, store.Document("a.pdf", "1", "Netflix report"), ["Revenue rose."])
    store.record_file(conn, "a.pdf", "1", 3, 4, "ingested")
    conn.close()
    monkeypatch.undo()

    conn = store.connect(path)
    assert [one["page"] for one in store.search_pages(conn, "Netflix revenue", None, 10)] == [1]
    assert store.file_records(conn)["a.pdf"]["size"] == 3 and len(store.list_documents(conn)) == 1
    conn.close()
    assert not (tmp_path / "index.new").exists()


def test_word_forms_of_other_languages_typos_and_words_close_together(tmp_path):
    conn = store.connect(str(tmp_path / "i"))
    store.replace_document(conn, store.Document("de.pdf", "1", "de"), [
        "Die Mitarbeiter und die Rechnungen sind nicht mit den anderen auf dem Tisch."])
    assert [one["page"] for one in store.search_pages(conn, "Rechnung", None, 10)] == [1]
    assert store.language_of("The staff are in the office and that is that.") == ""
    store.replace_document(conn, store.Document("en.pdf", "2", "en"), [
        "Parental " + "filler " * 40 + "leave", "Notes on parental leave " + "filler " * 40])
    assert [one["page"] for one in store.search_pages(conn, "parental leave", 2, 10)] == [2, 1]
    said = tools.run_tool(conn, "search", {"query": "parentel leave"}).text
    assert "spelled almost like them" in said and "p. 2" in said
    conn.close()
