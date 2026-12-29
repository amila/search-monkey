"""Makes what runs match what is wanted, over and over, whoever or whatever changed it."""

import hashlib
import json
import secrets
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .agents import Folders, providers_of
from .alerts import Alerts
from .db import Database
from .launcher import Driver, LaunchError, NoAnswer
from .passwords import Passwords, VaultError
from .settings import ControlSettings
from .stores import Stores, share_of

EVERY = 2  # seconds
FRESH = 35  # a heartbeat is due every 10 seconds, so three were missed
STARTING = 120  # how long an agent may take to its first heartbeat
WAITS = (5, 10, 20, 40, 80)  # seconds before each new try after a crash
STEADY = 300  # after running this long, earlier crashes are forgotten
LEARNING = ("converting", "embedding", "summarising", "picturing", "designing")  # what an agent says while it learns
PROVEN = 30  # after running this long and reporting, a new version of search-monkey is kept
LOOK_AT_IMAGES = 30


def decide(agent: dict, container: dict | None, now: float, steady: bool = False, trial: str = "") -> str | None:
    """What to do next for one agent: launch, restart, stop, crashed, forgive, accept, revert or nothing.

    trial: how it does with a new version of search-monkey, good or bad, once that is known.
    """
    running = bool(container and container["running"])
    if agent["wanted"] == "stopped":
        return "stop" if running else None
    if agent["restart"]:
        return "restart"
    if running:
        if container["launch"] != agent["launch"]:
            return "restart"  # from a launch that was cut short, so its secret is not known
        if agent["image_before"] and trial:
            return "accept" if trial == "good" else "revert"
        return "forgive" if agent["failures"] and steady else None
    if agent["launch"] != agent["ended"]:
        return "crashed"
    if agent["failures"] > len(WAITS):
        return None  # given up, until someone starts it
    return "launch" if now >= agent["next_try"] else None


def state_of(agent: dict, container: dict | None, heard: float | None, since: float, now: float) -> str:
    """In a word, for people. since: when the agent, or this control plane, started."""
    running = bool(container and container["running"])
    if agent["wanted"] == "stopped":
        return "stopping" if running else "stopped"
    if not running:
        return "crashed" if agent["failures"] > len(WAITS) else "starting"
    if agent["restart"]:
        return "starting"
    if heard is not None and now - heard <= FRESH:
        return "running"
    return "starting" if heard is None and now - since <= STARTING else "not responding"


