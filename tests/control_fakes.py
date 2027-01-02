"""A control plane without containers or a sign-in service, for the tests of control/."""

import json
import time

import httpx
from cryptography.fernet import Fernet
from starlette.testclient import TestClient

from search_monkey.control import app as control
from search_monkey.control.alerts import Alerts
from search_monkey.control.auth import Auth, Person
from search_monkey.control.connectors import Connectors
from search_monkey.control.db import Database
from search_monkey.control.feeds import Feeds
from search_monkey.control.launcher import LaunchError, NoAnswer
from search_monkey.control.passwords import AWAY, Passwords, VaultError
from search_monkey.control.services import Services
from search_monkey.control.settings import ControlSettings
from search_monkey.control.stores import Stores
from search_monkey.control.supervisor import Supervisor

URL = "http://localhost:8400"


class Clock:
    def __init__(self):
        self.now = time.time()

    def __call__(self):
        return self.now


class FakeVault:
    """Passwords in memory."""

    def __init__(self):
        self.kept, self.away = {}, False

    def check(self):
        if self.away:
            raise VaultError(AWAY)

    def save(self, name, text):
        self.check()
        self.kept[name] = text

    def read(self, name):
        self.check()
        return self.kept.get(name)

    def delete(self, name):
        self.check()
        self.kept.pop(name, None)


class FakeDriver:
    """Containers that are only notes."""

    def __init__(self):
        self.containers, self.done, self.broken, self.attached = {}, [], "", True
        self.shares, self.silent = {}, set()  # hosts of shares that do not answer
        self.at_work = {}  # containers of connectors
        self.converts, self.attaches = True, True
        self.image, self.built, self.ran = "one", {"one": "2026-01-01"}, []

    def _do(self, *what):
        if self.broken:
            raise LaunchError(self.broken)
        self.done.append(what)

    def list(self):
        if self.broken:
            raise LaunchError(self.broken)
        return [dict(c, attached=self.attached) for c in self.containers.values()]

    def attach(self):
        self._do("attach")
        self.attached = True

    def folders(self, path):
        if path not in ("", "hr", "law"):
            raise LaunchError(f"There is no folder {path!r}")
        return ["hr", "law"] if not path else []

    def images(self):
        if self.broken:
            raise LaunchError(self.broken)
        return {"current": self.image, "built": dict(self.built)}

    def forget_images(self, images):
        for image in images:
            del self.built[image]

    def _knock(self, *shares):
        for share in shares:
            if share["host"] in self.silent:
                raise NoAnswer(f"{share['host']} does not answer")

    def try_share(self, share):
        self._knock(share)
        self._do("try", share)
        return 3

    def start(self, agent_id, launch, memory_mb, cpus, folders, image, shares):
        self._knock(*shares.values())
        self.shares[agent_id] = shares
        self._do("start", agent_id, launch, memory_mb, cpus, folders)
        self.ran.append((agent_id, image))
        self.containers[agent_id] = {
            "id": agent_id, "launch": launch, "running": True, "exit_code": 0, "out_of_memory": False}

    def end(self, agent_id, code=0, **more):
        self.containers[agent_id] |= {"running": False, "exit_code": code} | more

    def stop(self, agent_id):
        self._do("stop", agent_id)
        self.end(agent_id)

    def kill(self, agent_id):
        self._do("kill", agent_id)
        if agent_id in self.containers:
            self.end(agent_id, 137)

    def remove(self, agent_id):
        self._do("remove", agent_id)
        self.containers.pop(agent_id, None)

    def logs(self, agent_id, lines):
        return "2026-01-01T00:00:00Z the last words"

    def collect(self, name, run, near=False):
        self._do("collect", name)
        self.near = near
        self.at_work[name] = {"id": name, "run": run, "running": True, "converts": False, "out_of_memory": False}

    def can_attach(self):
        return self.attaches

    def can_convert(self):
        return self.converts

    def convert(self, name, run):
        self._do("convert", name)
        self.at_work[name] = {"id": name, "run": run, "running": True, "converts": True, "out_of_memory": False}

    def collectors(self):
        if self.broken:
            raise LaunchError(self.broken)
        return [dict(one) for one in self.at_work.values()]

    def drop_collector(self, name):
        self.at_work.pop(name, None)


