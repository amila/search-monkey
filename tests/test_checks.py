"""Test questions: the file, the schedule, the runs and the health they give."""

import json
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from search_monkey import store
from search_monkey.config import Settings
from search_monkey.llm import LLMError, Reply, ToolCall
from search_monkey.server import checks as checks_module
from search_monkey.server.agent_config import AgentConfig, ConfigError, load_agent
from search_monkey.server.checks import (
    HEADER, CheckConfig, CheckConflict, Checks, ChecksFile, _words, compare, could_be_chance,
    health, next_due, side_by_side,
)
from search_monkey.server.history import History

PAIR = {"question": "How much leave?", "expected": "23 days"}


def write(path, text):
    path.write_text(text, encoding="utf-8")
    return ChecksFile(path)


# --- the file


def test_reads_yaml_as_people_write_it(tmp_path):
    config = write(tmp_path / "c.yaml", """
every: Monday
at: 14:30
healthy: 90
deteriorating: 72.5
questions:
  - {question: "How many days?", expected: 23}
  - {question: "When?", expected: 2024-05-01}
  - {question: "Dental?", not_in_documents: true}
  - question: Where?
    expected: Paris
    sources: [{path: docs/a.pdf, pages: [1, 2]}]
""").config
    assert (config.every, config.at, config.healthy, config.deteriorating) == ("monday", "14:30", 90, 72.5)
    assert [q["expected"] for q in config.questions] == ["23", "2024-05-01", "", "Paris"]
    assert config.questions[2]["not_in_documents"] is True
    for text, every, at in (("every: off", "off", "02:00"), ("every: 6 h", "6h", "02:00"),
                            ("at: 02:05", "day", "02:05"), ("at: 9:05", "day", "09:05"), ("", "day", "02:00")):
        config = write(tmp_path / "c.yaml", text).config
        assert (config.every, config.at) == (every, at)
    assert ChecksFile(tmp_path / "none.yaml").config == CheckConfig()
    # Someone who chose a schedule gets just that one; otherwise a night without changes is left out.
    for text, left_out in (("", True), ("every: day", False), ("every: off", False),
                           ("only_after_changes: false", False), ("every: day\nonly_after_changes: true", True)):
        assert write(tmp_path / "c.yaml", text).config.only_after_changes is left_out


@pytest.mark.parametrize("text, problem", [
    ("every: fortnight", "every must be"),
    ("every: 1m", "every must be"),
    ("every: true", "every must be"),
    ("at: 25:00", "at must be"),
    ("at: 1500", "at must be"),
    ("healthy: 101", "healthy must be"),
    ("healthy: .nan", "healthy must be"),
    ("healthy: 60\ndeteriorating: 60", "lower than healthy"),
    ("tell_users: sometimes", "tell_users must be"),
    ("colour: red", "colour"),
    ("- a", "key: value"),
    ("a: [", "not valid YAML at line 1"),
    ("questions: {a: 1}", "must be a list"),
    ("questions: [{question: q}]", "question 1: expected is missing"),
    ("questions: [{question: q, expected: yes}]", "quotes"),
    ("questions: [{question: q, expected: a, not_in_documents: true}]", "not both"),
    ("questions: [{expected: a}]", "question is missing"),
    ("questions: [{question: q, expected: a}, {question: q, expected: b}]", "twice"),
    ("questions: [{question: q, expected: a, sources: [{path: a.pdf}]}]", "list of pages"),
    ("questions: [{question: q, expected: a, sources: [{path: a.pdf, pages: [0]}]}]", "list of pages"),
])
def test_refuses_a_wrong_file(tmp_path, text, problem):
    with pytest.raises(ConfigError, match=problem):
        write(tmp_path / "c.yaml", text)


def test_a_file_that_goes_wrong_leaves_the_last_good_one(tmp_path):
    file = write(tmp_path / "c.yaml", "healthy: 90")
    file.path.write_text("healthy: 900")
    assert file.refresh().healthy == 90 and "100 or less" in file.error
    with pytest.raises(CheckConflict, match="by hand"):
        file.save(file.version, {"tell_users": "never"})
    file.path.write_text("healthy: 70")
    assert file.refresh().healthy == 70 and file.error is None
    file.path.unlink()
    assert file.refresh() == CheckConfig()