class Supervisor:
    def __init__(self, settings: ControlSettings, db: Database, driver: Driver, clock=time.time,
                 alerts: Alerts | None = None):
        self._alerts = alerts
        self._images, self._images_at = {"current": "", "built": {}}, 0.0
        self._settings, self._db, self._driver, self._clock = settings, db, driver, clock
        self._folders = Folders(settings.data_dir)
        self._stores = Stores(Passwords(settings.vault, db, settings.box), db, None)
        self._lock = threading.Lock()
        self._busy: set[str] = set()
        self._containers: dict[str, dict] = {}
        self._heard: dict[str, tuple[str, float, dict]] = {}  # launch, when, and what it said
        self._since: dict[str, float] = {}  # when the present launch was first seen here
        self._pool = ThreadPoolExecutor(8, "supervisor")
        self._wake, self._stopping = threading.Event(), threading.Event()
        self.problem = ""  # why nothing can be done at the moment

    # --- what people ask for

    def start(self, agent_id: str) -> None:
        agent = self._db.agent(agent_id)
        if agent["wanted"] == "running" and agent["failures"] <= len(WAITS):
            return
        # Whatever ended before does not count as a crash of this start.
        self._db.set(agent_id, wanted="running", restart=0, failures=0, next_try=0, error="",
                     ended=agent["launch"])
        self._wake.set()

    def restart(self, agent_id: str) -> None:
        self._db.set(agent_id, wanted="running", restart=1, failures=0, next_try=0, error="")
        self._wake.set()

    def stop(self, agent_id: str) -> None:
        self._remember_learning(agent_id)
        self._db.set(agent_id, wanted="stopped", restart=0, failures=0, error="")
        self._wake.set()

    def kill(self, agent_id: str) -> None:
        """At once, even in the middle of a slow stop."""
        self._remember_learning(agent_id)
        self._db.set(agent_id, wanted="stopped", restart=0, failures=0, error="")
        self._driver.kill(agent_id)
        self._wake.set()

    def delete(self, agent_id: str) -> None:
        """Only for an agent that is stopped. Raises LaunchError."""
        with self._claim(agent_id):
            self._driver.remove(agent_id)
            self._db.write("DELETE FROM agents WHERE id = ?", agent_id)
            self._folders.delete(agent_id)
        with self._lock:
            for known in (self._heard, self._since, self._containers):
                known.pop(agent_id, None)

    def upgrade(self, agent_id: str) -> None:
        """When its turn comes. One running agent at a time, and the others only if that went well."""
        self._db.set(agent_id, upgrade=1)
        self._wake.set()

    def give_state(self, agent_id: str, name: str, upload: Path) -> None:
        """A file that an agent brings from elsewhere. Only before its first start."""
        with self._claim(agent_id):
            agent = self._db.agent(agent_id)
            if agent is None or agent["launch"]:
                raise ValueError("This is only possible before the monkey's first start")
            self._folders.give_state(agent_id, name, upload)

    def logs(self, agent_id: str, lines: int) -> str:
        return self._driver.logs(agent_id, lines)

    def change_access(self, agent_id: str, definition: dict) -> None:
        self._folders.change_access(agent_id, definition)

    # --- what agents say

    def heard(self, agent: dict, report: dict) -> None:
        with self._lock:
            self._heard[agent["id"]] = (agent["launch"], self._clock(), report)
        if agent["learning"] and agent["wanted"] == "running" and report.get("ingest", {}).get("status") == "idle":
            self._db.set(agent["id"], learning="")  # it has caught up since

    def _remember_learning(self, agent_id: str) -> None:
        """So that a stopped agent can say that it was not done. What it says itself is gone once it has stopped."""
        agent = self._db.agent(agent_id)
        with self._lock:
            launch, _, report = self._heard.get(agent_id, ("", None, {}))
        if agent is None or agent["wanted"] == "stopped" or launch != agent["launch"]:
            return
        ingest = report.get("ingest", {})
        if ingest.get("status") in LEARNING:
            self._db.set(agent_id, learning=json.dumps({name: ingest.get(name) for name in ("status", "position", "total")}))

    def status(self, agent: dict) -> dict:
        now = self._clock()
        with self._lock:
            container = self._containers.get(agent["id"])
            launch, when, report = self._heard.get(agent["id"], ("", None, {}))
            since = self._since.get(agent["launch"], now)
        if launch != agent["launch"]:
            when, report = None, {}  # from before the last start
        state = state_of(agent, container, when, since, now)
        return {
            "state": state,
            "wanted": agent["wanted"],
            "heard_at": when,
            "report": report if state in ("running", "not responding") else {},
            "learning": json.loads(agent["learning"]) if agent["learning"] and state == "stopped" else None,
            "failures": agent["failures"],
            "next_try_at": agent["next_try"] if state == "starting" and agent["next_try"] > now else None,
            "error": agent["error"],
            "built": self._images["built"].get(agent["image"], ""),
            "newer": bool(agent["image"] and self._images["current"] not in ("", agent["image"])),
            "upgrading": "waiting" if agent["upgrade"] else "trying" if agent["image_before"] else "",
        }

    def newest_built(self) -> str:
        return self._images["built"].get(self._images["current"], "")

    # --- new versions of search-monkey

    def _trial(self, agent: dict, now: float) -> str:
        """good, bad, or nothing while it is not known."""
        if not agent["image_before"]:
            return ""
        with self._lock:
            launch, when, _ = self._heard.get(agent["id"], ("", None, {}))
            since = self._since.get(agent["launch"], now)
        if launch == agent["launch"] and now - when <= FRESH:
            return "good" if now - since >= PROVEN else ""
        return "bad" if now - since > STARTING else ""

    def _next_upgrade(self, agents: list[dict]) -> None:
        waiting = [agent for agent in agents if agent["upgrade"]]
        if not waiting or any(a["image_before"] and a["wanted"] == "running" for a in agents):
            return
        self._look_at_images()
        current = self._images["current"]
        agent = waiting[0]
        if not agent["image"] or agent["image"] == current:
            self._db.set(agent["id"], upgrade=0)
            return
        self._db.set(
            agent["id"], upgrade=0, image=current, image_before=agent["image_before"] or agent["image"],
            error="", **({"restart": 1, "failures": 0, "next_try": 0} if agent["wanted"] == "running" else {}),
        )
        self._db.log("control plane", "try a new version", agent["id"])

    def _look_at_images(self) -> None:
        self._images, self._images_at = self._driver.images(), self._clock()

    def _go_back(self, agent: dict, why: str) -> None:
        """To the version that worked, with what the agent had written before."""
        self._folders.put_state_back(agent["id"])
        self._db.set(
            agent["id"], image=agent["image_before"], image_before="", failures=0, next_try=0, ended=agent["launch"],
            error=f"The new version of search-monkey did not work here, so the earlier one runs again. {why}"[:2000],
        )
        self._db.write("UPDATE agents SET upgrade = 0")  # whatever it was could happen to the others too
        self._db.log("control plane", "go back to the earlier version", agent["id"], why)
        if self._alerts:
            name = self._db.definition(agent["id"], agent["version"])["name"]
            self._alerts.tell(agent["id"], name, "upgrade_undone",
                              "did not work with a new version of Search Monkey, and runs the earlier one again")

    # --- the loop

    def _claim(self, agent_id: str) -> "_Claim":
        return _Claim(self, agent_id)

    def tick(self, wait: bool = False) -> None:
        try:
            containers = {found["id"]: found for found in self._driver.list()}
            if any(not found["attached"] for found in containers.values()):
                self._driver.attach()
            if self._clock() - self._images_at >= LOOK_AT_IMAGES:
                self._look_at_images()
                # Read after the images were: only the current one can be newly in use since.
                used = {image for a in self._db.agents() for image in (a["image"], a["image_before"])}
                if unused := sorted(set(self._images["built"]) - used - {self._images["current"]}):
                    self._driver.forget_images(unused)
            self._next_upgrade(self._db.agents())
        except LaunchError as exc:
            self.problem = str(exc)
            return
        self.problem = ""
        agents, now = self._db.agents(), self._clock()
        with self._lock:
            self._containers = containers
            launches = {agent["launch"] for agent in agents}
            self._since = {name: when for name, when in self._since.items() if name in launches}
            for agent in agents:
                if agent["launch"]:
                    self._since.setdefault(agent["launch"], now)
            since = dict(self._since)
        jobs = []
        for agent in agents:
            steady = now - since.get(agent["launch"], now) >= STEADY
            action = decide(agent, containers.get(agent["id"]), now, steady, self._trial(agent, now))
            if self._alerts:
                name = self._db.definition(agent["id"], agent["version"])["name"]
                self._alerts.look(agent, name, self.status(agent))
            if action:
                jobs.append(self._pool.submit(self._act, agent["id"]))
        for unknown in set(containers) - {agent["id"] for agent in agents}:
            if containers[unknown]["running"]:
                jobs.append(self._pool.submit(self._stop_unknown, unknown))
        if wait:
            for job in jobs:
                job.result()

    def _stop_unknown(self, agent_id: str) -> None:
        """Such as after an older database was put back. Its files are left alone."""
        with self._lock:
            if agent_id in self._busy:
                return
            self._busy.add(agent_id)
        try:
            if self._db.agent(agent_id) is None:
                self._driver.stop(agent_id)
                self._db.log("control plane", "stop an agent that is not known here", agent_id)
        except LaunchError as exc:
            print(f"  {agent_id}: {exc}", file=sys.stderr, flush=True)
        finally:
            with self._lock:
                self._busy.discard(agent_id)

    def _act(self, agent_id: str) -> None:
        with self._lock:
            if agent_id in self._busy:
                return
            self._busy.add(agent_id)
        try:
            # Looked at again: another action may have just ended.
            agent = self._db.agent(agent_id)
            if agent is None:
                return
            container = next((c for c in self._driver.list() if c["id"] == agent_id), None)
            now = self._clock()
            with self._lock:
                steady = now - self._since.get(agent["launch"], now) >= STEADY
            action = decide(agent, container, now, steady, self._trial(agent, now))
            if action == "stop":
                self._driver.stop(agent_id)
            elif action == "restart":
                # First, so that a second request while this one is under way is not lost.
                self._db.set(agent_id, restart=0)
                if container and container["running"]:
                    self._driver.stop(agent_id)
                # Unless it was stopped meanwhile.
                if self._db.agent(agent_id)["wanted"] == "running":
                    self._launch(agent_id)
            elif action == "launch":
                self._launch(agent_id)
            elif action == "crashed":
                self._crashed(agent, container)
            elif action == "accept":
                self._db.set(agent_id, image_before="")
                self._folders.forget_state(agent_id)
                self._db.log("control plane", "keep the new version", agent_id)
            elif action == "revert":
                self._driver.kill(agent_id)
                self._go_back(agent, "It did not report within two minutes.")
            elif action == "forgive":
                self._db.set(agent_id, failures=0, error="")
            self._wake.set()  # there may be more to do
        except Exception as exc:  # tried again at the next round
            print(f"  {agent_id}: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        finally:
            with self._lock:
                self._busy.discard(agent_id)

    def _launch(self, agent_id: str) -> None:
        agent = self._db.agent(agent_id)
        definition = self._db.definition(agent_id, agent["version"])
        launch, secret = secrets.token_hex(8), secrets.token_urlsafe(32)
        # Written first: a container whose launch is not known would be replaced.
        self._db.set(
            agent_id, launch=launch, launched_version=agent["version"],
            secret=self._settings.box.encrypt(secret.encode()), secret_hash=hash_of(secret),
        )
        try:
            providers = {row["name"]: row for row in self._db.rows("SELECT * FROM providers")}
            for name in providers_of(definition):
                if name not in providers:
                    raise LaunchError(f"There is no provider called {name}")
            known = {row["name"]: row["path"] for row in self._db.rows("SELECT * FROM folders")}
            collected = {row["name"] for row in self._db.rows("SELECT name FROM connectors UNION SELECT name FROM services")}
            attached, shares, fetched = {}, {}, []
            for source, name in definition["folders"].items():
                store = self._stores.get(name)
                if name in known:
                    attached[source] = known[name]
                elif name in collected:
                    fetched.append(source)
                elif store is None:
                    raise LaunchError(f"There is no server folder, bucket, share, service or connector called {name}")
                elif store["kind"] == "s3":
                    fetched.append(source)
                else:
                    shares[source] = share_of(store)
            self._look_at_images()
            image = agent["image"]
            if image not in self._images["built"]:
                if image:
                    self._db.log("control plane", "earlier version is gone", agent_id, "The newest one is used.")
                image = self._images["current"]
                self._db.set(agent_id, image=image, image_before="")
            elif agent["image_before"]:
                self._folders.keep_state(agent_id)
            self._folders.prepare(agent_id, definition, providers, secret, fetched)
            self._driver.start(agent_id, launch, definition["memory_mb"], definition["cpus"], attached, image,
                               shares)
        except (LaunchError, VaultError, OSError) as exc:
            self._failed(agent | {"launch": launch}, f"It could not be started: {exc}", isinstance(exc, (NoAnswer, VaultError)))
        else:
            now = self._clock()
            with self._lock:
                self._since[launch] = now
                self._containers[agent_id] = {"running": True, "launch": launch}
            if self._db.agent(agent_id)["wanted"] == "stopped":
                self._driver.stop(agent_id)  # asked for in the meantime

    def _crashed(self, agent: dict, container: dict | None) -> None:
        if container is None:
            why = "Its container was removed."
        elif container.get("out_of_memory"):
            why = "It ran out of memory. Raise memory_mb."
        else:
            why = f"It ended with exit code {container.get('exit_code')}."
            try:
                last = [line.partition(" ")[2] for line in self._driver.logs(agent["id"], 5).splitlines()]
                why += " Its last words:\n" + "\n".join(last) if last else ""
            except LaunchError:
                pass
        self._failed(agent, why)

    def _failed(self, agent: dict, why: str, passing: bool = False) -> None:
        """passing: it is tried again for as long as it takes."""
        if agent["image_before"]:
            return self._go_back(agent, why)
        failures = agent["failures"] + 1
        if passing:
            failures = min(failures, len(WAITS))
        wait = WAITS[min(failures, len(WAITS)) - 1]
        self._db.set(
            agent["id"], failures=failures, next_try=self._clock() + wait, ended=agent["launch"],
            error=why[:2000],
        )
        given_up = " and is not started again" if failures > len(WAITS) else ""
        if failures == agent["failures"]:
            return  # said already
        self._db.log("control plane", f"agent failed{given_up}", agent["id"], why)

    def run(self) -> None:
        while not self._stopping.is_set():
            self._wake.clear()
            try:
                self.tick()
            except Exception as exc:
                self.problem = f"{type(exc).__name__}: {exc}"
                print(f"  supervisor: {self.problem}", file=sys.stderr, flush=True)
            self._wake.wait(EVERY)

    def begin(self) -> None:
        threading.Thread(target=self.run, name="supervisor", daemon=True).start()

    def end(self) -> None:
        """The agents are left running."""
        self._stopping.set()
        self._wake.set()
        self._pool.shutdown(wait=False, cancel_futures=True)


class _Claim:
    """Nobody else acts on the agent meanwhile. Raises LaunchError if someone is."""

    def __init__(self, supervisor: Supervisor, agent_id: str):
        self._of, self._id = supervisor, agent_id

    def __enter__(self) -> None:
        with self._of._lock:
            if self._id in self._of._busy:
                raise LaunchError("The monkey is busy starting or stopping. Try again in a moment.")
            self._of._busy.add(self._id)

    def __exit__(self, *problem) -> None:
        with self._of._lock:
            self._of._busy.discard(self._id)


def hash_of(secret: str) -> str:
    """For secrets that are long and random, so that a plain hash is enough."""
    return hashlib.sha256(secret.encode()).hexdigest()
