"""What an agent has done, in one SQLite file of its own: check runs and users' questions.

Unlike the workspace this cannot be rebuilt, so it is kept beside the agent file. Texts that
many runs share, such as the prompt, are stored once.
"""

import hashlib
import json
import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path

from .agent_config import ConfigError

VERSION = 5
TABLES = """
CREATE TABLE facts (name TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE texts (id TEXT PRIMARY KEY, body TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE setups (
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL UNIQUE,
    settings TEXT NOT NULL,
    prompt TEXT NOT NULL REFERENCES texts,
    instructions TEXT NOT NULL REFERENCES texts,
    documents TEXT NOT NULL REFERENCES texts
);
CREATE TABLE runs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT,
    outcome TEXT NOT NULL,
    error TEXT,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    setup INTEGER REFERENCES setups,
    correct INTEGER,
    total INTEGER NOT NULL,
    avg_seconds REAL,
    avg_tokens REAL,
    trial INTEGER NOT NULL DEFAULT 0
) WITHOUT ROWID;
CREATE INDEX runs_by_time ON runs (started_at);
CREATE TABLE results (
    run TEXT NOT NULL REFERENCES runs ON DELETE CASCADE,
    question_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    question TEXT NOT NULL,
    expected TEXT NOT NULL,
    answerable INTEGER NOT NULL,
    correct INTEGER NOT NULL DEFAULT 0,
    answer TEXT,
    error TEXT,
    cause TEXT,
    judge_reason TEXT,
    seconds REAL,
    tokens INTEGER,
    more TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (run, question_id)
) WITHOUT ROWID;
CREATE INDEX results_by_question ON results (question_id);
CREATE TABLE questions (
    number INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    asked_at TEXT NOT NULL,
    question TEXT NOT NULL,
    record TEXT NOT NULL,
    owner TEXT,
    datasources TEXT
);
CREATE INDEX questions_by_time ON questions (asked_at);
"""
DRAFTS = """
CREATE TABLE drafts (
    number INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    question TEXT NOT NULL,
    draft TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
);
"""
# What was tried to improve the agent, and what became of it.
ATTEMPTS = """
CREATE TABLE attempts (
    number INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    at TEXT NOT NULL,
    status TEXT NOT NULL,
    attempt TEXT NOT NULL
);
"""
TABLES += DRAFTS + ATTEMPTS
UPDATES = {  # by version
    2: "ALTER TABLE runs ADD COLUMN trial INTEGER NOT NULL DEFAULT 0;",
    # Who asked, and a JSON list of the datasources they could use then. Null: not known.
    3: "ALTER TABLE questions ADD COLUMN owner TEXT; ALTER TABLE questions ADD COLUMN datasources TEXT;",
    4: DRAFTS,
    5: ATTEMPTS,
}
# A question is for its owner, while they may still use all that it was answered from.
MINE = (
    "owner = ? AND datasources IS NOT NULL AND NOT EXISTS (SELECT 1 FROM json_each(datasources) "
    "WHERE value NOT IN (SELECT value FROM json_each(?)))"
)
WRONG = "json_extract(record, '$.feedback.right') = 0"
RESULT_COLUMNS = ("correct", "answer", "error", "cause", "judge_reason", "seconds", "tokens")
RUN_CHANGES = ("name", "note", "finished_at", "outcome", "error", "setup", "correct",
               "avg_seconds", "avg_tokens")


Reader = tuple[str, Iterable[str]]  # who is looking, and the datasources they may use; None: all


