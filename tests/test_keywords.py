from dataclasses import replace

from test_agent import ScriptedLLM, call, say

from search_monkey import agent, keywords, store


def test_query_joins_meaningful_words_from_question_and_terms():
    query = keywords.any_word_query("What is the capex?", ["Capital Spending", "capital"])
    assert query == '"capex" OR "capital" OR "spending"'


def test_unusable_reply_gives_no_terms():
    assert keywords.generate(ScriptedLLM(say("not json")), "q")[0] == []
    assert keywords.generate(ScriptedLLM(say('{"terms": ["a b", 3, " "]}')), "q")[0] == ["a b"]


def test_search_adds_related_pages_once_per_document(conn, settings, tmp_path):
    store.replace_document(
        conn,
        store.Document("a.pdf", "1", "A"),
        ["Capital spending was 5.", "Capex is discussed."],
    )
    settings = replace(settings, log_path=tmp_path / "log.jsonl", keywords=True)
    llm = ScriptedLLM(
        call("search", query="capex", doc_id=1),
        say('{"terms": ["capital spending"]}'),
        call("search", query="capex", doc_id=1),
        say("Not found"),
        say("Not found"),  # asked again, as it read nothing
    )

    answer = agent.ask(conn, llm, "How much capex?", settings)

    first, second = [m["content"] for m in llm.requests[-1]["messages"] if m["role"] == "tool"]
    assert "Other pages" in first and "doc 1, p. 1 (A)" in first
    assert first.count("doc 1, p. 2 (A)") == 1  # its own hit is not repeated
    assert "Other pages" not in second
    assert answer.keywords == ["capital spending"]
    assert answer.prompt_tokens == 500


def test_no_extra_call_when_off_or_without_a_document(conn, settings, tmp_path):
    store.replace_document(conn, store.Document("a.pdf", "1", "A"), ["Capital spending."])
    for enabled, args in ((False, {"doc_id": 1}), (True, {})):
        run = replace(settings, log_path=tmp_path / "log.jsonl", keywords=enabled)
        llm = ScriptedLLM(call("search", query="capex", **args), say("Not found"), say("Not found"))
        assert agent.ask(conn, llm, "How much capex?", run).keywords == []
        assert len(llm.requests) == 3
