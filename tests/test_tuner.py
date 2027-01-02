"""The tuner: what it tries, how it proves it, and what applying does."""

import json
import re
import threading
import time
from collections import Counter
from dataclasses import replace

import pytest

from search_monkey import agent, store, tools
from search_monkey.config import Finding, Settings
from search_monkey.llm import LLMError, Reply, ToolCall
from search_monkey.server import checks as checks_module
from search_monkey.server import tuner as tuner_module
from search_monkey.server.agent_config import AgentConfig
from search_monkey.server.checks import CheckConflict, Checks, ChecksFile
from search_monkey.server.history import History
from search_monkey.server.jobs import Questions
from search_monkey.server.tuner import Tuner, cause, hold_back, say, settled

TOWNS = ("Ulm", "Bonn", "Kiel", "Jena", "Hamm", "Gera", "Trier", "Worms", "Essen", "Halle", "Siegen", "Fulda",
         "Passau", "Speyer", "Celle", "Husum", "Emden", "Goslar", "Lindau", "Minden", "Rheine", "Stade", "Wesel", "Zwickau")


# Only pages with all the words, so that tuning has something to find. A new monkey shows others as well.
STRICT = Finding(widen="")


class Model:
    """Searches for the town and one word more, reads the first page found, and says what is on it."""

    model = "fake"

    def __init__(self, extra="allowance"):
        self.extra, self.tokens, self.down, self.asked = extra, 100, False, 0

    def chat(self, messages, tools=None, schema=None):
        text, last = messages[1]["content"], messages[-1]
        if self.down:
            raise LLMError("the model is down")
        if schema:
            expected, answer = re.search(r"Expected answer: (.*)\n\nAnswer to grade: (.*)", text, re.S).groups()
            return Reply(json.dumps({"reason": "", "correct": expected in answer}))
        if last["role"] != "tool":
            self.asked += last["content"] != agent.SEARCH_MORE
            query = f"{re.search(r'in (.*)[?]', text)[1]} {self.extra}"
            return Reply("", [ToolCall("search", {"query": query})], prompt_tokens=self.tokens)
        if last["name"] == "read_pages":
            return Reply(f"{last['content']} [doc {re.search(r'doc (.*?),', last['content'])[1]}, p. 1]")
        found = re.search(r"doc (\d+), p\. 1 ", last["content"])
        return Reply("", [ToolCall("read_pages", {"doc_id": int(found[1]), "start": 1, "end": 1})]) if found else Reply("Not found.")


def wait_for(tuner):
    deadline = time.monotonic() + 30
    while tuner.state()["running"]:
        assert time.monotonic() < deadline, "took too long"
        time.sleep(0.01)
    return tuner.state()


def questions_for(towns, known=True):
    return "questions:\n" + "".join(
        f"  - {{question: 'How many days are given in {town}?', expected: {n} days"
        + (f", sources: [{{path: {town}.pdf, pages: [1]}}]" if known else "") + "}\n"
        for n, town in enumerate(towns, start=100))


@pytest.fixture
def make(tmp_path):
    made = []

    def build(model, checks_text=questions_for(TOWNS), busy=lambda: False):
        out = tmp_path / "out"
        settings = Settings(tmp_path, out / "c.json", str(out / "index"), log_path=out / "q.jsonl", data_dir=out,
                            finding=STRICT)
        conn = store.connect(settings.index_path)
        for n, town in enumerate(TOWNS, start=100):
            store.replace_document(conn, store.Document(f"{town}.pdf", str(n), town), [f"{town} gives {n} days."])
        conn.close()
        config = AgentConfig(tmp_path / "agent.yaml", "a", "", out, settings)
        config.checks_path.write_text(checks_text)
        history = History(config.history_path)
        settings = settled(settings, history)
        checks = Checks(AgentConfig(config.path, "a", "", out, settings), model, ChecksFile(config.checks_path), history, busy)
        questions = Questions(settings, model, history)
        made.append(Tuner(settings, history, checks, questions, True, busy))
        checks.start()
        return made[-1]

    yield build
    for tuner in made:
        tuner.stop()
        tuner._checks.stop()


