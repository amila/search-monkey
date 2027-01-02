"""What an agent knows about its subject: who writes it, who gets it, and whether it helps."""

import json
import re
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from search_monkey import agent, store
from search_monkey.config import Settings
from search_monkey.llm import LLMError, Reply, ToolCall
from search_monkey.server.agent_config import AgentConfig
from search_monkey.server.checks import CheckConflict, Checks, ChecksFile
from search_monkey.server.history import History
from search_monkey.server.jobs import Questions
from search_monkey.server.notes import MAX_NOTE, MOST, Notes
from search_monkey.server.tuner import Tuner
from test_serve import bearer, call, make_shared_agent, model, serve, ANA, PROXY, SAM  # noqa: F401 (fixtures)

NEVER = lambda: False  # noqa: E731
QUIET = lambda *args: None  # noqa: E731


class Writer:
    """Writes the notes it is given, and answers rightly only if a note tells it the word to search for."""

    model = "fake"

    def __init__(self, **notes):
        self.notes, self.seen, self.down = notes, [], False

    def chat(self, messages, tools=None, schema=None):
        text = messages[1]["content"]
        if self.down:
            raise LLMError("the model is down")
        if schema and "notes" in schema["properties"]:
            self.seen.append(text)
            source = next(name for name in ("hr", "legal") if f"{name}/" in text)
            given = self.notes.get(source, [])
            return Reply(given if isinstance(given, str) else json.dumps({"notes": given}))
        if schema:
            expected, answer = re.search(r"Expected answer: (.*)\n\nAnswer to grade: (.*)", text, re.S).groups()
            return Reply(json.dumps({"reason": "", "correct": expected in answer}))
        self.seen.append(messages[0]["content"])
        if messages[-1]["role"] == "tool":
            return Reply("23 days [doc 1, p. 1]." if messages[-1]["name"] == "read_pages" else "Not found.")
        if "annual leave" in messages[0]["content"]:
            return Reply("", [ToolCall("read_pages", {"doc_id": 1, "start": 1, "end": 1})])
        return Reply("", [ToolCall("search", {"query": "holiday"})])


def note(text, doc_id=1, page=1):
    return {"text": text, "doc_id": doc_id, "page": page}


LEAVE = 'People say "holiday"; the handbook says "annual leave".'
LEASE = "The landlord is called the lessor."


@pytest.fixture
def make(tmp_path):
    made = []

    def build(llm, automatic=True, about="For staff in Ulm"):
        out = tmp_path / "out"
        sources = (("hr", tmp_path / "hr"), ("legal", tmp_path / "legal"))
        settings = Settings(tmp_path, out / "c.json", str(out / "index"), log_path=out / "q.jsonl", data_dir=out, sources=sources, about=about)
        conn = store.connect(settings.index_path)
        if not store.list_documents(conn):
            store.replace_document(conn, store.Document("hr/handbook.pdf", "1", "Handbook"), ["Annual leave is 23 days.", "Pay."])
            store.replace_document(conn, store.Document("legal/lease.pdf", "2", "Lease"), ["The lessor may end it."])
        conn.close()
        config = AgentConfig(tmp_path / "agent.yaml", "a", "", out, settings)
        config.checks_path.write_text("questions:\n" + "".join(
            f"  - {{question: 'How much holiday in year {n}?', expected: 23 days}}\n" for n in range(20)))
        history = History(config.history_path)
        checks = Checks(config, llm, ChecksFile(config.checks_path), history, NEVER)
        questions = Questions(settings, llm, history)
        tuner = Tuner(settings, history, checks, questions, True, NEVER)
        made.append((Notes(settings, history, checks, questions, tuner, True, automatic), checks))
        made[-1][0].asked = questions
        return made[-1][0]

    yield build
    for notes, checks in made:
        notes.stop()
        checks.stop()


def texts(notes):
    return [(n["source"], n["text"]) for n in notes.state()["notes"]]


def test_each_datasource_is_written_by_itself_and_only_when_it_changed(make, tmp_path):
    llm = Writer(hr=[note(LEAVE)], legal=[note(LEASE, 2)])
    notes = make(llm)
    assert notes.learn(llm, NEVER, QUIET) is None
    assert texts(notes) == [("hr", LEAVE), ("legal", LEASE)]
    hr, legal = llm.seen
    assert "Annual leave is 23" in hr and "For staff in Ulm" in hr and "lessor" not in hr and "legal/" not in hr
    assert "lessor" in legal and "handbook" not in legal and "Annual" not in legal
    notes.learn(llm, NEVER, QUIET)
    assert len(llm.seen) == 2

    conn = store.connect(notes._settings.index_path)
    store.replace_document(conn, store.Document("legal/lease.pdf", "3", "Lease"), ["The owner may end it."])
    conn.close()
    llm.notes["legal"] = []
    notes.learn(llm, NEVER, QUIET)
    assert len(llm.seen) == 3 and texts(notes) == [("hr", LEAVE)]
    # Another purpose is a reason to write them again too.
    assert make(llm, about="For managers").learn(llm, NEVER, QUIET) is None and len(llm.seen) == 5


