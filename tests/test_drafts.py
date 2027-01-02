"""Drafts of test questions: what is let through, what a person decides, and how searches are scored."""

import json
import random
import time

import pytest

from search_monkey import store
from search_monkey.config import Settings
from search_monkey.llm import LLMError, Reply
from search_monkey.server import drafts as d
from search_monkey.server import search_score
from search_monkey.server.agent_config import ConfigError
from search_monkey.server.checks import CheckConflict, ChecksFile
from search_monkey.server.history import History

FILLER = "The rules in this handbook hold for everybody who works here, in every office and at every site. " * 5
LEAVE = f"Leave handbook of Acme. Every member of staff is entitled to 23 working days of annual leave. {FILLER}"
TRAVEL = f"Travel handbook of Acme. Trips by rail are booked in second class, up to 300 euros a day. {FILLER}"
GOOD = {"usable": True, "question": "How many days off do people at Acme get, going by the leave rules?",
        "answer": "23 days", "quote": "entitled to 23 working  days"}


HOW = {"id": "s1", "name": "Leave for part-time staff", "when": "Part-time staff ask about annual leave.", "steps": "1. Find the full leave.\n2. Work out the share.",
       "sources": ["leave.pdf"]}
PART_TIME = {"usable": True, "question": "I work three days a week at Acme. How much leave do I get?", "answer": "13.8 days",
             "quote": "entitled to 23 working days", "quote_b": ""}


class Model:
    """Gives the replies set for each kind of request, by what the prompt is for."""

    model = "fake"

    def __init__(self, **replies):
        self.replies, self.asked = {
            "one page. Write one question\nthat": GOOD, "compares this fact": {"usable": False},
            "Decide whether": {"answered": False}, "Answer the question from": {"usable": True, "answer": "23"},
            "You grade": {"reason": "", "correct": True}, "that a person asked": {"usable": False},
            "follows a how-to": PART_TIME,
        } | replies, []

    def chat(self, messages, tools=None, schema=None):
        prompt = messages[0]["content"]
        reply = next(reply for words, reply in self.replies.items() if words in prompt)
        self.asked.append(messages)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        return Reply(reply if isinstance(reply, str) else json.dumps(reply))


PAGE, TWO, FOUND, AGAIN, GRADE, USER, SKILL = Model().replies


def until(condition):
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "took too long"
        time.sleep(0.01)


@pytest.fixture
def make(tmp_path):
    made = []

    def build(model, busy=lambda: False, pages=None, checks=""):
        settings = Settings(tmp_path, tmp_path / "c.json", str(tmp_path / "index"))
        conn = store.connect(settings.index_path)
        for number, (path, texts) in enumerate((pages or {"leave.pdf": [LEAVE], "travel.pdf": [TRAVEL]}).items()):
            store.replace_document(conn, store.Document(path, str(number), path[:-4].title()), texts)
        conn.close()
        (tmp_path / "checks.yaml").write_text(checks)
        history = History(tmp_path / "history.db")
        made.append(d.Drafts(settings, model, ChecksFile(tmp_path / "checks.yaml"), history, True, busy))
        return made[-1], history

    yield build
    for drafts in made:
        drafts.stop()


def writer(drafts, model):
    return d.Writer(store.snapshot(drafts._settings.index_path), model, random.Random(1))


def page_of(w, path):
    return w.page(next(i for i, doc in w.documents.items() if doc["path"] == path), 1)


def finish(drafts):
    until(lambda: not drafts.state()["running"])
    return drafts.state()


