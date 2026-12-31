"""Services such as SharePoint or an SFTP server: what they ask for, who may use them, and where their passwords go."""

import json
import stat
from pathlib import Path

import pytest
from control_fakes import Plane
from starlette.testclient import TestClient
from test_connector_owners import client, plane as with_accounts, s3  # noqa: F401
from test_connectors import finish, folder

from search_monkey.control.launcher import create_app as create_launcher
from search_monkey_connectors import services
from search_monkey_connectors.flow import simple

LOGOS = Path(services.__file__).parents[1] / "search_monkey/control/static/logos"
WORD = "a-very-secret-word"
SFTP = {"kind": "sftp", "host": "files.example", "user": "ana", "password": WORD, "folder": "/reports/"}
KEY, OTHER = "A" * 68, "B" * 68


def flow(folder="", service="files"):
    return {"flow": simple([{"kind": "service", "service": service, "folder": folder}])}


@pytest.fixture
def plane(tmp_path):
    return Plane(tmp_path)


@pytest.fixture
def admin(plane):
    return plane.client("admin")


def add(who, name="files", **change):
    return who.put(f"/api/services/{name}", json=SFTP | change)


# --- what they ask for


def test_what_people_are_asked_is_what_the_library_wants():
    for kind, one in services.SERVICES.items():
        library = {field["name"]: field for field in services.LIBRARY[kind]["fields"]}
        asked = {field["name"]: field for field in one["fields"]}
        told = [one["set"], *([one["set"] | way for way in one["when"][2:]] if "when" in one else [])]
        used = {name for some in (*told, one.get("environment", {})) for text in some.values() for name in services._names(text)}
        assert used == set(asked) and all(set(some) <= set(library) for some in told), kind
        assert set(services._names(one["where"])) <= {name for name, field in asked.items() if not field.get("secret")}, kind
        for some in told:
            assert {name for name, field in library.items() if field["needed"]} <= set(some), kind
            for name, text in some.items():  # a password must not end up where it would be shown
                if any(asked[each].get("secret") for each in services._names(text)):
                    assert library[name]["place"] == "access", (kind, name)
        assert one["group"] in ("files", "pages") and one["about"] and one["help"] and one.get("inside", kind) in (*asked, kind)


def test_each_question_is_at_the_step_where_its_answer_is_found():
    for one in map(services.shown, services.SERVICES):
        kind, asked = one["kind"], {field["name"]: field for field in one["fields"]}
        told = [name for step in one["steps"] for name in step["fields"]]
        assert len(told) == len(set(told)) and set(told) <= set(asked), kind
        assert {name for name, field in asked.items() if not field.get("free")} <= set(told), kind
        assert all(step["title"] and step["text"] for step in one["steps"]), kind
        assert (LOGOS / f"{kind}.svg").is_file(), kind
        assert all(not step["link"] or step["link"]["address"].startswith("https://") for step in one["steps"]), kind
        assert not one["called"] or not asked[one["called"]].get("secret"), kind


def test_one_that_nobody_described_works_too(monkeypatch):
    monkeypatch.setitem(services.LIBRARY, "new_thing", {"fields": [
        {"name": "api_key", "place": "access", "type": "string", "needed": True, "about": "A key"},
        {"name": "address", "place": "connection", "type": "string", "needed": True, "about": ""},
        {"name": "spaces", "place": "index", "type": "array", "needed": False, "about": ""},
        {"name": "recursive", "place": "index", "type": "boolean", "needed": False, "about": ""}]})
    assert services.kinds()[-1] == "new_thing" and services.shown("new_thing")["title"] == "New thing"
    settings, secret = services.check("new_thing", {"api_key": "k", "address": "a.example", "spaces": "x, y"})
    assert (settings, secret) == ({"address": "a.example", "spaces": "x\ny"}, {"api_key": "k"})
    assert services.for_library("new_thing", settings | secret) == {
        "access": {"api_key": "k"}, "connection": {"address": "a.example"}, "index": {"spaces": ["x", "y"], "recursive": True}, "download": {}}


def test_a_folder_is_always_below_the_one_that_was_allowed():
    given = {"host": "h.example", "port": "22", "user": "u", "password": "p", "folder": "a"}
    assert services.for_library("sftp", given, "b/c.d")["index"] == {"remote_url": "sftp://h.example:22/a/b/c.d/", "recursive": True}
    assert services.for_library("dropbox", {})["index"]["remote_url"] == "dropbox://"
    assert services.folder(" /a\\b/ ") == "a/b"
    for bad in ("..", "a/../b", "a//b", "./a", "a/*", "a?", "x#y", "a\nb", 5):
        with pytest.raises(ValueError):
            services.folder(bad)


