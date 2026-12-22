"""When to ingest, what is happening now, and the log of what was ingested."""

import json
import pickle
import subprocess
import sys
import threading
from collections import Counter, deque
from datetime import datetime, timedelta, timezone

from .. import store
from ..ingest import has_changes, summarise
from ..llm import LLM, OllamaLLM
from .agent_config import AgentConfig
from .jobs import Questions

LOGGED = ("added", "updated", "reindexed", "duplicate", "failed", "removed", "stopped")
KEEP = 500


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(when: datetime | None = None) -> str:
    return (when or _now()).isoformat(timespec="seconds")


class Ingestion:
    """One background thread: ingest at the start, on request, and when the folders change."""

    def __init__(self, config: AgentConfig, questions: Questions, llm: LLM):
        self._config, self._questions, self._llm = config, questions, llm
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._rescan = False
        self._stopping = False
        self._process: subprocess.Popen | None = None
        self._log_path = config.workspace / "logs" / "ingest.jsonl"
        self._log: deque[dict] = deque(self._read_log(), KEEP)
        self._state: dict = {
            "status": "idle",  # idle, checking, waiting, converting or summarising
            "current": None,
            "position": 0,
            "total": 0,
            "started_at": None,
            "finished_at": None,
            "next_check_at": None,
            "error": None,
            "missing": [],
        }

    def _read_log(self) -> list[dict]:
        entries = []
        try:
            with self._log_path.open(encoding="utf-8") as lines:
                for line in deque(lines, KEEP):
                    try:
                        entries.append(json.loads(line))
                    except ValueError:
                        continue  # a line cut short by a crash
        except OSError:
            pass
        return entries

    def start(self) -> None:
        threading.Thread(target=self._run, name="ingestion", daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            process = self._process
        self._wake.set()
        if process:
            process.kill()
            process.wait()

    def rescan(self) -> None:
        """Check every file again, including those that failed. Runs after any current run."""
        with self._lock:
            self._rescan = True
        self._wake.set()

    def state(self) -> dict:
        conn = store.connect(self._config.settings.db_path)
        try:
            files = Counter(row["status"] for row in store.file_records(conn).values())
        finally:
            conn.close()
        with self._lock:
            return self._state | {
                "rescan_requested": self._rescan,
                "questions_held": self._questions.paused,
                "watch_minutes": self._config.watch_minutes,
                "files": {name: files[name] for name in ("ingested", "duplicate", "failed")},
            }

    def log(self, limit: int = 100) -> list[dict]:
        """Newest first."""
        with self._lock:
            return list(reversed(self._log))[:limit]

    def _set(self, **values) -> None:
        with self._lock:
            self._state |= values

    def _record(self, event: dict) -> None:
        entry = {"time": _stamp()} | event
        with self._lock:
            self._log.append(entry)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        with self._log_path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _run(self) -> None:
        interval = self._config.watch_minutes * 60 or None
        first = True
        while not self._stopping:
            self._wake.clear()
            with self._lock:
                rescan, self._rescan = self._rescan, False
            try:
                self._once(rescan, retry_summaries=first or rescan)
            except Exception as exc:  # the watcher must survive anything
                self._fail(f"{type(exc).__name__}: {exc}")
            first = False
            next_check = _stamp(_now() + timedelta(seconds=interval)) if interval else None
            self._set(status="idle", current=None, position=0, total=0, next_check_at=next_check)
            self._wake.wait(interval)

    def _fail(self, error: str) -> None:
        with self._lock:
            repeated = self._state["error"] == error
            self._state["error"] = error
        if not repeated:  # a missing folder is found missing at every check
            self._record({"event": "stopped", "error": error})

    def _once(self, rescan: bool, retry_summaries: bool) -> None:
        settings = self._config.settings
        self._set(status="checking", next_check_at=None)
        conn = store.connect(settings.db_path)
        try:
            try:
                changed = rescan or has_changes(conn, settings)
            except FileNotFoundError as exc:
                return self._fail(str(exc))
            if changed:
                self._set(started_at=_stamp())
                finished = self._convert(rescan)
                self._set(finished_at=_stamp())
                if not finished:
                    return
            self._set(error=None)
            if self._config.summaries and (changed or retry_summaries) and not self._stopping:
                self._summarise(conn)
        finally:
            conn.close()

    def _convert(self, rescan: bool) -> bool:
        """Run the worker and follow its events. False if it did not finish."""
        worker_log = self._config.workspace / "logs" / "worker.log"
        worker_log.parent.mkdir(parents=True, exist_ok=True)
        finished = False
        with worker_log.open("wb") as errors:
            with self._lock:
                if self._stopping:
                    return False
                process = self._process = subprocess.Popen(
                    [sys.executable, "-m", "search_monkey.server.ingest_worker"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                )
            try:
                # Through the pipe, so that keys never show in the process list.
                process.stdin.write(pickle.dumps((self._config.settings, rescan)))
                process.stdin.flush()
                for line in process.stdout:
                    event = json.loads(line)
                    if event["event"] == "loading":
                        self._make_room()
                        process.stdin.write(b"go\n")
                        process.stdin.flush()
                    elif event["event"] == "finished":
                        finished = True
                        self._set(missing=event["missing"])
                    elif event["event"] == "stopped":
                        self._fail(event["error"])
                        return False
                    else:
                        self._follow(event)
            except BrokenPipeError:
                pass  # it died; reported below
            finally:
                process.stdin.close() if not process.stdin.closed else None
                process.wait()
                process.stdout.close()
                with self._lock:
                    self._process = None
                self._questions.resume()
        if not finished and not self._stopping:
            self._fail(
                f"The converter stopped unexpectedly (exit code {process.returncode}). "
                f"See {worker_log}, then re-scan to carry on."
            )
        return finished

    def _follow(self, event: dict) -> None:
        kind = event["event"]
        if kind == "start":
            self._set(total=event["total"])
        elif kind == "waiting":
            self._set(status="waiting")
        elif kind == "converting":
            self._set(status="converting", current=event["path"], position=event["position"])
        elif kind in LOGGED:
            self._record(event)

    def _make_room(self) -> None:
        """A local model and the converter may not fit in memory together."""
        if not self._config.pause_questions:
            return
        self._questions.pause()
        if isinstance(self._llm, OllamaLLM):
            self._llm.unload()

    def _summarise(self, conn) -> None:
        def follow(event: dict) -> None:
            self._set(status="summarising", current=event["path"],
                      position=event["position"], total=event["total"])

        for path, error in summarise(conn, self._config.settings, self._llm, events=follow).items():
            self._set(error=f"No summary for {path}: {error}")
