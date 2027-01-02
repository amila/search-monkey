"""Tells the control plane that runs this agent how it is, every few seconds."""

import json
import sys
import threading
import urllib.request
from importlib.metadata import version

from .agent_config import AgentConfig
from .checks import Checks
from .improver import Improver
from .ingestion import Ingestion
from .jobs import Questions

EVERY = 10  # seconds
TIMEOUT = 5
INGEST = ("status", "current", "position", "total", "error", "meaning_error", "missing", "unsupported", "files")


class Heartbeat:
    def __init__(self, config: AgentConfig, questions: Questions, ingestion: Ingestion, checks: Checks, improver: Improver):
        self._url, self._secret = f"{config.control_url}/heartbeat", config.control_secret
        self._questions, self._ingestion, self._checks, self._improver = questions, ingestion, checks, improver
        self._stopping = threading.Event()
        self._reached = True

    def report(self) -> dict:
        ingest = self._ingestion.state()
        return {
            "version": version("search-monkey"),
            "health": self._checks.health(),
            "questions": self._questions.load(),
            "improvements": self._improver.news(),
            "ingest": {name: ingest[name] for name in INGEST},
        }

    def _send(self) -> None:
        request = urllib.request.Request(
            self._url, json.dumps(self.report()).encode(),
            {"Content-Type": "application/json", "Authorization": f"Bearer {self._secret}"},
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            response.read()

    def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                self._send()
                self._reached = True
            except Exception as exc:  # the agent carries on without the control plane
                if self._reached:  # once, not every few seconds
                    print(f"  cannot reach the control plane: {exc}", file=sys.stderr, flush=True)
                self._reached = False
            self._stopping.wait(EVERY)

    def start(self) -> None:
        threading.Thread(target=self._run, name="heartbeat", daemon=True).start()

    def stop(self) -> None:
        self._stopping.set()
