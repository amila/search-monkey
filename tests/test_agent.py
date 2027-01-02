import json
import json
from dataclasses import replace

import pytest

from conftest import LITTLE_FOUND
from search_monkey import keywords, agent, figures, store
from search_monkey.ingest import ingest, summarise
from search_monkey.llm import LLMError, Reply, ServiceError, ToolCall


class ScriptedLLM:
    """Returns the given replies in order and records what it was sent."""

    model = "scripted"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []
        self.related: list[str] = []

    def chat(self, messages, tools=None, schema=None):
        if schema == keywords.SCHEMA and messages[0]["content"] == keywords.RELATED_PROMPT:
            return Reply(json.dumps({"terms": self.related}))  # asked after a search that found little
        self.requests.append({"messages": [dict(m) for m in messages], "tools": tools})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def call(name, **args):
    return Reply("", [ToolCall(name, args)], 100, 10)


def say(text):
    return Reply(text, [], 100, 10)


@pytest.fixture
def setup(conn, settings, tmp_path):
    store.replace_document(
        conn, store.Document("policy.pdf", "1", "Policy"), ["Rate is $45.", "Page two."]
    )
    return conn, replace(settings, log_path=tmp_path / "log.jsonl")


def test_answer_with_valid_citation(setup):
    conn, settings = setup
    llm = ScriptedLLM(call("read_pages", doc_id=1, start=1, end=1), say("$45 [doc 1, p. 1]."))

    answer = agent.ask(conn, llm, "What is the rate?", settings)

    assert answer.text == "$45 [Policy, p. 1]."
    assert [(c.doc_id, c.page, c.verified) for c in answer.citations] == [(1, 1, True)]
    assert answer.flags == [] and answer.pages_read == [(1, 1)]
    assert answer.prompt_tokens == 200
    assert "Policy" in llm.requests[0]["messages"][0]["content"]  # catalogue
    record = json.loads(settings.log_path.read_text())
    assert record["tool_calls"][0]["name"] == "read_pages" and record["model"] == "scripted"


def test_answer_names_cited_pages_read_from_pictures(setup):
    conn, settings = setup
    store.set_page(conn, 1, 1, figures.with_reading("Rate is $45.", "Share: 26%"))

    def answer(page):
        llm = ScriptedLLM(call("read_pages", doc_id=1, start=1, end=2), say(f"26% [doc 1, p. {page}]."))
        return agent.ask(conn, llm, "What is the share?", settings).text

    assert "Note: Policy, p. 1 includes text read from a picture" in answer(1)
    assert answer(2) == "26% [Policy, p. 2]."

    # Named even when the model cites the page from a search result, without reading it.
    llm = ScriptedLLM(say("26% [doc 1, p. 1]."), say("26% [doc 1, p. 1]."))
    unread = agent.ask(conn, llm, "What is the share?", settings).text
    assert "(unverified)" in unread and "Note: Policy, p. 1 includes" in unread


def test_unread_citation_is_corrected_once(setup):
    conn, settings = setup
    llm = ScriptedLLM(
        say("$45 [doc 1, p. 1]"),
        call("read_pages", doc_id=1, start=1, end=1),
        say("$45 [doc 1, p. 1]"),
    )

    answer = agent.ask(conn, llm, "rate?", settings)

    assert answer.flags == [] and answer.citations[0].verified
    assert "did not read" in llm.requests[1]["messages"][-1]["content"]


def test_bad_citation_is_flagged_after_one_retry(setup):
    conn, settings = setup
    llm = ScriptedLLM(say("$45 [doc 1, p. 2]"), say("$45 [doc 9, p. 2]"))

    answer = agent.ask(conn, llm, "rate?", settings)

    assert "unverified" in answer.text and len(answer.flags) == 1
    assert llm.replies == []