def test_saving_keeps_the_rest_and_refuses_an_old_version(tmp_path):
    original = "# mine\nevery: day\nat: 14:30\nhealthy: 85\nquestions: [{question: 'Où?', expected: 'no'}]\n"
    file = write(tmp_path / "c.yaml", original)
    file.path.chmod(0o600)
    old = file.version
    file.save(old, {"tell_users": "always"})

    again = ChecksFile(file.path)
    assert again.config == file.config
    assert (again.config.at, again.config.healthy, again.config.tell_users) == ("14:30", 85, "always")
    assert again.config.questions[0]["expected"] == "no"
    text = file.path.read_text(encoding="utf-8")
    assert text.startswith(HEADER) and "Où?" in text and "sources" not in text.split(HEADER)[1]
    assert (tmp_path / "c.yaml.bak").read_text(encoding="utf-8") == original
    assert file.path.stat().st_mode & 0o777 == 0o600
    assert "\nonly_after_changes" not in text  # an earlier version would refuse the file
    file.save(file.version, {"only_after_changes": True})
    assert ChecksFile(file.path).config.only_after_changes
    file.save(file.version, {"only_after_changes": False})
    assert (file.config.every, ChecksFile(file.path).config.only_after_changes) == ("day", False)

    with pytest.raises(CheckConflict, match="has changed since"):
        file.save(old, {"questions": []})
    before = file.path.read_bytes()
    with pytest.raises(ConfigError):
        file.save(file.version, {"questions": [{"question": "q"}]})
    assert file.path.read_bytes() == before

    new = ChecksFile(tmp_path / "new.yaml")
    new.save("", {"questions": [PAIR]})
    assert ChecksFile(new.path).config.questions[0]["question"] == PAIR["question"]


def test_the_file_is_named_after_the_agent_file(tmp_path):
    text = "datasources: [docs]\nagent_workspace: out\n"
    for name, wanted in (("agent.yaml", "checks.yaml"), ("hr.yaml", "hr.checks.yaml")):
        (tmp_path / name).write_text(text)
        assert load_agent(tmp_path / name).checks_path == (tmp_path / wanted).resolve()
    assert load_agent(tmp_path / "hr.yaml").page_edits is True
    (tmp_path / "hr.yaml").write_text(text + "server: {host: 0.0.0.0, auth_token: t}\n")
    assert load_agent(tmp_path / "hr.yaml").page_edits is False
    (tmp_path / "hr.yaml").write_text(text + "server: {host: 0.0.0.0, auth_token: t, page_edits: true}\n")
    assert load_agent(tmp_path / "hr.yaml").page_edits is True


def test_the_example_works():
    config = ChecksFile(Path(__file__).parents[1] / "examples" / "checks.yaml").config
    assert (config.every, config.at) == ("day", "02:00")
    assert [q["expected"] for q in config.questions] == ["1,577", ""]


# --- the schedule


def local(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute).astimezone()  # the 21st is a Monday


@pytest.mark.parametrize("every, last, since, due", [
    ("off", local(21, 5), local(20, 0), None),
    ("day", None, local(21, 1), local(21, 2)),
    ("day", None, local(21, 2), local(22, 2)),  # exactly then: the next one
    ("day", local(21, 2, 1), local(1, 0), local(22, 2)),
    ("day", local(21, 1), local(1, 0), local(21, 2)),  # a run by hand does not replace it
    ("day", local(1, 2), local(21, 9), local(22, 2)),  # a new schedule has no past
    ("monday", None, local(21, 3), local(28, 2)),
    ("friday", local(21, 3), local(1, 0), local(25, 2)),
    ("6h", local(21, 3), local(1, 0), local(21, 9)),
    ("6h", None, local(21, 3), local(21, 3)),
])
def test_next_due(every, last, since, due):
    assert next_due(CheckConfig(every=every), last, since) == due