@pytest.mark.parametrize("kind, given, name, value", [
    ("google_drive", "https://drive.google.com/drive/folders/1AbCdEfGhIjK?usp=sharing", "drive", "1AbCdEfGhIjK"),
    ("slack", "https://x.slack.com/archives/C0123ABCD, C0999ZZZZ", "channels", "C0123ABCD\nC0999ZZZZ"),
    ("notion", "https://notion.so/Team/Handbook-0123456789abcdef0123456789abcdef?pvs=4", "pages", "0123456789abcdef0123456789abcdef"),
    ("discord", "https://discord.com/channels/1/123456789012345678", "channels", "123456789012345678"),
])
def test_a_link_is_enough(kind, given, name, value):
    settings, _ = services.check(kind, {name: given}, held=True)
    assert settings[name] == value


def test_atlassians_own_cloud_signs_in_in_another_way():
    given = {"url": "https://x.atlassian.net", "projects": "HR", "email": "a@b.example", "key": "k"}
    told = services.for_library("jira", services.check("jira", given)[0] | {"key": "k"})
    assert told["access"] == {"password": "k"} and told["connection"] == {"url": "https://x.atlassian.net", "cloud": True, "username": "a@b.example"}
    own = services.for_library("jira", given | {"url": "https://jira.example.com"})
    assert own["access"] == {"token": "k"} and own["connection"] == {"url": "https://jira.example.com"}
    with pytest.raises(ValueError, match="Email"):
        services.check("jira", given | {"email": ""})


# --- for administrators


def test_its_password_is_in_the_vault_and_nowhere_else(plane, admin):
    reply = add(admin)
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"name": "files", "kind": "sftp", "title": "SFTP server", "where": "files.example/reports", "near": False, "groups": None,
                            "settings": {"host": "files.example", "port": "22", "user": "ana", "folder": "reports"}, "folders": True, "tried": True}
    assert [json.loads(one) for one in plane.vault.kept.values()] == [{"password": WORD}]
    listed = admin.get("/api/services").json()
    assert listed["services"] == [reply.json() | {"problem": ""}] and {one["kind"] for one in listed["kinds"]} == set(services.LIBRARY)
    assert WORD not in admin.get("/api/services").text + admin.get("/api/audit").text
    assert WORD not in json.dumps([dict(row, secret=str(row["secret"])) for row in plane.db.rows("SELECT * FROM services")])
    assert plane.client("operator").get("/api/services").json() == {"services": [
        {"name": "files", "kind": "sftp", "title": "SFTP server", "where": "files.example/reports", "folders": True}]}
    assert add(admin, password="another").status_code == 200 and len(plane.vault.kept) == 1  # the old one is gone
    assert admin.delete("/api/services/files").status_code == 200 and not plane.vault.kept
    assert admin.delete("/api/services/files").status_code == 404


def test_what_is_not_right_is_said(admin):
    for change, said in (({"kind": "ftp"}, "no such service"), ({"kind": ["sftp"]}, "no such service"), ({"host": ""}, "“Server” is missing"),
                         ({"host": "sftp://files.example"}, "“Server” must be"), ({"port": "x"}, "“Port” must be a number"), ({"password": ""}, "“Password” is missing"),
                         ({"user": "{password}"}, "cannot have a {"), ({"more": "x"}, "Unknown setting"), ({"folder": "../x"}, "Enter a folder"), ({"near": 1}, "near"),
                         ({"user": 5}, "must be text")):
        reply = add(admin, **change)
        assert reply.status_code == 400 and said in reply.json()["error"] and WORD not in reply.text, change
    assert add(admin, name="Not Good").status_code == 400
    for kind, given in (("s3", {"bucket": "docs", "endpoint": "http://s3.example", "key_id": "k", "secret": "s"}), ("github", {"url": "ftp://x", "token": "t"})):
        assert "https" in admin.put("/api/services/x", json={"kind": kind, **given}).json()["error"]
    assert admin.put("/api/services/x", json={"kind": "s3", "near": True, "bucket": "docs", "endpoint": "http://s3.lan:9000", "key_id": "k", "secret": "s"}).status_code == 200


