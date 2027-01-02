"""Improving by itself: what has to come first, what counts as proof, and what is applied, taken back and written down."""

import json
import re
import time
from datetime import datetime, timedelta, timezone

import pytest

from search_monkey import agent, store
from search_monkey.config import Finding, Settings
from search_monkey.llm import Reply, ToolCall
from search_monkey.server import improver as improver_module
from search_monkey.server.agent_config import AgentConfig
from search_monkey.server.checks import CheckConflict, Checks, ChecksFile, _identity
from search_monkey.server.drafts import Drafts
from search_monkey.server.history import History
from search_monkey.server.improver import Improver, twice
from search_monkey.server.jobs import Questions
from search_monkey.server.notes import Notes
from search_monkey.server.tuner import Tuner, settled
from test_tuner import STRICT, TOWNS, Model, questions_for

NEVER = lambda: False  # noqa: E731
SKILL = {"name": "Say the unit", "when": "Questions about days.", "steps": ["Find the number.", "Say the unit."]}


class Clever(Model):
    """Finds every page. For the towns in hard, it answers rightly only with the skill. For those in spoiled, only without."""

    def __init__(self, hard=(), spoiled=(), extra="days", skill=SKILL):
        super().__init__(extra)
        self.hard, self.spoiled, self.skill, self.drafted, self.grouped = set(hard), set(spoiled), skill, 0, 0

    def chat(self, messages, tools=None, schema=None):
        keys = set(schema["properties"]) if schema else set()
        system, text = messages[0]["content"], messages[1]["content"]
        if "steps" in keys:
            self.drafted += 1
            return Reply(json.dumps(self.skill))
        if "groups" in keys:
            self.grouped += 1
            return Reply(json.dumps({"groups": [{"topic": "Parental leave", "numbers": [1, 2, 99]}, {"topic": 3}]}))
        if keys == {"usable", "answer"} or "quote" in keys or "quote_a" in keys:
            town, days = re.search(r"(\w+) gives (\d+) days", text).groups()
            given = {"usable": True, "question": f"How long is the time off in {town}?", "answer": f"{days} days", "quote": f"{town} gives {days} days."}
            return Reply(json.dumps({key: given.get(key, "") for key in keys}))
        if keys == {"reason", "correct"} or not keys:
            reply = super().chat(messages, tools, schema)
            if not schema and not reply.tool_calls:
                town = next((town for town in TOWNS if town in text), "")
                with_skill = SKILL["name"] in system
                if town in self.hard and not with_skill or town in self.spoiled and with_skill:
                    return Reply(reply.content.replace("days", "weeks"), prompt_tokens=10)
            return reply
        raise AssertionError(f"not expected: {keys}")


@pytest.fixture
def make(tmp_path):
    made = []

    def build(model, checks_text=questions_for(TOWNS), finding=STRICT, measured=True):
        out = tmp_path / "out"
        settings = Settings(tmp_path, out / "c.json", str(out / "index"), log_path=out / "q.jsonl", data_dir=out, finding=finding,
                            sources=(("hr", tmp_path / "hr"),))
        conn = store.connect(settings.index_path)
        if not store.list_documents(conn):
            for n, town in enumerate(TOWNS, start=100):
                store.replace_document(conn, store.Document(f"{town}.pdf", str(n), town), [f"{town} gives {n} days. " + "This is a page about it. " * 30])
        conn.close()
        config = AgentConfig(tmp_path / "agent.yaml", "a", "", out, settings)
        if not config.checks_path.exists():
            config.checks_path.write_text(checks_text)
        history = History(config.history_path)
        settings = settled(settings, history)
        checks = Checks(AgentConfig(config.path, "a", "", out, settings), model, ChecksFile(config.checks_path), history, NEVER)
        questions = Questions(settings, model, history)
        tuner = Tuner(settings, history, checks, questions, True, NEVER)
        drafts = Drafts(settings, model, checks.file, history, True, NEVER)
        notes = Notes(settings, history, checks, questions, tuner, True, True)
        one = Improver(model, history, checks, drafts, tuner, notes, True, NEVER)
        made.append(one)
        if measured:
            checks.perform(checks.questions(), lambda spent: False)
        return one

    yield build
    for one in made:
        one.close()
        one._checks.stop()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(improver_module.time, "sleep", lambda seconds, real=time.sleep: real(0.005))


def look(improver, **given):
    improver.start(**given)
    return wait(improver)


