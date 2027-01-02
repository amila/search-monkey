"""Ingestion inside a running agent: the worker process, the watcher and the page."""

import json
import shutil
import time
import urllib.request

import pytest
from conftest import make_pdf

from search_monkey import meaning, store
from search_monkey.ingest import ingest
from search_monkey.llm import LLMError, Reply
from search_monkey.server.agent_config import load_agent
from search_monkey.server import ingestion as module
from search_monkey.server.ingestion import Ingestion
from test_serve import LEAVE, call, make_agent, model, serve  # noqa: F401 (fixtures)


def until(check, seconds=40):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(0.05)
    pytest.fail("timed out")


class Describer:
    """Writes catalogue entries."""

    model = "fake"

    def chat(self, messages, tools=None, schema=None):
        entry = {"title": "A title", "doc_type": "note", "doc_date": "", "summary": "About it."}
        return Reply(json.dumps(entry))


@pytest.fixture
def ingestion(tmp_path):
    """An agent with an empty document folder."""
    path = tmp_path / "agent" / "monkey.yaml"
    (path.parent / "docs").mkdir(parents=True)
    path.write_text("datasources: [docs]\nagent_workspace: out\ningest: {watch_minutes: 0}\n")
    config = load_agent(path)
    made = Ingestion(config, Describer())
    made.docs = path.parent / "docs"
    yield made
    made.stop()


def idle(ingestion):
    state = ingestion.state()
    return state if state["status"] == "idle" and not state["rescan_requested"] else None


def test_agent_ingests_watches_and_remembers(tmp_path, model, serve):  # noqa: F811
    path = make_agent(tmp_path, model, ingest_section="{summaries: false, watch_minutes: 0.01}")
    docs = tmp_path / "docs"
    process, url = serve(path)

    def events():
        entries = call(url + "/api/ingest/log")[1]["entries"]
        return {(e["event"], e.get("path")) for e in entries}

    (docs / "hours.pdf").write_bytes(make_pdf([["The depot opens at 06:45."]]))
    until(lambda: ("added", "docs/hours.pdf") in events())
    shutil.copy(docs / "leave.pdf", docs / "copy.pdf")
    until(lambda: ("duplicate", "docs/copy.pdf") in events())
    (docs / "bad.pdf").write_text("this is not a PDF")
    (docs / "notes.xlsx").write_text("not read")
    until(lambda: ("failed", "docs/bad.pdf") in events())
    (docs / "hours.pdf").unlink()
    until(lambda: ("removed", "docs/hours.pdf") in events())

    # The file's record goes just after its log entry.
    files = {"ingested": 1, "duplicate": 1, "failed": 1}
    until(lambda: call(url + "/api/ingest")[1]["files"] == files)
    assert "docs/notes.xlsx" in call(url + "/api/ingest")[1]["unsupported"]
    assert [d["path"] for d in call(url + "/api/documents")[1]["documents"]] == ["docs/leave.pdf"]
    assert call(url + "/api/ask", {"question": "How much leave?"})[0] == 200
    before = len(call(url + "/api/ingest/log")[1]["entries"])
    time.sleep(1.5)  # a few checks: neither the failure nor the copy is tried again
    assert len(call(url + "/api/ingest/log")[1]["entries"]) == before

    process.terminate()
    assert process.wait(10) == 0
    _, url = serve(path)
    assert len(call(url + "/api/ingest/log")[1]["entries"]) == before
    old = call(url + "/api/questions")[1]["questions"]
    assert [(q["question"], q["status"]) for q in old] == [("How much leave?", "done")]


def test_page_needs_no_token_but_its_data_does(tmp_path, model, serve):  # noqa: F811
    _, url = serve(make_agent(tmp_path, model, "server: {auth_token: letmein}\n"))
    for path in ("/", "/static/app.js", "/static/style.css", "/static/monkey.png"):
        with urllib.request.urlopen(url + path) as page:
            assert page.status == 200
            assert "script-src 'self'" in page.headers["Content-Security-Policy"]
    assert call(url + "/api/ingest", {})[0] == 401
    assert call(url + "/api/ingest/log")[0] == 401
    token = {"Authorization": "Bearer letmein"}
    assert call(url + "/api/ingest", {}, headers=token)[0] == 202
    evil = token | {"Origin": "http://evil.example"}
    assert call(url + "/api/ingest", {}, headers=evil)[0] == 403


