"""Search by meaning: cutting, keeping and comparing vectors, and what may never come out of it."""

import io
import json
import sys
import threading
import random
from dataclasses import replace
from pathlib import Path

import pytest
from test_agent import ScriptedLLM, call, say
from test_llm import fake_server

from search_monkey import agent, chunks, lance, llm, meaning, store, tools, tracking
from search_monkey.config import LANCEDB, Finding, load_settings
from search_monkey.llm import LLMError
from search_monkey.server import drafts, search_score
from search_monkey.server.agent_config import ConfigError, load_agent

SUBJECTS = (("holiday", "leave", "vacation"), ("car", "vehicle", "driving"), ("dentist", "teeth", "dental"))


class Embedder:
    """Knows three subjects, by whatever word they go."""

    model = "fake"

    def __init__(self):
        self.asked, self.broken = [], ""

    def embed(self, texts, query=False):
        if self.broken and any(self.broken in text for text in texts):
            raise LLMError("no such model")
        self.asked += texts
        return [[0.1] + [float(sum(text.lower().count(w) for w in words)) for words in SUBJECTS] for text in texts]


@pytest.fixture
def embedder(monkeypatch):
    fake = Embedder()
    monkeypatch.setattr(meaning, "build_embedder", lambda settings: fake)
    return fake


@pytest.fixture
def ours(settings, tmp_path):
    return replace(settings, search="meaning", index_path=f"{LANCEDB}{tmp_path / 'lancedb'}", log_path=tmp_path / "log.jsonl")


@pytest.fixture
def conn(ours):
    connection = store.connect(ours.index_path)
    yield connection
    connection.close()


def add(conn, path, sha256, *pages):
    store.replace_document(conn, store.Document(path, sha256, path), pages)


def vector_files(settings):
    folder = Path(settings.index_path.removeprefix(LANCEDB))
    return [path for table in folder.glob("m*.lance") for path in table.rglob("*.lance")]


def found(conn, settings, query, doc_id=None, limit=10):
    rows, waiting = meaning.Search(settings).pages(conn, query, doc_id, limit)
    return [(row["doc_id"], row["page"]) for row in rows], waiting


def test_pieces_cover_the_page_and_overlap():
    text = " ".join(f"word{n}" for n in range(1000)) + "   " + "." * 5000
    spans = chunks.pieces(text)
    assert spans[0][0] == 0 and spans[-1][1] == len(text)
    for (start, stop), (after, end) in zip(spans, spans[1:]):
        assert start < after < stop < end
        assert stop - after >= chunks.OVERLAP_CHARS - 1
    assert max(stop - start for start, stop in spans) < chunks.PIECE_CHARS + 200
    assert chunks.pieces(" \n ") == []
    # The spaces of a table do not count.
    assert len(chunks.pieces((" " * 300).join(["Total", "1", "2"]))) == 1


def cut(text, by):
    return [text[start:stop] for start, stop in chunks.pieces(text, by)]


def test_sentences_are_kept_whole():
    text = "\n".join(f"Rule {n} says that staff of grade {n} may\ntravel by train (see 4.{n})." for n in range(60))
    found = cut(text, "sentences")
    assert len(found) > 2 and max(map(len, found)) <= chunks.PIECE_CHARS + 2 * chunks.OVERLAP_CHARS
    assert all(piece.startswith("Rule") and piece.endswith(").") for piece in found)
    for before, after in zip(found, found[1:]):  # they share the last ones, and none is left out
        shared = after.split("Rule")[1].split()[0]
        assert before.endswith(after[: len(before) - before.index(f"Rule {shared} ")])
        assert chunks.OVERLAP_CHARS <= len(before) - before.index(f"Rule {shared} ") <= 2 * chunks.OVERLAP_CHARS
    # A table has rows in place of sentences.
    rows = [f"Revenue of year {n}    1,{n:03}    2,{n:03}" for n in range(100)]
    assert all(line in rows for piece in cut("\n".join(rows), "sentences") for line in piece.split("\n"))
    # What has no end is cut like a passage, and nothing is lost.
    endless = " ".join(f"word{n}" for n in range(1000))
    spans = chunks.pieces(f"Short. {endless}. Short again.", "sentences")
    assert all(after[0] <= before[1] + 1 for before, after in zip(spans, spans[1:]))
    assert (spans[0][0], spans[-1][1]) == (0, len(endless) + 21)
    assert cut(" \n ", "sentences") == [] and cut("No end", "sentences") == ["No end"]


