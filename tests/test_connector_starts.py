"""Connectors that start by themselves when a file appears, or when another system calls their address."""

import json

import pytest
from control_fakes import Plane
from test_connectors import SITE, connector, finish

from search_monkey_connectors.flow import LOOK_AGAIN, simple

SERVER = {"kind": "sftp", "address": "files.example.com", "user": "ana"}


@pytest.fixture
def plane(tmp_path):
    return Plane(tmp_path)


@pytest.fixture
def operator(plane):
    return plane.client("operator")


def begun(plane, start, source=SITE):
    body = {"title": "Reports", "flow": simple([source], {"kind": start})}
    reply = plane.client("operator").post("/api/connectors", json=body | ({"passwords": {"source-0": "pw"}} if source is SERVER else {}))
    assert reply.status_code == 201, reply.text
    plane.connectors.tick()
    return reply.json()["name"]


def again(plane, name, seconds):
    plane.clock.now += seconds
    plane.connectors.tick()
    return bool(plane.db.row("SELECT run FROM connectors WHERE name = ?", name)["run"])


def logged(plane, action):
    return [row for row in plane.db.rows("SELECT * FROM audit") if row["action"] == action]


# --- when a file appears


def test_it_looks_every_few_minutes(plane):
    name = begun(plane, "appears", SERVER)
    finish(plane, name, {})  # an empty folder is what it waits for, and no trouble
    now = connector(plane, name)
    assert (now["state"], now["note"], now["next_at"]) == ("good", "", plane.clock.now + LOOK_AGAIN)
    assert not again(plane, name, LOOK_AGAIN - 1) and again(plane, name, 1)
    finish(plane, name, {"a.pdf": b"%PDF a"})
    assert connector(plane, name)["documents"] == 1
    count = len(logged(plane, "connector collected"))
    for _ in range(3):
        assert again(plane, name, LOOK_AGAIN)
        finish(plane, name, {}, same=["a.pdf"])
    assert count == 2 and len(logged(plane, "connector collected")) == 2  # not each time that there was nothing


def test_files_that_go_are_kept_and_it_goes_on_looking(plane):
    name = begun(plane, "appears", SERVER)
    finish(plane, name, {"a.pdf": b"%PDF a"})
    for _ in range(3):
        assert again(plane, name, LOOK_AGAIN)
        finish(plane, name, {})
        now = connector(plane, name)
        assert now["state"] == "look" and now["documents"] == 1 and now["next_at"] == plane.clock.now + LOOK_AGAIN
    assert len(logged(plane, "connector needs a look")) == 1


def test_a_server_that_refuses_is_asked_less_and_less(plane):
    name = begun(plane, "appears", SERVER)
    waits = []
    for _ in range(4):
        finish(plane, name, {}, failed={"sftp://ana@files.example.com": "The server does not take the password"}, whole=False)
        waits.append(connector(plane, name)["next_at"] - plane.clock.now)
        assert again(plane, name, waits[-1])
    assert waits == pytest.approx([LOOK_AGAIN, 3600, 6 * 3600, 6 * 3600])


def test_a_website_cannot_be_watched(plane, operator):
    reply = operator.post("/api/connectors", json={"flow": simple([SITE], {"kind": "appears"})})
    assert reply.status_code == 400 and "SFTP servers and buckets" in reply.json()["error"]


# --- when another system calls


@pytest.fixture
def called(plane, operator):
    name = begun(plane, "called")
    finish(plane, name, {"a.pdf": b"%PDF a"})
    assert connector(plane, name)["next_at"] is None and not connector(plane, name)["has_address"]
    reply = operator.post(f"/api/connectors/{name}/address")
    assert reply.status_code == 201 and connector(plane, name)["has_address"]
    return name, reply.json()["address"].removeprefix(plane.settings.public_url)


def test_a_call_starts_it(plane, called):
    name, path = called
    nobody = plane.client()
    plane.clock.now += 100
    reply = nobody.post(path)
    assert (reply.status_code, reply.json()) == (202, {"started": True}) and name not in reply.text
    assert again(plane, name, 0)
    # One that comes while it is at work means that there may be more, so it goes once more after that.
    for _ in range(5):
        assert nobody.post(path, content=b"x" * 1000).status_code == 202
    finish(plane, name, {}, same=["a.pdf"])
    assert not again(plane, name, 0) and again(plane, name, 61)
    finish(plane, name, {}, same=["a.pdf"])
    assert not again(plane, name, 10**6)
    assert len(logged(plane, "start connector by its address")) == 2


def test_only_the_address_of_now_works(plane, operator, called):
    name, path = called
    nobody = plane.client()
    assert nobody.post("/start/x").status_code == 404 and nobody.post("/start/").status_code == 404
    assert nobody.get(path).status_code == 405  # such as the preview of a link in a chat
    assert nobody.post(path, headers={"host": "elsewhere.example"}).status_code == 403
    code = path.removeprefix("/start/")
    assert len(code) > 40 and code not in json.dumps([plane.db.rows(f"SELECT * FROM {table}") for table in ("connectors", "audit")])
    new = operator.post(f"/api/connectors/{name}/address").json()["address"].removeprefix(plane.settings.public_url)
    assert nobody.post(path).status_code == 404 and nobody.post(new).status_code == 202
    operator.put(f"/api/connectors/{name}/stopped", json={"stopped": True})
    assert nobody.post(new).status_code == 409
    operator.put(f"/api/connectors/{name}/stopped", json={"stopped": False})
    operator.put(f"/api/connectors/{name}", json={"flow": simple([SITE], {"kind": "asked"})})
    assert nobody.post(new).status_code == 404 and operator.post(f"/api/connectors/{name}/address").status_code == 400
    operator.delete(f"/api/connectors/{name}")
    assert nobody.post(new).status_code == 404


def test_what_a_call_started_is_tried_again(plane, called):
    name, path = called
    plane.clock.now += 100
    plane.client().post(path)
    plane.connectors.tick()
    finish(plane, name, {}, failed={"town.example": "The site does not answer"}, whole=False)
    assert connector(plane, name)["next_at"] == pytest.approx(plane.clock.now + 3600)
