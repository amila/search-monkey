"""The questions an agent is handling: a bounded queue answered by worker threads."""

import json
import queue
import threading
import uuid
from collections import OrderedDict, deque
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone

from .. import agent, store
from ..config import Settings
from ..llm import LLM, LLMError

MAX_QUESTION_CHARS = 4000
KEEP = 200  # finished questions kept in memory; all of them are in the log


class QueueFull(RuntimeError):
    pass


class NotReady(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Job:
    answer: agent.Answer  # filled in while the question is being answered
    status: str = "queued"  # queued, running, done or failed
    asked_at: str = field(default_factory=_now)
    finished_at: str | None = None
    error: str | None = None
    paths: dict[int, str] = field(default_factory=dict)  # file of each cited document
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
            "warnings": list(answer.flags),
            "tool_calls": [{"name": c["name"], "args": c["args"]} for c in list(answer.tool_calls)],
            "tokens": answer.prompt_tokens + answer.completion_tokens,
            "seconds": answer.seconds,
            "error": self.error,
        }


def _history(settings: Settings) -> list[Job]:
    """Questions from before the last restart, and from the command line, out of the log."""
    jobs = []
    try:
        with settings.log_path.open(encoding="utf-8") as log:
            lines = deque(log, KEEP)
    except OSError:
        return []
    names = {f.name for f in fields(agent.Answer)}
    for line in lines:
        try:
            record = json.loads(line)
            answer = agent.Answer(**{k: v for k, v in record.items() if k in names})
            answer.citations = [agent.Citation(**c) for c in answer.citations]
            answer.id = answer.id or uuid.uuid4().hex[:12]
            answer.source = answer.source or "cli"
            job = Job(answer, asked_at=record["time"], finished_at=record["time"])
        except (ValueError, KeyError, TypeError, AttributeError):
            continue  # a damaged line, or one from another version
        job.error = record.get("error") or (None if answer.text else "It did not finish.")
        job.status = "failed" if job.error else "done"
        job.finished.set()
        jobs.append(job)
    return jobs


class Questions:
    def __init__(self, settings: Settings, llm: LLM, concurrent: int = 1, queue_size: int = 50):
        self._settings, self._llm = settings, llm
        self._waiting: queue.Queue[Job] = queue.Queue()
        self._room = concurrent + queue_size  # being answered, plus waiting
        self._jobs = OrderedDict((job.id, job) for job in _history(settings))
        self._lock = threading.Lock()
        self._turn = threading.Condition()
        self._running = 0
        self.paused = False
        for number in range(concurrent):
            threading.Thread(target=self._work, name=f"questions-{number}", daemon=True).start()

    def submit(self, question: str, source: str) -> Job:
        """Raises ValueError, NotReady or QueueFull."""
        question = question.strip()
        if not question:
            raise ValueError("The question is empty.")
        if len(question) > MAX_QUESTION_CHARS:
            raise ValueError(f"The question is longer than {MAX_QUESTION_CHARS} characters.")
        conn = store.connect(self._settings.db_path)
        try:
            if not store.document_hashes(conn):
                raise NotReady("No documents are indexed yet.")
        finally:
            conn.close()

        job = Job(agent.Answer(question, id=uuid.uuid4().hex[:12], source=source))
        with self._lock:
            finished = [j.id for j in self._jobs.values() if j.finished.is_set()]
            if len(self._jobs) - len(finished) >= self._room:
                raise QueueFull("Too many questions are waiting; try again later.")
            self._jobs[job.id] = job
            self._waiting.put(job)
            for old in finished[: max(0, len(finished) - KEEP)]:
                del self._jobs[old]
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def recent(self) -> list[Job]:
        """Newest first."""
        with self._lock:
            return list(reversed(self._jobs.values()))

    def pause(self) -> None:
        """Start no more questions, and return once those being answered are done."""
        with self._turn:
            self.paused = True
            self._turn.wait_for(lambda: not self._running)

    def resume(self) -> None:
        with self._turn:
            self.paused = False
            self._turn.notify_all()

    def _work(self) -> None:
        while True:
            job = self._waiting.get()
            with self._turn:
                self._turn.wait_for(lambda: not self.paused)
                self._running += 1
            job.status = "running"
            status = "failed"
            try:
                self._answer(job)
                status = "done"
            except LLMError as exc:
                job.error = str(exc)
            except Exception as exc:  # one bad question must not stop the worker
                job.error = f"{type(exc).__name__}: {exc}"
            job.finished_at = _now()
            job.status = status
            job.finished.set()
            with self._turn:
                self._running -= 1
                self._turn.notify_all()

    def _answer(self, job: Job) -> None:
        conn = store.snapshot(self._settings.db_path)
        try:
            agent.ask(conn, self._llm, job.answer.question, self._settings, job.answer)
            job.paths = {row["doc_id"]: row["path"] for row in store.list_documents(conn)}
        finally:
            conn.close()