def test_the_password_cannot_be_sent_elsewhere(admin):
    add(admin)
    same = {name: value for name, value in SFTP.items() if name != "password"}
    assert admin.put("/api/services/files", json=same | {"folder": "other"}).json()["where"] == "files.example/other"
    reply = admin.put("/api/services/files", json=same | {"host": "evil.example"})
    assert reply.status_code == 400 and "enter it again" in reply.json()["error"]
    assert "kind cannot be changed" in admin.put("/api/services/files", json={"kind": "dropbox"}).json()["error"]


def test_one_name_is_one_place(plane, admin):
    add(admin)
    assert admin.put("/api/folders/files", json={"path": "hr"}).status_code == 409
    assert admin.put("/api/stores/files", json={"kind": "nfs", "host": "nas.example", "path": "/x"}).status_code == 409
    admin.put("/api/folders/hr", json={"path": "hr"})
    assert add(admin, name="hr").status_code == 409
    made = plane.client("operator").post("/api/connectors", json=flow()).json()
    assert (made["name"], made["title"]) == ("files-2", "files")
    assert add(admin, name="files-2").status_code == 409


# --- for connectors


def handed(plane, name):
    path = folder(plane, name) / "job" / "passwords.json"
    if not path.exists():
        return None
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    return json.loads(path.read_text())


def job(plane, name):
    return json.loads((folder(plane, name) / "job" / "job.json").read_text())


def test_the_container_gets_it_for_one_run(plane, admin):
    add(admin, near=True)
    add(admin, name="other", password="not-for-this-one")
    operator = plane.client("operator")
    name = operator.post("/api/connectors", json=flow("2026")).json()["name"]
    plane.connectors.tick()
    assert handed(plane, name) == {"files": {"password": WORD}} and plane.driver.near
    assert WORD not in json.dumps(job(plane, name)) and list(job(plane, name)["services"]) == ["files"]
    (folder(plane, name) / "out" / "progress.json").write_text('{"done": 0}')  # it has read them
    plane.connectors.tick()
    assert handed(plane, name) is None and plane.connectors.get(name)["state"] == "collecting"
    finish(plane, name, {"a.pdf": b"%PDF a"}, host_keys={"files": KEY, "other": KEY, "x": 5})
    assert plane.connectors.get(name)["documents"] == 1
    # The server is known again by the key that it had first, until someone enters the password again.
    operator.post(f"/api/connectors/{name}/collect", json={})
    plane.connectors.tick()
    assert job(plane, name)["services"]["files"]["host_key"] == KEY
    finish(plane, name, {}, ["a.pdf"], host_keys={"files": OTHER})
    assert [row["host_key"] for row in plane.db.rows("SELECT host_key FROM services ORDER BY name")] == [KEY, ""]
    assert handed(plane, name) is None
    add(admin)
    assert plane.db.row("SELECT host_key FROM services WHERE name = 'files'")["host_key"] == ""
    reply = admin.delete("/api/services/files")
    assert reply.status_code == 409 and "files" in reply.json()["error"]
    operator.delete(f"/api/connectors/{name}")
    assert admin.delete("/api/services/files").status_code == 200
    assert WORD.encode() not in b"".join(one.read_bytes() for one in plane.settings.data_dir.rglob("*") if one.is_file())


def test_passwords_go_when_it_is_stopped_or_cannot_begin(plane, admin):
    add(admin)
    operator = plane.client("operator")
    name = operator.post("/api/connectors", json=flow()).json()["name"]
    plane.connectors.tick()
    assert handed(plane, name) and plane.driver.near is False
    operator.put(f"/api/connectors/{name}/stopped", json={"stopped": True})
    plane.connectors.tick()
    assert handed(plane, name) is None
    operator.put(f"/api/connectors/{name}/stopped", json={"stopped": False})
    plane.driver.collect = lambda *a: (_ for _ in ()).throw(OSError("no"))
    plane.connectors.tick()
    assert handed(plane, name) is None and "could not begin" in plane.connectors.get(name)["note"]


def test_a_look_gets_the_password_too(plane, admin):
    add(admin)
    step = {"id": "source", "kind": "service", "service": "files", "folder": ""}
    look = admin.post("/api/looks", json={"flow": {"steps": [step], "lines": []}, "source": "source"}).json()["id"]
    assert handed(plane, look) == {"files": {"password": WORD}} and job(plane, look)["look"]
    (folder(plane, look) / "out" / "progress.json").write_text("{}")
    assert admin.get(f"/api/looks/{look}").json() == {"found": None} and handed(plane, look) is None
    (folder(plane, look) / "out" / "result.json").write_text(json.dumps({"count": 2, "kinds": {".pdf": 2}, "host_keys": {"files": KEY}}))
    assert admin.get(f"/api/looks/{look}").json()["found"]["count"] == 2
    assert plane.db.row("SELECT host_key FROM services")["host_key"] == KEY
    assert "cannot collect from gone" in admin.post("/api/looks", json=flow(service="gone")).json()["error"]