def wait(improver):
    deadline = time.monotonic() + 40
    while improver.state()["running"]:
        assert time.monotonic() < deadline, improver.steps.read()["entries"][-3:]
        time.sleep(0.01)
    return improver.state()


def kinds(state):
    return [(one["kind"], one["status"]) for one in reversed(state["past"])]


def asked(number, question, **more):
    return {"id": f"u{number}", "asked_at": datetime.now(timezone.utc).isoformat(), "question": question, "status": "done", "answer": "Not found.",
            "not_found": True, "citations": [], "tool_calls": []} | more


# --- the steps before


def test_questions_come_first_then_measuring_then_improving(make):
    own = questions_for(TOWNS[:19]) + "  - {question: 'And in Zwickau?', expected: 1 day, origin: agent}\n"
    improver = make(Clever(), own, measured=False)
    state = improver.state()
    assert (state["missing"], state["approved"], state["needed"], state["first"]) == ("questions", 19, 20, None)  # its own do not count
    with pytest.raises(CheckConflict, match="at least 20 test questions"):
        improver.start()
    improver._checks.file.path.write_text(questions_for(TOWNS))
    assert improver.state()["missing"] == "measure"
    for act in (improver.start, lambda: improver.choose("self")):
        with pytest.raises(CheckConflict, match="Measure the monkey first"):
            act()
    improver._checks.perform(improver._checks.questions(), lambda spent: False)
    state = improver.state()
    assert state["missing"] == "" and (state["first"]["correct"], state["first"]["total"]) == (24, 24) and state["mode"] == "off"
    improver.choose("ask")
    with pytest.raises(ValueError):
        improver.choose("always")


# --- searching


def test_a_better_way_of_searching_waits_and_can_be_applied_and_taken_back(make):
    improver = make(Model())
    improver.choose("ask")
    improver._notes.switch(False)  # nothing about skills here
    improver._save(asked_about=improver_module._digest(improver._documents()))
    state = look(improver, who="ana")
    assert kinds(state) == [] and improver.waiting() == 1
    one = state["waiting"][0]
    assert (one["kind"], one["proof"]["before"], one["proof"]["after"], one["proof"]["questions"]) == ("search", 0, 12, 12)
    assert one["why"] == ["Somebody asked for it"] and one["asked_by"] == "ana" and one["tokens"] and one["change"]["after"] == one["title"]
    log = improver.attempt(one["id"])["log"]
    assert any(entry.get("question") for entry in log) and "waits for someone" in log[-1]["text"]
    assert improver._checks.settings.finding == STRICT and improver.news()["number"] == 0  # whoever pressed the button sees it

    improver.apply(one["id"], "ana")
    state = improver.state()
    assert improver._checks.settings.finding == Finding(widen="empty") and state["waiting"] == []
    assert state["past"][0]["decided"]["who"] == "ana" and not state["past"][0]["decided"]["by_itself"] and state["past"][0]["can_undo"]
    with pytest.raises(CheckConflict, match="not wait any more"):
        improver.apply(one["id"])

    state = look(improver)  # measured again, and compared with before
    assert state["first"]["correct"] == 0 and state["now"]["correct"] == 24
    later = next(o for o in state["past"] if o["id"] == one["id"])["later"]
    assert (later["before"], later["after"], later["worse"]) == (0, 24, 0)
    improver.undo(one["id"], "ana")
    assert improver._checks.settings.finding == STRICT
    with pytest.raises(CheckConflict, match="nothing to go back"):
        improver.undo(one["id"])
    look(improver)  # the same is not offered again, but another way may be
    assert all(w["finding"] != one["finding"] for w in improver.state()["waiting"])


def test_one_dismissed_is_not_offered_again_until_something_changes(make):
    improver = make(Model())
    improver._notes.switch(False)
    improver._save(asked_about=improver_module._digest(improver._documents()))
    one = look(improver)["waiting"][0]
    improver.dismiss(one["id"])
    assert all(w["finding"] != one["finding"] for w in look(improver)["waiting"])
    conn = store.connect(improver._checks.settings.index_path)
    store.replace_document(conn, store.Document("new.pdf", "x", "new"), ["More."])
    conn.close()
    improver._save(asked_about=improver_module._digest(improver._documents()))
    assert any(w["finding"] == one["finding"] for w in look(improver)["waiting"])


