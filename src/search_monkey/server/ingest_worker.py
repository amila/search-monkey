"""Converts and indexes files in a process of its own.

Docling's memory goes back to the system when the process ends, and a crash in it does not
stop the agent. The parent sends the pickled configuration and then answers "go" when the
converter may be loaded. Events come back as one JSON object per line. If the parent dies,
its end of the pipe closes and the worker stops too.
"""

import json
import os
import pickle
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from .. import store
from ..ingest import ingest
from . import locks


class LazyConverter:
    """Loads Docling for the first file that needs it, one process at a time per machine."""

    def __init__(self, ocr: bool, waiting: Callable[[], None], ready: Callable[[], None]):
        self._ocr, self._waiting, self._ready = ocr, waiting, ready
        self._extract = None

    def __call__(self, path: Path) -> list[str]:
        if self._extract is None:
            self._lock = locks.converter(self._waiting)  # held until this process ends
            self._ready()
            from ..extract import DoclingExtractor

            self._extract = DoclingExtractor(ocr=self._ocr)
        return self._extract(path)


def main() -> None:
    # Libraries print to standard output; keep the event stream to ourselves.
    events_out = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)
    settings, rescan = pickle.load(sys.stdin.buffer)

    def emit(event: dict) -> None:
        events_out.write(json.dumps(event, ensure_ascii=False) + "\n")

    may_load = threading.Event()

    def listen() -> None:
        for _ in sys.stdin.buffer:
            may_load.set()
        os._exit(3)  # the agent is gone

    threading.Thread(target=listen, daemon=True).start()

    def ready() -> None:
        emit({"event": "loading"})
        may_load.wait()

    conn = store.connect(settings.db_path)
    try:
        extract = LazyConverter(settings.ocr, lambda: emit({"event": "waiting"}), ready)
        report = ingest(conn, settings, extract, events=emit, watching=not rescan)
        emit({"event": "finished", "missing": report.missing})
    except FileNotFoundError as exc:
        emit({"event": "stopped", "error": str(exc)})
    finally:
        conn.close()
    events_out.flush()
    os._exit(0)  # skip the slow teardown of the model libraries


if __name__ == "__main__":
    main()