@pytest.fixture
def conn(tmp_path):
    conn = store.connect(str(tmp_path / "words"))
    store.replace_document(conn, store.Document("a.pdf", "1", "a"), ["red green blue", "red green", "red"])
    yield conn
    conn.close()


# --- the settings


@pytest.mark.parametrize("args, finding, pages, says", [
    ({"query": "red green"}, STRICT, {1, 2}, ""),
    ({"query": "red green"}, Finding(), {1, 2, 3}, "Pages with only some"),
    ({"query": "red green"}, Finding(widen="empty"), {1, 2}, ""),  # some pages have them all
    ({"query": "red green"}, Finding(widen="fill"), {1, 2, 3}, "Pages with only some"),
    ({"query": "red green", "limit": 2}, Finding(widen="fill"), {1, 2}, ""),
    ({"query": "red yellow"}, STRICT, set(), "No matches"),
    ({"query": "red yellow"}, Finding(widen="empty"), {1, 2, 3}, "No page has all the words"),
    ({"query": "red AND yellow"}, Finding(widen="empty"), {1, 2, 3}, "No page has all the words"),
    ({"query": "yellow"}, Finding(widen="fill"), set(), "No matches"),
    ({"query": "red yellow", "exact": True}, Finding(widen="fill"), set(), "No exact matches"),
    ({"query": "red", "limit": 1}, Finding(results=2), None, ""),  # at least two
    ({"query": "red", "limit": 3}, Finding(results=2), {1, 2, 3}, ""),
])
def test_ways_of_searching(conn, args, finding, pages, says):
    result = tools.run_tool(conn, "search", args, finding=finding)
    assert says in result.text and len(set(result.found)) == len(result.found)
    assert len(result.found) == 2 if pages is None else {page for _, page in result.found} == pages


def test_pages_with_all_the_words_stay_first(conn):
    found = tools.run_tool(conn, "search", {"query": "red green"}, finding=Finding(widen="fill")).found
    assert found[-1] == (1, 3)


def test_only_what_differs_is_in_the_setup_of_a_run(make):
    tuner = make(Model())
    asked = tuner._checks.questions()
    with_it = tuner._checks.perform(asked[:1], lambda spent: False, replace(tuner._settings, finding=Finding(20, "fill")))
    without = tuner._checks.perform(asked[:1], lambda spent: False)
    new, old = (tuner._history.get_setup(run["setup"])["settings"] for run in (with_it, without))
    assert (new["results"], new["widen"]) == (20, "fill") and "results" not in old and "widen" not in old


def test_ways_are_said_in_plain_words():
    said = [say(way) for ways in tuner_module.WAYS.values() for way in ways]
    assert len(set(said)) == 7 and "Search as a new monkey does" in said
    assert say(Finding(20, "empty")) == (
        "List 20 pages for each search instead of 10, and show pages with only some of the words only when no page has them all")


# --- the questions held back


def test_questions_are_split_evenly_and_for_good():
    def q(n, answerable=True, sources=True):
        return {"id": str(n), "answerable": answerable, "sources": [{}] if sources else []}

    first = [q(n) for n in range(21)] + [q(n, False, False) for n in range(30, 36)]
    sides = hold_back(first, {})
    held = Counter((x["answerable"], sides[x["id"]]) for x in first)
    assert (held[True, True], held[True, False], held[False, True], held[False, False]) == (10, 11, 3, 3)
    more = first[5:] + [q(n) for n in range(100, 110)]
    again = hold_back(more, sides)
    assert {x: again[x] for x in sides} == sides
    counts = Counter(again[x["id"]] for x in more if x["answerable"])
    assert abs(counts[True] - counts[False]) <= 1