def test_a_missed_time_is_due_at_once():
    assert next_due(CheckConfig(every="day"), local(18, 2), local(1, 0)) < local(21, 9)


# --- health


@pytest.mark.parametrize("correct, total, status, score", [
    (4, 5, "healthy", 80), (3, 5, "deteriorating", 60), (2, 5, "poor", 40),
    (797, 1000, "deteriorating", 79), (599, 1000, "poor", 59), (0, 1, "poor", 0), (1, 1, "healthy", 100),
])
def test_health_at_the_thresholds(correct, total, status, score):
    run = {"correct": correct, "total": total, "finished_at": "2026-12-22T12:00:00+00:00"}
    found = health(CheckConfig(), run)
    assert (found["status"], found["score"]) == (status, score)
    assert f"{status}: {correct} of {total}" in found["message"] and "Dec 2026" in found["message"]


def test_compare_names_what_changed():
    def r(id, correct, expected="x"):
        return {"id": id, "question": id.upper(), "expected": expected, "correct": correct}

    found = compare(
        [r("a", True), r("b", True), r("c", False), r("d", False), r("gone", True)],
        [r("a", True), r("b", False, "y"), r("c", True), r("d", False), r("new", True)],
        {"model": "m1", "corpus_sha": "1"}, {"model": "m2", "corpus_sha": "1"},
    )
    assert {k: [q["id"] for q in v] for k, v in found.items() if k != "conditions"} == {
        "right_right": ["a"], "right_wrong": ["b"], "wrong_right": ["c"], "wrong_wrong": ["d"],
        "added": ["new"], "removed": ["gone"],
    }
    assert found["right_wrong"][0]["expected_changed"] and found["conditions"] == ["model"]


@pytest.mark.parametrize("worse, better, chance", [
    (0, 0, True), (0, 5, True), (0, 6, False), (6, 0, False), (1, 7, True), (1, 8, False), (10, 10, True),
    (0, 500, False),
])
def test_what_could_be_chance(worse, better, chance):
    assert could_be_chance(worse, better) is chance


def test_only_shared_questions_are_compared():
    def r(id, correct, expected="x", answer="a"):
        return {"id": id, "question": id, "expected": expected, "answerable": True, "correct": correct,
                "answer": answer, "seconds": 2.0, "tokens": 10}

    found = side_by_side(
        [r("a", True), r("b", True), r("c", False), r("changed", True), r("gone", True)],
        [r("a", True), r("b", False), r("c", False, answer=None), r("changed", False, "y"), r("new", True)],
    )
    assert [q["id"] for q in found["questions"]] == ["a", "b", "c"]
    assert {q["question"] for q in found["left_out"]} == {"changed", "gone", "new"}
    assert (found["worse"], found["better"], found["could_be_chance"]) == (1, 0, True)
    assert found["totals"]["before"] == {"correct": 2, "avg_seconds": 2.0, "avg_tokens": 10.0}
    assert found["totals"]["after"]["correct"] == 1
    assert side_by_side([r("a", True)], [r("b", True, answer=None)])["totals"]["after"]["avg_tokens"] is None


def test_prompts_are_compared_by_word():
    assert _words("same", "same") is None
    parts = _words("Be brief.\n\nCite pages.", "Be very brief.\n\nCite pages.")
    assert parts == [["same", "Be "], ["added", "very "], ["same", "brief.\n\nCite pages."]]
    parts = _words("one two", "")
    assert parts == [["removed", "one two"]]


# --- running