def test_by_itself_it_applies_what_is_proven_and_goes_back_if_it_was_no_good(make):
    model = Model()
    improver = make(model)
    improver.choose("self")
    improver._notes.switch(False)
    improver._save(asked_about=improver_module._digest(improver._documents()))
    state = look(improver, reasons=["It has not looked before"])
    assert kinds(state) == [("search", "applied")] and state["past"][0]["decided"]["by_itself"]
    assert improver._checks.settings.finding == Finding(widen="empty") and improver.news() == {"waiting": 0, "number": 1, "event": "applied"}

    # As if it had been right before, and is not now.
    improver._history.change_attempt(state["past"][0]["id"], compare_with=improver._checks.perform(
        improver._checks.questions(), NEVER_HALT)["id"])
    model.extra = "allowance nothing at all"
    real = model.chat
    model.chat = lambda messages, tools=None, schema=None: real(messages, tools, schema) if schema else Reply("Not found.")
    improver._checks.file.path.write_text(questions_for(TOWNS) + "  - {question: 'Anything else?', not_in_documents: true}\n")
    assert improver._reasons()[0] == "An improvement was applied, and is checked now"
    state = look(improver, reasons=improver._reasons())
    assert improver._checks.settings.finding == STRICT and improver.news()["event"] == "undone" and improver.news()["number"] == 2
    undone = next(one for one in state["past"] if one["status"] == "undone")
    assert undone["undone"]["by_itself"] and "24 → 0 of 24" in undone["undone"]["why"]
    assert kinds(state)[-1] == ("measure", "done")  # and nothing more on that night


NEVER_HALT = lambda spent: False  # noqa: E731


def test_its_own_questions_do_not_make_up_for_those_of_people(make):
    """The new way helps the agent's own questions, and spoils those that people approved."""
    improver = make(Model(), questions_for(TOWNS).replace("}]}", "}], origin: agent}", 0))
    before = [{"id": str(n), "question": str(n), "expected": "", "answerable": True, "correct": n < 10, "answer": "", "seconds": 1, "tokens": 1} for n in range(24)]
    after = [one | {"correct": not one["correct"]} for one in before]
    people = {str(n) for n in range(10)}
    improver._tuner.start = lambda *args, **kwargs: None
    report = {"status": "done", "verdict": "better", "spent": 1, "confirmed": [], "text": "T", "finding": {}, "started_at": "", "run": "a",
              "proof": {"run": "b", "before": 10, "after": 14, "questions": 24, "better": 14, "worse": 10, "could_be_chance": False}}
    state = improver._tuner.state() | {"missing": "", "report": report}
    improver._tuner.state = lambda: state
    improver._checks.results = lambda run: after
    improver._checks.approved = lambda: people
    improver._why, improver._by_hand, improver._who = [], True, None
    improver._done = improver_module.Counter()
    assert improver._search({"id": "a"}, before) is False
    assert improver.attempts(1, 0)["attempts"][0]["result"] == "It did better only on questions that the monkey had added by itself."


def test_questions_held_back_are_used_up_and_replaced(make):
    improver = make(Clever())
    questions = improver._checks.questions()
    sides = improver._sides(questions)
    improver._history.set_fact("held_back", sides)
    for _ in range(4):
        improver._used([q["id"] for q in questions])
    assert improver._lacking(questions) == 0 and improver._sides(questions) == sides
    improver._used([q["id"] for q in questions])
    assert improver._lacking(questions) == 7 == improver.state()["used_up"]
    more = [q | {"id": f"n{n}"} for n, q in enumerate(questions[:7])]
    assert improver._lacking([*questions, *more]) == 0  # the new ones take their place
    improver._note("x")
    improver._why, improver._by_hand, improver._who = [], True, None
    assert improver._search({}, []) is False and "7 new ones would help" in improver.steps.read()["entries"][-1]["text"]


# --- skills


def only_skills(improver):
    improver._search = lambda base, before: False
    improver._save(asked_about=improver_module._digest(improver._documents()))


def test_a_skill_is_offered_if_it_helps_twice_and_spoils_nothing(make):
    model = Clever(hard=TOWNS[:6])
    improver = make(model)
    only_skills(improver)
    state = look(improver)
    one = state["waiting"][0]
    assert (one["kind"], one["new"]["name"], one["proof"]["better"], one["proof"]["worse"], one["proof"]["weaker"]) == ("skill", "Say the unit", 6, 0, True)
    assert (one["proof"]["before"], one["proof"]["after"]) == (18, 24) and improver._checks.settings.skills == ()
    sides = improver._history.fact("held_back") or improver._sides(improver._checks.questions())
    assert not sides[_identity(one["question"])]  # it learns from none that is held back
    improver.apply(one["id"], "ana")
    assert [skill.name for skill in improver._checks.settings.skills] == ["Say the unit"]
    assert improver._notes.state()["skills"][0]["proved"] and improver._notes.state()["skills"][0]["who"] == "ana"
    improver.undo(one["id"])
    assert improver._checks.settings.skills == () and improver.attempt(one["id"])["status"] == "undone"