@pytest.mark.parametrize("change, expected", [
    ({}, "not_found"),
    ({"steps": [{"name": "search", "found": [["a.pdf", 1]]}]}, "not_opened"),
    ({"page_found": True}, "misread"),
    ({"answerable": False}, "invented"),
    ({"sources": []}, "other"),
    ({"steps": None, "error": "down"}, "other"),
])
def test_causes(change, expected):
    result = {"answerable": True, "sources": [{"path": "a.pdf", "pages": [1]}], "steps": [], "page_found": False}
    assert cause(result | change) == expected


# --- a tuning


def test_finds_what_helps_and_proves_it(make):
    model = Model()  # "allowance" is on no page, so that nothing is found
    tuner = make(model)
    assert tuner.state()["missing"] == "" and tuner.state()["estimate"] == {"questions": 60, "tokens": None, "seconds": None}
    with pytest.raises(CheckConflict):
        tuner.apply()
    tuner.start()
    with pytest.raises(CheckConflict, match="already"):
        tuner.start()
    state = wait_for(tuner)
    report = state["report"]
    assert (report["status"], report["verdict"], report["finding"]) == ("done", "better", {"results": 0, "widen": "empty", "size": 0})
    assert (report["practised"], report["held_back"], report["wrong"]) == (12, 12, 12)
    assert [(c["cause"], c["count"]) for c in report["causes"]] == [("not_found", 12)]
    assert [(t["present"], t["found"]) for t in report["tried"]] == [(True, 0), (False, 12), (False, 12), (False, 0), (False, 12), (False, 12)]
    proof = report["proof"]
    assert (proof["before"], proof["after"], proof["better"], proof["worse"], proof["could_be_chance"]) == (0, 12, 12, 0, False)
    assert model.asked == 24 + 2 * 12 + 12 and report["spent"] == 8400  # a third of it by asking to look further

    # Nothing is changed before someone says so, and the trials do not touch the health.
    assert state["can_apply"] and tuner._questions._settings.finding == STRICT
    assert tuner._checks.health()["correct"] == 0
    runs = tuner._checks.list_runs(9)[0]
    assert [r["trial"] for r in runs] == [True, True, True, False] and runs[0]["name"] == "Tuning, questions held back"
    # The way was chosen without the questions held back.
    sides = tuner._history.fact("held_back")
    asked = [{sides[r["id"]] for r in tuner._checks.results(run["id"])} for run in runs]
    assert asked == [{True}, {False}, {False}, {True, False}]


def test_the_log_says_what_happened(make):
    model = Model()
    tuner = make(model)
    tuner.start()
    wait_for(tuner)
    log = tuner.steps.read()
    said = [entry["text"] for entry in log["entries"]]
    assert [entry["text"] for entry in log["entries"] if entry["tone"] == "step"] == [
        "Seeing how the monkey does now", "Trying other ways of searching", "Answering with the best ways, 1 of 2",
        "Answering with the best ways, 2 of 2", "Proving it on the questions held back"]
    asked = [entry for entry in log["entries"] if "question" in entry]
    assert len(asked) == 60 and asked[0]["text"] == "Question 1 of 24: wrong" and asked[0]["tone"] == "bad"
    assert asked[-1]["text"] == "Question 12 of 12: right, was wrong" and asked[-1]["question"].startswith("How many days")
    assert tuner._checks.run_details(asked[-1]["run"])["name"] == "Tuning, questions held back"
    assert "12 of these: searching never found the page with the answer" in said
    assert "Show only pages that have all the words (as now): finds the page with the answer for 0 of 12" in said
    assert "0 → 12 of 12 right: 12 got better, none got worse" in said and said[-1].startswith("Done. The new way is better")
    assert log["total"] == len(said) and tuner.steps.read(log["total"] - 1)["entries"] == log["entries"][-1:]

    tuner.apply()
    later = make(model)  # it is still there after a restart, and goes with the next tuning
    assert later.steps.read()["entries"][:-1] == log["entries"] and later.steps.read()["entries"][-1]["text"].startswith("Applied.")
    later.start()
    wait_for(later)
    assert later.steps.read()["started_at"] != log["started_at"] and "Applied" not in str(later.steps.read())