class Model:
    """Reads page 1 and says 23 days; marks an answer right if 23 was expected."""

    model = "fake"

    def __init__(self):
        self.failing = {}  # text in a question: how many more times it fails

    def chat(self, messages, tools=None, schema=None):
        text = messages[1]["content"]
        for word in self.failing:
            if word in text and self.failing[word]:
                self.failing[word] -= 1
                raise LLMError(f"{word} is down")
        if schema:
            right = "Expected answer: 23" in text
            return Reply(json.dumps({"reason": "compared", "correct": right}))
        if "Dental" in text and messages[-1]["role"] == "tool":
            return Reply("Not found.")
        if messages[-1]["role"] == "tool":
            return Reply("They get 23 days [doc 1, p. 1].")
        return Reply("", [ToolCall("read_pages", {"doc_id": 1, "start": 1, "end": 1})])


@pytest.fixture
def make(tmp_path):
    made, histories = [], []

    def build(text, model=None, busy=lambda: False, documents=True):
        out = tmp_path / "out"
        settings = Settings(tmp_path, out / "c.json", str(out / "index"), log_path=out / "q.jsonl", data_dir=out)
        if documents:
            conn = store.connect(settings.index_path)
            store.replace_document(conn, store.Document("a.pdf", "1", "a"), ["Leave is 23 days."])
            conn.close()
        config = AgentConfig(tmp_path / "agent.yaml", "a", "", out, settings)
        if text is not None:
            config.checks_path.write_text(text)
        histories.append(History(config.history_path))
        checks = Checks(config, model or Model(), ChecksFile(config.checks_path), histories[-1], busy)
        made.append(checks)
        return checks

    yield build
    for checks in made:
        checks.stop()


def until(condition):
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "took too long"
        time.sleep(0.01)


def run_now(checks):
    before = len(checks.state()["runs"])
    checks.request()
    until(lambda: (s := checks.state()) and len(s["runs"]) > before and not s["running"])
    return checks.state()["runs"][0]


THREE = """questions:
  - {question: "How much leave?", expected: 23 days, sources: [{path: a.pdf, pages: [1]}]}
  - {question: "How much sick leave?", expected: Ten weeks}
  - {question: "Dental cover?", not_in_documents: true}
"""


def test_a_run_gives_health_and_is_kept(make, tmp_path):
    checks = make(THREE)
    assert checks.health()["status"] == "unknown" and checks.state()["next_run_at"]
    checks.start()
    run = run_now(checks)
    assert (run["outcome"], run["correct"], run["total"], run["score"], run["status"]) == (
        "finished", 2, 3, 66, "deteriorating")
    details = checks.run_details(run["id"])
    assert [r["correct"] for r in details["results"]] == [True, False, True]
    assert details["results"][1]["cause"] == "answer wrong" and details["changes"] is None
    assert details["results"][1]["judge_reason"] == "compared"
    assert not (tmp_path / "out/q.jsonl").exists()  # apart from users' questions

    checks.file.path.write_text(THREE.replace("Ten weeks", "23 days") + "healthy: 100\n")
    second = run_now(checks)
    assert second["status"] == "healthy"
    changes = checks.run_details(second["id"])["changes"]
    assert [q["question"] for q in changes["wrong_right"]] == ["How much sick leave?"]
    assert changes["wrong_right"][0]["expected_changed"] and changes["previous"] == run["id"]
    assert changes["conditions"] == [] and len(changes["right_right"]) == 2
    checks.stop()

    again = make(None)
    assert [r["id"] for r in again.state()["runs"]] == [second["id"], run["id"]]
    assert again.health()["score"] == 100
    assert again.run_details("../../x") is None


def test_results_say_which_skill_they_tested(make):
    from search_monkey.agent import Skill

    class Follows(Model):
        def chat(self, messages, tools=None, schema=None):
            reply = super().chat(messages, tools, schema)
            return Reply(reply.content + "\n\nSkill used: Work out leave") if "23 days [" in (reply.content or "") and "sick" not in messages[1]["content"] else reply

    checks = make(THREE.replace("{question: ", "{skill: s1, question: ", 2).replace('{question: "Dental', '{skill: gone, question: "Dental'), Follows())
    checks.skills = lambda: {"s1": "Work out leave"}
    checks.start()
    results = [r.get("skill") for r in checks.run_details(run_now(checks)["id"])["results"]]
    assert results == [{"name": "Work out leave", "used": False, "followed": False}] * 2 + [None]  # notes and skills are turned off

    checks.change(skills=(Skill(frozenset({"a"}), "Work out leave", "Leave", "Look."),))
    results = [r.get("skill") for r in checks.run_details(run_now(checks)["id"])["results"]]
    assert [(one["used"], one["followed"]) for one in results[:2]] == [(True, True), (True, False)]
    assert checks.question_details(checks.run_details(checks.state()["runs"][0]["id"])["results"][0]["id"], 5)["results"][0]["skill"]["followed"]
    assert checks.state()["skills"] == {"s1": "Work out leave"} and checks.state()["questions"][0]["skill"] == "s1"