def test_a_page_is_one_piece_unless_the_model_would_leave_some_out():
    page = "The allowance is paid monthly. " * 130
    assert cut(page, "pages") == [page.strip()]
    figures = "1,234,567 " * 600
    spans = chunks.pieces(figures, "pages")
    assert len(spans) > 1 and spans[-1][1] == len(figures.rstrip())
    assert all(after[0] < before[1] for before, after in zip(spans, spans[1:]))
    assert cut(" \n ", "pages") == []


@pytest.mark.parametrize("by", ["sentences", "pages"])
def test_another_way_of_cutting_makes_its_own_vectors(conn, ours, embedder, by):
    add(conn, "a.pdf", "a", "Vacation is long. " * 100, "Teeth.", "")
    meaning.prepare(conn, ours, embedder)
    other = replace(ours, chunks=by)
    with pytest.raises(meaning.NotReady):
        found(conn, other, "holiday")
    assert meaning.prepare(conn, other, embedder) == {}
    assert found(conn, other, "holiday", limit=1) == ([(1, 1)], [])
    assert found(conn, other, "dental", limit=1) == ([(1, 2)], [])


def test_finds_other_words_for_the_same(conn, ours, embedder):
    add(conn, "a.pdf", "a", "Vacation is 23 days.", "", "Company vehicle rules.")
    add(conn, "b.pdf", "b", "Teeth.")
    assert meaning.prepare(conn, ours, embedder) == {}
    assert found(conn, ours, "holiday")[0][0] == (1, 1)
    assert found(conn, ours, "driving", limit=1) == ([(1, 3)], [])
    assert found(conn, ours, "holiday", doc_id=2) == ([(2, 1)], [])
    result = tools.run_tool(conn, "search", {"query": "holiday", "limit": 1}, by_meaning=meaning.Search(ours))
    assert result.text == "doc 1, p. 1 (a.pdf): Vacation is 23 days." and result.found == ((1, 1),)
    for args in ({"query": " "}, {"query": "x", "doc_id": 9}, {}):
        assert tools.run_tool(conn, "search", args, by_meaning=meaning.Search(ours)).text.startswith("Error:")


def test_what_was_learned_can_be_looked_at(conn, ours, embedder):
    add(conn, "a.pdf", "a", "Vacation is long.  " * 100, "", "Company vehicle rules.")
    add(conn, "notes.md", "b", "Health > Teeth\nSee a dentist.")
    before = meaning.learned(conn, ours)
    assert (before["pieces"], before["numbers"]) == (0, None) and [doc["waiting"] for doc in before["documents"]] == [3, 1]
    meaning.prepare(conn, ours, embedder)
    now = meaning.learned(conn, ours)
    first, second = now["documents"]
    assert now["numbers"] == 4 and now["pieces"] == first["pieces"] + 1 == len(embedder.asked)
    assert first["waiting"] == second["waiting"] == 0 and second["pieces"] == 1

    # Exactly what was embedded, in the order of the document, in as many parts as one likes.
    whole = meaning.learned_from(conn, ours, 1, 50, 0)
    assert [piece["text"] for piece in whole["pieces"]] == embedder.asked[:-1] and whole["total"] == first["pieces"] > 2
    assert whole["empty"] == [2] and whole["waiting"] == 0 and whole["pieces"][-1]["place"] == "p. 3"
    parts = [meaning.learned_from(conn, ours, 1, 1, at)["pieces"] for at in range(whole["total"] + 1)]
    assert sum(parts, []) == whole["pieces"] and parts[-1] == []
    assert meaning.learned_from(conn, ours, 2, 50, 0)["pieces"][0]["place"] == "part 1: Health > Teeth"
    assert meaning.learned_from(conn, ours, 9, 50, 0) is None


