"""The questions an agent is handling: a bounded queue answered by worker threads."""

import hashlib
import json
import os
import queue
import sqlite3
import sys
import threading
import uuid
from collections import OrderedDict
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime, timezone
from pathlib import Path

from .. import add_ons, agent, clock, store, trouble
from ..config import Settings
from ..llm import LLM, LLMError
from .access import UNRESTRICTED, Access, Principal
from .history import History

MAX_QUESTION_CHARS = 4000
MAX_CORRECTION = 2000  # characters
KEEP = 200  # finished questions kept in memory when they cannot be saved


class QueueFull(RuntimeError):
    pass


class NotReady(RuntimeError):
    pass


class NoAccess(RuntimeError):
    pass


NOT_THERE = "The earlier question is not there, or it is not yours. Ask without it, and say all that the answer needs."
NOTHING_TO_USE = "Not found. There are no documents that you have access to."


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Job:
    answer: agent.Answer  # filled in while the question is being answered
    status: str = "queued"  # queued, running, done or failed
    asked_at: str = field(default_factory=_now)
    finished_at: str | None = None
    error: str | None = None
    problem: dict | None = None  # the same for people: see trouble.explain
    paths: dict[int, str] = field(default_factory=dict)  # file of each document
    principal: Principal = UNRESTRICTED  # who asked, and what they may use
    follows: dict | None = None  # the id and text of the question before it in the conversation
    zone: str | None = None  # the time zone of who asked, if known
    finished: threading.Event = field(default_factory=threading.Event)

    @property
    def id(self) -> str:
        return self.answer.id

    def as_dict(self) -> dict:
        answer = self.answer
        done = self.status == "done"
        return {
            "id": self.id,
            "question": answer.question,
            "source": answer.source,
            "status": self.status,
            "asked_at": self.asked_at,
            "finished_at": self.finished_at,
            "answer": answer.text if done else None,
            "not_found": answer.not_found if done else None,
            "citations": [
                asdict(c) | {"path": self.paths.get(c.doc_id)} for c in answer.citations
            ] if done else [],
            "add_ons": list(answer.add_ons) if done else [],
            "skills": list(answer.skills) if done else [],
            "warnings": list(answer.flags),
            "tool_calls": agent.steps(list(answer.tool_calls), self.paths, list(answer.troubles)),
            "tokens": answer.prompt_tokens + answer.completion_tokens,
            "seconds": answer.seconds,
            "error": self.error,
            "problem": self.problem,
            "follows": self.follows,
        } | ({"asked_by": self.principal.id} if self.principal.id else {})


def _logged(path: Path, start: int) -> tuple[list[dict], int]:
    """Questions in the log from there on, and where it ends.

    The log is from versions without a history, and from the command line.
    """
    records = []
    try:
        with path.open("rb") as log:
            if log.seek(0, os.SEEK_END) < start:  # begun afresh
                start = 0
            log.seek(start)
            lines = log.readlines()
            end = log.tell()
    except OSError:
        return [], start
    names = {f.name for f in fields(agent.Answer)}
    for line in lines:
        try:
            record = json.loads(line)
            answer = agent.Answer(**{k: v for k, v in record.items() if k in names})
            answer.citations = [agent.Citation(**c) for c in answer.citations]
            answer.id = answer.id or hashlib.sha256(line).hexdigest()[:12]
            answer.source = answer.source or "cli"
            job = Job(answer, asked_at=record["time"], finished_at=record["time"])
            job.error = record.get("error") or (None if answer.text else "It did not finish.")
            job.status = "failed" if job.error else "done"
            records.append(job.as_dict())
        except (ValueError, KeyError, TypeError, AttributeError):
            continue  # a damaged line, or one from another version
    return records, end


def _visible(job: Job, principal: Principal) -> bool:
    return principal.may_see(job.principal.id, job.principal.datasources)


def _is_by(principal: Principal, record: dict) -> bool:
    return record.get("asked_by") == principal.id


def _reader(principal: Principal) -> tuple[str, frozenset[str]] | None:
    return None if principal.manage else (principal.id, principal.datasources)


