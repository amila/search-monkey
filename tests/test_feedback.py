"""Saying whether an answer was right: who may, what those who run the agent see, and what becomes of it."""

import json

from search_monkey.llm import Reply
from test_notes import make  # noqa: F401 (fixture)
from test_serve import bearer, call, make_shared_agent, model, serve, ANA, PROXY  # noqa: F401 (fixtures)
from test_suggestions import Suggester, asked, one

WRONG = {"right": False, "text": "It is 30 days.", "at": "2026-01-02T00:00:00"}


def test_a_wrong_answer_leads_to_a_suggestion_at_once_and_once(make):  # noqa: F811
    llm = Suggester(one("PTO means annual leave."))
    notes = make(llm)
    notes._history.add_questions([asked(1, "How much PTO?", queries=(("leave", True),), answer="23 days")])
    notes._history.mark("q1", "feedback", WRONG)
    notes.suggestions.rated("q1")
    notes.suggestions.look(llm)
    assert "It answered: 23 days\nThe person who asked marked this as wrong, and says: It is 30 days." in llm.seen[0]
    assert "Annual leave is 23" in llm.seen[0]
    found = notes.state()["suggestions"][0]
    assert found["wrong"] and found["asked"] == "q1" and notes.asked._settings.notes == ()
    notes.suggestions.look(llm)
    assert len(llm.seen) == 1


def test_one_without_a_page_counts_only_if_its_datasource_is_clear(make):  # noqa: F811
    llm = Suggester(one("PTO means annual leave."))
    notes = make(llm)
    notes._history.add_questions([asked(1, not_found=True, citations=[], answer="Not found")])
    notes._history.mark("q1", "feedback", WRONG)
    notes.suggestions.rated("q1")
    notes.suggestions.look(llm)  # two datasources, so it cannot tell
    assert not llm.seen and not notes.suggestions._kept["rated"]


def test_only_the_asker_rates_and_managers_see_it(tmp_path, model, serve):  # noqa: F811
    _, url = serve(make_shared_agent(tmp_path, model))
    ana, kim = bearer(ANA), bearer(PROXY, **{"X-User": "kim", "X-Groups": "Everyone"})
    status, answer = call(url + "/api/ask", {"question": "How much leave?"}, kim)
    address = f"{url}/api/questions/{answer['id']}"
    assert call(address + "/feedback", {"right": False}, ana)[0] == 404  # not theirs, though they see it
    assert call(address + "/feedback", {"right": "no"}, kim)[0] == 400
    assert call(address + "/feedback", {"right": False, "text": "x" * 2001}, kim)[0] == 400
    status, record = call(address + "/feedback", {"right": False, "text": " 30  days "}, kim)
    assert status == 200 and record["feedback"]["text"] == "30 days"
    listed = call(url + "/api/questions?wrong=true", headers=ana)[1]
    assert [q["id"] for q in listed["questions"]] == [answer["id"]] and listed["total"] == 1
    assert call(url + "/api/agent", headers=ana)[1]["marked_wrong"] == 1
    assert "marked_wrong" not in call(url + "/api/agent", headers=kim)[1]
    assert call(address + "/done", {}, kim)[0] == 403 and call(address + "/done", {}, ana)[0] == 200
    assert call(url + "/api/agent", headers=ana)[1]["marked_wrong"] == 0
    assert call(address + "/feedback", {"right": True, "text": "ignored"}, kim)[1]["feedback"]["text"] == ""
    assert call(url + "/api/questions?wrong=true", headers=ana)[1]["total"] == 0