@pytest.mark.parametrize("model, result", [
    (Clever(hard=TOWNS[:6], spoiled=TOWNS[10:11]), "1 other answer went wrong both times"),
    (Clever(hard=TOWNS[:6], skill={"name": "Of no use", "when": "Always.", "steps": ["Nothing."]}), "It did not make any wrong answer right."),
    (Clever(hard=TOWNS[:6], skill={"name": "", "when": "", "steps": []}), "The AI model saw no skill"),
])
def test_a_skill_that_does_not_hold_up_is_written_down_and_left(make, model, result):
    improver = make(model)
    improver.choose("self")
    only_skills(improver)
    state = look(improver, reasons=["Because"])
    assert state["waiting"] == [] and {one["status"] for one in state["past"]} == {"none"} and result in state["past"][0]["result"]
    assert improver._checks.settings.skills == () and len(state["past"]) in (1, 2)
    drafted = model.drafted
    look(improver, reasons=["Because"])
    look(improver, reasons=["Because"])
    assert model.drafted <= 6 and model.drafted > drafted - 1  # one try for each wrong answer, as long as nothing changes
    look(improver, reasons=["Because"])
    assert "No skills are tried." in str(improver.steps.read())


def test_by_itself_a_skill_is_in_force_at_once_and_is_taken_back(make):
    model = Clever(hard=TOWNS[:6])
    improver = make(model)
    improver.choose("self")
    only_skills(improver)
    assert kinds(look(improver, reasons=["Because"])) == [("skill", "applied")]
    assert len(improver._checks.settings.skills) == 1
    model.spoiled = set(TOWNS)
    state = look(improver, reasons=["Because"])
    assert improver._checks.settings.skills == () and kinds(state) == [("skill", "undone"), ("measure", "done")]


def test_a_skill_that_a_person_suggested_is_tried_first(make):
    improver = make(Clever(hard=TOWNS[:6]))
    only_skills(improver)
    draft = {"id": "d1", "sources": ["hr"], "at": "", "asked": "u1", "question": "Q?", "answer": "A", "wrong": True, "correction": "B", "who": "kim",
             "path": None, "page": None, "name": SKILL["name"], "when": SKILL["when"], "steps": "1. Say the unit."}
    improver._notes.skills._save(open=[draft])
    one = next(one for one in look(improver)["waiting"] if one["draft"])
    improver._notes.skills.dismiss("d1")  # under What it knows
    state = improver.state()
    assert one["id"] not in [w["id"] for w in state["waiting"]] and improver.attempt(one["id"])["status"] == "replaced"


def test_only_what_changes_both_times_counts():
    def run(*right):
        return [{"id": str(n), "question": str(n), "expected": "", "answerable": True, "correct": r, "answer": "", "seconds": 1, "tokens": 1} for n, r in enumerate(right)]

    found = twice(run(0, 0, 1, 1, 1), run(1, 1, 0, 0, 1), run(1, 0, 1, 0, 1))
    assert (found["better"], found["worse"], found["before"], found["after"], found["questions"]) == (["0"], ["3"], 3, 3, 5)


# --- questions and gaps


def test_new_questions_wait_for_a_person_or_are_added_and_count_apart(make):
    improver = make(Clever())
    improver.choose("ask")
    improver._search = lambda base, before: False
    state = look(improver, reasons=["Because"])
    assert state["waiting"], improver._drafts.state()
    one = state["waiting"][0]
    assert one["kind"] == "questions" and len(one["drafts"]) == 5 and len(improver._checks.questions()) == 24
    with pytest.raises(CheckConflict, match="one by one"):
        improver.apply(one["id"])
    for draft in one["drafts"]:
        improver._drafts.drop(draft)
    assert improver.state()["waiting"] == [] and improver.attempt(one["id"])["status"] == "done"
    assert look(improver, reasons=["Because"])["waiting"] == []  # no new documents, no new questions

    improver.choose("self")
    improver._save(asked_about=None)
    state = look(improver, reasons=["Because"])
    added = next(one for one in state["past"] if one["kind"] == "questions" and one["status"] == "applied")
    own = [q for q in improver._checks.file.config.questions if q["origin"] == "agent"]
    assert [q["question"] for q in own] == added["added"] and len(own) == 5 and state["approved"] == 24
    assert improver._checks.state()["origins"]["agent"] == 5
    state = look(improver)
    assert state["own"], state["looked"]
    assert state["now"]["total"] == 24 and state["own"]["now"]["total"] == 5
    improver.undo(added["id"])
    assert len(improver._checks.questions()) == 24