def test_only_notes_that_a_page_shows_are_kept(make):
    many = [note(f"Term {n} stands for something.") for n in range(MOST + 5)]
    llm = Writer(hr=[note("From nowhere", 9), note("Not shown", 1, 7), note("x" * (MAX_NOTE + 1)), note(" "), {"text": 3},
                     note(LEAVE), note(LEAVE.upper()), note("About the lease", 2), *many])
    notes = make(llm)
    notes.learn(llm, NEVER, QUIET)
    found = [text for source, text in texts(notes) if source == "hr"]
    assert found[0] == LEAVE and found[1].startswith("Term 0") and len(found) == MOST


def test_a_model_that_is_down_is_asked_again_and_a_useless_reply_is_not(make):
    llm = Writer(hr=[note(LEAVE)], legal="no JSON")
    llm.down = True
    notes = make(llm)
    assert "the model is down" in notes.learn(llm, NEVER, QUIET)
    llm.down = False
    assert notes.learn(llm, NEVER, QUIET) is None and texts(notes) == [("hr", LEAVE)]
    assert "no usable notes" in notes.state()["written"]["legal"]["error"]
    asked = len(llm.seen)
    notes.learn(llm, NEVER, QUIET)
    assert len(llm.seen) == asked
    assert make(llm, automatic=False).learn(llm, NEVER, QUIET) is None and len(llm.seen) == asked


def test_what_people_decide_outlives_new_notes_and_a_restart(make):
    llm = Writer(hr=[note(LEAVE), note("Ulm is the head office.")], legal=[note(LEASE, 2)])
    notes = make(llm)
    notes.learn(llm, NEVER, QUIET)
    by_text = {n["text"]: n["id"] for n in notes.state()["notes"]}
    assert notes.edit(by_text[LEAVE], "Holiday is  called annual leave.", "ana") and notes.delete(by_text["Ulm is the head office."])
    notes.add("hr", "The boss is Kim.", "ana")
    for wrong in (("hr", " "), ("hr", "x" * (MAX_NOTE + 1)), ("other", "A note"), ("hr", "the boss is KIM")):
        with pytest.raises(ValueError):
            notes.add(*wrong)
    assert not notes.edit("none", "A note") and not notes.delete("none")

    again = make(llm, about="Something else")  # so that all are written again, with the same reply
    again.learn(llm, NEVER, QUIET)
    assert sorted(texts(again)) == [("hr", "Holiday is called annual leave."), ("hr", "The boss is Kim."), ("legal", LEASE)]
    assert "Notes that people deleted:\n" in llm.seen[-2] and "- Ulm is the head office." in llm.seen[-2]
    assert "Kim" not in llm.seen[-1]  # that of the other datasource
    kept = {n["text"]: n for n in again.state()["notes"]}
    assert kept["Holiday is called annual leave."]["who"] == "ana" and kept["Holiday is called annual leave."]["place"] == "p. 1"


def test_the_model_gets_the_notes_of_what_the_person_may_ask_about(make):
    llm = Writer(hr=[note(LEAVE)], legal=[note(LEASE, 2)])
    notes = make(llm)
    notes.learn(llm, NEVER, QUIET)

    def prompt(allowed):
        principal = SimpleNamespace(id="x", manage=False, datasources=frozenset(allowed) if allowed else None,
                                    may_see=lambda *_: True, identity=None)
        llm.seen.clear()
        job = notes.asked.submit("Holiday?", "rest", principal)
        assert job.finished.wait(10) and job.status == "done", job.error
        return llm.seen[0]

    assert LEAVE in prompt(["hr"]) and LEASE not in prompt(["hr"])
    assert LEASE in prompt(["legal"]) and LEAVE not in prompt(["legal"])
    assert LEASE in prompt(None) and LEAVE in prompt(None) and "For staff in Ulm" in prompt(None)
    notes.switch(False)
    assert LEAVE not in prompt(None) and "For staff in Ulm" in prompt(None)