def test_it_can_be_tried_before_it_is_added(plane, admin):
    assert plane.client("operator").post("/api/trials", json={"service": SFTP}).status_code == 403
    reply = admin.post("/api/trials", json={"service": SFTP | {"near": True}})
    look = reply.json()["id"]
    assert reply.status_code == 201 and WORD not in reply.text and plane.driver.near
    [(name, given)] = handed(plane, look).items()
    assert given == {"password": WORD} and WORD not in json.dumps(job(plane, look)) and list(job(plane, look)["services"]) == [name]
    add(admin, name=name)  # one that is really called so keeps its own key
    (folder(plane, look) / "out" / "result.json").write_text(json.dumps({"count": 1, "first": [{"name": "a.pdf", "kind": ".pdf"}], "host_keys": {name: KEY}}))
    assert admin.get(f"/api/looks/{look}").json()["found"]["first"] == [{"name": "a.pdf", "kind": ".pdf"}]
    assert not folder(plane, look).exists() and plane.db.row("SELECT host_key FROM services")["host_key"] == ""
    admin.delete(f"/api/services/{name}")
    assert admin.get("/api/services").json()["services"] == [] and plane.db.rows("SELECT * FROM connectors") == []
    assert WORD.encode() not in b"".join(one.read_bytes() for one in plane.settings.data_dir.rglob("*") if one.is_file())
    for wrong in ({"service": SFTP | {"host": ""}}, {"service": {"kind": "gone"}}, {"service": SFTP, "folder": "x"}, {"service": "x"}, {"folder": {}}, {}, []):
        assert admin.post("/api/trials", json=wrong).status_code == 400, wrong


def test_only_some_groups_may_use_it(with_accounts):  # noqa: F811
    plane = with_accounts
    root, ana, ben = client(plane, "root", "admin"), client(plane, "ana"), client(plane, "ben", groups=["staff"])
    assert add(ana).status_code == 403
    assert add(root, groups=["nobody"]).status_code == 400
    assert add(root, groups=["staff"]).json()["groups"] == ["staff"]
    assert ana.get("/api/services").json() == {"services": []} and [one["name"] for one in ben.get("/api/connectors").json()["services"]] == ["files"]
    for path in ("/api/connectors", "/api/looks"):
        reply = ana.post(path, json=flow())
        assert reply.status_code == 400 and "You cannot collect from files" in reply.json()["error"]
    made = ben.post("/api/connectors", json=flow("2026")).json()["name"]
    ben.put(f"/api/connectors/{made}/access", json={"editor_people": ["ana"]})
    # She may change the rest, but not look into other folders.
    assert ana.put(f"/api/connectors/{made}", json={"title": "Reports"}).status_code == 200
    assert ana.put(f"/api/connectors/{made}", json=flow("salaries")).status_code == 400
    plane.connectors.groups_changed(lambda group: "team" if group == "staff" else group)
    assert root.get("/api/services").json()["services"][0]["groups"] == ["team"]


def test_a_service_without_folders_takes_none(plane, admin):
    reply = admin.put("/api/services/chat", json={"kind": "slack", "channels": "C0123ABCD", "token": "xoxb-1"})
    assert reply.json()["folders"] is False
    assert "no folders" in plane.client("operator").post("/api/connectors", json=flow("x", "chat")).json()["error"]


def test_the_launcher_is_told_whether_it_may_go_near():
    asked = []

    class Driver:
        def collect(self, *what):
            asked.append(what)

        def convert(self, *what):
            raise AssertionError

    launcher = TestClient(create_launcher(Driver()))
    assert launcher.post("/connectors/town/collect", json={"run": "0" * 16, "near": True}).status_code == 200
    assert launcher.post("/connectors/town/collect", json={"run": "0" * 16}).status_code == 200
    assert launcher.post("/connectors/town/collect", json={"run": "0" * 16, "near": "yes"}).status_code == 400
    assert asked == [("town", "0" * 16, True), ("town", "0" * 16, False)]
