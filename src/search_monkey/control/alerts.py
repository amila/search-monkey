"""Tells people through webhooks when an agent fails or its health drops, when it is well again, and when it has found an improvement.

What was told last is kept with the agent, so that a restart of the control plane says nothing twice.
Only the agent's name and what happened are sent: errors can hold text from documents.

It also tells when someone who runs the agents gets at what is in them; see announce().
"""

import json
import queue
import sys
import threading
import time
from collections import defaultdict, deque

import httpx

from .db import Database
from .passwords import Passwords, VaultError
from .settings import ControlSettings

WAITS = (5, 30)  # seconds before each new try
MOST = 12  # alerts an hour for each agent, whatever it reports
WORSE = {"healthy": 0, "deteriorating": 1, "poor": 2}
TROUBLE = {
    "failing": "stopped working and is being started again",
    "crashed": "keeps failing and is not started again",
    "not responding": "runs, but does not respond",
}
IMPROVED = {  # the last thing that came of a night, at most one each
    "waiting": ("improvement_waiting", "has found an improvement, which waits for you under Monitor and improve"),
    "applied": ("improvement_applied", "has improved itself. What it changed is under Monitor and improve"),
    "undone": ("improvement_undone", "took back a change of its own, as more answers went wrong after it"),
}


def news(told: dict, status: dict) -> tuple[dict, list[tuple[str, str]]]:
    """What to remember now, and what to say, as (event, sentence)."""
    trouble, health = told.get("trouble", ""), told.get("health", "")
    state, said = status["state"], []
    now = trouble
    if state in ("running", "stopped"):
        now = ""
    elif state in ("crashed", "not responding"):
        now = state
    elif state == "starting" and status["failures"]:
        now = "failing"
    if now != trouble:
        if now:
            said.append((now.replace(" ", "_"), TROUBLE[now]))
        elif state == "running":
            said.append(("recovered", "is running again"))
    found = status["report"].get("health", {}) if state == "running" else {}
    if found.get("status") in WORSE:
        level = found["status"]
        score = f" ({found['score']}% of its test questions are right)" if found.get("score") is not None else ""
        if WORSE[level] > WORSE.get(health, 0):
            said.append(("health_dropped", f"is in {level} health{score}"))
        elif level == "healthy" and WORSE.get(health, 0):
            said.append(("health_recovered", f"is healthy again{score}"))
        health = level
    known = told.get("improvement", 0)
    found = status["report"].get("improvements", {}) if state == "running" else {}
    number = found.get("number")
    if number is not None and number != known:
        # A lower number is from an agent whose history was lost, and no news.
        if number > known and found.get("event") in IMPROVED:
            said.append(IMPROVED[found["event"]])
        known = number
    return {"trouble": now, "health": health} | ({"improvement": known} if known else {}), said


class Alerts:
    def __init__(self, settings: ControlSettings, db: Database, http: httpx.Client | None = None, sleep=time.sleep):
        self._settings, self._db, self._sleep = settings, db, sleep
        self._passwords = Passwords(settings.vault, db, settings.box)
        # Redirects are not followed: the address that an administrator gave is the only one used.
        self._http = http or httpx.Client(timeout=10, follow_redirects=False, trust_env=False)
        self._waiting: queue.Queue = queue.Queue(1000)
        self._sent: dict[str, deque] = defaultdict(lambda: deque(maxlen=MOST))

    # --- where to

    def webhooks(self) -> list[dict]:
        """Without their addresses, which often hold a secret."""
        return self._db.rows("SELECT name, host, sent_at, problem FROM webhooks ORDER BY name")

    # --- what happens

    def look(self, agent: dict, name: str, status: dict) -> None:
        told = json.loads(agent["told"] or "{}")
        now, said = news(told, status)
        if now != told:
            self._db.set(agent["id"], told=json.dumps(now))
        for event, sentence in said:
            self.tell(agent["id"], name, event, sentence)

    def tell(self, agent_id: str, name: str, event: str, sentence: str) -> None:
        recent, now = self._sent[agent_id], time.time()
        if len(recent) == MOST and now - recent[0] < 3600:
            return
        recent.append(now)
        self._put(event, f"{name} {sentence}.", f"#agent/{agent_id}", agent_id, name)

    def announce(self, event: str, text: str, place: str, agent_id: str = "", name: str = "") -> None:
        """Without a limit, or someone could use it up first so that nobody hears of what they do next."""
        self._put(event, text, place, agent_id, name)

    def _put(self, event: str, text: str, place: str, agent_id: str, name: str) -> None:
        link = f"{self._settings.public_url}/{place}"
        message = {
            "event": event, "agent": agent_id, "name": name, "message": text, "link": link, "time": int(time.time()),
            # As chat services want it: Slack and Mattermost read text, Discord content.
            "text": f"{text} {link}", "content": f"{text} {link}",
        }
        for hook in self._db.rows("SELECT name FROM webhooks"):
            try:
                self._waiting.put_nowait((hook["name"], message))
            except queue.Full:
                return

    # --- sending

    def send(self, hook: str, message: dict) -> str:
        """One try. The problem, or nothing."""
        row = self._db.row("SELECT * FROM webhooks WHERE name = ?", hook)
        if row is None:
            return ""
        try:
            response = self._http.post(self._passwords.open(row["url"]), json=message)
            problem = "" if response.is_success else f"It answered with status {response.status_code}"
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            problem = f"It cannot be reached ({type(exc).__name__})"  # without the address
        except VaultError as exc:
            problem = str(exc).rstrip(".")
        if problem:
            self._db.write("UPDATE webhooks SET problem = ? WHERE name = ?", problem, hook)
        else:
            self._db.write("UPDATE webhooks SET problem = '', sent_at = ? WHERE name = ?", time.time(), hook)
        return problem

    def _deliver(self, hook: str, message: dict) -> None:
        for wait in (*WAITS, None):
            if not self.send(hook, message):
                return
            if wait is not None:
                self._sleep(wait)
        self._db.log("control plane", "alert not delivered", message["agent"], hook)

    def _run(self) -> None:
        while True:
            job = self._waiting.get()
            try:
                self._deliver(*job)
            except Exception as exc:
                print(f"  alerts: {type(exc).__name__}", file=sys.stderr, flush=True)

    def begin(self) -> None:
        threading.Thread(target=self._run, name="alerts", daemon=True).start()
