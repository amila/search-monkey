"""When to ingest, what is happening now, and the log of what was ingested."""

import json
import pickle
import subprocess
import sys
import threading
import time
from collections import Counter, deque
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from .. import chunks, figures, meaning, store
from ..config import Finding
from ..ingest import (find_sources, find_unsupported, format_unsupported, has_changes, has_pictures, read_figures,
                      summarise)
from ..llm import LLM, LLMError, build_embedder
from . import designer
from .agent_config import AgentConfig
from .notes import Notes

LOGGED = ("added", "updated", "duplicate", "failed", "removed", "stopped")
KEEP = 500
ENOUGH = 5  # documents: a way of cutting that was made from fewer is made once more


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(when: datetime | None = None) -> str:
    return (when or _now()).isoformat(timespec="seconds")


class Ingestion:
    """One background thread: ingest at the start, on request, and when the folders change."""

    def __init__(self, config: AgentConfig, llm: LLM):
        self._config, self._llm = config, llm
        self.notes: Notes | None = None  # set by serve
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._rescan = False
        self._stopping = False
        self._checked = False  # whether the folders have been gone through since the start
        self._process: subprocess.Popen | None = None
        self._summaries_due = True
        self._pictures_due = True
        self._by_meaning = config.settings.search != "words"
        self._vectors_due = self._by_meaning
        self._redesign = False  # asked for by a person
        self._design_error: str | None = None
        self._picture_error: str | None = None  # stays until they are tried again
        self._broken_off = False  # summaries or pictures were left for new files, so go round again at once
        self._log_path = config.workspace / "logs" / "ingest.jsonl"
        self._log: deque[dict] = deque(self._read_log(), KEEP)
        self._state: dict = {
            "status": "idle",  # idle, checking, converting, embedding, summarising, picturing or designing
            "current": None,
            "current_since": None,  # when work on it began
            "position": 0,
            "total": 0,
            "started_at": None,
            "finished_at": None,
            "next_check_at": None,
            "error": None,
            "meaning_error": None,  # why the model that search by meaning needs did not work
            "missing": [],
            "unsupported": "",  # a sentence on the files that are not read, if any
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

    def cut_as(self, finding: Finding, again: bool) -> None:
        """Tuning chose another size for the pieces of pages. again: they may have to be made, so look at once."""
        with self._lock:
            self._config = replace(self._config, settings=replace(self._config.settings, finding=finding))
            self._vectors_due |= again and self._by_meaning
        if again:
            self._wake.set()

    def rescan(self) -> None:
        """Check every file again, including those that failed. Runs after any current run."""
        with self._lock:
            self._rescan = True
        self._wake.set()

    def state(self) -> dict:
        conn = store.connect(self._config.settings.index_path)
        try:
            files = Counter(row["status"] for row in store.file_records(conn).values())
            waiting = len(self.unlearned(conn))
        finally:
            conn.close()
        with self._lock:
            return self._state | {
                "rescan_requested": self._rescan,
                "watch_minutes": self._config.watch_minutes,
                "files": {name: files[name] for name in ("ingested", "duplicate", "failed")} | ({"unlearned": waiting} if self._by_meaning else {}),
            }

    def unlearned(self, conn) -> set[str]:
        """The files that were read, but have yet to be learned before they can be found by meaning."""
        with self._lock:
            settled = self._state["status"] == "idle" and not self._vectors_due
        if not self._by_meaning or settled:
            return set()
        try:
            return meaning.unlearned(conn, self._config.settings)
        except LLMError:
            return set()

    def steps(self, conn, path: str) -> list[dict] | None:
        """What has been done to one file that was read, and what is still to do. None: there is no such file.

        The state of a step is done, now or waiting.
        """
        record = store.file_records(conn).get(path)
        doc = next((doc for doc in store.list_documents(conn) if doc["path"] == path), None)
        if not record or record["status"] != "ingested" or not doc:
            return None
        with self._lock:
            state, log = dict(self._state), list(self._log)
        settings = self._config.settings

        def step(name: str, finished: bool, working: str, **more) -> dict:
            current = state["current"] or ""
            # Pictures are told by page: "report.pdf p. 3".
            now = not finished and state["status"] == working and (
                current == path or working == "picturing" and current.startswith(f"{path} "))
            since = {"since": state["current_since"]} if now else {}
            return {"name": name, "state": "done" if finished else "now" if now else "waiting"} | since | more

        seconds = next((event.get("seconds") for event in reversed(log)
                        if event.get("path") == path and event["event"] in ("added", "updated")), None)
        found = [step("read", True, "converting", pages=doc["page_count"], seconds=seconds)]
        if self._by_meaning:
            try:
                learned = meaning.pages_learned(conn, settings, doc)
                problem = state["meaning_error"] if learned < doc["page_count"] else None
                found.append(step("meaning", learned >= doc["page_count"], "embedding",
                                  done=learned, pages=doc["page_count"], problem=problem))
            except LLMError as exc:
                found.append(step("meaning", False, "embedding", problem=str(exc)))
        if self._config.summaries:
            found.append(step("describe", bool(doc["summary"]), "summarising"))
        if settings.vision_model and has_pictures(path):
            entry = read_figures(settings).get(doc["sha256"])
            counts = {"done": len(entry["pages"]), "pictures": len(entry["found"])} if entry else {}
            found.append(step("pictures", figures.is_complete(entry, figures.reader_id(settings)), "picturing", **counts))
        return found

    def busy(self) -> bool:
        """Whether files are being read or summarised, or have yet to be looked at.

        Reading pictures does not count: it can take hours, and the text is there already.
        """
        with self._lock:
            return not self._checked or self._state["status"] in (
                "checking", "converting", "embedding", "summarising"
            )

    def log(self, limit: int = 100) -> list[dict]:
        """Newest first."""
        with self._lock:
            return list(reversed(self._log))[:limit]

    def _set(self, **values) -> None:
        with self._lock:
            current = values.get("current", self._state["current"])
            if current != self._state["current"] or values.get("status", self._state["status"]) != self._state["status"]:
                values["current_since"] = _stamp() if current else None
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
                self._once(rescan, retry=first or rescan)
            except Exception as exc:  # the watcher must survive anything
                self._fail(f"{type(exc).__name__}: {exc}")
            first = False
            self._checked = True
            again, self._broken_off = self._broken_off, False
            if again:
                continue  # without a moment of idle, in which a check would begin
            next_check = _stamp(_now() + timedelta(seconds=interval)) if interval else None
            self._set(status="idle", current=None, position=0, total=0, next_check_at=next_check)
            self._wake.wait(interval)

    def _fail(self, error: str) -> None:
        with self._lock:
            repeated = self._state["error"] == error
            self._state["error"] = error
        if not repeated:  # a missing folder is found missing at every check
            self._record({"event": "stopped", "error": error})

    def _once(self, rescan: bool, retry: bool) -> None:
        settings = self._config.settings
        self._summaries_due |= retry
        self._pictures_due |= retry
        self._set(status="checking", next_check_at=None)
        conn = store.connect(settings.index_path)
        try:
            try:
                found = find_sources(settings)
                self._set(missing=found[1])
                changed = rescan or has_changes(conn, settings, found)
            except FileNotFoundError as exc:
                return self._fail(str(exc))
            unsupported = find_unsupported(settings)
            self._set(unsupported=format_unsupported(unsupported) if unsupported else "")
            if changed:
                self._set(started_at=_stamp())
                finished = self._work("files", rescan)
                self._set(finished_at=_stamp())
                if not finished:
                    return
            self._set(error=self._picture_error)
            self._vectors_due |= changed and self._by_meaning
            self._summaries_due |= changed
            self._pictures_due |= changed
            if self._vectors_due and not self._stopping:
                self._embed(conn)  # before the summaries, since nothing is found without it
            if self._config.summaries and self._summaries_due and not self._stopping:
                self._summarise(conn)
            if not self._stopping:
                conn.tidy()
        finally:
            conn.close()
        if self._broken_off:
            return  # the new files come before the pictures
        if settings.vision_model and self._pictures_due and not self._stopping:
            self._picture_error = None
            self._set(error=None)
            self._work("pictures")
            self._pictures_due = self._broken_off
            if self._by_meaning and not self._stopping:  # for the text that was added
                conn = store.connect(settings.index_path)
                try:
                    self._embed(conn)
                finally:
                    conn.close()
        if settings.chunks == "custom" and not (self._vectors_due or self._broken_off or self._stopping):
            self._design()

    def _new_files(self, since: float) -> bool:
        """Whether files are waiting. Summaries and pictures can take hours, and are broken off for them."""
        with self._lock:
            if self._rescan:
                return True
        interval = self._config.watch_minutes * 60
        if not interval or time.monotonic() - since < interval:
            return False
        conn = store.connect(self._config.settings.index_path)
        try:
            return has_changes(conn, self._config.settings)
        except FileNotFoundError:
            return False
        finally:
            conn.close()

    def _work(self, task: str, rescan: bool = False) -> bool:
        """Run the worker and follow its events. False if it did not finish."""
        checked = time.monotonic()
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
                process.stdin.write(pickle.dumps((self._config.settings, task, rescan)))
                process.stdin.flush()
                for line in process.stdout:
                    event = json.loads(line)
                    if event["event"] == "finished":
                        finished = True
                        if task == "files":
                            self._set(missing=event["missing"])
                        if failed := event.get("failed"):
                            place, error = next(iter(failed.items()))
                            more = f" (and {len(failed) - 1} more)" if len(failed) > 1 else ""
                            self._picture_error = f"Pictures not read in {place}{more}: {error}"
                            self._set(error=self._picture_error)
                    elif event["event"] == "stopped":
                        self._fail(event["error"])
                        return False
                    else:
                        self._follow(event)
                    if task == "pictures" and event["event"] == "picture":
                        if self._new_files(checked):
                            self._broken_off = True
                            process.kill()  # what it has read is saved
                            return False
                        if time.monotonic() - checked >= self._config.watch_minutes * 60:
                            checked = time.monotonic()
            except BrokenPipeError:
                pass  # it died; reported below
            finally:
                process.stdin.close() if not process.stdin.closed else None
                process.wait()
                process.stdout.close()
                with self._lock:
                    self._process = None
        if not finished and not self._stopping:
            self._fail(
                f"Reading the files stopped unexpectedly (exit code {process.returncode}). "
                f"See {worker_log}, then re-scan to carry on."
            )
        return finished

    def _follow(self, event: dict) -> None:
        kind = event["event"]
        if kind == "start":
            self._set(total=event["total"])
        elif kind == "converting":
            self._set(status="converting", current=event["path"], position=event["position"])
        elif kind == "picture":
            self._set(status="picturing", current=event["path"],
                      position=event["position"], total=event["total"])
        elif kind in LOGGED:
            self._record(event)

    def _embed(self, conn) -> None:
        def follow(event: dict) -> None:
            self._set(status="embedding", current=event["path"],
                      position=event["position"], total=event["total"])

        settings = self._config.settings
        self._vectors_due = True  # also if this is cut short
        design = chunks.read_design(settings.data_dir) if settings.chunks == "custom" else {}
        try:
            embedder = build_embedder(settings)
            following = chunks.settled(settings, "next") if design.get("next") else None
            failed = meaning.prepare(conn, settings, embedder, events=follow, beside=following)
            if following and not failed:  # questions go on with the way before it until this is done
                failed = meaning.prepare(
                    conn, following, embedder, events=follow, beside=settings,
                    adopt=lambda: chunks.write_design(settings.data_dir, design | {"use": design["next"], "next": None}))
        except LLMError as exc:
            failed = {"any document": str(exc)}
        self._vectors_due = bool(failed)  # tried again at the next check
        self._set(meaning_error=next(iter(failed.values())) if failed else None)
        if failed:
            path, error = next(iter(failed.items()))
            self._set(error=f"{path} cannot be searched by meaning yet: {error}")

    # --- a way of cutting for these documents

    def design(self) -> dict:
        """What was worked out, and whether it is being worked out again."""
        settings = self._config.settings
        with self._lock:
            again, error = self._redesign, self._design_error
        return {"chunks": settings.chunks, "requested": again, "error": error,
                "design": chunks.read_design(settings.data_dir) or None}

    def redesign(self) -> None:
        """Raises ValueError unless the agent is to work out its own way."""
        if not self._by_meaning or self._config.settings.chunks != "custom":
            raise ValueError("Set chunks to custom first.")
        with self._lock:
            self._redesign = True
        self._wake.set()

    def _design(self) -> None:
        """At the first documents, once more when there are enough to choose samples from, and when asked."""
        settings, folder = self._config.settings, self._config.settings.data_dir
        before = chunks.read_design(folder)
        conn = store.connect(settings.index_path)
        try:
            count, known = len(store.list_documents(conn)), before.get("count", 0)
            if not count or not (self._redesign or not known or known < ENOUGH <= count):
                return
            checked = time.monotonic()

            def pause() -> None:
                nonlocal checked
                if self._stopping:
                    raise designer.Stopped
                if self._new_files(checked):  # they may be better samples, and wait to be read
                    self._broken_off = True
                    raise designer.Stopped
                if time.monotonic() - checked >= self._config.watch_minutes * 60:
                    checked = time.monotonic()

            def tell(doing: str, position: int, total: int) -> None:
                self._set(status="designing", current=doing, position=position, total=total)

            view = store.snapshot(settings.index_path)
            try:
                found = designer.Design(view, self._llm, build_embedder(settings), pause, tell).run()
            except designer.Stopped:
                return
            except LLMError as exc:  # tried again at the next check
                self._design_error = str(exc)
                self._set(error=f"The way to cut up pages could not be worked out yet: {exc}")
                return
            except ValueError as exc:
                found = {"way": before.get("use") or {"chunks": "passages", "recipe": None}, "note": str(exc)}
            finally:
                view.close()
            self._redesign, self._design_error = False, None
            way = found.pop("way")
            chunks.write_design(folder, found | {
                "use": before.get("use"), "next": way, "count": count, "finished_at": _stamp()})
            self._embed(conn)
        finally:
            conn.close()

    def _summarise(self, conn) -> None:
        def follow(event: dict) -> None:
            self._set(status="summarising", current=event["path"],
                      position=event["position"], total=event["total"])

        checked = time.monotonic()

        def enough() -> bool:
            nonlocal checked
            if not self._stopping and self._new_files(checked):  # nothing can be found in them until they are read
                self._broken_off = True
            elif time.monotonic() - checked >= self._config.watch_minutes * 60:
                checked = time.monotonic()
            return self._stopping or self._broken_off

        failed = summarise(conn, self._config.settings, self._llm, events=follow, enough=enough)
        for path, error in failed.items():
            self._set(error=f"No summary for {path}: {error}")
        problem = None
        if self.notes and not failed and not enough():  # they are made from the summaries too
            problem = self.notes.learn(self._llm, enough, lambda source, position, total: follow(
                {"path": f"the subject of {source}", "position": position, "total": total}))
            if problem:
                self._set(error=problem)
        self._summaries_due = self._broken_off or bool(problem)
