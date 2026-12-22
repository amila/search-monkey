"""Ingestion inside a running agent: the worker process, the watcher, pausing and the page."""

import json
import threading
import time
import urllib.request

import pytest

from search_monkey import store
from search_monkey.ingest import ingest
from search_monkey.llm import OllamaLLM, Reply
from search_monkey.server import locks
from search_monkey.server.agent_config import load_agent
from search_monkey.server.ingestion import Ingestion
from search_monkey.server.jobs import Questions
from test_serve import LEAVE, SlowModel, call, make_agent, model, serve  # noqa: F401 (fixtures)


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
def ingestion(tmp_path, monkeypatch, request):
    """An agent with one ingested file, and the converter lock in a folder of its own."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    path = tmp_path / "agent" / "monkey.yaml"
    (path.parent / "docs").mkdir(parents=True)
    path.write_text("datasources: [docs]\nagent_workspace: out\ningest: {watch_minutes: 0}\n")
    config = load_agent(path)
    store.use_wal(config.settings.db_path)
    made = Ingestion(config, Questions(config.settings, Describer()), Describer())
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

    (docs / "hours.md").write_text("# Hours\n\nThe depot opens at 06:45.")
    until(lambda: ("added", "docs/hours.md") in events())
    (docs / "copy.md").write_text(LEAVE)
    until(lambda: ("duplicate", "docs/copy.md") in events())
    (docs / "bad.pdf").write_text("this is not a PDF")
    until(lambda: ("failed", "docs/bad.pdf") in events())
    (docs / "hours.md").unlink()
    until(lambda: ("removed", "docs/hours.md") in events())

    state = call(url + "/api/ingest")[1]
    assert state["files"] == {"ingested": 1, "duplicate": 1, "failed": 1}
    assert [d["path"] for d in call(url + "/api/documents")[1]["documents"]] == ["docs/leave.md"]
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


def test_waits_for_another_agent_then_survives_a_crash(ingestion):
    (ingestion.docs / "a.md").write_text(LEAVE)
    other = locks.converter(lambda: None)
    ingestion.start()
    until(lambda: ingestion.state()["status"] == "waiting")
    assert not ingestion.state()["questions_held"]

    ingestion._process.kill()
    state = until(lambda: idle(ingestion))
    assert "stopped unexpectedly" in state["error"]
    assert ingestion.log()[0]["event"] == "stopped"

    other.close()
    ingestion.rescan()
    until(lambda: ingestion.state()["files"]["ingested"] == 1)
    state = until(lambda: idle(ingestion))
    assert state["error"] is None
    conn = store.connect(ingestion._config.settings.db_path)
    assert store.list_documents(conn)[0]["summary"] == "About it."


def test_missing_folder_is_reported_once(ingestion):
    ingestion.docs.rmdir()
    ingestion.start()
    until(lambda: ingestion.state()["error"])
    ingestion.rescan()
    until(lambda: idle(ingestion))
    assert "not found" in ingestion.state()["error"]
    assert len(ingestion.log()) == 1


def test_pausing_waits_for_the_running_question(ingestion):
    settings = ingestion._config.settings
    conn = store.connect(settings.db_path)
    store.replace_document(conn, store.Document("a.md", "1", "a"), [LEAVE])
    slow = SlowModel()
    questions = Questions(settings, slow, concurrent=2)
    first = questions.submit("one", "rest")
    until(lambda: first.status == "running")

    pausing = threading.Thread(target=questions.pause)
    pausing.start()
    until(lambda: questions.paused)
    second = questions.submit("two", "rest")
    time.sleep(0.2)
    assert pausing.is_alive() and second.status == "queued"
    slow.go.set()
    pausing.join(10)
    assert not pausing.is_alive() and first.status == "done" and second.status == "queued"
    questions.resume()
    assert second.finished.wait(10)


def test_unloading_an_absent_ollama_is_harmless():
    OllamaLLM("m", "http://127.0.0.1:9", 4096).unload()


def test_files_are_searched_filtered_and_paged(tmp_path, model):  # noqa: F811
    path = make_agent(tmp_path, model)
    settings = load_agent(path).settings
    conn = store.connect(settings.db_path)
    for number in range(12):
        name = f"docs/Report_{number:02}.md"
        (tmp_path / name).write_text(f"Report {number}")
    (tmp_path / "docs" / "Copy.md").write_text(LEAVE)
    ingest(conn, settings, lambda file: [file.read_text()])
    store.record_file(conn, "docs/Report_00.md", "0", 1, 1, "failed", error="broken")
    store.delete_document(conn, "docs/Report_00.md")
    title = store.Document("docs/Report_03.md", "", "Depot hours", "note", "2024", "Opening 100% of days")
    store.set_catalogue(conn, title)

    def find(query):
        rows, counts = store.find_files(conn, **query)
        return [row["path"].removeprefix("docs/") for row in rows], counts

    assert find({"text": "opening DEPOT"})[0] == ["Report_03.md"]
    assert find({"text": "100%"})[0] == ["Report_03.md"]
    assert find({"text": "%"})[0] == ["Report_03.md"]  # not a wildcard
    assert find({"text": "report_1", "order": "name"})[0] == ["Report_10.md", "Report_11.md"]
    assert find({"text": "\\"})[0] == []
    failed, counts = find({"text": "report", "status": "failed"})
    assert failed == ["Report_00.md"] and counts == {"ingested": 11, "failed": 1}
    # Copy.md, leave.md and Report_00 to Report_11
    assert find({"order": "name", "limit": 2, "offset": 12})[0] == ["Report_10.md", "Report_11.md"]
    conn.close()


def test_files_api(tmp_path, model, serve):  # noqa: F811
    path = make_agent(tmp_path, model, "server: {auth_token: letmein}\n")
    _, url = serve(path)
    token = {"Authorization": "Bearer letmein"}
    assert call(url + "/api/files")[0] == 401
    status, found = call(url + "/api/files?q=leave&status=ingested&limit=1", headers=token)
    assert status == 200 and found["total"] == 1 and found["counts"] == {"ingested": 1}
    assert found["files"][0]["path"] == "docs/leave.md" and found["files"][0]["page_count"] == 1
    assert call(url + "/api/files?q=nothing", headers=token)[1]["files"] == []
    assert call(url + "/api/files?limit=x&offset=-1", headers=token)[0] == 200
    assert call(url + "/api/files?sort=path;drop", headers=token)[0] == 400
    assert call(url + "/api/files?status=other", headers=token)[0] == 400