def test_a_draft_must_quote_its_page_and_hold_up(make):
    drafts, _ = make(Model())
    for change, usable in (
        ({}, True),
        ({PAGE: GOOD | {"quote": "entitled to 25 working days"}}, False),  # not what the page says
        ({PAGE: GOOD | {"quote": "23"}}, False),  # too short to prove anything
        ({PAGE: GOOD | {"usable": False}}, False),
        ({PAGE: GOOD | {"answer": 23}}, False),
        ({PAGE: "not JSON"}, False),
        ({AGAIN: {"usable": False, "answer": ""}}, False),  # it cannot be answered from the page after all
        ({GRADE: {"reason": "", "correct": False}}, False),  # another answer the second time
    ):
        model = Model(**change)
        w = writer(drafts, model)
        draft = w.from_page(page_of(w, "leave.pdf"))
        assert (draft is not None) is usable, change
    assert Model().replies[PAGE]["answer"] not in model.asked[1][1]["content"]  # the second time it is not told


@pytest.mark.parametrize("question, told", [
    ("How many days of leave does the table show?", "without the page"),
    ("How many days off do people get?", "cannot tell what it is about"),
    ("Is every member of staff entitled to leave at Acme?", "every member of staff is entitled"),
])
def test_a_question_that_leans_on_its_page_is_asked_for_again(make, question, told):
    if told.startswith("every"):
        question = "At Acme, every member of staff is entitled to how much leave?"
    model = Model(**{PAGE: [GOOD | {"question": question}, GOOD]})
    drafts, _ = make(model)
    w = writer(drafts, model)
    assert w.from_page(page_of(w, "leave.pdf")).question == GOOD["question"]
    assert told in model.asked[1][-1]["content"]


def test_a_question_about_two_documents_quotes_both(make):
    both = {"usable": True, "question": "Is the leave at Acme in days more than the travel allowance in euros?",
            "answer": "No, 23 against 300", "quote_a": "23 working days", "quote_b": "up to 300 euros a day"}
    model = Model(**{TWO: both})
    drafts, _ = make(model)
    w = writer(drafts, model)
    draft = w.from_two(page_of(w, "leave.pdf"))
    assert [(s["path"], s["page"]) for s in draft.sources] == [("leave.pdf", 1), ("travel.pdf", 1)]
    model.replies[TWO] = both | {"quote_b": "up to 400 euros a day"}
    assert w.from_two(page_of(w, "leave.pdf")) is None


def test_a_question_without_an_answer_is_of_another_time(make):
    question = "How many days off did people at Acme get in {}, going by the leave rules?"
    model = Model(**{PAGE: GOOD | {"question": question.format(2024)}})
    drafts, _ = make(model)
    w = writer(drafts, model)
    draft = w.without_answer(page_of(w, "leave.pdf"))
    assert draft.question == question.format(2009) and draft.sources == [] and draft.closest[0]["path"] == "leave.pdf"
    for said in ({"answered": True}, "nonsense"):  # it is looked for, and has to be missing for certain
        model.replies[FOUND] = said
        assert w.without_answer(page_of(w, "leave.pdf")) is None
    model.replies |= {FOUND: {"answered": False}, PAGE: GOOD}  # no year to change
    assert w.without_answer(page_of(w, "leave.pdf")) is None


def test_figures_that_are_not_on_the_page():
    assert d.unsupported("$1,577 or 1577, up 12%", ["It was 1577 million"]) == ["12"]


def test_drafts_wait_for_a_person_and_become_check_questions(make, tmp_path):
    drafts, history = make(Model(**{PAGE: [GOOD, GOOD | {"question": "What leave do new people at Acme have, in days?"}]}),
                           checks="healthy: 90\n", pages={"leave.pdf": [LEAVE]})
    drafts.start(2)
    state = finish(drafts)
    assert state["counts"]["open"] == 2 and drafts._file.refresh().questions == ()
    first, second = state["drafts"]
    shown = drafts.details(first["id"])
    assert "23 working days" in shown["pages"][0]["text"] and shown["not_on_pages"] == []

    drafts.approve(first["id"], {})
    drafts.approve(second["id"], {"expected": "23 working days"})
    config = drafts._file.refresh()
    assert [(q["expected"], q["origin"]) for q in config.questions] == [("23 days", "drafted"), ("23 working days", "drafted")]
    assert config.questions[0]["sources"] == [{"path": "leave.pdf", "pages": [1]}] and config.healthy == 90
    with pytest.raises(CheckConflict, match="already decided"):
        drafts.drop(first["id"])
    assert drafts.state()["counts"] == {"open": 0, "good": 2, "dropped": 0} and drafts.details("none") is None