def test_notices_follow_the_setting(make):
    checks = make(THREE)
    checks.start()
    assert checks.notice() is None  # not checked yet, and not known to be unhealthy
    run_now(checks)
    assert checks.notice()["status"] == "deteriorating"
    for setting, healthy, told in (("never", 90, False), ("always", 50, True), ("when_not_healthy", 50, False)):
        low = "deteriorating: 20\n"
        checks.file.path.write_text(f"{THREE}tell_users: {setting}\nhealthy: {healthy}\n{low}")
        assert bool(checks.notice()) is told


def test_a_question_that_fails_is_asked_once_more(make):
    model = Model()
    model.failing = {"sick": 1}
    checks = make(THREE.replace("Ten weeks", "23 days"), model)
    checks.start()
    assert run_now(checks)["correct"] == 3
    model.failing = {"sick": 2}
    run = run_now(checks)
    assert (run["outcome"], run["correct"], run["total"]) == ("finished", 2, 3)
    assert checks.run_details(run["id"])["results"][1]["error"] == "sick is down"


def test_a_check_that_cannot_be_done_leaves_the_health(make):
    model = Model()
    checks = make(THREE, model)
    checks.start()
    run_now(checks)
    model.failing = {"": 99}
    run = run_now(checks)
    assert run["outcome"] == "stopped" and "is down" in run["error"]
    assert checks.health()["correct"] == 2
    assert len(checks.run_details(run["id"])["results"]) == 3


def test_many_failures_spread_out_count_as_wrong(make):
    names = ["bad1", "ok1", "bad2", "ok2", "bad3", "ok3", "bad4"]
    model = Model()
    model.failing = {n: 99 for n in names if n.startswith("bad")}
    checks = make("questions:\n" + "".join(f"  - {{question: {n}, expected: 23 days}}\n" for n in names), model)
    checks.start()
    run = run_now(checks)
    assert (run["outcome"], run["correct"], run["total"]) == ("finished", 3, 7)


def test_without_documents(make):
    checks = make(THREE, documents=False)
    checks.start()
    assert "No documents" in run_now(checks)["error"]


def test_gives_way_to_other_work(make):
    busy = threading.Event()
    busy.set()
    checks = make(THREE, busy=busy.is_set)
    checks.start()
    checks.request()
    until(lambda: (checks.state()["running"] or {}).get("waiting"))
    with pytest.raises(CheckConflict, match="already"):
        checks.request()
    assert checks.state()["running"]["position"] == 0
    busy.clear()
    until(lambda: checks.state()["runs"][0]["outcome"] == "finished")


def test_nothing_to_ask(make):
    checks = make("every: 5m\n")
    assert checks.state()["next_run_at"] is None
    with pytest.raises(CheckConflict, match="no test questions"):
        checks.request()


def test_the_schedule_runs_by_itself_and_not_again_after_a_restart(make):
    checks = make("every: 6h\n" + THREE)
    checks.start()
    until(lambda: checks.state()["runs"] and checks.state()["runs"][0]["outcome"] == "finished")
    due = datetime.fromisoformat(checks.state()["next_run_at"])
    assert timedelta(hours=5.9) < due - datetime.now(timezone.utc) < timedelta(hours=6.1)
    checks.stop()
    again = make(None)
    assert again.state()["next_run_at"] == checks.state()["next_run_at"]