def test_only_what_is_new_is_embedded(conn, ours, embedder):
    add(conn, "a.pdf", "a", "Vacation.", "Vehicle.")
    meaning.prepare(conn, ours, embedder)
    embedder.asked.clear()
    add(conn, "renamed.pdf", "a", "Vacation.", "Vehicle.")
    store.delete_document(conn, "a.pdf")
    meaning.prepare(conn, ours, embedder)
    assert embedder.asked == []
    store.set_page(conn, 2, 2, "Vehicle.\nTeeth, from a picture.")
    meaning.prepare(conn, ours, embedder)
    assert embedder.asked == ["Vehicle.\nTeeth, from a picture."]
    assert found(conn, ours, "dental", limit=1)[0] == [(2, 2)]
    store.delete_document(conn, "renamed.pdf")
    meaning.prepare(conn, ours, embedder)
    assert meaning._Vectors(ours).seen() == {}
    left = [path for path in vector_files(ours) if path.is_file()]
    assert left == []  # what is deleted is gone from the disk too


def test_another_model_makes_its_own_vectors(conn, ours, embedder):
    add(conn, "a.pdf", "a", "Vacation.")
    add(conn, "b.pdf", "b", "Teeth.")
    meaning.prepare(conn, ours, embedder)
    other = replace(ours, embedding_model="other")
    with pytest.raises(meaning.NotReady):  # they are never compared with those of another
        found(conn, other, "holiday")
    embedder.broken = "."
    assert list(meaning.prepare(conn, other, embedder)) == ["a.pdf", "b.pdf"]
    assert found(conn, ours, "dental", limit=1) == ([(2, 1)], [])  # a model that does not work deletes nothing
    embedder.broken = "Teeth"
    assert list(meaning.prepare(conn, other, embedder)) == ["b.pdf"]
    with pytest.raises(meaning.NotReady):  # one that works does, with its first document
        found(conn, ours, "holiday")
    assert found(conn, other, "holiday", limit=1) == ([(1, 1)], [2])
    embedder.broken = ""
    assert meaning.prepare(conn, other, embedder) == {}
    assert found(conn, other, "dental", limit=1) == ([(2, 1)], [])


def test_a_way_that_is_in_use_stays_until_the_next_is_adopted(conn, ours, embedder):
    add(conn, "a.pdf", "a", "Vacation.")
    add(conn, "b.pdf", "b", "Teeth.")
    old, following = replace(ours, embedding_model="old"), replace(ours, chunks="pages")
    meaning.prepare(conn, old, embedder)
    assert meaning.prepare(conn, ours, embedder, beside=following) == {}
    with pytest.raises(meaning.NotReady):
        found(conn, old, "dental")
    embedder.broken, adopted = "Teeth", []
    adopt = lambda: adopted.append(found(conn, ours, "dental", limit=1))  # noqa: E731
    assert list(meaning.prepare(conn, following, embedder, adopt=adopt, beside=ours)) == ["b.pdf"]
    assert found(conn, ours, "dental", limit=1) == ([(2, 1)], []) and not adopted
    embedder.broken = ""
    assert meaning.prepare(conn, ours, embedder, beside=following) == {}
    assert found(conn, following, "holiday", limit=1) == ([(1, 1)], [2])  # what was made of it is not lost
    assert meaning.prepare(conn, following, embedder, adopt=adopt, beside=ours) == {}
    assert adopted == [([(2, 1)], [])]
    with pytest.raises(meaning.NotReady):
        found(conn, ours, "dental")


def test_says_what_was_not_searched(conn, ours, embedder):
    add(conn, "a.pdf", "a", "Vacation.")
    add(conn, "b.pdf", "b", "Teeth.")
    embedder.broken = "Teeth"
    assert meaning.prepare(conn, ours, embedder) == {"b.pdf": "no such model"}
    embedder.broken = ""
    assert found(conn, ours, "dental") == ([(1, 1)], [2])
    result = tools.run_tool(conn, "search", {"query": "dental", "doc_id": 2}, by_meaning=meaning.Search(ours))
    assert result.found == () and "still being prepared: doc 2" in result.text