def test_what_was_decided_is_not_offered_again(make):
    drafts, _ = make(Model())
    drafts.start(1)
    drafts.drop(finish(drafts)["drafts"][0]["id"])
    drafts.start(1)
    state = finish(drafts)
    assert state["drafts"] == [] and "Only 0 of 1" in state["error"]


def test_a_refused_correction_leaves_the_draft(make):
    drafts, _ = make(Model())
    drafts.start(1)
    draft = finish(drafts)["drafts"][0]
    with pytest.raises(ConfigError, match="expected is missing"):
        drafts.approve(draft["id"], {"expected": ""})
    drafts.approve(draft["id"], {"not_in_documents": True})
    assert drafts._file.refresh().questions[0]["not_in_documents"] and not drafts._file.config.questions[0]["sources"]


def asked(number, question, **values):
    return {"id": str(number), "asked_at": f"2026-01-0{number}", "question": question, "status": "done", "answer": "23 days",
            "not_found": False, "tool_calls": [], "citations": [{"path": "leave.pdf", "page": 1}]} | values


def test_what_users_asked_comes_first(make):
    model = Model(**{USER: {"usable": True, "answer": "23 days", "quote": "23 working days of annual leave"}})
    drafts, history = make(model)
    history.add_questions([
        asked(1, "how much leave do i get"), asked(2, "How much leave do I get?"), asked(3, "And the dentist on rail trips?", not_found=True, tool_calls=[{"name": "search", "path": "travel.pdf"}]),
        asked(4, "Broken", status="failed"), asked(5, "Uncited?", citations=[]),
        asked(6, "And how much on Fridays?", follows={"id": "1", "question": "how much leave do i get"}),
    ])
    drafts.start(4)
    state = finish(drafts)
    assert [(x["kind"], x["question"]) for x in state["drafts"]] == [
        ("user", "And the dentist on rail trips?"), ("user", "How much leave do I get?"), ("page", GOOD["question"])]
    assert [place["path"] for place in state["drafts"][0]["closest"]] == ["travel.pdf"]  # where the agent looked
    assert not state["drafts"][0]["sources"] and state["drafts"][1]["given"] == "23 days"
    drafts.approve(state["drafts"][1]["id"], {})
    assert drafts._file.config.questions[0]["origin"] == "user"


def for_a_skill(make, model, **skill):
    pages = {"hr/leave.pdf": [LEAVE], "legal/travel.pdf": [TRAVEL]}
    drafts, history = make(model, pages=pages)
    kept = HOW | {"sources": ["hr"]} | skill
    drafts.skill = {"s1": kept}.get
    return drafts, history


def test_questions_for_a_skill_are_from_its_own_documents_and_say_which_it_is(make, tmp_path):
    model = Model()
    drafts, _ = for_a_skill(make, model)
    with pytest.raises(CheckConflict, match="not in use"):
        drafts.start(1, "s2")
    drafts.start(1, "s1")
    draft = finish(drafts)["drafts"][0]
    assert (draft["kind"], draft["skill"], draft["sources"][0]["path"]) == ("skill", "s1", "hr/leave.pdf")
    texts = [asked[1]["content"] for asked in model.asked]
    assert all("Work out the share" in text and "rail" not in text for text in texts[:2])
    drafts.approve(draft["id"], {})
    question = ChecksFile(tmp_path / "checks.yaml").config.questions[0]
    assert (question["skill"], question["expected"], question["origin"]) == ("s1", "13.8 days", "drafted")
    drafts.start(1, "s1")
    assert not [one for one in finish(drafts)["drafts"]]  # the model only has the same question
    assert any("Already asked" in asked[1]["content"] for asked in model.asked)

    for change in ({"quote": "entitled to 25 working days"}, {"quote_b": "not on any page at all"}, {"usable": False}):
        drafts, _ = for_a_skill(make, Model(**{SKILL: PART_TIME | {"question": "How long is my leave at Acme if I work half?"} | change}))
        drafts.start(1, "s1")
        assert not finish(drafts)["drafts"]