def test_prepares_search_by_meaning_and_tries_again(tmp_path, monkeypatch):
    path = tmp_path / "agent.yaml"
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.pdf").write_bytes(make_pdf([[LEAVE]]))
    path.write_text("datasources: [docs]\nagent_workspace: out\nsearch: {by: meaning}\ningest: {watch_minutes: 0.005}\n")
    config = load_agent(path)

    class Embedder:
        model, away, seen = "fake", True, []

        def embed(self, texts, query=False):
            self.seen.append(ingestion.state()["status"])
            if self.away:
                raise LLMError("no such model")
            return [[1.0, 0.0]] * len(texts)

    embedder = Embedder()
    monkeypatch.setattr(module, "build_embedder", lambda settings: embedder)
    monkeypatch.setattr(meaning, "build_embedder", lambda settings: embedder)
    ingestion = Ingestion(config, Describer())
    ingestion.start()
    try:
        until(lambda: "docs/a.pdf cannot be searched by meaning yet: no such model" == ingestion.state()["error"])
        assert ingestion.state()["files"]["unlearned"] == 1 and ingestion.state()["meaning_error"] == "no such model"
        snapshot = store.snapshot(config.settings.index_path)
        read, learn, *_ = ingestion.steps(snapshot, "docs/a.pdf")
        assert (read["state"], read["pages"]) == ("done", 1)
        assert learn["state"] != "done" and (learn["done"], learn["pages"]) == (0, 1)
        assert ingestion.steps(snapshot, "docs/none.pdf") is None
        embedder.away = False  # nobody has to ask for it
        until(lambda: ingestion.state()["error"] is None and idle(ingestion))
        assert set(embedder.seen) == {"embedding"}
        assert ingestion.state()["files"]["unlearned"] == 0 and ingestion.state()["meaning_error"] is None
        snapshot = store.snapshot(config.settings.index_path)
        assert meaning.Search(config.settings).pages(snapshot, "?", None, 5)[0][0]["page"] == 1
        learn = ingestion.steps(snapshot, "docs/a.pdf")[1]
        assert (learn["state"], learn["done"], learn["problem"]) == ("done", 1, None)
        done = len(embedder.seen)
        time.sleep(1)  # a few checks: nothing is embedded again
        assert len(embedder.seen) == done
    finally:
        ingestion.stop()


def test_survives_a_crash_of_the_worker(ingestion, monkeypatch):
    (ingestion.docs / "a.pdf").write_bytes(make_pdf([[LEAVE]]))
    follow = ingestion._follow

    def crash(event):
        if event["event"] == "converting":
            ingestion._process.kill()
        follow(event)

    # A pipe that is not read holds the worker up, so many files keep it busy until the kill.
    for number in range(200):
        (ingestion.docs / f"b{number}.pdf").write_bytes(make_pdf([[f"Page {number}"]] * 5))
    monkeypatch.setattr(ingestion, "_follow", crash)
    ingestion.start()
    state = until(lambda: idle(ingestion) if ingestion.state()["error"] else None)
    assert "stopped unexpectedly" in state["error"]
    assert ingestion.log()[0]["event"] == "stopped"

    for number in range(200):
        (ingestion.docs / f"b{number}.pdf").unlink()
    monkeypatch.setattr(ingestion, "_follow", follow)
    ingestion.rescan()
    until(lambda: ingestion.state()["files"]["ingested"] == 1)
    state = until(lambda: idle(ingestion))
    assert state["error"] is None
    conn = store.connect(ingestion._config.settings.index_path)
    assert store.list_documents(conn)[0]["summary"] == "About it."