def test_not_found_needs_a_search_but_no_citation(setup):
    conn, settings = setup
    llm = ScriptedLLM(
        say("Not found. I searched everything."),
        call("search", query="Tesla"),
        say("**Not found** in the documents."),
    )

    answer = agent.ask(conn, llm, "Tesla revenue?", settings)

    assert answer.not_found and answer.flags == []


def test_not_found_is_sent_back_if_no_good_page_was_opened(setup):
    conn, settings = setup
    llm = ScriptedLLM(
        call("search", query="rate", doc_id=1),
        say("Not found what you looked for."),
        call("read_pages", doc_id=1, start=1, end=1),
        say("The rate is $45 [doc 1, p. 1]."),
    )
    answer = agent.ask(conn, llm, "Tell me about the rate", settings)
    assert not answer.not_found and answer.citations[0].verified and answer.flags == []
    assert llm.requests[2]["messages"][-1]["content"] == agent.GAVE_UP

    # Asked once. It may well be that nothing fits, which is no fault to flag.
    llm = ScriptedLLM(call("search", query="rate", doc_id=1), say("Not found."), say("Not found."))
    answer = agent.ask(conn, llm, "What is the bonus?", settings)
    assert answer.not_found and answer.flags == [] and llm.replies == []



def test_not_found_is_sent_back_after_too_few_searches(setup):
    conn, settings = setup
    searches = [call("search", query=words) for words in ("Tesla", "car maker", "electric vehicles")]
    llm = ScriptedLLM(searches[0], say("Not found."), *searches[1:], say("Not found."))
    answer = agent.ask(conn, llm, "How did Tesla do?", settings)
    assert answer.not_found and llm.replies == []
    assert llm.requests[2]["messages"][-1]["content"] == agent.SEARCH_MORE
    assert [(one["said"][:22], one["bad"], one["matters"]) for one in answer.troubles] == [("It found no answer at ", False, False)]

    # Not after enough of them. The same search again is none.
    llm = ScriptedLLM(*searches, say("Not found."))
    assert agent.ask(conn, llm, "How did Tesla do?", settings).troubles == [] and llm.replies == []
    llm = ScriptedLLM(*searches[:1] * 3, say("Not found."), say("Not found."))
    assert agent.ask(conn, llm, "How did Tesla do?", settings).troubles and llm.replies == []


def test_an_empty_reply_is_no_reason_to_give_up(setup):
    conn, settings = setup
    empty = Reply("", why="MALFORMED_FUNCTION_CALL")
    llm = ScriptedLLM(empty, call("read_pages", doc_id=1, start=1, end=1), say("$45 [doc 1, p. 1]."))
    answer = agent.ask(conn, llm, "rate?", settings)
    assert answer.text == "$45 [Policy, p. 1]." and llm.requests[1]["messages"][-1]["content"] == agent.EMPTY
    assert answer.troubles[0]["detail"] == "MALFORMED_FUNCTION_CALL" and answer.troubles[0]["bad"]
    with pytest.raises(ServiceError, match="sent no answer"):
        agent.ask(conn, ScriptedLLM(empty, empty, empty), "rate?", settings)


def test_says_what_made_an_answer_worse(setup):
    conn, settings = setup
    llm = ScriptedLLM(call("read_pages", doc_id=1, start=9, end=9), Reply("$45 [doc 1, p. 1]", cut=True), Reply("$45", cut=True))
    answer = agent.ask(conn, llm, "rate?", replace(settings, max_tool_calls=1))
    assert [one["said"].split(",")[0] for one in answer.troubles if one["matters"]] == [
        "It used all of its 1 steps", "The answer became too long and was cut off"]
    steps = agent.steps(answer.tool_calls, {1: "policy.pdf"}, answer.troubles)
    assert steps[0]["why"] == "Document 1 has only 2 pages." and [s["name"] for s in steps] == ["read_pages", "trouble", "trouble"]


@pytest.mark.parametrize("search", ["words", "meaning"])
def test_told_what_to_do_with_a_broad_question(search):
    told = agent.system_prompt(search)
    assert "A broad question" in told and "answer only a part" in told