def test_the_question_that_a_skill_is_from_comes_first_with_what_was_right(make):
    found = {"usable": True, "answer": "13.8 days", "quote": "entitled to 23 working days"}
    for grade, kind, expected in ((True, "user", "14, rounded up"), (False, "skill", "13.8 days")):
        model = Model(**{USER: found, GRADE: [{"reason": "", "correct": grade}, {"reason": "", "correct": True}]})
        drafts, history = for_a_skill(make, model, asked=f"q{kind}")
        history.add_questions([asked(1, f"How much leave for me, {kind}?", answer="23", citations=[{"path": "hr/leave.pdf", "page": 1}]) | {"id": f"q{kind}"}])
        history.mark(f"q{kind}", "feedback", {"right": False, "text": "14, rounded up", "at": "2026-01-02T00:00:00"})
        drafts.start(1, "s1")
        draft = finish(drafts)["drafts"][-1]
        assert (draft["kind"], draft["expected"], draft["skill"]) == (kind, expected, "s1")


def test_gives_way_and_can_be_stopped(make):
    drafts, _ = make(Model(), busy=lambda: True)
    drafts.start(5)
    until(lambda: (drafts.state()["running"] or {}).get("waiting"))
    with pytest.raises(CheckConflict):
        drafts.start(1)
    drafts.stop()
    assert finish(drafts)["error"] is None
    for count in (0, d.MOST + 1):
        with pytest.raises(ValueError):
            drafts.start(count)


def test_a_model_that_is_down_ends_it(make):
    model = Model(**{PAGE: LLMError("no model")})
    drafts, _ = make(model)
    drafts.start(5)
    assert "no model" in finish(drafts)["error"] and len(model.asked) == 3


def test_searches_are_scored_without_the_answers():
    def step(*found):
        return {"name": "search", "args": {}, "found": [list(place) for place in found]}

    a, b = {"path": "a.pdf", "pages": [1, 2]}, {"path": "b.pdf", "pages": [5]}
    steps = [step(("a.pdf", 9), ("a.pdf", 2)), {"name": "read_pages", "args": {}}, step(("a.pdf", 1), ("x", 1), ("b.pdf", 5))]
    assert search_score.rank(steps, [a]) == 1 and search_score.rank(steps, [a, b]) == 3
    assert search_score.rank(steps[:1], [a]) == 2 and search_score.rank(steps[:1], [a, b]) is None
    results = [{"steps": steps, "sources": [a]}, {"steps": steps[:1], "sources": [a, b]}, {"steps": steps, "sources": []}, {}]
    assert search_score.score(results) == {"questions": 2, "found": 1, "first": 1, "score": 0.5}
    assert search_score.score([]) is None


def test_recorded_searches_can_be_done_again(make):
    drafts, _ = make(Model())
    conn = store.snapshot(drafts._settings.index_path)
    before = [{"sources": [{"path": "leave.pdf", "pages": [1]}], "steps": [
        {"name": "search", "args": {"query": "annual leave", "doc_id": 99}, "path": "leave.pdf", "found": []},
        {"name": "read_pages", "args": {}}]}]
    after = search_score.again(conn, before)
    assert after[0]["steps"][0]["found"] == [["leave.pdf", 1]] and before[0]["steps"][0]["found"] == []
    assert search_score.score(after)["first"] == 1
