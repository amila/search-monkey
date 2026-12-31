"""Whose a connector is, who else may open it, and which groups may fill a bucket."""

import json

import pytest
from control_fakes import Plane
from starlette.testclient import TestClient
from test_connectors import NEW, WRITES, Storage, finish, into
from test_people import KEYCLOAK
from test_stores import S3

from search_monkey.control.auth import Person
from search_monkey.control.gateway import create_gateway
from search_monkey.control.people import People

GROUPS = ["staff", "law"]
CLOSED = {"name", "title", "owner", "state", "stopped", "open"}


@pytest.fixture
def s3():
    return Storage({"hr/other.pdf": b"%PDF x"})


@pytest.fixture
def plane(tmp_path, s3, monkeypatch):
    """With accounts, of whom everyone is known."""
    monkeypatch.setattr(People, "groups", lambda self: [{"id": one, "path": one} for one in GROUPS])
    monkeypatch.setattr(People, "has", lambda self, user: user != "nobody")
    return Plane(tmp_path, upstream=s3, keycloak_url=KEYCLOAK)


def client(plane, user, role="operator", groups=()):
    token, _ = plane.auth.new_token(Person(user, role, frozenset(groups)), "t", role, None)
    found = plane.client()
    found.headers["Authorization"] = f"Bearer {token}"
    return found


@pytest.fixture
def ana(plane):
    return client(plane, "ana")


@pytest.fixture
def ben(plane):
    return client(plane, "ben", groups=["staff"])


@pytest.fixture
def root(plane):
    return client(plane, "root", "admin")


def seen(who):
    return who.get("/api/connectors").json()["connectors"]


def make(who, **more):
    reply = who.post("/api/connectors", json=NEW | {"title": "Planning"} | more)
    assert reply.status_code == 201, reply.text
    return f"/api/connectors/{reply.json()['name']}"


def test_it_is_its_owners(plane, ana, ben, root):
    path = make(ana)
    [mine] = seen(ana)
    assert (mine["owner"], mine["open"], mine["decides"]) == ("ana", True, True)
    assert seen(ben) == []
    for method, end, body in (("PUT", "", NEW), ("DELETE", "", None), ("POST", "/collect", {}), ("PUT", "/access", {"people": ["ben"]}),
                              ("PUT", "/stopped", {"stopped": True})):
        assert ben.request(method, path + end, json=body).status_code == 404, end
    assert ben.post(f"{path}/open").status_code == 403  # needs the role
    # An administrator knows of it, and not where it gets documents from.
    [closed] = seen(root)
    assert set(closed) == CLOSED and closed["open"] is False and "town.example" not in root.get("/api/audit").text
    for method, end, body in (("PUT", "", NEW), ("DELETE", "", None), ("POST", "/collect", {}), ("PUT", "/access", {"people": ["root"]})):
        assert root.request(method, path + end, json=body).status_code == 403, end


def test_sharing(plane, ana, ben, root):
    path = make(ana)
    assert ana.put(f"{path}/access", json={"groups": ["staff"]}).json()["groups"] == ["staff"]
    [shared] = seen(ben)
    assert shared["open"] and not shared["decides"] and not shared["changes"] and "used_by" not in shared
    for method, end, body in (("PUT", "", NEW), ("POST", "/collect", {}), ("POST", "/address", None), ("PUT", "/stopped", {"stopped": True}),
                              ("PUT", "/access", {"editor_people": ["ben"]}), ("DELETE", "", None)):
        assert ben.request(method, path + end, json=body).status_code == 403, end
    # Who is let change it can, and still does not decide who else may.
    assert ana.put(f"{path}/access", json={"editor_groups": ["staff"]}).json()["editor_groups"] == ["staff"]
    [shared] = seen(ben)
    assert shared["changes"] and not shared["decides"] and shared["used_by"] == []
    assert ben.put(path, json=NEW | {"title": "Town"}).json()["title"] == "Town"
    assert ben.put(f"{path}/access", json={"people": ["ben"]}).status_code == ben.delete(path).status_code == 403
    ana.put(f"{path}/access", json={"editor_groups": []})
    for bad in ({}, {"groups": ["none"]}, {"people": ["nobody"]}, {"groups": "staff"}, {"people": [5]}, {"owner": "ben"}):
        assert ana.put(f"{path}/access", json=bad).status_code == 400, bad
    assert ana.put(f"{path}/access", json={"groups": [], "people": ["carl"]}).json()["people"] == ["carl"]
    assert seen(ben) == [] and len(seen(client(plane, "carl"))) == 1