def test_a_model_that_is_away_ends_the_question(conn, ours, embedder):
    add(conn, "a.pdf", "a", "Vacation.")
    with pytest.raises(LLMError, match="still being prepared"):
        agent.ask(conn, ScriptedLLM(call("search", query="holiday")), "?", ours)
    meaning.prepare(conn, ours, embedder)
    embedder.broken = "holiday"
    with pytest.raises(LLMError, match="no such model"):
        agent.ask(conn, ScriptedLLM(call("search", query="holiday")), "?", ours)


def test_nothing_of_what_someone_may_not_see(ours, embedder):
    """Not in the results, nor by their order or number, nor in what is said to be waiting."""
    conn = store.connect(ours.index_path)
    try:
        add(conn, "hr/secret.pdf", "a", "Vacation vacation vacation.")
        add(conn, "law/open.pdf", "b", "Vacation and vehicle.", "Teeth.")
        meaning.prepare(conn, ours, embedder)
        add(conn, "hr/new.pdf", "c", "Not prepared.")
    finally:
        conn.close()
    law = store.snapshot(ours.index_path, {"law"})
    assert found(law, ours, "holiday", limit=1) == ([(2, 1)], [])
    assert found(law, ours, "holiday")[0] == [(2, 1), (2, 2)]
    refused = tools.run_tool(law, "search", {"query": "holiday", "doc_id": 1}, by_meaning=meaning.Search(ours))
    assert "No document with id 1" in refused.text
    assert found(store.snapshot(ours.index_path, set()), ours, "holiday") == ([], [])
    assert found(store.snapshot(ours.index_path, {"hr"}), ours, "holiday", limit=1) == ([(1, 1)], [3])


def test_searches_while_files_are_added_and_tidied(conn, ours, embedder):
    add(conn, "a.pdf", "a", "Vacation.")
    meaning.prepare(conn, ours, embedder)
    wrong, done = [], threading.Event()

    def look():
        while not done.is_set():
            try:
                rows = meaning._Vectors(ours)
                assert "a" in rows.seen() and rows.closest([0.1, 1, 0, 0], [{"sha256": "a"}], 5)[0]["page"] == 1
            except Exception as exc:
                wrong.append(exc)
                return

    threads = [threading.Thread(target=look) for _ in range(3)]
    for thread in threads:
        thread.start()
    try:
        for number in range(8):
            add(conn, "b.pdf", f"b{number}", "Teeth.")
            assert meaning.prepare(conn, ours, embedder) == {}
    finally:
        done.set()
        for thread in threads:
            thread.join()
    assert wrong == []


def test_many_pieces_of_one_page_do_not_hide_the_others(conn, ours, embedder):
    add(conn, "a.pdf", "a", "vacation " * 5000, "Vacation and vehicle.", "Teeth.")
    meaning.prepare(conn, ours, embedder)
    assert found(conn, ours, "holiday", limit=2)[0] == [(1, 1), (1, 2)]


def test_vectors_that_cannot_be_read_end_the_question(conn, ours, embedder, monkeypatch):
    add(conn, "a.pdf", "it's", "Vacation.")
    meaning.prepare(conn, ours, embedder)
    assert found(conn, ours, "holiday")[0] == [(1, 1)]
    with monkeypatch.context() as patch:
        patch.setattr(lance, "_lacks_avx2", lambda: True)
        with pytest.raises(LLMError, match="AVX2"):
            found(conn, ours, "holiday")
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "lancedb", None)
        with pytest.raises(LLMError, match="needs LanceDB"):
            found(conn, ours, "holiday")
    embedder.embed = lambda texts, query=False: [[1.0, 2.0] for _ in texts]
    with pytest.raises(LLMError, match="another length"):
        found(conn, ours, "holiday")
    del embedder.embed
    lance._session.cache_clear()
    for path in vector_files(ours):
        if path.is_file():
            path.write_bytes(b"broken")
    with pytest.raises(LLMError, match="Cannot use"):
        found(conn, ours, "holiday")


