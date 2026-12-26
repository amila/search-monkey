"""Reads files or their pictures in a process of its own, so that a crash does not stop the agent.

The parent sends the pickled configuration and what to do, "files" or "pictures". Events come back as one JSON object per line. If
the parent dies, its end of the pipe closes and the worker stops too.
"""

import json
import os
import pickle
import sys
import threading

from .. import store
from ..extract import extract
from ..ingest import ingest, read_pictures
from ..llm import build_vision_llm
from ..remote import forget_fetched


def main() -> None:
    # Libraries print to standard output; keep the event stream to ourselves.
    events_out = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)
    settings, task, rescan = pickle.load(sys.stdin.buffer)

    def emit(event: dict) -> None:
        events_out.write(json.dumps(event, ensure_ascii=False) + "\n")

    def listen() -> None:
        sys.stdin.buffer.read()
        os._exit(3)  # the agent is gone

    threading.Thread(target=listen, daemon=True).start()

    forget_fetched(settings)  # of a run that was cut short
    try:
        conn = store.connect(settings.index_path)
        try:
            if task == "pictures":
                failed = read_pictures(conn, settings, build_vision_llm(settings), events=emit)
                done = {"failed": failed}
            else:
                report = ingest(conn, settings, extract, events=emit, watching=not rescan)
                done = {"missing": report.missing}
        finally:
            conn.close()
        emit({"event": "finished"} | done)
    except (FileNotFoundError, store.IndexBusy, store.IndexUnusable) as exc:
        emit({"event": "stopped", "error": str(exc)})
    forget_fetched(settings)
    events_out.flush()
    os._exit(0)  # the listening thread is still waiting for input


if __name__ == "__main__":
    main()