def _for(reader: Reader | None) -> tuple[str, tuple]:
    """What to add to a WHERE, and its values."""
    if reader is None:
        return "", ()
    owner, datasources = reader
    return f" AND {MINE}", (owner, json.dumps(sorted(datasources)))


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class History:
    """Raises ConfigError if the file cannot be used. Any thread may call it."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(mode=0o600)  # it holds what users asked
            self._db = sqlite3.connect(path, check_same_thread=False, timeout=10)
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA foreign_keys = ON")
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            if version > VERSION:
                raise ConfigError(f"{path} is from a newer version of search-monkey")
            if version == 0:
                self._db.executescript(f"BEGIN;{TABLES}PRAGMA user_version = {VERSION};COMMIT;")
            elif version < VERSION:
                changes = "".join(UPDATES[number] for number in range(version + 1, VERSION + 1))
                self._db.executescript(f"BEGIN;{changes}PRAGMA user_version = {VERSION};COMMIT;")
        except (OSError, sqlite3.Error) as exc:
            raise ConfigError(f"Cannot use the history in {path}: {exc}") from exc

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _rows(self, sql: str, *values) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, values).fetchall()

    def _write(self, sql: str, *values) -> None:
        with self._lock, self._db:
            self._db.execute(sql, values)

    # --- small facts

    def fact(self, name: str):
        rows = self._rows("SELECT value FROM facts WHERE name = ?", name)
        return json.loads(rows[0]["value"]) if rows else None

    def set_fact(self, name: str, value) -> None:
        self._write("INSERT OR REPLACE INTO facts VALUES (?, ?)", name, json.dumps(value))

    # --- check runs

    def _text(self, body: str) -> str:
        key = _digest(body)
        self._db.execute("INSERT OR IGNORE INTO texts VALUES (?, ?)", (key, body))
        return key

    def setup(self, settings: dict, prompt: str, instructions: str, documents: list[dict]) -> int:
        """The number of this combination, the same each time it is used."""
        listed = json.dumps(sorted(documents, key=lambda d: d["path"]), ensure_ascii=False)
        chosen = json.dumps(settings, sort_keys=True, ensure_ascii=False)
        key = _digest("\x00".join((chosen, prompt, instructions, listed)))
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR IGNORE INTO setups (key, settings, prompt, instructions, documents) "
                "VALUES (?, ?, ?, ?, ?)",
                (key, chosen, self._text(prompt), self._text(instructions), self._text(listed)),
            )
            return self._db.execute("SELECT id FROM setups WHERE key = ?", (key,)).fetchone()["id"]

    def get_setup(self, number: int) -> dict | None:
        rows = self._rows(
            "SELECT s.id, s.settings, p.body AS prompt, i.body AS instructions, d.body AS documents "
            "FROM setups s JOIN texts p ON p.id = s.prompt JOIN texts i ON i.id = s.instructions "
            "JOIN texts d ON d.id = s.documents WHERE s.id = ?", number,
        )
        if not rows:
            return None
        row = dict(rows[0])
        return row | {key: json.loads(row[key]) for key in ("settings", "documents")}

    def add_run(self, run: dict, questions: list[dict]) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO runs (id, started_at, outcome, provider, model, total, trial) "
                "VALUES (:id, :started_at, :outcome, :provider, :model, :total, :trial)",
                {"trial": False} | run,
            )
            self._db.executemany(
                "INSERT INTO results (run, question_id, position, question, expected, answerable) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [(run["id"], q["id"], n, q["question"], q["expected_answer"], q["answerable"])
                 for n, q in enumerate(questions)],
            )

    def change_run(self, run_id: str, **values) -> None:
        assert values and set(values) <= set(RUN_CHANGES)
        names = ", ".join(f"{name} = ?" for name in values)
        self._write(f"UPDATE runs SET {names} WHERE id = ?", *values.values(), run_id)

    def save_result(self, run_id: str, question_id: str, values: dict, more: dict) -> None:
        names = ", ".join(f"{name} = ?" for name in RESULT_COLUMNS)
        self._write(
            f"UPDATE results SET {names}, more = ? WHERE run = ? AND question_id = ?",
            *(bool(values.get(n)) if n == "correct" else values.get(n) for n in RESULT_COLUMNS),
            json.dumps(more, ensure_ascii=False), run_id, question_id,
        )

    def averages(self, run_id: str) -> dict:
        row = self._rows(
            "SELECT round(avg(seconds), 1) AS avg_seconds, round(avg(tokens)) AS avg_tokens "
            "FROM results WHERE run = ? AND answer IS NOT NULL", run_id,
        )[0]
        return dict(row)

    def runs(self) -> list[dict]:
        """Oldest first."""
        rows = self._rows("SELECT * FROM runs ORDER BY started_at, id")
        return [dict(row) | {"trial": bool(row["trial"])} for row in rows]

    def results(self, run_id: str) -> list[dict]:
        """One for each question, in order, including those that failed or were not reached."""
        rows = self._rows("SELECT * FROM results WHERE run = ? ORDER BY position", run_id)
        return [_result(row) for row in rows]

    def question_results(self, question_id: str, limit: int, offset: int = 0) -> tuple[list[dict], int, int]:
        """How a test question went in each finished run but trials, newest first; of how many, and how many right."""
        joined = "FROM results JOIN runs ON runs.id = run WHERE question_id = ? AND outcome = 'finished' AND NOT trial"
        with self._lock:
            counts = self._rows(
                f"SELECT count(*) AS total, coalesce(sum(results.correct), 0) AS correct {joined}", question_id
            )[0]
            rows = self._rows(
                f"SELECT results.* {joined} ORDER BY started_at DESC, runs.id DESC LIMIT ? OFFSET ?",
                question_id, limit, offset,
            )
        return [_result(row) | {"run": row["run"]} for row in rows], counts["total"], counts["correct"]

    def delete_runs(self, run_ids: Iterable[str]) -> None:
        """And whatever only they used."""
        with self._lock, self._db:
            self._db.executemany("DELETE FROM runs WHERE id = ?", [(i,) for i in run_ids])
            self._db.execute(
                "DELETE FROM setups WHERE id NOT IN (SELECT setup FROM runs WHERE setup IS NOT NULL) "
                "AND id < (SELECT max(id) FROM setups)"  # so that no number is given out twice
            )
            self._db.execute(
                "DELETE FROM texts WHERE id NOT IN (SELECT prompt FROM setups "
                "UNION SELECT instructions FROM setups UNION SELECT documents FROM setups)"
            )

    # --- drafts of test questions. Those decided on are kept, so that they are not offered again.

    def add_draft(self, draft: dict) -> None:
        self._write("INSERT INTO drafts (id, question, draft) VALUES (?, ?, ?)",
                    draft["id"], draft["question"], json.dumps(draft, ensure_ascii=False))

    def drafts(self, status: str) -> list[dict]:
        """Oldest first."""
        rows = self._rows("SELECT draft, status FROM drafts WHERE status = ? ORDER BY number", status)
        return [json.loads(row["draft"]) | {"status": row["status"]} for row in rows]

    def draft(self, draft_id: str) -> dict | None:
        rows = self._rows("SELECT draft, status FROM drafts WHERE id = ?", draft_id)
        return json.loads(rows[0]["draft"]) | {"status": rows[0]["status"]} if rows else None

    def draft_questions(self) -> list[str]:
        return [row["question"] for row in self._rows("SELECT question FROM drafts")]

    def draft_counts(self) -> dict:
        found = {row["status"]: row["n"] for row in self._rows("SELECT status, count(*) AS n FROM drafts GROUP BY status")}
        return {status: found.get(status, 0) for status in ("open", "good", "dropped")}

    def decide_draft(self, draft_id: str, status: str) -> bool:
        """False if there is no such draft, or it was decided on before."""
        with self._lock, self._db:
            changed = self._db.execute(
                "UPDATE drafts SET status = ? WHERE id = ? AND status = 'open'", (status, draft_id))
            return changed.rowcount == 1

    # --- what was tried to improve the agent

    def add_attempt(self, attempt: dict) -> None:
        """It has an id, at and status, and whatever else there is to say."""
        self._write("INSERT INTO attempts (id, at, status, attempt) VALUES (?, ?, ?, ?)",
                    attempt["id"], attempt["at"], attempt["status"], json.dumps(attempt, ensure_ascii=False))

    def change_attempt(self, attempt_id: str, **values) -> None:
        with self._lock:
            new = self.attempt(attempt_id) | values
            self._write("UPDATE attempts SET status = ?, attempt = ? WHERE id = ?",
                        new["status"], json.dumps(new, ensure_ascii=False), attempt_id)

    def attempt(self, attempt_id: str) -> dict | None:
        rows = self._rows("SELECT attempt FROM attempts WHERE id = ?", attempt_id)
        return json.loads(rows[0]["attempt"]) if rows else None

    def attempts(self, *statuses: str, limit: int = -1, offset: int = 0) -> tuple[list[dict], int]:
        """Newest first and without their logs, and how many there are in all. No statuses: all."""
        only = f"WHERE status IN ({', '.join('?' * len(statuses))})" if statuses else ""
        with self._lock:
            total = self._rows(f"SELECT count(*) AS n FROM attempts {only}", *statuses)[0]["n"]
            rows = self._rows(f"SELECT json_remove(attempt, '$.log') AS attempt FROM attempts {only} "
                              "ORDER BY number DESC LIMIT ? OFFSET ?", *statuses, limit, offset)
        return [json.loads(row["attempt"]) for row in rows], total

    def delete_attempts(self, before: str) -> None:
        """Those decided on before this time."""
        self._write("DELETE FROM attempts WHERE at < ? AND status NOT IN ('running', 'waiting')", before)

    # --- users' questions

    def add_questions(
        self, records: Iterable[dict], owner: str | None = None, datasources: Iterable[str] | None = None
    ) -> None:
        """Those already there are left as they are."""
        used = None if datasources is None else json.dumps(sorted(datasources))
        with self._lock, self._db:
            self._db.executemany(
                "INSERT OR IGNORE INTO questions (id, asked_at, question, record, owner, datasources) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [(r["id"], r["asked_at"], r["question"], json.dumps(r, ensure_ascii=False), owner, used)
                 for r in records],
            )

    def question(self, question_id: str, reader: Reader | None = None) -> dict | None:
        only, values = _for(reader)
        rows = self._rows(f"SELECT record FROM questions WHERE id = ?{only}", question_id, *values)
        return json.loads(rows[0]["record"]) if rows else None

    def last_question(self) -> int:
        """Its number. Later ones have higher numbers, and none is given twice."""
        return self._rows("SELECT coalesce(max(number), 0) AS n FROM questions")[0]["n"]

    def questions_after(self, number: int, limit: int) -> list[tuple[int, dict]]:
        """Of everyone, oldest first."""
        rows = self._rows("SELECT number, record FROM questions WHERE number > ? ORDER BY number LIMIT ?", number, limit)
        return [(row["number"], json.loads(row["record"])) for row in rows]

    def mark(self, question_id: str, name: str, value) -> bool:
        """Sets one field of a question's record. False if there is no such question."""
        with self._lock, self._db:
            changed = self._db.execute("UPDATE questions SET record = json_set(record, ?, json(?)) WHERE id = ?",
                                       (f"$.{name}", json.dumps(value, ensure_ascii=False), question_id))
            return changed.rowcount == 1

    def count_wrong(self) -> int:
        """Those marked wrong that nobody who runs the agent has dealt with."""
        return self._rows(f"SELECT count(*) AS n FROM questions WHERE {WRONG} "
                          "AND json_extract(record, '$.feedback.done') IS NULL")[0]["n"]

    def find_questions(
        self, text: str = "", limit: int = 50, offset: int = 0, reader: Reader | None = None,
        by: tuple[str | None] | None = None, wrong: bool = False,
    ) -> tuple[list[dict], int]:
        """Newest first, and how many there are in all. by: only from this owner, where (None,) is one not known.
        wrong: only those marked wrong."""
        only, values = _for(reader)
        if by is not None:
            only, values = f"{only} AND owner IS ?", (*values, *by)
        if wrong:
            only = f"{only} AND {WRONG}"
        # Plain text to look for, so its % and _ mean themselves.
        pattern = "%" + _escaped(text) + "%"
        with self._lock:
            total = self._rows(
                f"SELECT count(*) AS n FROM questions WHERE question LIKE ? ESCAPE '\\'{only}",
                pattern, *values,
            )[0]["n"]
            rows = self._rows(
                f"SELECT record FROM questions WHERE question LIKE ? ESCAPE '\\'{only} "
                "ORDER BY asked_at DESC, number DESC LIMIT ? OFFSET ?", pattern, *values, limit, offset,
            )
        return [json.loads(row["record"]) for row in rows], total


def _result(row: sqlite3.Row) -> dict:
    result = dict(row)
    more = json.loads(result.pop("more"))
    del result["run"], result["position"]
    result["id"] = result.pop("question_id")
    for name in ("answerable", "correct"):
        result[name] = bool(result[name])
    if result["answer"] is None and result["error"] is None:
        result["error"] = "It was not asked."
    return result | more


def _escaped(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