def test_tool_limit_forces_an_answer(setup):
    conn, settings = setup
    settings = replace(settings, max_tool_calls=2)
    llm = ScriptedLLM(
        call("search", query="rate"),
        call("search", query="allowance"),
        say("Not found; only two searches were possible."),
    )

    answer = agent.ask(conn, llm, "rate?", settings)

    assert answer.hit_limit and len(answer.tool_calls) == 2
    assert llm.requests[-1]["tools"] is None
    assert llm.requests[-1]["messages"][-1]["content"] == agent.LIMIT_MESSAGE


def test_model_failure_is_logged(setup):
    conn, settings = setup
    with pytest.raises(LLMError):
        agent.ask(conn, ScriptedLLM(LLMError("server down")), "rate?", settings)

    assert json.loads(settings.log_path.read_text())["error"] == "server down"


@pytest.mark.parametrize(
    "text, pages",
    [
        ("[doc 1, p. 1]", [1]),
        ("as shown (doc 1, p. 2).", [2]),
        ("(see Policy, p. 2)", []),
        ("[Policy, p. 1]", [1]),
        ("[policy.pdf, page 2]", [2]),
        ("[doc 1, pp. 1-2]", [1, 2]),
        ("[doc 1, p. 1, 2]", [1, 2]),
        ("[doc 1, p. 1; doc 1, p. 2]", [1, 2]),
        ("[see note] and [1]", []),
    ],
)
def test_citation_forms(setup, text, pages):
    conn, _ = setup
    documents = [dict(row) for row in store.list_documents(conn)]

    _, citations = agent.check_citations(text, documents, {(1, 1), (1, 2)})

    assert [c.page for c in citations] == pages
    assert all(c.verified for c in citations)


def test_old_tool_results_are_dropped_to_fit_context():
    messages = [
        {"role": "system", "content": "rules"},
        {"role": "tool", "name": "read_pages", "content": "a" * 30000},
        {"role": "tool", "name": "read_pages", "content": "b" * 3000},
    ]

    agent.fit_context(messages, num_ctx=10000)

    assert messages[0]["content"] == "rules"
    assert messages[1]["content"] == agent.ELIDED
    assert messages[2]["content"] == "b" * 3000


def test_long_reads_only_count_the_pages_returned(setup):
    from search_monkey import tools

    conn, _ = setup
    store.replace_document(conn, store.Document("long.pdf", "2", "Long"), ["x" * 600] * 3)

    result = tools.run_tool(
        conn, "read_pages", {"doc_id": 2, "start": 1, "end": 3}, max_read_chars=1000
    )

    assert result.pages_read == ((2, 1),) and "Stopped before p. 2" in result.text


def test_column_spacing_does_not_use_up_the_read_limit(setup):
    from search_monkey import tools

    conn, _ = setup
    table = "\n".join(f"Row {n}{' ' * 60}1,234" for n in range(10))
    store.replace_document(conn, store.Document("wide.pdf", "2", "Wide"), [table] * 3)

    result = tools.run_tool(
        conn, "read_pages", {"doc_id": 2, "start": 1, "end": 3}, max_read_chars=1000
    )

    assert len(result.text) > 1000 and result.pages_read == ((2, 1), (2, 2), (2, 3))
    assert " " * 60 in result.text


def test_summary_failure_leaves_the_document_indexed(conn, settings):
    (settings.pdf_dir / "a.pdf").write_text("x")
    ingest(conn, settings, lambda path: ["text"])

    failed = summarise(conn, settings, ScriptedLLM(say("not json")))

    assert "a.pdf" in failed and len(store.list_documents(conn)) == 1