def test_there_is_no_tantivy_index(tmp_path, ours, embedder, monkeypatch):
    def refuse(*args, **options):
        raise AssertionError("opened a Tantivy index")

    monkeypatch.setattr(store.tantivy, "Index", refuse)
    conn = store.connect(ours.index_path)
    add(conn, "a.pdf", "a", "Vacation is 23 days.")
    meaning.prepare(conn, ours, embedder)
    conn.close()
    view = store.snapshot(ours.index_path)
    model = ScriptedLLM(call("list_docs"), call("search", query="holiday"),
                        call("read_pages", doc_id=1, start=1, end=1), say("23 [doc 1, p. 1]."))
    assert agent.ask(view, model, "How much holiday?", ours).text == "23 [a.pdf, p. 1]."


def test_the_model_is_told_how_to_search(conn, ours, settings, embedder):
    add(conn, "a.pdf", "a", "Vacation is 23 days.")
    meaning.prepare(conn, ours, embedder)
    model = ScriptedLLM(call("search", query="holiday"), call("read_pages", doc_id=1, start=1, end=1),
                        say("23 [doc 1, p. 1]."))
    answer = agent.ask(conn, model, "How much holiday?", ours)
    assert answer.text == "23 [a.pdf, p. 1]." and answer.flags == []
    told = model.requests[0]
    search = next(tool for tool in told["tools"] if tool["name"] == "search")
    assert "exact" not in search["parameters"]["properties"] and "meaning" in search["description"]
    system = told["messages"][0]["content"]
    assert "every word on the same page" not in system and "Always read a page" in system
    assert "every word on the same page" in agent.system_prompt("words")
    questions = tmp = ours.log_path.with_name("q")
    tmp.write_text("")
    assert "meaning" in tracking.parameters(ours, questions, [], [])["search"]
    assert "search" not in tracking.parameters(settings, questions, [], [])


# --- the models

def test_ollama(monkeypatch):
    sent = fake_server(monkeypatch, {"embeddings": [[1, 2], [3, 4]]}, {"embeddings": [[1, 2]]}, {"embeddings": []}, 404)
    model = llm.OllamaEmbedder("embeddinggemma")
    assert model.embed(["a", "b"]) == [[1, 2], [3, 4]]
    model.embed(["a"], query=True)
    assert sent[0].full_url == "http://127.0.0.1:11434/api/embed"
    assert json.loads(sent[0].data)["input"] == ["title: none | text: a", "title: none | text: b"]
    assert json.loads(sent[1].data)["input"] == ["task: search result | query: a"]
    for _ in range(2):  # too few vectors, and no such model
        with pytest.raises(LLMError):
            model.embed(["a"])


def test_gemini(monkeypatch):
    sent = fake_server(monkeypatch, *[{"embeddings": [{"values": [1, 2]}]}] * 2)
    llm.GeminiEmbedder("gemini-embedding-2", "SECRET").embed(["a"])
    llm.GeminiEmbedder("gemini-embedding-001", "SECRET").embed(["a"], query=True)
    assert sent[0].full_url.endswith("/v1beta/models/gemini-embedding-2:batchEmbedContents")
    assert sent[0].get_header("X-goog-api-key") == "SECRET"
    first, second = (json.loads(request.data)["requests"][0] for request in sent)
    assert first == {"model": "models/gemini-embedding-2", "outputDimensionality": 768,
                     "content": {"parts": [{"text": "title: none | text: a"}]}}
    assert second["taskType"] == "RETRIEVAL_QUERY" and second["content"]["parts"] == [{"text": "a"}]


def test_openai(monkeypatch):
    data = [{"index": 1, "embedding": [3, 4]}, {"index": 0, "embedding": [1, 2]}]
    sent = fake_server(monkeypatch, {"data": data})
    assert llm.OpenAIEmbedder("m", "SECRET", "http://localhost:1/v1").embed(["a", "b"]) == [[1, 2], [3, 4]]
    assert sent[0].full_url == "http://localhost:1/v1/embeddings"
    assert sent[0].get_header("Authorization") == "Bearer SECRET"
    assert json.loads(sent[0].data) == {"model": "m", "input": ["a", "b"]}


