"""Pictures in PDFs: finding them, reading them once, and keeping what was read."""

import base64
import io
import json
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pypdfium2
import pytest
from conftest import make_pdf
from PIL import Image

from search_monkey import figures, store, tools
from search_monkey.config import Settings
from search_monkey.extract import extract
from search_monkey.ingest import ingest, read_figures, read_pictures
from search_monkey.llm import LLMError, Reply, build_vision_llm
from search_monkey.server.agent_config import load_agent
from search_monkey.server.ingestion import Ingestion
from test_ingestion import Describer, until

WORDS = "This page holds enough ordinary text to count as a page with real content on it."
CHART = "| Series | 2022 |\n| --- | --- |\n| Zebra revenue | $5,013 |"


def pdf_with(pages: list[tuple[list[str], tuple | None]]) -> bytes:
    """Each page is its lines of text, and where its picture is: left, bottom, width, height."""
    pdf = pypdfium2.PdfDocument(make_pdf([lines for lines, _ in pages]))
    for number, (_, box) in enumerate(pages):
        if box:
            page = pdf[number]
            image = pypdfium2.PdfImage.new(pdf)
            image.set_bitmap(pypdfium2.PdfBitmap.from_pil(Image.new("RGB", (40, 40), "red")))
            image.set_matrix(pypdfium2.PdfMatrix(box[2], 0, 0, box[3], box[0], box[1]))
            page.insert_obj(image)
            page.gen_content()
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


class Viewer:
    """A vision model that says the same about every picture. Its messages leave out titles."""

    model = "fake"

    def __init__(self, *replies, title="None."):
        self.replies = list(replies) or [CHART]
        self.title = title
        self.messages = []

    def chat(self, messages, tools=None, schema=None):
        if messages[0]["content"] == figures.TITLE_PROMPT:
            return Reply(self.title)
        self.messages += messages
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return Reply(reply)


@pytest.fixture
def seeing(settings) -> Settings:
    return replace(settings, vision_model="eyes")


def put(settings, name="a.pdf", pages=(([WORDS], None), ([WORDS], (100, 100, 300, 300)))):
    (settings.pdf_dir / name).write_bytes(pdf_with(list(pages)))


def content(conn, page=2, doc_id=None) -> str:
    doc_id = doc_id or store.list_documents(conn)[-1]["doc_id"]
    return tools.read_pages(conn, doc_id, page, page)[0].content


def test_finds_pages_worth_reading(settings):
    put(settings, pages=[
        ([WORDS], None),
        ([WORDS], (100, 100, 300, 300)),
        ([WORDS], (100, 100, 40, 40)),  # a logo
        ([], (0, 0, 612, 792)),  # a scan
        ([WORDS] * 8, (0, 0, 612, 792)),  # a scan that has its text already
    ])
    found = figures.find_figures(settings.pdf_dir / "a.pdf", 50)
    assert [(f.page, f.is_scan) for f in found] == [(2, False), (4, True)]
    assert (found[1].below, found[1].above) == (0, 0)


def test_the_crop_cuts_through_no_line(settings):
    # The first line is at 720 points and is about 9 high; the picture ends in the middle of it.
    put(settings, pages=[([WORDS], (100, 400, 300, 324))])
    figure = figures.find_figures(settings.pdf_dir / "a.pdf", 50)[0]
    assert 792 - figure.above > 729
    assert figure.below == pytest.approx(394)
    image = Image.open(io.BytesIO(base64.b64decode(figures.picture(settings.pdf_dir / "a.pdf", figure))))
    assert image.size[0] == figures.LONG_SIDE


def test_readings_can_be_found_and_cited(conn, seeing):
    put(seeing)
    ingest(conn, seeing, extract)
    before = store.list_documents(conn)
    events = []
    llm = Viewer()
    assert read_pictures(conn, seeing, llm, events=events.append) == {}

    assert [e["path"] for e in events] == ["a.pdf p. 2"]
    assert [(h.page) for h in tools.search(conn, "zebra")] == [2]
    assert content(conn).startswith(WORDS) and content(conn).endswith(CHART)
    assert figures.NOTE in content(conn) and content(conn, 1) == WORDS
    assert store.list_documents(conn) == before  # the same id, so answers can still cite it
    assert len(list(store.iter_pages(conn, None))) == 2
    assert llm.messages[0]["content"] == figures.FIGURE_PROMPT


def test_each_picture_is_read_once(conn, seeing):
    put(seeing)
    llm = Viewer()
    ingest(conn, seeing, extract)
    read_pictures(conn, seeing, llm)
    read_pictures(conn, seeing, llm)
    ingest(conn, seeing, extract, force=True)
    assert content(conn).count("Zebra") == 1

    (seeing.pdf_dir / "a.pdf").rename(seeing.pdf_dir / "moved.pdf")
    empty = store.connect(seeing.index_path)  # the index was deleted
    ingest(empty, seeing, extract)
    assert "Zebra" in content(empty)
    read_pictures(empty, seeing, llm)
    assert len(llm.messages) == 1


