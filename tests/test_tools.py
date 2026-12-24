import pytest

from search_monkey import store, tools
from search_monkey.cli import main

POLICY = [
    "Section 147(5) sets the travel allowance. Lodge form T4-A by March.",
    "The rate is $45.00 per day.\n\n| Grade | Rate |\n|-------|------|\n| A1 | $45.00 |",
    'Spending on R&D rose. The "special" clause 1475 applies to net_sales.',
]
REPORT = ["Travelling expenses and allowances increased in 2023."] + [
    f"Filler page {n}." for n in range(2, 16)
]


@pytest.fixture
def library(conn):
    store.replace_document(conn, store.Document("policy.pdf", "1", "policy"), POLICY)
    store.replace_document(conn, store.Document("report.pdf", "2", "report"), REPORT)
    ids = {d["title"]: d["doc_id"] for d in tools.list_docs(conn)}
    return conn, ids["policy"], ids["report"]


def pages(hits):
    return [(h.title, h.page) for h in hits]


def test_list_docs(library):
    conn, *_ = library
    assert [(d["title"], d["page_count"]) for d in tools.list_docs(conn)] == [
        ("policy", 3),
        ("report", 15),
    ]
    assert "policy | 3 pages" in tools.run_tool(conn, "list_docs", {}).text


def test_long_catalogue_drops_summaries(conn):
    for n in range(100):
        doc = store.Document(f"{n}.pdf", "1", f"report {n}", summary="word " * 40)
        store.replace_document(conn, doc, ["text"])

    text = tools.run_tool(conn, "list_docs", {}).text

    assert "report 99" in text and "word" not in text


def test_search_ranks_stems_and_filters(library):
    conn, _, report = library
    assert set(pages(tools.search(conn, "allowance"))) == {("policy", 1), ("report", 1)}
    assert pages(tools.search(conn, "allowance", doc_id=report)) == [("report", 1)]
    assert len(tools.search(conn, "filler", limit=3)) == 3
    assert "[allowance" in tools.search(conn, "allowance", limit=1)[0].snippet.lower()


@pytest.mark.parametrize(
    "query",
    ["147(5)", "T4-A", "$45.00", "R&D", "what is the allowance?", 'unbalanced "quote', "a:b", "*"],
)
def test_search_accepts_odd_punctuation(library, query):
    conn, *_ = library
    tools.search(conn, query)  # must not raise


def test_search_punctuation_finds_the_page(library):
    conn, *_ = library
    assert pages(tools.search(conn, "147(5)"))[0] == ("policy", 1)
    assert pages(tools.search(conn, "T4-A"))[0] == ("policy", 1)
    assert pages(tools.search(conn, "R&D"))[0] == ("policy", 3)


def test_search_treats_code_as_words(library):
    conn, *_ = library
    tools.search(conn, "'; DROP TABLE documents; --")
    assert len(tools.list_docs(conn)) == 2


def test_exact_search_finds_the_text_as_written(library):
    conn, policy, _ = library
    assert pages(tools.search(conn, "147(5)", exact=True)) == [("policy", 1)]  # not page 3's 1475
    assert pages(tools.search(conn, "allowance", exact=True)) == [("policy", 1)]  # not allowances
    assert pages(tools.search(conn, "$45.00", doc_id=policy, exact=True)) == [("policy", 2)]
    assert len(tools.search(conn, "filler", limit=5, exact=True)) == 5


@pytest.mark.parametrize("exact", [True, "true", "True"])
def test_exact_search_as_the_model_calls_it(library, exact):
    conn, *_ = library
    result = tools.run_tool(conn, "search", {"query": "T4-A", "exact": exact})
    assert "p. 1 (policy)" in result.text and "[T4-A]" in result.text
    missing = tools.run_tool(conn, "search", {"query": "T4-B", "exact": exact})
    assert missing.text.startswith("No exact matches")


def test_exact_search_without_a_match_tries_longer_words_but_not_longer_numbers(library):
    conn, *_ = library
    result = tools.run_tool(conn, "search", {"query": "Travelling expense", "exact": True})
    assert "Matches for Travelling expense*" in result.text and "p. 1 (report)" in result.text
    number = tools.run_tool(conn, "search", {"query": "147(5) sets the travel 14", "exact": True})
    assert number.text.startswith("No exact matches. Try")
    assert "p. 3" not in tools.run_tool(conn, "search", {"query": "14", "exact": True}).text


def test_read_pages(library):
    conn, policy, report = library
    assert [p.content for p in tools.read_pages(conn, policy, 2, 3)] == POLICY[1:]
    assert [p.page for p in tools.read_pages(conn, report, 14, 20)] == [14, 15]

    result = tools.run_tool(conn, "read_pages", {"doc_id": str(policy), "start": 1, "end": 2})
    assert result.pages_read == ((policy, 1), (policy, 2))
    assert f"doc {policy}, p. 2 (policy)" in result.text


def test_long_range_returns_the_first_ten_pages(library):
    conn, _, report = library

    result = tools.run_tool(conn, "read_pages", {"doc_id": report, "start": 2, "end": 40})

    assert result.pages_read == tuple((report, n) for n in range(2, 12))
    assert "read from p. 12" in result.text
    exact = tools.run_tool(conn, "read_pages", {"doc_id": report, "start": 2, "end": 11})
    assert "per call" not in exact.text


@pytest.mark.parametrize(
    "name, args, message",
    [
        ("read_pages", {"doc_id": 99, "start": 1, "end": 1}, "No document with id 99"),
        ("read_pages", {"doc_id": 2, "start": 0, "end": 1}, "numbered from 1"),
        ("read_pages", {"doc_id": 2, "start": 3, "end": 2}, "before start"),
        ("read_pages", {"doc_id": 2, "start": 16, "end": 17}, "only 15 pages"),
        ("read_pages", {"doc_id": 2}, "Missing argument: start"),
        ("read_pages", {"doc_id": 2, "start": 1.5, "end": 2}, "whole number"),
        ("search", {"query": "x", "doc_id": 10**30}, "out of range"),
        ("search", {"query": "  "}, "empty"),
        ("search", {"query": 5}, "must be text"),
        ("search", {}, "Missing argument: query"),
        ("search", {"query": " ", "exact": True}, "empty"),
        ("search", {"query": "x", "exact": "maybe"}, "true or false"),
        ("grep", {"pattern": "x"}, "Unknown tool"),
        ("delete_docs", {}, "Unknown tool"),
    ],
)
def test_bad_calls_return_messages(library, name, args, message):
    conn, *_ = library
    result = tools.run_tool(conn, name, args)
    assert result.text.startswith("Error:") and message in result.text
    assert result.pages_read == ()


def test_cli_search(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SEARCH_MONKEY_HOME", str(tmp_path))
    conn = store.connect(str(tmp_path / "data" / "index"))
    store.replace_document(conn, store.Document("policy.pdf", "1", "policy"), POLICY)
    conn.close()

    assert main(["search", "147(5)"]) == 0
    assert "p. 1 (policy)" in capsys.readouterr().out
    assert main(["search", "allowances", "--exact"]) == 0
    assert "p. 1 (policy)" not in capsys.readouterr().out
    assert main(["search", "x", "--doc", "9"]) == 2