@pytest.mark.parametrize("asked", [True, False])  # by an upload, or found by the watcher
def test_new_files_are_read_before_the_other_summaries(tmp_path, asked):
    path, docs = tmp_path / "agent.yaml", tmp_path / "docs"
    docs.mkdir()
    for name in "abc":
        (docs / f"{name}.pdf").write_bytes(make_pdf([[f"Page {name}"]]))
    path.write_text(f"datasources: [docs]\nagent_workspace: out\ningest: {{watch_minutes: {0 if asked else 0.001}}}\n")
    read, statuses = [], []

    class Slow(Describer):
        def chat(self, messages, tools=None, schema=None):
            read.append(ingestion.state()["files"]["ingested"])
            if len(read) == 1:
                (docs / "d.pdf").write_bytes(make_pdf([["Page d"]]))
                if asked:
                    ingestion.rescan()
                else:
                    time.sleep(0.1)  # longer than between two checks
            return super().chat(messages)

    ingestion = Ingestion(load_agent(path), Slow())
    keep = ingestion._set
    ingestion._set = lambda **values: (statuses.append(values.get("status")), keep(**values))
    ingestion.start()
    try:
        until(lambda: len(read) >= 4 and idle(ingestion))
    finally:
        ingestion.stop()
    assert read == [3, 4, 4, 4]  # one summary, the new file, then the others, each once
    assert "idle" not in statuses[:len(statuses) - statuses[::-1].index("summarising")]
    conn = store.connect(ingestion._config.settings.index_path)
    assert all(doc["summary"] for doc in store.list_documents(conn))
    conn.close()


def test_missing_folder_is_reported_once(ingestion):
    ingestion.docs.rmdir()
    ingestion.start()
    until(lambda: ingestion.state()["error"])
    ingestion.rescan()
    until(lambda: idle(ingestion))
    assert "not found" in ingestion.state()["error"]
    assert len(ingestion.log()) == 1


def test_files_are_searched_filtered_and_paged(tmp_path, model):  # noqa: F811
    path = make_agent(tmp_path, model)
    settings = load_agent(path).settings
    conn = store.connect(settings.index_path)
    for number in range(12):
        name = f"docs/Report_{number:02}.pdf"
        (tmp_path / name).write_text(f"Report {number}")
    shutil.copy(tmp_path / "docs" / "leave.pdf", tmp_path / "docs" / "Copy.pdf")
    ingest(conn, settings, lambda file: ["text"])
    store.record_file(conn, "docs/Report_00.pdf", "0", 1, 1, "failed", error="broken")
    store.delete_document(conn, "docs/Report_00.pdf")
    title = store.Document("docs/Report_03.pdf", "", "Depot hours", "note", "2024", "Opening 100% of days")
    store.set_catalogue(conn, title)

    def find(query):
        rows, counts = store.find_files(conn, **query)
        return [row["path"].removeprefix("docs/") for row in rows], counts

    assert find({"text": "opening DEPOT"})[0] == ["Report_03.pdf"]
    assert find({"text": "100%"})[0] == ["Report_03.pdf"]
    assert find({"text": "%"})[0] == ["Report_03.pdf"]  # not a wildcard
    assert find({"text": "report_1", "order": "name"})[0] == ["Report_10.pdf", "Report_11.pdf"]
    assert find({"text": "\\"})[0] == []
    failed, counts = find({"text": "report", "status": "failed"})
    assert failed == ["Report_00.pdf"] and counts == {"ingested": 11, "failed": 1}
    # Copy.pdf, leave.pdf and Report_00 to Report_11
    assert find({"order": "name", "limit": 2, "offset": 12})[0] == ["Report_10.pdf", "Report_11.pdf"]
    conn.close()


def test_files_api(tmp_path, model, serve):  # noqa: F811
    path = make_agent(tmp_path, model, "server: {auth_token: letmein}\n")
    _, url = serve(path)
    token = {"Authorization": "Bearer letmein"}
    assert call(url + "/api/files")[0] == 401
    status, found = call(url + "/api/files?q=leave&status=ingested&limit=1", headers=token)
    assert status == 200 and found["total"] == 1 and found["counts"] == {"ingested": 1}
    assert found["files"][0]["path"] == "docs/leave.pdf" and found["files"][0]["page_count"] == 1
    assert call(url + "/api/files?q=nothing", headers=token)[1]["files"] == []
    assert call(url + "/api/files?limit=x&offset=-1", headers=token)[0] == 200
    assert call(url + "/api/files?sort=path;drop", headers=token)[0] == 400
    assert call(url + "/api/files?status=other", headers=token)[0] == 400