def test_cohere(monkeypatch, settings):
    good = {"embeddings": {"float": [[1, 2]]}}
    sent = fake_server(monkeypatch, good, good, {"embeddings": [[1, 2]]})
    cohere = replace(settings, embedding_provider="cohere", embedding_model="embed-v5.0-fast")
    with pytest.raises(LLMError, match="No API key"):
        llm.build_embedder(cohere)
    model = llm.build_embedder(replace(cohere, embedding_key="SECRET"))
    assert model.embed(["a"]) == [[1, 2]]
    llm.CohereEmbedder("embed-multilingual-v3.0", "SECRET").embed(["a"], query=True)
    assert sent[0].full_url == "https://api.cohere.com/v2/embed"
    assert sent[0].get_header("Authorization") == "Bearer SECRET"
    asked = {"texts": ["a"], "embedding_types": ["float"]}
    assert json.loads(sent[0].data) == asked | {
        "model": "embed-v5.0-fast", "input_type": "search_document", "output_dimension": 1024}
    assert json.loads(sent[1].data) == asked | {"model": "embed-multilingual-v3.0", "input_type": "search_query"}
    with pytest.raises(LLMError, match="Unexpected reply"):
        model.embed(["a"])


def test_which_model(settings):
    hosted = replace(settings, embedding_provider="openai", embedding_model="m")
    with pytest.raises(LLMError, match="No API key"):
        llm.build_embedder(hosted)
    with pytest.raises(LLMError, match="no embedding models"):
        llm.build_embedder(replace(settings, embedding_provider="anthropic"))
    inside = llm.build_embedder(replace(hosted, gateway="http://control:8100/llm", gateway_secret="hush"))
    assert inside._url == "http://control:8100/llm/embedding/embeddings" and inside._key == "hush"


