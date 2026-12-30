"""Notes that the agent suggests from questions: which questions count, and that nothing is used before a person approves."""

import json

import pytest

from search_monkey.llm import LLMError, Reply
from search_monkey.server.checks import CheckConflict
from search_monkey.server.suggestions import FEWEST, LOOK_BACK, MAX_NOTE, MOST_OPEN
from test_notes import LEAVE, make  # noqa: F401 (fixture)
from test_serve import bearer, call, make_shared_agent, model, serve, ANA, PROXY  # noqa: F401 (fixtures)


class Suggester:
    model = "fake"

    def __init__(self, *notes):
        self.notes, self.seen, self.down = list(notes), [], False

    def chat(self, messages, tools=None, schema=None):
        if self.down:
            raise LLMError("the model is down")
        self.seen.append(messages[1]["content"])
        return Reply(self.notes if isinstance(self.notes, str) else json.dumps({"notes": self.notes}))


def one(text=LEAVE, question=1):
    return {"text": text, "question": question}


def asked(number, question="How much holiday?", paths=("hr/handbook.pdf",), queries=(("holiday", False), ("leave", True)), **more):
    calls = [{"name": "search", "args": {"query": q}, "path": None, "at": 1, "failed": False,
              "found": [["hr/handbook.pdf", 1]] if hit else []} for q, hit in queries]
    return {"id": f"q{number}", "asked_at": f"2026-01-01T00:{number // 60:02}:{number % 60:02}", "question": question, "status": "done", "not_found": False,
            "citations": [{"path": path, "page": 1} for path in paths], "tool_calls": calls, "follows": None} | more


def ask(notes, *records):
    notes._history.add_questions(records)


def waiting(notes):
    return [(s["source"], s["text"]) for s in notes.state()["suggestions"]]


def test_only_questions_with_a_detour_are_looked_at_and_only_once(make):  # noqa: F811
    llm = Suggester(one())
    notes = make(llm)
    straight = (("leave", True),)
    ask(notes, asked(1), asked(2, queries=(("holiday", False),)), asked(3, queries=straight), asked(4, not_found=True, citations=[]),
        asked(5, paths=("hr/handbook.pdf", "legal/lease.pdf")), asked(6, status="failed", citations=[]))
    notes.suggestions.look(llm)
    assert not llm.seen  # two are not enough
    ask(notes, asked(7, "And for my team?", queries=straight, follows={"id": "q4", "question": "How many days off?"}))
    notes.suggestions.look(llm)
    assert len(llm.seen) == 1 and llm.seen[0].count("--- question") == 3 == FEWEST
    assert "Searched for: holiday (nothing found)\nSearched for: leave\n" in llm.seen[0] and "Annual leave is 23" in llm.seen[0]
    assert "Asked before that, without an answer: How much holiday?" in llm.seen[0] and "lessor" not in llm.seen[0]
    found = notes.state()["suggestions"][0]
    assert (found["text"], found["source"], found["question"], found["asked"], found["place"]) == (LEAVE, "hr", "How much holiday?", "q1", "p. 1")
    notes.suggestions.look(llm)
    again = make(llm)  # after a restart
    again.suggestions.look(llm)
    assert len(llm.seen) == 1 and waiting(again) == [("hr", LEAVE)]


def test_each_datasource_is_asked_about_by_itself(make):  # noqa: F811
    llm = Suggester(one("A note"))
    notes = make(llm)
    ask(notes, asked(1), asked(2), asked(3, "Can the landlord end it?", paths=("legal/lease.pdf",)))
    notes.suggestions.look(llm)
    hr, legal = llm.seen
    assert "landlord" not in hr and "lessor" not in hr and "holiday" not in legal.replace("Searched for: holiday", "") and "Annual" not in legal
    assert waiting(notes) == [("hr", "A note"), ("legal", "A note")]


