import json
from dataclasses import replace

import pytest

from search_monkey import agent, store
from search_monkey.ingest import ingest, load_from_markdown, summarise
from search_monkey.llm import LLMError, Reply, ToolCall


class ScriptedLLM:
    """Returns the given replies in order and records what it was sent."""

    model = "scripted"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def chat(self, messages, tools=None, schema=None):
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


def test_summaries_are_saved_and_survive_a_rebuild(conn, settings):
    (settings.pdf_dir / "a.pdf").write_text("x")
    ingest(conn, settings, lambda path: ["Annual report of Acme."])
    entry = {"title": "Acme report", "doc_type": "10-K", "doc_date": "2020", "summary": "About."}

    assert summarise(conn, settings, ScriptedLLM(say(json.dumps(entry)))) == {}
    assert summarise(conn, settings, ScriptedLLM()) == {}  # nothing left to do

    fresh = store.connect(settings.db_path)
    load_from_markdown(fresh, settings.markdown_dir)
    assert store.list_documents(fresh)[0]["title"] == "Acme report"
    assert store.list_documents(fresh)[0]["summary"] == "About."


def test_summary_failure_leaves_the_document_indexed(conn, settings):
    (settings.pdf_dir / "a.pdf").write_text("x")
    ingest(conn, settings, lambda path: ["text"])

    failed = summarise(conn, settings, ScriptedLLM(say("not json")))

    assert "a.pdf" in failed and len(store.list_documents(conn)) == 1
