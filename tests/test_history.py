"""The agent's own database: opening it, and users' questions."""

import json
import sqlite3
import threading

import pytest

from search_monkey.config import Settings
from search_monkey.server.agent_config import ConfigError
from search_monkey.server.history import History
from search_monkey.server.jobs import Questions


def record(number, question="How much leave?"):
    return {"id": str(number), "asked_at": f"2026-01-01T00:00:{number:02}+00:00", "question": question}


def test_files_that_cannot_be_used(tmp_path):
    (tmp_path / "text.db").write_text("not a database, " * 100)
    with pytest.raises(ConfigError, match="Cannot use the history"):
        History(tmp_path / "text.db")
    history = History(tmp_path / "new.db")
    history._db.execute("PRAGMA user_version = 99")
    history.close()
    with pytest.raises(ConfigError, match="newer version"):
        History(tmp_path / "new.db")


def test_questions_are_found_page_by_page(tmp_path):
    history = History(tmp_path / "h.db")
    history.add_questions([record(1), record(2, "100% of it?"), record(3, "a_b"), record(2, "again")])
    history.close()
    history = History(tmp_path / "h.db")
    assert [q["id"] for q in history.find_questions()[0]] == ["3", "2", "1"]
    assert history.find_questions(limit=1, offset=2) == ([record(1)], 3)
    # Signs with a meaning in a search are only themselves here.
    assert [q["id"] for q in history.find_questions("%")[0]] == ["2"]
    assert [q["id"] for q in history.find_questions("_")[0]] == ["3"]
    assert history.find_questions("' OR 1=1 --") == ([], 0)
    assert history.question("2")["question"] == "100% of it?" and history.question("9") is None


def test_many_threads_at_once(tmp_path):
    history = History(tmp_path / "h.db")
    threads = [
        threading.Thread(target=lambda n=n: [history.add_questions([record(n * 10 + i)]) for i in range(10)])
        for n in range(5)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert history.find_questions()[1] == 50


def test_shared_texts_are_stored_once_and_go_with_their_last_run(tmp_path):
    history = History(tmp_path / "h.db")
    files = [{"path": "b", "sha256": "2"}, {"path": "a", "sha256": "1"}]
    one = history.setup({"model": "m"}, "prompt", "brief", files)
    assert history.setup({"model": "m"}, "prompt", "brief", files[::-1]) == one
    two = history.setup({"model": "n"}, "prompt", "brief", files)
    assert two != one and len(history._rows("SELECT * FROM texts")) == 3
    question = {"id": "q", "question": "?", "expected_answer": "!", "answerable": True}
    for run_id, setup in (("r1", one), ("r2", two)):
        history.add_run({"id": run_id, "started_at": run_id, "outcome": "running", "provider": "p",
                         "model": "m", "total": 1}, [question])
        history.change_run(run_id, setup=setup)
    history.delete_runs(["r1"])
    assert history.get_setup(one) is None and history.get_setup(two)["prompt"] == "prompt"
    assert [r["id"] for r in history.runs()] == ["r2"] and history.results("r1") == []


def test_the_old_log_is_taken_over_once(tmp_path):
    log = tmp_path / "q.jsonl"
    line = {"time": "2026-01-01T00:00:00+00:00", "question": "Old?", "text": "Yes [a, p. 1].", "id": "abc",
            "source": "rest", "citations": [{"doc_id": 1, "label": "a", "page": 1, "verified": True}]}
    log.write_text(json.dumps(line) + "\nrubbish\n")
    settings = Settings(tmp_path, tmp_path / "m", str(tmp_path / "index"), log_path=log)

    def start():
        return Questions(settings, None, History(tmp_path / "h.db"))

    found, total = start().find()
    assert total == 1 and found[0]["answer"] == "Yes [a, p. 1]." and found[0]["status"] == "done"
    with log.open("a") as out:  # asked from the command line since
        out.write(json.dumps(line | {"id": "", "source": "", "question": "New?"}) + "\n")
    assert [(q["question"], q["source"]) for q in start().find()[0]] == [("New?", "cli"), ("Old?", "rest")]
    assert start().find()[1] == 2


def test_a_question_that_cannot_be_saved_stays_in_memory(tmp_path, monkeypatch):
    settings = Settings(tmp_path, tmp_path / "m", str(tmp_path / "index"), log_path=tmp_path / "q.jsonl")
    from search_monkey import store

    conn = store.connect(settings.index_path)
    store.replace_document(conn, store.Document("a.pdf", "1", "a"), ["text"])
    history = History(tmp_path / "h.db")
    questions = Questions(settings, None, history)  # no model, so it fails

    def full(*args):
        raise sqlite3.OperationalError("disk is full")

    monkeypatch.setattr(history, "add_questions", full)
    job = questions.submit("Well?", "web")
    assert job.finished.wait(10)
    assert questions.get(job.id)["status"] == "failed" and questions.find()[1] == 1


def test_a_history_from_before_trials_is_brought_up_to_date(tmp_path):
    history = History(tmp_path / "h.db")
    history.add_run({"id": "r1", "started_at": "1", "outcome": "finished", "provider": "p", "model": "m", "total": 0}, [])
    history._db.executescript(
        "ALTER TABLE runs DROP COLUMN trial; ALTER TABLE questions DROP COLUMN owner; "
        "ALTER TABLE questions DROP COLUMN datasources; DROP TABLE drafts; DROP TABLE attempts; PRAGMA user_version = 1;"
    )
    history.close()
    for _ in range(2):
        history = History(tmp_path / "h.db")
        assert [(r["id"], r["trial"]) for r in history.runs()] == [("r1", False)]
        assert history.drafts("open") == [] and history.draft_counts() == {"open": 0, "good": 0, "dropped": 0}
        history.close()


def test_attempts_are_kept_and_forgotten(tmp_path):
    history = History(tmp_path / "h.db")
    history._db.executescript("DROP TABLE attempts; PRAGMA user_version = 4;")  # from the version before
    history.close()
    history = History(tmp_path / "h.db")
    for number, status in enumerate(("none", "waiting", "applied"), start=1):
        history.add_attempt({"id": str(number), "at": f"2026-01-0{number}", "status": status, "log": [{"text": "x"}], "title": "é"})
    found, total = history.attempts(limit=2)
    assert total == 3 and [one["id"] for one in found] == ["3", "2"] and "log" not in found[0]
    assert history.attempts("waiting", "none", offset=1)[0][0]["id"] == "1"
    history.change_attempt("1", status="done", result="fine")
    assert history.attempt("1") == {"id": "1", "at": "2026-01-01", "status": "done", "log": [{"text": "x"}], "title": "é", "result": "fine"}
    history.delete_attempts("2026-01-03")
    assert [one["id"] for one in history.attempts()[0]] == ["3", "2"] and history.attempt("1") is None  # what waits stays