def test_the_log_says_why_it_ended(make):
    model = Model()
    model.down = True
    tuner = make(model)
    tuner.start()
    wait_for(tuner)
    entries = tuner.steps.read()["entries"]
    assert "no answer: the model is down" in str(entries) and "Nothing was changed." in entries[-1]["text"]
    assert entries[-1]["tone"] == "bad"


def test_apply_and_go_back(make):
    tuner = make(Model())
    tuner.start()
    wait_for(tuner)
    tuner.apply()
    state = tuner.state()
    assert state["tuned"] and state["can_undo"] and not state["can_apply"] and state["applied_at"]
    assert tuner._questions._settings.finding == Finding(widen="empty") and tuner._questions._settings.log_path is None
    job = tuner._questions.submit("How many days are given in Ulm?", "rest")
    assert job.finished.wait(10) and "100 days" in job.answer.text
    assert tuner._checks._changed()  # so the next night asks again

    later = make(Model())  # a restart
    assert later._settings.finding == Finding(widen="empty") and later.state()["can_undo"]
    later.undo()
    assert not later.state()["can_undo"] and later.state()["can_apply"]
    with pytest.raises(CheckConflict, match="nothing to go back"):
        later.undo()
    assert make(Model())._settings.finding == STRICT


def test_what_was_applied_is_only_for_the_same_kind_of_search(tmp_path):
    history = History(tmp_path / "h.db")
    settings = Settings(tmp_path, tmp_path / "c", ":memory:")
    history.set_fact("tuned", {"search": "meaning", "finding": {"results": 30, "widen": ""}, "previous": None, "at": ""})
    assert settled(settings, history).finding == Finding()
    history.set_fact("tuned", {"search": "words", "finding": {"results": 20, "colour": "red"}, "previous": None, "at": ""})
    assert settled(settings, history).finding == Finding()  # of another version


def test_nothing_wrong_and_nothing_better(make):
    model = Model(extra="days")
    tuner = make(model)
    tuner.start()
    assert wait_for(tuner)["report"]["verdict"] == "nothing_wrong" and model.asked == 24
    # The page is found, so no other way of searching can help.
    text = questions_for(TOWNS).replace("expected: 1", "expected: 9")
    tuner._checks.file.path.write_text(text)
    tuner.start()
    state = wait_for(tuner)
    report = state["report"]
    assert report["verdict"] == "none" and report["confirmed"] == [] and "proof" not in report and not state["can_apply"]
    assert [c["cause"] for c in report["causes"]] == ["misread"] and model.asked == 48
    tuner.start()  # what the last check says still holds, so it is not done again
    wait_for(tuner)
    assert model.asked == 48


def test_a_gain_that_does_not_hold_is_not_offered(make, monkeypatch):
    tuner = make(Model())
    sides = {}
    real = checks_module.Checks.perform

    def perform(self, questions, halt, trial=None, name="", tell=None):
        if name.endswith("held back"):
            sides["held"] = len(questions)
            trial = tuner._settings  # as if it did not help there
        return real(self, questions, halt, trial, name, tell)

    monkeypatch.setattr(checks_module.Checks, "perform", perform)
    tuner.start()
    state = wait_for(tuner)
    assert sides["held"] == 12 and state["report"]["verdict"] == "none" and state["report"]["proof"]["better"] == 0
    assert not state["can_apply"]


def test_a_small_gain_is_said_to_be_perhaps_chance(make):
    # Two of twenty-four need another way: too few to be sure.
    class Mostly(Model):
        def chat(self, messages, tools=None, schema=None):
            self.extra = "allowance" if re.search("Ulm|Bonn|Kiel|Jena|Hamm|Gera", messages[1]["content"]) else "days"
            return super().chat(messages, tools, schema)

    tuner = make(Mostly())
    tuner.start()
    report = wait_for(tuner)["report"]
    assert report["proof"]["could_be_chance"] and report["verdict"] == ("maybe" if report["proof"]["better"] else "none")