class Plane:
    """The whole of it, with a client for any person."""

    def __init__(self, tmp_path, agent=None, upstream=None, first_run=None, **settings):
        self.clock, self.driver = Clock(), FakeDriver()
        self.settings = ControlSettings(
            public_url=URL, data_dir=tmp_path, db_path=":memory:", box=Fernet(Fernet.generate_key()),
            vault=FakeVault(), **settings)
        self.vault = self.settings.vault
        self.db = Database(":memory:")
        control.add_ollama(self.settings, self.db)
        self.posted = []  # to webhooks
        self.hook_status = 200
        self.alerts = Alerts(self.settings, self.db, httpx.Client(transport=httpx.MockTransport(self._hook)),
                             lambda seconds: None)
        self.supervisor = Supervisor(self.settings, self.db, self.driver, self.clock, self.alerts)
        self.auth = Auth(self.settings, self.db, self.clock)
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(agent)) if agent else httpx.AsyncClient(
            transport=httpx.MockTransport(upstream or (lambda request: httpx.Response(200, json={}))))
        passwords = Passwords(self.vault, self.db, self.settings.box)
        self.connectors = Connectors(
            self.settings, self.db, self.driver, Stores(passwords, self.db, None), Services(passwords, self.db), self.alerts, self.clock,
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
        self.feeds = Feeds(self.settings, self.driver, Services(passwords, self.db), self.clock)
        self.app = control.create_app(self.settings, self.db, self.driver, self.auth, self.supervisor, self.http,
                                      alerts=self.alerts, connectors=self.connectors, feeds=self.feeds,
                                      first_run=first_run and first_run(self.settings, self.db))

    def _hook(self, request):
        self.posted.append((str(request.url), json.loads(request.content)))
        return httpx.Response(self.hook_status)

    def told(self):
        """Sends the alerts that wait, and gives their events."""
        self.posted.clear()
        while not self.alerts._waiting.empty():
            self.alerts._deliver(*self.alerts._waiting.get())
        return [message["event"] for _, message in self.posted]

    def token(self, role, groups=(), agents=None):
        return self.auth.new_token(Person(f"{role}-1", role, frozenset(groups)), "t", role, agents)[0]

    def client(self, role=None, groups=(), agents=None):
        headers = {"Authorization": f"Bearer {self.token(role, groups, agents)}"} if role else {}
        return TestClient(self.app, base_url=URL, headers=headers, follow_redirects=False)

    def session(self, role, groups=()):
        """A client that is signed in with a cookie."""
        from search_monkey.control.supervisor import hash_of

        now = self.clock()
        self.db.write("INSERT INTO sessions VALUES (?, ?, ?, ?, NULL, ?, ?)", hash_of(f"cookie-{role}"),
                      f"{role}-1", role, json.dumps(sorted(groups)), now, now + 3600)
        client = self.client()
        client.cookies.set("monkey", f"cookie-{role}")
        return client

    def create(self, **definition):
        made = self.client("operator").post("/api/agents", json={"name": "HR", "model": "m"} | definition)
        assert made.status_code == 201, made.text
        return made.json()["id"]

    def create_long_ago(self, access=None, people=None, **definition):
        """One with access for names that need not be groups or accounts any more. It could not be given now."""
        made = self.create(**definition)
        self.db.write("UPDATE versions SET definition = ? WHERE agent = ?", json.dumps(
            self.db.definition(made, 1) | {"access": access or {}, "people": people or {}}), made)
        return made

    def run(self, agent_id):
        """Starts it, and gives its secret."""
        self.supervisor.start(agent_id)
        self.supervisor.tick(wait=True)
        return self.settings.box.decrypt(self.db.agent(agent_id)["secret"]).decode()