def test_an_administrator_who_opens_it_is_seen(plane, ana, root):
    root.put("/api/webhooks/chat", json={"url": "https://chat.example/x"})
    path = make(ana)
    assert root.post(f"{path}/open").json()["people"] == ["root"]
    assert root.post(f"{path}/open").status_code == 200  # and nothing new to tell
    assert plane.told() == ["access_taken"] and "the connector Planning" in plane.posted[0][1]["text"]
    [notice] = client(plane, "other", "admin").get("/api/me").json()["notices"]
    assert (notice["action"], notice["detail"]) == ("give themselves a connector", path.rpartition("/")[2])
    assert seen(root)[0]["flow"] and root.delete(path).status_code == 200


def test_stopping(plane, ana, ben, root):
    path = make(ana)
    name = path.rpartition("/")[2]
    plane.connectors.tick()
    assert name in plane.driver.at_work
    assert set(root.put(f"{path}/stopped", json={"stopped": True}).json()) == CLOSED
    plane.connectors.tick()
    assert not plane.driver.at_work and seen(ana)[0]["state"] == "stopped"
    assert ana.post(f"{path}/collect").status_code == 400
    assert ana.put(f"{path}/stopped", json={"stopped": False}).status_code == 403
    assert ana.put(f"{path}/stopped", json={"stopped": True}).status_code == 403  # which would make it hers to start
    plane.connectors.tick()
    assert not plane.driver.at_work
    root.put(f"{path}/stopped", json={"stopped": False})
    plane.connectors.tick()
    finish(plane, name, {"a.pdf": b"%PDF a"})  # what was broken off is done now
    assert seen(ana)[0]["documents"] == 1
    # Those who may change it can stop it too, and start it again.
    ana.put(f"{path}/access", json={"editor_people": ["ben"]})
    assert ben.put(f"{path}/stopped", json={"stopped": True}).json()["stopped"] == "user"
    plane.clock.now += 30 * 86400
    plane.connectors.tick()
    assert not plane.driver.at_work
    assert ana.put(f"{path}/stopped", json={"stopped": False}).json()["state"] == "waiting"
    for bad in ({}, {"stopped": 1}, {"stopped": True, "x": 1}):
        assert ana.put(f"{path}/stopped", json=bad).status_code == 400


def test_monkeys_are_built_on_ones_own(plane, ana, ben):
    name = make(ana).rpartition("/")[2]
    new = {"name": "HR", "model": "m", "folders": {"documents": name}}
    refused = ben.post("/api/agents", json=new)
    assert refused.status_code == 400 and "There is no" in refused.text
    agent = ana.post("/api/agents", json=new).json()["id"]
    assert seen(ana)[0]["used_by"] == ["HR"]
    # Another operator can change that monkey, which keeps its documents, but cannot give them to another one.
    changed = ben.put(f"/api/agents/{agent}", json={"version": 1, "description": "x"})
    assert changed.status_code == 200 and changed.json()["definition"]["folders"] == {"documents": name}
    other = ben.post("/api/agents", json={"name": "Mine", "model": "m"}).json()["id"]
    assert ben.put(f"/api/agents/{other}", json={"version": 1, "folders": {"documents": name}}).status_code == 400
    assert ben.put(f"/api/agents/{agent}", json={"version": 2, "folders": {}}).status_code == 200
    assert ben.post(f"/api/agents/{agent}/versions/1/restore", json={"version": 3}).status_code == 400


def test_a_look_is_for_who_asked(plane, ana, ben):
    look = ana.post("/api/looks", json=NEW).json()["id"]
    assert ben.get(f"/api/looks/{look}").status_code == 404 and ana.get(f"/api/looks/{look}").status_code == 200