def test_a_night_without_changes_is_left_out(make, monkeypatch):
    checks = make("every: 6h\nonly_after_changes: true\n" + THREE)
    checks.start()
    until(lambda: checks.state()["runs"] and checks.state()["runs"][0]["outcome"] == "finished")
    assert not checks._changed() and checks.state()["skipped_at"] is None
    checks.stop()

    def in_the_past(checks):  # so that the next one is due
        run = checks._runs[max(checks._runs)]
        run["started_at"] = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat()

    again = make(None)
    in_the_past(again)
    again.start()
    until(lambda: again.state()["skipped_at"])
    state = again.state()
    assert len(state["runs"]) == 1 and state["error"] is None
    # The next look is a full interval away, also for a change that comes right after, and after a restart.
    assert datetime.fromisoformat(state["next_run_at"]) - datetime.now(timezone.utc) > timedelta(hours=5.9)
    again.stop()
    assert make(None).state()["skipped_at"] == state["skipped_at"]

    busy = [True]
    later = make(None, busy=lambda: busy[0])
    in_the_past(later)
    later._history.set_fact("check_skipped", None)
    conn = store.connect(later._settings.index_path)
    store.replace_document(conn, store.Document("b.pdf", "2", "b"), ["Travel is by rail."])
    conn.close()
    monkeypatch.setattr(checks_module, "POLL_SECONDS", 0.05)
    later.start()
    time.sleep(0.2)
    assert len(later.state()["runs"]) == 1  # files may still be being read
    busy[0] = False
    until(lambda: len(later.state()["runs"]) == 2 and later.state()["runs"][0]["outcome"] == "finished")


def test_what_counts_as_a_change(make):
    checks = make(THREE)
    assert checks._changed()  # never checked
    checks.start()
    run_now(checks)
    assert not checks._changed()
    usual = checks._settings
    for settings in (replace(usual, model="other"), replace(usual, instructions="Be brief."), replace(usual, max_tool_calls=99)):
        checks._settings = settings
        assert checks._changed()
    checks._settings = usual
    checks.file.path.write_text(THREE.replace("23 days", "24 days"))
    checks.file.refresh()
    assert checks._changed()
    checks.file.path.write_text(THREE)
    checks.file.refresh()
    conn = store.connect(usual.index_path)
    store.replace_document(conn, store.Document("a.pdf", "9", "a"), ["Leave is 25 days."])
    conn.close()
    assert checks._changed()


def test_a_run_cut_short_by_a_stop(make):
    checks = make(THREE, busy=lambda: True)
    checks.start()
    checks.request()
    until(lambda: checks.state()["running"])
    checks.stop()
    assert checks.state()["runs"][0]["outcome"] == "stopped"
    # And one where the agent had no time to say so.
    checks._history.change_run(checks.state()["runs"][0]["id"], outcome="running", error=None)
    runs = make(None).state()["runs"]
    assert len(runs) == 1 and "stopped during" in runs[0]["error"]


def test_a_run_keeps_what_the_agent_was_and_did(make):
    checks = make(THREE)
    checks.start()
    first, second = run_now(checks), run_now(checks)
    assert first["setup"] == second["setup"] and first["avg_seconds"] is not None
    details = checks.run_details(first["id"])
    setup = details["setup_details"]
    assert setup["settings"]["model"] == checks._settings.model and "{catalogue}" in setup["prompt"]
    assert setup["documents"] == [{"path": "a.pdf", "sha256": "1"}]
    result = details["results"][0]
    assert result["sources"] == [{"path": "a.pdf", "pages": [1]}] and result["pages_read"] == [["a.pdf", 1]]
    assert result["steps"][0].pop("at") >= 0 and result["steps"] == [
        {"name": "read_pages", "args": {"doc_id": 1, "start": 1, "end": 1}, "path": "a.pdf", "failed": False}]

    conn = store.connect(checks._settings.index_path)
    store.replace_document(conn, store.Document("b.pdf", "2", "b"), ["More."])
    conn.close()
    third = run_now(checks)
    assert third["setup"] != first["setup"]
    assert checks.run_details(third["id"])["changes"]["conditions"] == ["documents"]
    assert [r["id"] for r in checks.list_runs(1, 1)[0]] == [second["id"]] and checks.list_runs(1)[1] == 3