def test_nothing_is_used_before_a_person_approves(make):  # noqa: F811
    llm = Suggester(one(), one("Bad one", 2), one("PTO is annual leave.", 3), one("x" * (MAX_NOTE + 1)), one("No such question", 9), one(LEAVE.upper()), {"text": 3})
    notes = make(llm)
    ask(notes, *(asked(n) for n in range(3)))
    notes.suggestions.look(llm)
    assert [text for _, text in waiting(notes)] == [LEAVE, "Bad one", "PTO is annual leave."]
    assert notes.asked._settings.notes == () and not notes.state()["notes"]

    first, bad, third = (s["id"] for s in notes.state()["suggestions"])
    notes.approve(first, None, "ana")
    notes.dismiss(bad)
    with pytest.raises(ValueError, match="empty"):
        notes.approve(third, " ", "kim")
    notes.approve(third, "PTO means annual leave.", "kim")
    for decide in (notes.dismiss, notes.approve):
        with pytest.raises(CheckConflict, match="already decided"):
            decide(first)
    kept = {n["text"]: n for n in notes.state()["notes"]}
    assert (kept[LEAVE]["who"], kept[LEAVE]["by"], kept[LEAVE]["place"], kept[LEAVE]["approved"]) == ("ana", "person", "p. 1", True) and kept["PTO means annual leave."]["who"] == "kim"
    assert ("hr", LEAVE) in notes.asked._settings.notes and not waiting(notes)

    # What was decided on does not come again, also not in the wording from before.
    ask(notes, *(asked(n) for n in range(10, 13)))
    notes.suggestions.look(llm)
    assert not waiting(notes) and "Notes that people turned down:\n- Bad one\n- PTO is annual leave." in llm.seen[-1] and f"- {LEAVE}" in llm.seen[-1]


def test_when_it_does_not_look(make):  # noqa: F811
    llm = Suggester(*(one(f"Note {n}") for n in range(MOST_OPEN + 5)))
    quiet = make(llm, automatic=False)
    ask(quiet, *(asked(n) for n in range(5)))
    quiet.suggestions.look(llm)
    notes = make(llm)
    notes.switch(False)
    notes.suggestions.look(llm)
    assert not llm.seen
    notes.switch(True)
    llm.down = True
    with pytest.raises(LLMError):
        notes.suggestions.look(llm)
    llm.down = False  # the same questions again, as they were not looked at
    notes.suggestions.look(llm)
    assert len(waiting(notes)) == MOST_OPEN and len(llm.seen) == 1
    ask(notes, *(asked(n) for n in range(10, 15)))
    notes.suggestions.look(llm)
    assert len(llm.seen) == 1  # those that wait come first


def test_a_useless_reply_and_a_document_that_is_gone(make):  # noqa: F811
    llm = Suggester()
    llm.notes = "no JSON"
    notes = make(llm)
    ask(notes, *(asked(n) for n in range(3)))
    notes.suggestions.look(llm)
    notes.suggestions.look(llm)
    assert len(llm.seen) == 1 and not waiting(notes)
    ask(notes, *(asked(n, paths=("hr/gone.pdf",)) for n in range(3, 6)))
    notes.suggestions.look(llm)
    assert len(llm.seen) == 1


def test_of_many_old_questions_only_the_last_are_looked_at(make):  # noqa: F811
    llm = Suggester(one())
    notes = make(llm)
    ask(notes, *(asked(n, f"Old {n}") for n in range(4)), *(asked(n, queries=(("leave", True),)) for n in range(4, 4 + LOOK_BACK)))
    notes.suggestions.look(llm)
    assert not llm.seen and notes.suggestions._kept["seen"] == 4 + LOOK_BACK


def test_only_managers_decide_over_http(tmp_path, model, serve):  # noqa: F811
    _, url = serve(make_shared_agent(tmp_path, model))
    ana, kim = bearer(ANA), bearer(PROXY, **{"X-User": "kim", "X-Groups": "Everyone"})
    assert call(url + "/api/notes/suggestions/x", {}, kim)[0] == 403 and call(url + "/api/notes/suggestions/x", {}, ana)[0] == 409
    assert call(url + "/api/notes/suggestions/x", {"text": 3}, ana)[0] == 400
    assert call(url + "/api/agent", headers=ana)[1]["suggested_notes"] == 0 and "suggested_notes" not in call(url + "/api/agent", headers=kim)[1]