class Questions:
    def __init__(
        self, settings: Settings, llm: LLM, history: History, concurrent: int = 1, queue_size: int = 50,
        access: Access | None = None,
    ):
        records, end = _logged(settings.log_path, history.fact("log_read") or 0)
        history.add_questions(records)
        history.set_fact("log_read", end)
        self._history, self._access = history, access
        self._settings, self._llm = replace(settings, log_path=None), llm
        self._waiting: queue.Queue[Job] = queue.Queue()
        self._room = concurrent + queue_size  # being answered, plus waiting
        self._jobs: OrderedDict[str, Job] = OrderedDict()  # those not in the history yet
        self._lock = threading.Lock()
        for number in range(concurrent):
            threading.Thread(target=self._work, name=f"questions-{number}", daemon=True).start()

    @property
    def llm(self) -> LLM:
        return self._llm

    def submit(
        self, question: str, source: str, principal: Principal = UNRESTRICTED, follows: str | None = None,
        zone: str | None = None,
    ) -> Job:
        """follows: the id of an earlier question that this one goes on from. zone: where the person is, as in zone_of. Raises ValueError, NotReady or QueueFull."""
        question = question.strip()
        if not question:
            raise ValueError("The question is empty.")
        if len(question) > MAX_QUESTION_CHARS:
            raise ValueError(f"The question is longer than {MAX_QUESTION_CHARS} characters.")
        before = None
        if follows:
            found = self._own(follows, principal)
            if not found:
                raise ValueError(NOT_THERE)
            if not found["finished_at"]:
                raise ValueError("The earlier question is still being answered. Wait for its answer first.")
            before = {"id": found["id"], "question": found["question"]}
        conn = store.connect(self._settings.index_path)
        try:
            if not store.document_hashes(conn):
                raise NotReady("No documents are indexed yet.")
        finally:
            conn.close()

        job = Job(
            agent.Answer(question, id=uuid.uuid4().hex[:12], source=source), principal=principal, follows=before,
            zone=self.zone_of(principal, zone),
        )
        with self._lock:
            finished = [j.id for j in self._jobs.values() if j.finished.is_set()]
            if len(self._jobs) - len(finished) >= self._room:
                raise QueueFull("Too many questions are waiting; try again later.")
            self._jobs[job.id] = job
            self._waiting.put(job)
            for old in finished[: max(0, len(finished) - KEEP)]:
                del self._jobs[old]
        if self._access:
            self._access.audit.write("ask", principal, question=job.id, by=source)
        return job

    def zone_of(self, principal: Principal, given: str | None) -> str | None:
        """The time zone of this person: the one given, or else the one of last time, as not all AI tools say it."""
        if not principal.id:  # it may be anyone
            return clock.valid(given)
        name = f"time_zone:{principal.id}"
        try:
            before, zone = self._history.fact(name), clock.valid(given)
            if zone and zone != before:
                self._history.set_fact(name, zone)
            return zone or before
        except sqlite3.Error:  # it cannot be kept now, which is no reason to refuse a question
            return clock.valid(given)

    def get(self, job_id: str, principal: Principal = UNRESTRICTED) -> dict | None:
        """None if there is none, or none for this person."""
        with self._lock:
            job = self._jobs.get(job_id)
        if job:
            return job.as_dict() if _visible(job, principal) else None
        return self._history.question(job_id, _reader(principal))

    def _own(self, job_id: str, principal: Principal) -> dict | None:
        """One that this person asked. Those who manage the agent see others' too, but do not go on from them."""
        record = self.get(job_id, principal)
        return record if record and _is_by(principal, record) else None

    def _earlier(self, job: Job) -> list[tuple[str, str]]:
        """What was said before in the conversation, oldest first, as far as the person may still see it."""
        said: list[tuple[str, str]] = []
        follows = job.follows
        while follows and len(said) < agent.EARLIER:
            record = self._own(follows["id"], job.principal)
            if record is None:
                if follows is job.follows:  # it may have been answered from what they may no longer use
                    raise NoAccess(NOT_THERE)
                break
            if record["answer"]:  # one that failed says nothing
                said.insert(0, (record["question"], record["answer"]))
            follows = record.get("follows")
        return said

    def find(
        self, text: str = "", limit: int = 200, offset: int = 0, principal: Principal = UNRESTRICTED,
        mine: bool = False, wrong: bool = False,
    ) -> tuple[list[dict], int]:
        """Newest first, and how many there are in all. mine: without those of others, which managers see too.
        wrong: only those marked wrong."""
        with self._lock:
            jobs = [job.as_dict() for job in reversed(self._jobs.values()) if _visible(job, principal)]
        now = [
            job for job in jobs
            if not wrong and text.casefold() in job["question"].casefold() and (not mine or _is_by(principal, job))
        ]
        found, total = self._history.find_questions(
            text, limit, max(0, offset - len(now)), _reader(principal), (principal.id,) if mine else None, wrong
        )
        ids = {job["id"] for job in now}  # one may have been saved a moment ago
        listed = now[offset:] + [record for record in found if record["id"] not in ids]
        return listed[:limit], len(now) + total

    def rate(self, question_id: str, principal: Principal, right: bool, text: str = "") -> dict | None:
        """What the person who asked says of the answer. None if it is not one of theirs. Raises ValueError."""
        record = self._own(question_id, principal)
        if record is None:
            return None
        if record["status"] != "done":
            raise ValueError("Only an answer can be marked right or wrong.")
        text = "" if right else " ".join(text.split())
        if len(text) > MAX_CORRECTION:
            raise ValueError(f"What it should have said can have {MAX_CORRECTION} characters.")
        feedback = {"right": right, "text": text, "at": _now()}
        if not self._history.mark(question_id, "feedback", feedback):
            raise ValueError("The answer is still being saved. Try again.")
        return record | {"feedback": feedback}

    def suggest_skill(self, question_id: str, principal: Principal) -> dict | None:
        """The person who asked wants a skill made from this answer. None if it is not one of theirs. Raises ValueError."""
        record = self._own(question_id, principal)
        if record is None:
            return None
        if record["status"] != "done" or record["not_found"]:
            raise ValueError("Only a question that got an answer can become a skill.")
        if record.get("feedback") and not record["feedback"]["right"]:
            raise ValueError("You marked this answer as wrong.")
        if not self._history.mark(question_id, "skill_suggested", _now()):
            raise ValueError("The answer is still being saved. Try again.")
        return record | {"skill_suggested": _now()}

    def done_with(self, question_id: str) -> bool:
        """Somebody who runs the agent has dealt with an answer marked wrong. False if there is none."""
        record = self._history.question(question_id)
        if not record or not record.get("feedback"):
            return False
        return self._history.mark(question_id, "feedback", record["feedback"] | {"done": _now()})

    def count_wrong(self) -> int:
        return self._history.count_wrong()

    def load(self) -> dict:
        with self._lock:
            states = [job.status for job in self._jobs.values()]
        return {"running": states.count("running"), "waiting": states.count("queued")}

    def change(self, **values) -> None:
        """From the next question on."""
        with self._lock:
            self._settings = replace(self._settings, **values)

    def busy(self) -> bool:
        """Whether any question is waiting or being answered."""
        with self._lock:
            return any(not job.finished.is_set() for job in self._jobs.values())

    def _work(self) -> None:
        while True:
            job = self._waiting.get()
            job.status = "running"
            status = "failed"
            try:
                self._answer(job)
                status = "done"
            except (LLMError, NoAccess) as exc:
                job.error, job.problem = str(exc), trouble.explain(exc)
            except Exception as exc:  # one bad question must not stop the worker
                job.error = f"{type(exc).__name__}: {exc}"
                job.problem = trouble.explain(exc) | {"detail": job.error}
            job.finished_at = _now()
            job.status = status
            try:
                self._history.add_questions([job.as_dict()], job.principal.id, job.principal.datasources)
                with self._lock:
                    self._jobs.pop(job.id, None)
            except sqlite3.Error as exc:  # it stays in memory
                print(f"  could not save a question: {exc}", file=sys.stderr, flush=True)
            job.finished.set()

    def _answer(self, job: Job) -> None:
        if self._access:  # it may have been taken away while the question waited
            principal = self._access.principal(job.principal.identity)
            if principal is None:
                raise NoAccess("You no longer have access to this agent.")
            job.principal = principal
        conn = store.snapshot(self._settings.index_path, job.principal.datasources)
        try:
            job.paths = {row["doc_id"]: row["path"] for row in store.list_documents(conn)}
            if not job.paths and job.principal.datasources is not None:
                job.answer.text, job.answer.not_found = NOTHING_TO_USE, True
                return
            allowed = job.principal.datasources
            settings = self._settings
            if allowed is not None:  # the model never gets the notes and skills on what the person may not see
                settings = replace(settings, notes=tuple(note for note in settings.notes if note[0] in allowed),
                                   skills=tuple(skill for skill in settings.skills if skill.sources <= allowed))
            agent.ask(conn, self._llm, job.answer.question, settings, job.answer, self._earlier(job),
                      add_ons.load(settings), job.zone)
        finally:
            conn.close()