def test_two_runs_and_one_question_over_time(make):
    checks = make(THREE)
    checks.start()
    first = run_now(checks)
    checks._settings = replace(checks._settings, instructions="Be brief.", max_tool_calls=3)
    second = run_now(checks)
    found = checks.compare_runs(first["id"], second["id"])
    assert (found["before"]["id"], found["after"]["id"]) == (first["id"], second["id"])
    assert len(found["questions"]) == 3 and not found["left_out"] and found["could_be_chance"]
    assert found["setup"]["instructions"] == [["added", "Be brief."]] and found["setup"]["prompt"] is None
    assert [s["name"] for s in found["setup"]["settings"]] == ["max_tool_calls"]
    assert found["setup"]["documents"] == {"added": [], "removed": [], "changed": []}
    assert checks.compare_runs(first["id"], "x") is None

    wrong = next(r for r in found["questions"] if r["question"] == "How much sick leave?")
    history = checks.question_details(wrong["id"], 10)
    assert (history["total"], history["correct"]) == (2, 0)
    assert [r["run"]["id"] for r in history["results"]] == [second["id"], first["id"]]
    assert len(checks.question_details(wrong["id"], 1, 1)["results"]) == 1
    assert checks.question_details("x", 10) is None


def test_a_run_can_be_named(make):
    checks = make(THREE)
    checks.start()
    run = run_now(checks)
    assert checks.describe(run["id"], " shorter  prompt ", "why\nnot") and not checks.describe("x", "", "")
    with pytest.raises(ValueError):
        checks.describe(run["id"], "x" * 101, "")
    assert make(None).state()["runs"][0]["name"] == "shorter prompt"


def test_old_runs_go_but_never_the_one_behind_the_health(make):
    checks = make(THREE)
    checks.start()
    runs = [run_now(checks) for _ in range(3)]
    checks.stop()
    long_ago = "2020-01-01T00:00:0{}+00:00"
    db = checks._history._db
    with db:
        for n, run in enumerate(runs):
            db.execute("UPDATE runs SET started_at = ? WHERE id = ?", (long_ago.format(n), run["id"]))
    again = make(THREE)
    again._forget_old_runs()
    assert len(again.state()["runs"]) == 3  # everything is kept unless told otherwise
    again.file.path.write_text("keep_runs: 30d\n" + THREE)
    again.file.refresh()
    again._forget_old_runs()
    assert [r["id"] for r in again.state()["runs"]] == [runs[2]["id"]] and again.health()["correct"] == 2
    assert again.run_details(runs[0]["id"]) is None and not again._history.results(runs[0]["id"])
    assert again.run_details(runs[2]["id"])["setup_details"]


@pytest.mark.parametrize("value", ["0d", "30", "2w", "-1d", "ever"])
def test_keep_runs_must_make_sense(tmp_path, value):
    path = tmp_path / "checks.yaml"
    path.write_text(f"keep_runs: {value}\n")
    with pytest.raises(ConfigError, match="keep_runs"):
        ChecksFile(path)


# --- trials


def trial_now(checks, model="fake", prompt="Be brief."):
    before = checks.list_runs(1)[1]
    checks.try_change(model, prompt)
    until(lambda: checks.list_runs(1)[1] > before and not checks.state()["running"])
    return checks.list_runs(1)[0][0]


