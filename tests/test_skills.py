"""Skills: nothing is used before a person approves it, and only people who may use all it is from get it."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from search_monkey import agent
from search_monkey.agent import Skill
from search_monkey.llm import LLMError, Reply
from search_monkey.server.checks import CheckConflict
from search_monkey.server.skills import MAX_NAME, MOST_OPEN
from test_notes import NEVER, QUIET, Writer, finish, make, note, LEAVE  # noqa: F401 (fixture)
from test_serve import bearer, call, make_shared_agent, model, serve, ANA, PROXY  # noqa: F401 (fixtures)
from test_suggestions import asked

PART = {"name": "Work out leave for part-time staff", "when": "Someone who works part-time asks about leave.", "steps": "1. Find the full leave.\n2. Work out the share."}
WRONG = {"right": False, "text": "15, as they work three days.", "at": "2026-01-02T00:00:00"}
READ = [{"name": "read_pages", "args": {"doc_id": 1, "start": 1, "end": 2}, "path": "hr/handbook.pdf", "at": 1, "failed": False}]


class Drafter:
    model = "fake"

    def __init__(self, **skill):
        self.skill, self.seen, self.down = {"name": PART["name"], "when": PART["when"], "steps": ["1. Find the full leave.", " Work out  the share. "]} | skill, [], False

    def chat(self, messages, tools=None, schema=None):
        if self.down:
            raise LLMError("the model is down")
        self.seen.append(messages[1]["content"])
        return Reply(json.dumps(self.skill))


def add(notes, *records, feedback=None):
    notes._history.add_questions(records)
    for record in records if feedback else ():
        notes._history.mark(record["id"], "feedback", feedback)


def drafts(notes):
    return notes.state()["skill_drafts"]


def test_a_good_answer_becomes_a_skill_once_somebody_approves_it(make):  # noqa: F811
    llm = Drafter()
    notes = make(llm)
    add(notes, asked(1, "I work three days. How much leave?", answer="15 days", tool_calls=READ))
    notes.skills.suggested("q1", "priya")
    notes.skills.look(llm)
    notes.skills.look(llm)
    assert len(llm.seen) == 1 and "was right" in llm.seen[0] and "It answered: 15 days" in llm.seen[0]
    assert "Annual leave is 23" in llm.seen[0] and "lessor" not in llm.seen[0]
    draft = drafts(notes)[0]
    assert {key: draft[key] for key in PART} == PART and (draft["sources"], draft["who"], draft["wrong"], draft["place"]) == (["hr"], "priya", False, "p. 1")
    assert notes.asked._settings.skills == () and notes.waiting() == 1

    with pytest.raises(ValueError, match="steps are empty"):
        notes.skills.approve(draft["id"], PART | {"steps": " \n "}, "ana")
    with pytest.raises(ValueError, match="80 characters"):
        notes.skills.approve(draft["id"], PART | {"name": "x" * (MAX_NAME + 1)}, "ana")
    notes.skills.approve(draft["id"], PART | {"steps": "1. Look it up."}, "ana")
    for decide in (lambda: notes.skills.approve(draft["id"], PART), lambda: notes.skills.dismiss(draft["id"])):
        with pytest.raises(CheckConflict, match="already decided"):
            decide()
    kept = notes.state()["skills"][0]
    assert (kept["who"], kept["approved"], kept["steps"], kept["fits"]) == ("ana", True, "1. Look it up.", True)
    assert "question" not in kept and "answer" not in kept
    for user in (notes.asked._settings, notes._checks.settings, make(llm).asked._settings):  # the last is after a restart
        assert user.skills == (Skill(frozenset({"hr"}), PART["name"], PART["when"], "1. Look it up."),)


def test_a_wrong_answer_leads_to_a_draft_only_if_it_is_said_what_was_right(make):  # noqa: F811
    llm = Drafter()
    notes = make(llm)
    add(notes, asked(1, answer="25 days"), feedback=WRONG)
    add(notes, asked(2, answer="25 days"), feedback=WRONG | {"text": ""})
    notes.rated("q1")
    notes.rated("q2")
    notes.skills.look(llm)
    assert len(llm.seen) == 1 and "marked this answer as wrong" in llm.seen[0] and "It should have said: 15, as they" in llm.seen[0]
    assert drafts(notes)[0]["wrong"] and drafts(notes)[0]["correction"] == WRONG["text"]


def test_when_the_model_has_no_skill_to_give(make):  # noqa: F811
    llm = Drafter(name="", steps=[])
    notes = make(llm)
    add(notes, asked(1, answer="25 days"), feedback=WRONG)
    add(notes, asked(2, answer="25 days"))
    notes.rated("q1")
    notes.skills.suggested("q2")
    notes.skills.look(llm)
    assert [(one["asked"], one["name"]) for one in drafts(notes)] == [("q2", "")]  # somebody asked for it, so a person can write it


def test_a_skill_keeps_the_datasources_of_all_that_was_read(make):  # noqa: F811
    llm = Drafter()
    notes = make(llm)
    notes.skills.add({"name": "End a lease", "when": "Leases", "steps": "Look"}, ["legal"])
    add(notes, asked(1, "Who may end it?", paths=("legal/lease.pdf",), answer="The lessor"),
        asked(2, "And my leave?", answer="23", tool_calls=READ, follows={"id": "q1", "question": "Who may end it?"}),
        asked(3, answer="Something", citations=[], tool_calls=[]), asked(4, paths=("gone/a.pdf",), answer="Old"),
        asked(5, "Leave?", answer="23", tool_calls=READ))
    for number in range(1, 6):
        notes.skills.suggested(f"q{number}")
    notes.skills.look(llm)
    assert [(one["asked"], one["sources"]) for one in drafts(notes)] == [
        ("q1", ["legal"]), ("q2", ["hr", "legal"]), ("q3", ["hr", "legal"]), ("q5", ["hr"])]
    assert "Asked before that: Who may end it?" in llm.seen[1] and "lessor" in llm.seen[1]
    assert "End a lease" in llm.seen[0] and "End a lease" not in llm.seen[-1]  # the name of a skill is for those who may use it, too


def test_only_people_who_may_use_all_it_is_from_get_a_skill(make):  # noqa: F811
    llm = Writer()
    notes = make(llm)
    notes.skills.add(PART, ["hr"])
    notes.skills.add({"name": "Compare both", "when": "Differences", "steps": "Read both."}, ["legal", "hr"])

    def prompt(allowed):
        principal = SimpleNamespace(id="x", manage=False, datasources=frozenset(allowed) if allowed else None, may_see=lambda *_: True, identity=None)
        llm.seen.clear()
        job = notes.asked.submit("Holiday?", "rest", principal)
        assert job.finished.wait(10) and job.status == "done", job.error
        return llm.seen[0]

    assert PART["name"] in prompt(["hr"]) and "Compare both" not in prompt(["hr"])
    assert "Skills:" not in prompt(["legal"]) and PART["name"] not in prompt(["legal"])
    assert "Compare both" in prompt(["hr", "legal"]) and "Compare both" in prompt(None)
    notes.switch(False)
    assert "Skills:" not in prompt(None)


def test_what_people_change(make):  # noqa: F811
    notes = make(Drafter())
    for sources in ([], ["hr", "secret"]):
        with pytest.raises(ValueError, match="Choose which"):
            notes.skills.add(PART, sources)
    notes.skills.add(PART, ["hr"], "sam")
    with pytest.raises(ValueError, match="this name"):
        notes.skills.add(PART | {"name": PART["name"].upper()}, ["legal"])
    one = notes.state()["skills"][0]["id"]
    assert notes.skills.edit(one, PART | {"when": "Anyone part-time"}, "kim") and not notes.skills.edit("x", PART)
    assert notes.state()["skills"][0]["who"] == "kim" and notes.asked._settings.skills[0].when == "Anyone part-time"
    notes.skills._settings = replace(notes.skills._settings, sources=(("legal", None),))
    assert not notes.state()["skills"] and not notes.skills.delete(one)  # its datasource is gone
    notes.skills._settings = notes._settings
    assert notes.skills.delete(one) and not notes.skills.delete(one) and notes.asked._settings.skills == ()


def test_drafts_wait_while_the_model_is_down_and_while_there_are_many(make):  # noqa: F811
    llm = Drafter()
    notes = make(llm)
    count = MOST_OPEN + 2
    add(notes, *(asked(n, answer="23") for n in range(count)))
    for n in range(count):
        notes.skills.suggested(f"q{n}")
    llm.down = True
    with pytest.raises(LLMError):
        notes.skills.look(llm)
    llm.down = False
    notes.skills.look(llm)
    assert len(drafts(notes)) == MOST_OPEN
    notes.skills.dismiss(drafts(notes)[0]["id"])
    notes.skills.look(llm)
    assert len(drafts(notes)) == MOST_OPEN and len(llm.seen) == MOST_OPEN + 1
    notes.switch(False)
    with pytest.raises(CheckConflict, match="no suggestions"):
        notes.skills.suggested("q1")
    assert not make(llm, automatic=False).skills.takes()


def test_skills_are_tested_together_with_the_notes(make):  # noqa: F811
    llm = Writer()
    notes = make(llm)
    notes.skills.add(PART | {"steps": "Search for annual leave."}, ["hr"])  # the word that the model needs
    notes.test()
    state = finish(notes)
    assert (state["test"]["without"], state["test"]["with"], state["on"]) == (0, 20, True)
    compared = notes._checks.compare_runs(state["test"]["before"], state["test"]["after"])
    assert "skills" in [one["name"] for one in compared["setup"]["settings"]]


def test_the_line_on_the_skill_is_taken_out_of_the_answer(settings):
    skills = (Skill(frozenset(), "Work out leave", "", ""), Skill(frozenset(), "Compare", "", ""))
    read = lambda text: agent.without_skill_line(text, skills)  # noqa: E731
    assert read("15 days [doc 1, p. 1].\n\nSkill used: Work out leave") == ("15 days [doc 1, p. 1].", ["Work out leave"])
    assert read("15 days.\n**Skill used: compare.**") == ("15 days.", ["Compare"])
    assert read("15 days.\nSkill used: none") == ("15 days.", []) and read("My skill used: well") == ("My skill used: well", [])
    assert agent.without_skill_line("Skill used: x", ()) == ("Skill used: x", [])
    many = tuple(Skill(frozenset(), str(n), "", "x" * 900) for n in range(5))
    assert [one.name for one in agent.fitting(many, 4096)] == ["0"] and agent.how_to(settings) == ""


def test_who_may_do_what_over_http(tmp_path, model, serve):  # noqa: F811
    path = make_shared_agent(tmp_path, model)
    path.write_text(path.read_text().replace("summaries: false", "summaries: true"))
    _, url = serve(path)
    ana, kim = bearer(ANA), bearer(PROXY, **{"X-User": "kim", "X-Groups": "Everyone"})
    answer = call(url + "/api/ask", {"question": "How much leave?"}, kim)[1]
    suggest = f"{url}/api/questions/{answer['id']}/skill"
    assert call(url + "/api/agent", headers=kim)[1]["skills"] and not answer["not_found"]
    assert call(suggest, {}, ana)[0] == 404  # not theirs, though they see it
    assert call(suggest, {}, kim)[1]["skill_suggested"]
    call(f"{url}/api/questions/{answer['id']}/feedback", {"right": False}, kim)
    assert call(suggest, {}, kim)[0] == 400
    for path in ("", "/drafts/x"):
        assert call(url + "/api/skills" + path, PART, kim)[0] == 403
    sources = [one["name"] for one in call(url + "/api/agent", headers=ana)[1]["datasources"]]
    assert call(url + "/api/skills", PART, ana)[0] == 400
    status, state = call(url + "/api/skills", PART | {"sources": sources[:1]}, ana)
    assert status == 200 and state["skills"][0]["name"] == PART["name"] and state["skills"][0]["sources"] == sources[:1]
    assert call(url + "/api/skills/drafts/x", PART, ana)[0] == 409 and call(url + "/api/notes", headers=kim)[0] == 403