def test_saved_readings_reach_an_index_made_without_them(conn, settings, seeing):
    put(settings)
    ingest(conn, seeing, extract)
    read_pictures(conn, seeing, Viewer())
    other = store.connect(settings.index_path)
    ingest(other, settings, extract)  # the setting is off
    assert content(other) == WORDS
    llm = Viewer()
    read_pictures(other, seeing, llm)
    assert "Zebra" in content(other) and not llm.messages


def test_another_model_reads_again(conn, seeing):
    put(seeing)
    ingest(conn, seeing, extract)
    read_pictures(conn, seeing, Viewer())
    read_pictures(conn, replace(seeing, vision_model="new"), Viewer("A lion."))
    assert "A lion." in content(conn) and "Zebra" not in content(conn)


def test_a_changed_file_is_read_again_and_the_old_reading_forgotten(conn, seeing):
    put(seeing)
    ingest(conn, seeing, extract)
    read_pictures(conn, seeing, Viewer())
    put(seeing, pages=[(["Changed. " + WORDS], None), ([WORDS], (90, 90, 300, 300))])
    ingest(conn, seeing, extract)
    assert "Zebra" not in content(conn)
    read_pictures(conn, seeing, Viewer("A lion."))
    assert "A lion." in content(conn)
    assert len(read_figures(seeing)) == 1


def test_a_logo_adds_nothing_and_is_not_read_again(conn, seeing):
    put(seeing)
    ingest(conn, seeing, extract)
    llm = Viewer("None.")
    read_pictures(conn, seeing, llm)
    read_pictures(conn, seeing, llm)
    assert content(conn) == WORDS and len(llm.messages) == 1


def test_a_title_inside_the_picture_is_searchable(conn, seeing):
    put(seeing)
    ingest(conn, seeing, extract)
    read_pictures(conn, seeing, Viewer(title="South America\nFacilities in Chile"))
    assert f"# South America Facilities in Chile\n\n{CHART}" in content(conn)
    assert [h.page for h in tools.search(conn, "south america")] == [2]


@pytest.mark.parametrize("title", ["none", "Zebra  Revenue", "word " * 50])
def test_no_title_is_added(conn, seeing, title):  # there is none, it was read already, or it is a paragraph
    put(seeing)
    ingest(conn, seeing, extract)
    read_pictures(conn, seeing, Viewer(title=title))
    assert content(conn).endswith(f"{figures.NOTE}\n{CHART}")


def test_a_title_is_asked_for_only_on_pages_with_little_text(settings):
    put(settings, pages=[
        ([WORDS], (100, 100, 300, 300)),
        ([WORDS] * 8, (100, 100, 300, 300)),
        ([], (0, 0, 612, 792)),  # a scan, copied whole
    ])
    found = figures.find_figures(settings.pdf_dir / "a.pdf", 50)
    assert [f.ask_title for f in found] == [True, False, False]


THREE = [([WORDS], (100, 100, 300, 300))] * 3


def test_a_failed_page_is_reported_and_tried_again(conn, seeing):
    put(seeing, pages=THREE)
    ingest(conn, seeing, extract)
    failed = read_pictures(conn, seeing, Viewer("one", LLMError("too big"), "three"))
    assert failed == {"a.pdf p. 2": "too big"}
    assert "three" in content(conn, 3)
    llm = Viewer("two")
    assert read_pictures(conn, seeing, llm) == {}
    assert "two" in content(conn, 2) and len(llm.messages) == 1


def test_stops_when_the_server_is_down(conn, seeing):
    put(seeing, pages=THREE)
    ingest(conn, seeing, extract)
    llm = Viewer(LLMError("down"))
    assert list(read_pictures(conn, seeing, llm)) == ["a.pdf p. 1", "a.pdf p. 2"]
    assert len(llm.messages) == 2


def test_a_damaged_file_does_not_stop_the_others(conn, seeing, monkeypatch):
    put(seeing, "a.pdf")
    put(seeing, "b.pdf", THREE[:1])
    ingest(conn, seeing, extract)
    find = figures.find_figures

    def broken(path, minimum):
        if path.name == "a.pdf":
            raise ValueError("bad page")
        return find(path, minimum)

    monkeypatch.setattr(figures, "find_figures", broken)
    assert read_pictures(conn, seeing, Viewer()) == {"a.pdf": "ValueError: bad page"}
    assert [h.title for h in tools.search(conn, "zebra")] == ["b"]


@pytest.mark.parametrize("text, expected", [
    ("a\nb\n" + "row\n" * 50 + "ro", "a\nb\nrow"),
    ("title\n" + "x\ny\n\n" * 9, "title\nx\ny"),
    ("| 7% |\n| 7% |\n| 7% |", "| 7% |\n| 7% |\n| 7% |"),
    ("plain", "plain"),
])
def test_loops_are_cut(text, expected):
    assert figures.without_loop(text) == expected


