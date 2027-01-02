import json
from dataclasses import replace

import pytest

from search_monkey import evaluate, store
from search_monkey.cli import main
from search_monkey.llm import LLMError, Reply, ToolCall


class ScriptedLLM:
    model = "scripted"

    def __init__(self, *replies):
        self.replies = list(replies)

    def chat(self, messages, tools=None, schema=None):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def say(text):
    return Reply(text, [], 100, 10)


def read(page):
    return Reply("", [ToolCall("read_pages", {"doc_id": 1, "start": page, "end": page})], 100, 10)


def verdict(correct):
    return say(json.dumps({"reason": "r", "correct": correct}))


def question(id, expected, pages, type="t"):
    sources = [{"path": "a.pdf", "pages": pages}] if pages else []
    return {"id": id, "question": id, "expected_answer": expected, "sources": sources, "type": type}


@pytest.fixture
def setup(conn, settings, tmp_path):
    store.replace_document(conn, store.Document("a.pdf", "1", "A"), ["capex 1,577", "other"])
    return conn, replace(settings, log_path=tmp_path / "log.jsonl"), tmp_path / "run"


@pytest.mark.parametrize(
    "expected, answer, present",
    [
        ("$1577.00", "It was $1,577 million.", True),
        ("$1577.00", "It was $1.577 billion.", True),
        ("$8.70", "$8.738 billion", True),
        ("0.01", "0.0142", True),
        ("65.4%", "about 65.4%", True),
        ("24.26", "25.1 [doc 1, p. 24]", False),
        ("$1577.00", "see [doc 1, p. 1577]", False),
        ("No, it fell by 3%.", "anything", None),
    ],
)
def test_number_present(expected, answer, present):
    assert evaluate.number_present(expected, answer) is present


def test_scores_each_outcome_separately(setup):
    conn, settings, out = setup
    llm = ScriptedLLM(
        read(1), say("1,577 [doc 1, p. 1]"), verdict(True),
        read(1), say("999 [doc 1, p. 1]"),  # wrong number: no judge needed
        read(2), say("Growth was strong [doc 1, p. 2]"), verdict(False),
        Reply("", [ToolCall("search", {"query": "zzz"})]), say("Not found."), say("Not found."),  # told to look further
    )
    questions = [
        question("q1", "$1577.00", [1]),
        question("q2", "$1577.00", [1]),
        question("q3", "It was weak.", [1]),
        question("q4", "Not found in the documents.", []),
    ]

    results = evaluate.run(conn, llm, settings, questions, out)
    summary = evaluate.summarise_results(results)

    assert [r["correct"] for r in results] == [True, False, False, True]
    assert summary["page_found"] == 0.667 and summary["answer_correct"] == 0.333
    assert summary["correct_refusals"] == 1.0 and summary["false_refusals"] == 0.0
    assert summary["causes"] == {
        "page read, answer wrong": 1,
        "right document, expected page not read": 1,
    }
    assert "answer correct    33% of 3" in evaluate.format_summary(summary)
    assert llm.replies == []


def test_answers_without_known_pages(setup):
    conn, settings, out = setup
    llm = ScriptedLLM(
        read(1), say("Up [doc 1, p. 1]"), verdict(True), read(1), say("Up [doc 1, p. 1]"), verdict(False)
    )
    questions = [question(q, "Up.", []) | {"answerable": True} for q in ("q1", "q2")]

    results = evaluate.run(conn, llm, settings, questions, out)
    summary = evaluate.summarise_results(results)

    assert [r["cause"] for r in results] == [None, "answer wrong"]
    assert (summary["answerable"], summary["answer_correct"], summary["page_found"]) == (2, 0.5, None)


def test_resume_keeps_scores_and_retries_errors(setup):
    conn, settings, out = setup
    questions = [question("q1", "x", [1]), question("q2", "x", [1])]
    first = ScriptedLLM(read(1), say("x [doc 1, p. 1]"), verdict(True), LLMError("down"))
    evaluate.run(conn, first, settings, questions, out)

    second = ScriptedLLM(read(1), say("x [doc 1, p. 1]"), verdict(True))
    results = evaluate.run(conn, second, settings, questions, out)

    assert [r["correct"] for r in results] == [True, True]
    assert len((out / "results.jsonl").read_text().splitlines()) == 2


def test_sample_is_repeatable_and_mixes_types():
    questions = [question(f"{t}{n}", "x", [1], type=t) for t in "abc" for n in range(5)]

    chosen = evaluate.sample(questions, 6)

    assert chosen == evaluate.sample(list(reversed(questions)), 6)
    assert sorted(q["type"] for q in chosen) == ["a", "a", "b", "b", "c", "c"]


def test_cli_eval_leaves_the_questions_file_alone(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SEARCH_MONKEY_HOME", str(tmp_path))
    conn = store.connect(str(tmp_path / "data" / "index"))
    store.replace_document(conn, store.Document("a.pdf", "1", "A"), ["text"])
    conn.close()
    path = tmp_path / "eval" / "questions.jsonl"
    path.parent.mkdir()
    original = json.dumps(question("q1", "Not found in the documents.", [])) + "\n"
    path.write_text(original)
    replies = [Reply("", [ToolCall("search", {"query": "zzz"})]), say("Not found."), say("Not found.")]
    monkeypatch.setattr("search_monkey.cli.build_llm", lambda settings: ScriptedLLM(*replies))

    assert main(["eval", "--no-mlflow"]) == 0
    assert "correct refusals  100% of 1" in capsys.readouterr().out
    assert path.read_text() == original