def test_a_trial_leaves_the_live_agent_alone(make, monkeypatch):
    class Other(Model):
        """Never finds anything, and must not be asked to mark that."""

        model = "other"

        def chat(self, messages, tools=None, schema=None):
            assert not schema, "the live model marks trials"
            assert "Be brief." in messages[0]["content"]
            reply = super().chat(messages, tools)
            return reply if reply.tool_calls else Reply("Not found.")

    built = []
    monkeypatch.setattr(checks_module, "build_llm", lambda settings: built.append(settings.model) or Other())
    checks = make("every: 1h\n" + THREE)
    checks.start()  # a new interval begins with a check
    until(lambda: (s := checks.state())["runs"] and not s["running"])
    live = checks.state()["runs"][0]
    due, health_before = checks.state()["next_run_at"], checks.health()
    trial = trial_now(checks, " other ")
    assert (trial["trial"], trial["model"], trial["correct"], trial["outcome"]) == (True, "other", 1, "finished")
    assert "status" not in trial and built == ["other"]
    state = checks.state()
    assert checks.health() == health_before and state["next_run_at"] == due
    assert [r["id"] for r in state["runs"]] == [live["id"]] and state["live"]["instructions"] == ""
    assert checks._settings.model != "other"
    assert [r["id"] for r in checks.list_runs(9, trials=True)[0]] == [trial["id"]]

    details = checks.run_details(trial["id"])
    assert details["changes"]["previous"] == live["id"] and "model" in details["changes"]["conditions"]
    assert yaml.safe_load(details["agent_lines"]) == {"llm": {"model": "other"}, "meta_prompt": "Be brief."}
    assert checks.compare_runs(live["id"], trial["id"])["worse"] == 1
    assert checks.question_details(details["results"][0]["id"], 9)["total"] == 1

    # The next check is compared with the last one of the live agent, not with the trial.
    assert checks.run_details(run_now(checks)["id"])["changes"]["previous"] == live["id"]
    assert make(None).list_runs(9, trials=True)[1] == 1


def test_a_trial_of_only_the_prompt_uses_the_same_model(make, monkeypatch):
    monkeypatch.setattr(checks_module, "build_llm", lambda settings: pytest.fail("built another"))
    checks = make(THREE)
    checks.start()
    prompt = "Line one:\n  - indented\n\nLast: yes # no comment"
    lines = checks.run_details(trial_now(checks, checks._settings.model, prompt)["id"])["agent_lines"]
    assert lines.startswith("meta_prompt: |") and yaml.safe_load(lines) == {"meta_prompt": prompt}
    assert checks.health()["status"] == "unknown"


@pytest.mark.parametrize("model, prompt, problem", [
    ("", "x", "name of a model"), ("a b", "x", "name of a model"), ("../x", "x", "name of a model"),
    ("m", "x" * 50_001, "longer"), (None, " ", "Change the model or the prompt"),
])
def test_trials_that_make_no_sense(make, model, prompt, problem):
    checks = make(THREE)
    with pytest.raises(ValueError, match=problem):
        checks.try_change(checks._settings.model if model is None else model, prompt)


def test_a_trial_can_be_stopped(make):
    busy = threading.Event()
    checks = make(THREE, busy=busy.is_set)
    with pytest.raises(CheckConflict):
        checks.stop_trial()
    checks.try_change(checks._settings.model, "x")
    checks.stop_trial()  # before it began
    assert not checks.state()["requested"]
    busy.set()  # so that it waits
    checks.start()
    checks.try_change(checks._settings.model, "x")
    until(lambda: checks.state()["running"])
    with pytest.raises(CheckConflict):
        checks.request()
    checks.stop_trial()
    until(lambda: not checks.state()["running"])
    run = checks.list_runs(1)[0][0]
    assert run["outcome"] == "stopped" and "stopped from the page" in run["error"]
    busy.clear()
    assert run_now(checks)["outcome"] == "finished" and not checks.state()["stopping"]


def test_a_trial_with_a_model_that_fails(make, monkeypatch):
    def none(settings):
        raise LLMError("no such model")

    monkeypatch.setattr(checks_module, "build_llm", none)
    checks = make(THREE)
    checks.start()
    run = trial_now(checks, "nothing")
    assert run["outcome"] == "stopped" and run["error"] == "no such model"
    assert checks.health()["status"] == "unknown"