@pytest.mark.parametrize("values, expected", [
    (range(100, 205, 5), True),  # seen on a chart of 60 uneven points
    (range(300, 80, -20), True),
    ([100, 100, 100, 100, 100, 100, 100, 100, 100], False),
    ([100, 110, 120, 130, 140, 150], False),
    ([100, 95, 126, 147, 190, 157, 100, 93, 138, 193], False),
])
def test_estimates_in_equal_steps_are_dropped(values, expected):
    assert figures.is_invented("| Share | " + " | ".join(f"~${v}" for v in values)) is expected


def test_only_ollama_is_shown_pictures(settings):
    hosted = replace(settings, provider="openai", llm_url="https://far.example/v1", vision_model="eyes")
    assert build_vision_llm(hosted)._url == "http://127.0.0.1:11434/api/chat"
    own = replace(settings, provider="ollama", llm_url="http://gpu.lan:11434", model="eyes", vision_model="eyes")
    llm = build_vision_llm(own)
    assert llm._url == "http://gpu.lan:11434/api/chat" and llm._num_ctx == own.num_ctx


@pytest.fixture
def ollama():
    """A stand-in for Ollama. It answers slowly enough for a run to be interrupted."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            server.gate.wait(5)
            reply = json.dumps({"message": {"content": CHART}}).encode()
            try:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(reply)
            except OSError:
                pass  # the reader was stopped

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.gate, server.seen = threading.Event(), seen
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.gate.set()
    server.shutdown()


def test_agent_breaks_off_for_new_files_and_carries_on(tmp_path, ollama):
    docs = tmp_path / "docs"
    docs.mkdir()
    path = tmp_path / "agent.yaml"
    path.write_text(
        "datasources: [docs]\nagent_workspace: out\n"
        f"llm: {{base_url: 'http://127.0.0.1:{ollama.server_port}'}}\n"
        "ingest: {watch_minutes: 0, summaries: false, vision_model: eyes}\n"
    )
    (docs / "a.pdf").write_bytes(pdf_with(THREE))
    ingestion = Ingestion(load_agent(path), Describer())
    ingestion.start()
    try:
        until(lambda: ollama.seen)
        assert ingestion.state()["status"] == "picturing"
        assert ollama.seen[0]["model"] == "eyes" and ollama.seen[0]["messages"][0]["images"]
        (docs / "b.pdf").write_bytes(pdf_with([(["Newcomer. " + WORDS], None)]))
        ingestion.rescan()
        ollama.gate.set()
        until(lambda: ingestion.state()["files"]["ingested"] == 2)
        conn = store.connect(ingestion._config.settings.index_path)
        until(lambda: len(tools.search(conn, "zebra")) == 3)
        until(lambda: ingestion.state()["status"] == "idle")
        assert ingestion.state()["error"] is None
        assert len(ollama.seen) <= 8  # two questions a page; at most the page it was on is read twice
    finally:
        ingestion.stop()


def test_agent_keeps_reporting_pictures_it_could_not_read(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.pdf").write_bytes(pdf_with(THREE[:1]))
    path = tmp_path / "agent.yaml"
    path.write_text(
        "datasources: [docs]\nagent_workspace: out\n"
        "llm: {base_url: 'http://127.0.0.1:9'}\n"  # nothing listens there
        "ingest: {watch_minutes: 0.01, summaries: false, vision_model: eyes}\n"
    )
    ingestion = Ingestion(load_agent(path), Describer())
    ingestion.start()
    try:
        until(lambda: "Pictures not read in docs/a.pdf p. 1" in (ingestion.state()["error"] or ""))
        time.sleep(1.5)  # a few checks of the folder
        assert "Pictures not read" in ingestion.state()["error"]
        assert ingestion.state()["files"]["ingested"] == 1
    finally:
        ingestion.stop()


def test_paddleocr_is_given_its_tasks_and_a_made_up_table_is_not_kept():
    good = "Units | North | South\nQ1 | 10 | 8\nQ2 | 14 | 9"
    assert figures.is_table(good)
    assert not figures.is_table("Costs | Rent | Other\n45% | 10% | 5%\n30% | 25% | 1%")
    assert not figures.is_table("Revenue | 2022 | 2023\n2022 | 31 | 33\n2023 | 33 | 35")
    assert not figures.is_table("Request Manager approves")
    assert figures._without_run("a $45" + "0" * 80) == "a $45"
    years = "Revenue\n" + "\n".join(str(year) for year in range(2022, 2096))
    assert figures.without_counting(years) == "Revenue"
    assert figures.without_counting("Steps\n1\n2\n3") == "Steps\n1\n2\n3"