def test_notes_take_only_their_share_of_the_context(settings):
    many = replace(settings, num_ctx=4096, notes=tuple(("hr", f"{n} " + "x" * 298) for n in range(9)))
    text = agent.subject(many)
    assert "- 3 x" in text and "- 4 x" not in text
    assert agent.subject(settings) == ""


def finish(notes):
    deadline = time.monotonic() + 30
    while notes.state()["testing"]:
        assert time.monotonic() < deadline, "took too long"
        time.sleep(0.02)
    return notes.state()


def test_notes_stay_on_only_if_they_help(make):
    llm = Writer(hr=[note(LEAVE)], legal=[])
    notes = make(llm)
    with pytest.raises(CheckConflict, match="no notes"):
        notes.test()
    notes.learn(llm, NEVER, QUIET)
    notes.test()
    with pytest.raises(CheckConflict, match="already"):
        notes.test()
    state = finish(notes)
    assert (state["test"]["without"], state["test"]["with"], state["on"]) == (0, 20, True)
    log = notes.steps.read()["entries"]
    assert [e["text"] for e in log if e["tone"] == "step"] == [f"Asking the test questions {how} the notes and skills" for how in ("without", "with")]
    asked = [e for e in log if "question" in e]
    assert len(asked) == 40 and asked[0]["text"] == "Question 1 of 20: wrong" and asked[-1]["text"] == "Question 20 of 20: right, was wrong"
    assert log[-2]["text"].startswith("0 → 20 of 20 right") and "so the monkey uses them" in log[-1]["text"]
    assert make(llm).steps.read()["entries"] == log  # after a restart too
    compared = notes._checks.compare_runs(state["test"]["before"], state["test"]["after"])
    assert {"name": "notes", "before": None, "after": LEAVE} in compared["setup"]["settings"]

    # One that says nothing useful is no better than none.
    notes.edit(notes.state()["notes"][0]["id"], "The handbook is a book.")
    notes.test()
    state = finish(notes)
    assert (state["test"]["without"], state["test"]["with"], state["on"]) == (0, 0, False)
    log = notes.steps.read()["entries"]
    assert log[0]["tone"] == "step" and "does not use them" in log[-1]["text"]  # the log is of this test alone
    assert notes.asked._settings.notes == () and notes._checks.settings.notes == ()


def test_a_test_that_cannot_end_changes_nothing(make):
    llm = Writer(hr=[note(LEAVE)], legal=[])
    notes = make(llm)
    notes.learn(llm, NEVER, QUIET)
    llm.down = True
    notes.test()
    state = finish(notes)
    assert state["test"]["status"] == "failed" and "down" in state["test"]["error"] and state["on"]
    log = notes.steps.read()["entries"]
    assert "no answer: the model is down" in str(log) and "Nothing was changed." in log[-1]["text"]
    notes._checks.file.path.write_text("questions:\n  - {question: 'One?', expected: 'two'}\n")
    with pytest.raises(CheckConflict, match="at least 20"):
        notes.test()


def test_notes_over_http_are_for_those_who_manage_the_agent(tmp_path, model, serve):  # noqa: F811
    _, url = serve(make_shared_agent(tmp_path, model))
    ana, kim = bearer(ANA), bearer(PROXY, **{"X-User": "kim", "X-Groups": "Everyone"})
    for person in (kim, bearer(SAM)):
        assert call(url + "/api/notes", headers=person)[0] == 403
        assert call(url + "/api/notes", {"source": "docs", "text": "A note"}, person)[0] == 403
    status, state = call(url + "/api/notes", {"source": "legal", "text": "The lessor is the landlord."}, ana)
    assert status == 200 and state["notes"][0]["who"] == "ana" and state["on"] and not state["automatic"]
    assert state["about"] == "Knows the leave policy."
    for wrong in ({}, {"source": "docs"}, {"source": "none", "text": "A note"}, {"source": "docs", "text": ""}):
        assert call(url + "/api/notes", wrong, ana)[0] == 400
    assert call(url + "/api/notes/test", {}, ana)[0] == 409
    assert call(url + "/api/notes/test/log", headers=ana)[1]["entries"] == []
    assert call(url + "/api/notes/test/log", headers=kim)[0] == 403
    call(url + "/api/ask", {"question": "How much leave?"}, kim)
    assert "lessor" not in json.dumps(model.seen)
    call(url + "/api/ask", {"question": "How much leave?"}, bearer(SAM))
    assert "The lessor is the landlord." in json.dumps(model.seen)