def test_steps_say_what_was_found_and_when(setup):
    conn, settings = setup
    llm = ScriptedLLM(
        call("search", query="rate"), call("search", query="zebra"), call("read_pages", doc_id=[9], start=1, end=1),
        call("read_pages", doc_id="1", start=1, end=1), say("$45 [doc 1, p. 1]."),
    )
    answer = agent.ask(conn, llm, "What is the rate?", settings)
    steps = agent.steps(answer.tool_calls, {1: "policy.pdf"})
    assert steps[0]["found"][0][0] == "policy.pdf" and steps[1]["found"] == []
    assert [s["failed"] for s in steps] == [False, False, True, False]
    assert [s["path"] for s in steps] == [None, None, None, "policy.pdf"]
    assert all(s["at"] >= 0 for s in steps)
    assert agent.steps([{"name": "search", "args": {}}], {}) == [{"name": "search", "args": {}, "path": None}]


def test_a_follow_up_question_gets_the_conversation_but_must_read_again(setup):
    conn, settings = setup
    before = [("What is the rate?", "$45 [Policy, p. 1].")]
    llm = ScriptedLLM(say("$45 [Policy, p. 1]."), call("read_pages", doc_id=1, start=1, end=1), say("Still $45 [doc 1, p. 1]."))
    answer = agent.ask(conn, llm, "And now?", settings, earlier=before)

    sent = llm.requests[0]["messages"]
    assert [(m["role"], m["content"]) for m in sent[1:]] == [
        ("user", "What is the rate?"), ("assistant", "$45 [Policy, p. 1]."), ("user", "And now?")]
    assert "This is a conversation" in sent[0]["content"]
    # The page was read for the earlier answer, not for this one.
    assert "you did not read" in llm.requests[1]["messages"][-1]["content"]
    assert answer.text == "Still $45 [Policy, p. 1]." and not answer.flags and answer.question == "And now?"

    llm = ScriptedLLM(call("search", query="rate"), say("Not found."), say("Not found."))
    agent.ask(conn, llm, "What is the rate?", settings)
    assert "conversation" not in llm.requests[0]["messages"][0]["content"]


def test_only_what_fits_of_a_conversation_is_told_again():
    short = [(f"q{n}", f"a{n}") for n in range(9)]
    assert agent.recall(short, 32768) == short[-agent.EARLIER:]
    long = [("first", "x" * 1000), ("second", "y" * 1000), ("third", "z" * 900)]
    assert agent.recall(long, 4096) == long[-1:]  # room for 1,280 characters
    (question, text), = agent.recall([("q" * 4000, "z" * 9000)], 4096)
    assert len(question) + len(text) == 1280 and text
    assert agent.recall([], 4096) == []


def test_other_words_are_tried_once_when_no_page_has_them_all(conn, settings, monkeypatch):
    monkeypatch.setattr(agent, "LITTLE_FOUND", LITTLE_FOUND)
    store.replace_document(conn, store.Document("a.pdf", "1", "a"), ["Total revenue rose."])
    llm = ScriptedLLM(call("search", query="zzzz turnover"), call("search", query="yyyy turnover"), say("Not found."), say("Not found."))
    llm.related = ["revenue"]
    answer = agent.ask(conn, llm, "turnover?", settings)
    told = [m["content"] for m in llm.requests[-1]["messages"] if m["role"] == "tool"]
    assert "Pages that use related words (revenue)" in told[0] and "related words" not in told[1]
    assert answer.keywords == ["revenue"]


def test_an_answer_has_only_addresses_that_it_was_given(setup):
    conn, settings = setup
    store.replace_document(conn, store.Document("help.pdf", "2", "Help"), ["Call https://help.example/now."])
    text = "![x](https://other.example/?a=45) https://help.example/now or https://desk.example/ [doc 2, p. 1]."
    read = call("read_pages", doc_id=2, start=1, end=1)

    def answer(settings):
        return agent.ask(conn, ScriptedLLM(read, say(text)), "Who helps?", settings).text

    assert answer(settings) == "x https://help.example/now or (address left out) [Help, p. 1]."
    assert answer(replace(settings, instructions="Name https://desk.example/ too.")) == "x https://help.example/now or https://desk.example/ [Help, p. 1]."