def test_gaps_say_what_people_asked_in_vain(make):
    model = Clever()
    improver = make(model)
    only_skills(improver)
    improver._history.add_questions([asked(1, "How long is parental leave?"), asked(2, "Leave for fathers?"), asked(3, "Canteen menu?"),
                                     asked(4, "And then?", follows={"id": "u1"}), asked(5, "Old?", asked_at="2020-01-01"), asked(6, "Known?", not_found=False)])
    gaps = look(improver)["gaps"]
    assert [(gap["topic"], len(gap["questions"])) for gap in gaps] == [("Parental leave", 2), ("How long is parental leave?", 1)]
    look(improver)
    assert model.grouped == 1  # nothing new was asked
    improver.close_gap([one["id"] for one in gaps[0]["questions"]])
    assert [gap["topic"] for gap in improver.state()["gaps"]] == ["How long is parental leave?"]


# --- when, and what goes wrong


def test_it_looks_once_a_night_and_only_with_a_reason(make):
    improver = make(Clever())
    only_skills(improver)
    assert not improver.look_if_due()  # off
    improver.choose("ask")
    assert not improver.look_if_due()  # not yet night
    ago = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds")
    improver._save(since=ago)
    improver._checks.overdue = lambda: True
    assert not improver.look_if_due()  # the check goes first
    improver._checks.overdue = lambda: False
    assert improver.look_if_due()
    wait(improver)
    assert not improver.look_if_due()  # that was for today
    improver._save(looked={"at": ago, "result": ""})
    assert not improver.look_if_due() and "Nothing has changed" in improver.state()["looked"]["result"]
    improver._history.add_questions([asked(1, "Q?")])
    improver._history.mark("u1", "feedback", {"right": False, "text": "", "at": ""})
    assert improver._reasons() == ["1 answer was marked as wrong"]


def test_a_stop_and_a_restart_change_nothing(make):
    model = Model()
    improver = make(model)
    improver.choose("self")
    started = improver_module.threading.Event()
    real = model.chat

    def chat(*args, **kwargs):
        started.set()
        return real(*args, **kwargs)

    model.chat = chat
    improver.start()
    with pytest.raises(CheckConflict, match="already"):
        improver.start()
    assert started.wait(10)
    improver.stop()
    state = wait(improver)
    assert "ended early" in state["looked"]["result"] and "Nothing was changed" in state["looked"]["result"]
    assert improver._checks.settings.finding == STRICT and state["past"][0]["status"] == "stopped" and not improver._kept["seen"]
    improver._history.add_attempt({"id": "x", "at": "2026", "status": "running", "kind": "search", "title": "T", "log": []})
    assert make(Model(), measured=False).attempt("x")["status"] == "stopped"


def test_a_model_that_is_down_is_tried_again_the_next_night(make):
    model = Model()
    improver = make(model)
    model.down = True
    improver._checks.file.path.write_text(questions_for(TOWNS) + "  - {question: 'More?', expected: no}\n".replace("no}", "'no'}"))
    state = look(improver, reasons=["Because"])
    assert "is down" in state["looked"]["result"] and kinds(state) == [("measure", "failed")] and improver._reasons() == ["It has not looked before"]


def test_what_was_tuned_before_can_still_be_taken_back(make):
    improver = make(Model(), measured=False)
    improver._history.set_fact("tuned", {"search": "words", "finding": {"results": 20, "widen": "", "size": 0},
                                         "previous": {"results": 0, "widen": "", "size": 0}, "at": "2026-12-28T00:00:00+00:00"})
    later = make(Model(), measured=False)
    one = later.state()["past"][0]
    assert one["can_undo"] and "20 pages" in one["title"] and later._applied()[0]["later"] == {}
    later.undo(one["id"])
    assert later._checks.settings.finding == STRICT