def test_settings_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("SEARCH_MONKEY_HOME", str(tmp_path))
    assert load_settings().search == "words"
    monkeypatch.setenv("SEARCH_MONKEY_SEARCH", "meaning")
    monkeypatch.setenv("SEARCH_MONKEY_EMBEDDING_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    found = load_settings()
    assert found.index_path == f"{LANCEDB}{tmp_path / 'data' / 'lancedb'}"
    assert (found.search, found.embedding_model, found.embedding_key) == ("meaning", "gemini-embedding-2", "k")
    monkeypatch.setenv("SEARCH_MONKEY_CHUNKS", "pages")
    assert load_settings().chunks == "pages"
    monkeypatch.setenv("SEARCH_MONKEY_SEARCH", "guess")
    with pytest.raises(ValueError, match="words, meaning"):
        load_settings()


# --- the second model, that re-sorts

class Reranker:
    def __init__(self, order=(), broken=False):
        self.asked, self.order, self.broken = [], order, broken

    def best(self, query, texts, limit):
        self.asked.append((query, texts, limit))
        if self.broken:
            raise LLMError("away")
        return sorted(range(len(texts)), key=lambda place: self.order.index(texts[place][-1]))[:limit]


def test_re_sorting(conn, ours, embedder, capsys):
    add(conn, "leave.pdf", "a", *(f"Holiday rules, part {name}" for name in "ABCDE"))
    assert not meaning.prepare(conn, ours, embedder)
    plain, _ = meaning.Search(ours).pages(conn, "holiday", None, 2)
    assert [row["page"] for row in plain] == [1, 2]
    sorter = Reranker("EDCBA")
    rows, waiting = meaning.Search(ours, reranker=sorter).pages(conn, "holiday", None, 2)
    # It chose from more pages than were asked for, with the title and the text of each.
    assert [row["page"] for row in rows] == [5, 4] and rows[0]["snippet"].endswith("E") and not waiting
    query, texts, limit = sorter.asked[0]
    assert (query, len(texts), limit) == ("holiday", 5, 2) and texts[0] == "leave.pdf\n\nHoliday rules, part A"

    # Without it, there are still results. It is not asked again for this question.
    away = Reranker(broken=True)
    search = meaning.Search(ours, reranker=away)
    for _ in range(2):
        assert search.pages(conn, "holiday", None, 2)[0] == plain
    assert len(away.asked) == 1 and "not re-sorted: away" in capsys.readouterr().err


def test_the_reranker_sees_only_what_the_person_may(conn, ours, embedder):
    add(conn, "law/a.pdf", "a", "holiday secret X")
    add(conn, "hr/b.pdf", "b", "holiday Y")
    add(conn, "hr/c.pdf", "c", "holiday Z")
    assert not meaning.prepare(conn, ours, embedder)
    sorter = Reranker("XZY")
    meaning.Search(ours, reranker=sorter).pages(store.snapshot(ours.index_path, {"hr"}), "holiday", None, 5)
    assert len(sorter.asked[0][1]) == 2 and "secret" not in str(sorter.asked)


def test_asking_a_reranker(monkeypatch):
    sent, replies = [], []

    def urlopen(request, timeout, context):
        sent.append(request)
        return io.BytesIO(json.dumps(replies.pop(0)).encode())

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    replies += [{"results": [{"index": 0, "relevance_score": 0.2}, {"index": 2, "relevance_score": 0.9}]}]
    model = llm.Reranker("m", "SECRET", "http://x/rerank")
    assert model.best("q", ["a", "b", "c"], 2) == [2, 0]
    assert json.loads(sent[0].data) == {"model": "m", "query": "q", "documents": ["a", "b", "c"], "top_n": 2}
    assert sent[0].get_header("Authorization") == "Bearer SECRET"
    for wrong in ({}, [], {"results": []}, {"results": [{"index": 3, "relevance_score": 1}]},
                  {"results": [{"index": -1, "relevance_score": 1}]}, {"results": [{"index": 0}]}):
        replies.append(wrong)
        with pytest.raises(LLMError, match="Unexpected reply"):
            model.best("q", ["a", "b", "c"], 2)

    # One that is too slow is not asked the same again, and one that cannot be reached is.
    for problem, times in ((TimeoutError("timed out"), 1), (ConnectionRefusedError("no"), 2)):
        tried = []

        def fails(request, timeout, context):
            tried.append(timeout)
            raise problem

        monkeypatch.setattr(llm.urllib.request, "urlopen", fails)
        with pytest.raises(LLMError, match="cannot be reached"):
            llm.Reranker("m", "", "http://x/rerank", sleep=lambda s: None, report=lambda text: None).best("q", ["a", "b"], 1)
        assert tried == [60] * times


def test_which_reranker(settings):
    assert llm.build_reranker(settings) is None
    cohere = replace(settings, rerank_provider="cohere", rerank_model="m")
    with pytest.raises(LLMError, match="No API key"):
        llm.build_reranker(cohere)
    assert llm.build_reranker(replace(cohere, rerank_key="k"))._url == "https://api.cohere.com/v2/rerank"
    own = replace(settings, rerank_provider="openai", rerank_model="m")
    with pytest.raises(LLMError, match="address"):
        llm.build_reranker(own)
    assert llm.build_reranker(replace(own, rerank_url="http://gpu.lan/v1/"))._url == "http://gpu.lan/v1/rerank"
    inside = llm.build_reranker(replace(cohere, gateway="http://control:8100/llm", gateway_secret="hush"))
    assert inside._url == "http://control:8100/llm/rerank/v2/rerank" and inside._key == "hush"


def test_the_reranker_in_the_settings(monkeypatch, tmp_path):
    (tmp_path / "pdfs").mkdir()
    file = tmp_path / "agent.yaml"

    def told(rerank):
        file.write_text("name: A\ndatasources: [{name: a, path: pdfs}]\nagent_workspace: w\n"
                        f"search: {{by: meaning, rerank: {rerank}}}\n")
        return load_agent(file).settings

    monkeypatch.setenv("COHERE_API_KEY", "k")
    found = told("{provider: cohere}")
    assert (found.rerank_provider, found.rerank_model, found.rerank_key) == ("cohere", "rerank-v5.0-fast", "k")
    assert told("{provider: openai, model: bge, base_url: http://gpu.lan/v1}").rerank_url == "http://gpu.lan/v1"
    assert told("null").rerank_provider == ""
    for wrong in ("{provider: ollama}", "{model: m}", "{provider: openai, model: m}",
                  "{provider: openai, base_url: http://x}", "{by: x}"):
        with pytest.raises(ConfigError):
            told(wrong)
    monkeypatch.setenv("SEARCH_MONKEY_HOME", str(tmp_path))
    monkeypatch.setenv("SEARCH_MONKEY_RERANK_PROVIDER", "cohere")
    assert load_settings().rerank_model == "rerank-v5.0-fast"


def test_drafting_and_scoring_search_as_the_agent_does(conn, ours, embedder):
    add(conn, "handbook.pdf", "a", "Annual leave is 23 days.", "Every company car is a hybrid.")
    add(conn, "teeth.pdf", "b", "Dental care is paid in full.")
    meaning.prepare(conn, ours, embedder)
    by_meaning = meaning.Search(ours)
    writer = drafts.Writer(conn, None, random.Random(1), by_meaning=by_meaning)
    assert [(p.path, p.page) for p in writer._nearest("Which vehicle do people get?", 1)] == [("handbook.pdf", 2)]
    assert [p.path for p in writer._nearest("Which vehicle do people get?", 1, other_than="handbook.pdf")] == ["teeth.pdf"]

    recorded = [{"sources": [{"path": "handbook.pdf", "pages": [1]}],
                 "steps": [{"name": "search", "args": {"query": "vacation"}, "found": []}]}]
    assert search_score.score(search_score.again(conn, recorded, by_meaning))["first"] == 1


def test_tuning_can_choose_another_size_of_piece(conn, ours, embedder):
    add(conn, "a.pdf", "1", "Staff may work from home.")
    smaller = replace(ours, finding=Finding(size=600))
    assert meaning.model_id(smaller) != meaning.model_id(ours)
    meaning.prepare(conn, ours, embedder)
    meaning.prepare(conn, smaller, embedder, beside=ours, drop=False)
    assert meaning._Vectors(ours).seen() and meaning._Vectors(smaller).seen()  # both, while they are compared
    assert meaning.learned(conn, smaller)["chunks"] == "passages"


def test_both_kinds_of_search_at_once(conn, ours, embedder, tmp_path):
    both = replace(ours, search="both", index_path=str(tmp_path / "index"))
    words = store.connect(both.index_path)
    add(words, "a.pdf", "1", "Staff may work from home.", "Invoice 4471 is overdue.")
    meaning.prepare(words, both, embedder)
    found, waiting = meaning.Search(both).pages(words, "invoice 4471", None, 5)
    assert found[0]["page"] == 2 and not waiting
    said = tools.run_tool(words, "search", {"query": "4471", "exact": True}, by_meaning=meaning.Search(both))
    assert said.found == ((1, 2),)
    words.close()


def test_search_by_words_can_be_re_sorted(ours, tmp_path):
    class Last:
        def best(self, query, texts, limit):
            return list(range(len(texts)))[::-1][:limit]

    sorting = replace(ours, search="words", index_path=str(tmp_path / "index"), rerank_provider="cohere")
    conn = store.connect(sorting.index_path)
    add(conn, "a.pdf", "1", "leave leave leave", "leave and other things that make this page longer")
    found, _ = meaning.Search(sorting, reranker=Last()).pages(conn, "leave", None, 1)
    assert [row["page"] for row in found] == [2]
    conn.close()


def test_which_documents_have_yet_to_be_learned(conn, ours, embedder):
    add(conn, "docs/a.pdf", "a", "one")
    assert meaning.unlearned(conn, ours) == {"docs/a.pdf"}
    meaning.prepare(conn, ours, embedder)
    assert meaning.unlearned(conn, ours) == set()
