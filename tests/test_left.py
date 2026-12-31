"""Connectors that leave documents where they are: nothing of them is kept, and agents still read them."""

import json
import threading

import pytest
from control_fakes import Plane
from test_collect import PDF, TOWN, Sites, page
from test_feeds import SFTP, Entry, gateway, plane, runs, service  # noqa: F401

from search_monkey.control import feeds
from search_monkey_connectors import collect, hand
from search_monkey_connectors.collect import Collector, Fetcher, Refused, fetch_one
from search_monkey_connectors.flow import LEFT, check, simple

PLAN = b"%PDF-1.7 the plan"


def left(*sources):
    return simple(list(sources), store=LEFT)


def test_converted_documents_cannot_be_left():
    drawn = left({"kind": "links", "addresses": ["https://town.example/a.pdf"]})
    drawn["steps"].append({"id": "md", "kind": "markdown", "x": 1, "y": 1})
    drawn["lines"] = [{"from": "start", "to": "source-0"}, {"from": "source-0", "to": "md"}, {"from": "md", "to": "storage"}]
    with pytest.raises(ValueError, match="new files"):
        check(drawn)


def test_a_run_keeps_no_files_and_a_page_can_be_fetched_again(tmp_path):
    sites = Sites({f"{TOWN}/a/": page('<a href="plan.pdf">Plan</a>', "Houses"), f"{TOWN}/a/plan.pdf": PDF})
    result = Collector({"flow": left({"kind": "website", "address": f"{TOWN}/a/"})}, tmp_path, sites.fetcher()).run()
    assert not [one for one in tmp_path.iterdir() if one.name != "progress.json"]
    assert {(one["file"], one["store"], one["ref"]["web"]) for one in result["files"].values()} == {(None, LEFT, True)}
    title = fetch_one(sites.fetcher(), f"{TOWN}/a/", "2026-01-01T00:00:00Z", tmp_path / "again")
    assert title == "Houses" and b"search-monkey-fetched: 2026-01-01" in (tmp_path / "again").read_bytes()
    with pytest.raises(Refused):
        fetch_one(sites.fetcher(), f"{TOWN}/a/gone.pdf", "", tmp_path / "gone")


def test_an_agent_reads_what_was_left_at_the_source(plane, service, monkeypatch):  # noqa: F811
    service.there = [Entry("plan.pdf", PLAN, mark="1")]
    admin = plane.client("admin")
    assert admin.put("/api/services/files", json=SFTP).status_code == 200
    flow = left({"kind": "service", "service": "files", "folder": ""})
    made = admin.post("/api/connectors", json={"title": "Plans", "flow": flow})
    assert made.status_code == 201, made.text

    # The connector's run, then the containers that hand out documents.
    run, handed = Collector, plane.driver.collect

    def collect_(name, key, near=False):
        root = plane.settings.data_dir / "connectors" / name
        job = json.loads((root / "job" / "job.json").read_text())
        if "hand" in job:
            return handed(name, key, near)
        plane.driver.at_work[name] = {"id": name, "run": key, "running": False}
        collect.write_json(root / "out" / "result.json", run(job, root / "out", Fetcher(), service).run())

    plane.driver.collect = collect_
    plane.connectors.tick()
    plane.connectors.tick()
    one = plane.connectors.get("plans")
    assert (one["documents"], one["state"], one["stores"]) == (1, "good", [LEFT]), one["note"]
    assert not list((plane.settings.data_dir / "connectors" / "plans").glob("kept/*"))

    agent = plane.create(folders={"documents": "plans"})
    plane.run(agent)
    plane.agent = agent
    reads = gateway(plane, agent)
    [found] = reads.get("/documents/documents").json()["files"]
    assert found["size"] == -1 and found["name"].endswith("plan.pdf")
    before = service.fetched[:]
    reply = reads.get(f"/documents/documents/{found['name']}", params={"tag": found["tag"]})
    assert (reply.status_code, reply.content) == (200, PLAN) and service.fetched == [*before, "plan.pdf"]


def test_links_that_were_left_are_fetched_from_the_web(tmp_path, monkeypatch):
    plane = Plane(tmp_path)
    monkeypatch.setattr(feeds, "STEP", 0.002)
    monkeypatch.setattr(feeds, "ALIVE_EVERY", 10**9)
    monkeypatch.setattr(hand, "LOOK_EVERY", 0.002)
    sites = Sites({f"{TOWN}/plan.pdf": PDF})
    admin = plane.client("admin")
    made = admin.post("/api/connectors", json={"title": "Plans", "flow": left({"kind": "links", "addresses": [f"{TOWN}/plan.pdf"]})})
    assert made.status_code == 201, made.text
    handed = plane.driver.collect

    def collect_(name, key, near=False):
        root = plane.settings.data_dir / "connectors" / name
        job = json.loads((root / "job" / "job.json").read_text())
        if "hand" not in job:
            plane.driver.at_work[name] = {"id": name, "run": key, "running": False}
            return collect.write_json(root / "out" / "result.json", Collector(job, root / "out", sites.fetcher()).run())
        assert (job["hand"], job["services"]) == (hand.WEB, {})
        handed(name, key, near)
        collect.write_json(root / "out" / "progress.json", {"done": 0})
        web = hand.Hand(root, hand.WEB, None, clock=lambda: 0 if plane.driver.at_work.get(name, {}).get("run") == key else 10**6,
                        fetcher=sites.fetcher())
        threading.Thread(target=web.run, daemon=True).start()

    plane.driver.collect = collect_
    plane.connectors.tick()
    plane.connectors.tick()
    agent = plane.create(folders={"documents": "plans"})
    plane.run(agent)
    reads = gateway(plane, agent)
    [found] = reads.get("/documents/documents").json()["files"]
    reply = reads.get(f"/documents/documents/{found['name']}", params={"tag": found["tag"]})
    assert (reply.status_code, reply.content) == (200, b"%PDF-1.7 the plan")