def test_groups_that_may_fill_a_bucket(plane, ana, ben, root):
    assert root.put("/api/stores/docs", json=WRITES | {"connector_groups": ["none"]}).status_code == 400
    assert root.put("/api/stores/docs", json=WRITES | {"connector_groups": "staff"}).status_code == 400
    assert root.put("/api/stores/docs", json=WRITES | {"connector_groups": ["staff"]}).json()["connector_groups"] == ["staff"]
    places = [who.get("/api/connectors").json()["places"] for who in (ana, ben, root)]
    assert places == [[], ["docs"], ["docs"]]
    assert ana.post("/api/connectors", json=into("docs")).status_code == 400
    make(ben, **into("docs"))
    kept = {key: value for key, value in WRITES.items() if "secret" not in key}
    assert root.put("/api/stores/docs", json=kept).json()["connector_groups"] == ["staff"]  # it stays unless it is sent
    assert root.put("/api/stores/docs", json=kept | {"connector_groups": None}).json()["connector_groups"] is None
    assert ana.get("/api/connectors").json()["places"] == ["docs"]
    assert "connector_groups" not in ana.get("/api/stores").text


def test_a_bucket_does_not_show_what_connectors_put_in_it(plane, s3, ana, ben, root):
    root.put("/api/stores/docs", json=WRITES)
    root.put("/api/stores/same", json=S3 | {"prefix": ""})  # the same bucket, by another name
    name = make(ana, **into("docs")).rpartition("/")[2]
    plane.connectors.tick()
    finish(plane, name, {"a.pdf": b"%PDF a"})
    root.put("/api/stores/inside", json=S3 | {"prefix": f"hr/{name}/town.example"})
    root.put("/api/stores/beside", json=S3 | {"prefix": f"hr/{name}-2"})
    s3.files[f"hr/{name}-2/b.pdf"] = b"%PDF b"
    expected = {"docs": ["other.pdf", f"{name}-2/b.pdf"], "same": ["hr/other.pdf", f"hr/{name}-2/b.pdf"], "inside": [], "beside": ["b.pdf"]}
    for store, files in expected.items():
        agent = ben.post("/api/agents", json={"name": store, "model": "m", "folders": {"documents": store}}).json()["id"]
        gateway = TestClient(create_gateway(plane.settings, plane.db, plane.supervisor, plane.http),
                             headers={"Authorization": f"Bearer {plane.run(agent)}"})
        assert sorted(one["name"] for one in gateway.get("/documents/documents").json()["files"]) == sorted(files), store
        for hidden in (f"{name}/town.example/a.pdf", f"hr/{name}/town.example/a.pdf", "a.pdf"):
            assert gateway.get(f"/documents/documents/{hidden}").status_code == 502
    assert "Documents in it: 2" in root.post("/api/stores/docs/test").text


def test_groups_and_people_that_change(plane, ana, root):
    root.put("/api/stores/docs", json=WRITES | {"connector_groups": ["staff"]})
    path = make(ana)
    ana.put(f"{path}/access", json={"groups": ["staff", "law"], "people": ["ben"], "editor_groups": ["staff"], "editor_people": ["ben"]})
    plane.connectors.groups_changed(lambda name: {"staff": "team"}.get(name))
    [mine] = seen(ana)
    assert mine["groups"] == mine["editor_groups"] == ["team"]
    assert json.loads(plane.db.row("SELECT groups FROM write_keys")["groups"]) == ["team"]
    plane.connectors.groups_changed(lambda name: None)
    assert root.get("/api/stores").json()["stores"][0]["connector_groups"] == []  # nobody, and not everyone
    plane.connectors.person_gone("ben")
    assert json.loads(plane.db.row("SELECT editor_people FROM connectors")["editor_people"]) == []
    plane.connectors.person_gone("ana")
    assert seen(ana) == [] and seen(client(plane, "ben")) == []  # someone new of that name
    assert seen(root)[0]["owner"] == "" and root.post(f"{path}/open").status_code == 200


def test_without_accounts_there_is_nobody_to_keep_out(tmp_path, s3):
    alone = Plane(tmp_path, upstream=s3)
    path = make(alone.client("operator"))
    [one] = seen(alone.client("admin"))
    assert one["open"] and one["decides"] and alone.client("admin").delete(path).status_code == 200