@pytest.mark.parametrize("text, problem", [
    (questions_for(TOWNS[:19]), "at least 20 test questions, and there are 19"),
    (questions_for(TOWNS, known=False), "which pages hold the answer, and 0 do"),
])
def test_what_it_needs_first(make, text, problem):
    tuner = make(Model(), text)
    assert problem in tuner.state()["missing"]
    with pytest.raises(CheckConflict, match="Tuning needs"):
        tuner.start()


def test_can_be_stopped_and_gives_way(make):
    busy = threading.Event()
    busy.set()
    tuner = make(Model(), busy=busy.is_set)
    tuner.start()
    deadline = time.monotonic() + 10
    while not (tuner._checks.state()["running"] or {}).get("waiting"):
        assert time.monotonic() < deadline
        time.sleep(0.01)
    with pytest.raises(CheckConflict, match="already running"):
        tuner._checks.request()
    tuner.stop()
    state = wait_for(tuner)
    assert state["report"]["status"] == "stopped" and state["report"]["error"] == "" and not state["can_apply"]
    busy.clear()
    tuner.start()
    assert wait_for(tuner)["report"]["verdict"] == "better"


def test_ends_when_it_costs_too_much(make):
    class Growing(Model):
        def chat(self, messages, tools=None, schema=None):
            self.tokens = 100 if self.asked < 24 else 1000
            return super().chat(messages, tools, schema)

    model = Growing()
    tuner = make(model)
    tuner.start()
    report = wait_for(tuner)["report"]
    assert report["status"] == "stopped" and "2 times the tokens" in report["error"] and model.asked < 24 + 36


def test_a_model_that_is_down_and_a_restart_meanwhile(make):
    model = Model()
    model.down = True
    tuner = make(model)
    tuner.start()
    report = wait_for(tuner)["report"]
    assert report["status"] == "stopped" and "is down" in report["error"]
    tuner._history.set_fact("tuning", report | {"status": "running"})
    assert make(Model()).state()["report"]["error"] == tuner_module.STOPPED


def test_changed_documents_end_it(make, monkeypatch):
    tuner = make(Model())
    real = Tuner._screen

    def screen(self, results):
        found = real(self, results)
        conn = store.connect(self._settings.index_path)
        store.replace_document(conn, store.Document("new.pdf", "x", "new"), ["More."])
        conn.close()
        return found

    monkeypatch.setattr(Tuner, "_screen", screen)
    tuner.start()
    assert "Documents were added" in wait_for(tuner)["report"]["error"]


def test_search_by_meaning_has_its_own_ways(make, monkeypatch):
    class ByMeaning:
        """The right page is the fifteenth."""

        words = False

        def pages(self, conn, query, doc_id, limit):
            rows = [{"doc_id": n, "title": "", "page": 1, "snippet": ""} for n in range(2, 16)]
            return (rows + [{"doc_id": 1, "title": "", "page": 1, "snippet": ""}])[:limit], []

    cut = []
    monkeypatch.setattr(tuner_module.meaning, "build_search", lambda settings: ByMeaning())
    monkeypatch.setattr(Tuner, "_cut", lambda self, conn, way: cut.append(way.size))
    tuner = make(Model())
    tuner._running = {}
    tuner._settings = replace(tuner._settings, search="meaning", finding=Finding())
    recorded = [{"sources": [{"path": "Ulm.pdf", "pages": [1]}], "steps": [{"name": "search", "args": {"query": "leave"}, "found": []}]}]
    tried, best = tuner._screen(recorded)
    assert cut == [600, 2400]  # sizes of piece are tried too, each with its own reading of the pages
    assert [t["found"] for t in tried] == [0, 1, 1, 0, 0] and best == [Finding(results=20), Finding(results=30)]
    assert tuner._screen([{"sources": [], "steps": []}]) == ([], [])
    tuner._running = None
