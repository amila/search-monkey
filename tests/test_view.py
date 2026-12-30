"""Opening the document that an answer cites: who may, what is shown, and the way there."""

import base64
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import make_pdf
from control_fakes import Plane
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from test_control_auth import URL, begin, issuer, plane  # noqa: F401 (fixtures)
from test_formats import make_docx, para
from test_serve import SAM, bearer, call, make_agent, make_shared_agent, model, serve  # noqa: F401 (fixtures)

from search_monkey import store
from search_monkey.extract import extract
from search_monkey.ingest import ingest
from search_monkey.server import viewing
from search_monkey.server.agent_config import load_agent


def reread(path):
    settings = load_agent(path).settings
    conn = store.connect(settings.index_path)
    ingest(conn, settings, extract)
    conn.close()


def test_each_kind_is_shown_as_it_can_be(tmp_path, model, serve):
    path = make_agent(tmp_path, model)
    docs = tmp_path / "docs"
    (docs / "leave.pdf").write_bytes(make_pdf([["Page one."], ["Page two."]]))
    (docs / "rules.docx").write_bytes(make_docx(para("No pets in the office.")))
    (docs / "notes.md").write_text("# Parking\n\nBehind the building.\n")
    reread(path)
    _, url = serve(path)

    status, pdf = call(f"{url}/api/view?path=docs/leave.pdf&page=2")
    assert status == 200 and (pdf["kind"], pdf["page"], pdf["pages"], pdf["place"]) == ("pdf", 2, 2, "p. 2")
    assert base64.b64decode(pdf["image"]).startswith(b"\x89PNG") and "Page two." in pdf["text"] and "file" not in pdf
    assert call(f"{url}/api/view?path=docs/leave.pdf&page=9")[1]["page"] == 1

    found = call(f"{url}/api/view?path=docs/rules.docx")[1]
    assert found["kind"] == "word" and base64.b64decode(found["file"]) == (docs / "rules.docx").read_bytes()
    found = call(f"{url}/api/view?path=docs/notes.md")[1]
    assert found["kind"] == "text" and "Behind the building." in found["text"] and "file" not in found

    # Gone since it was read: what was read is still there to see.
    (docs / "leave.pdf").rename(docs / "moved.bin")
    found = call(f"{url}/api/view?path=docs/leave.pdf")[1]
    assert found["kind"] == "text" and "Page one." in found["text"] and "cannot be opened" in found["note"]

    for unknown in ("docs/none.pdf", "../monkey.yaml", "docs/../monkey.yaml", "/etc/passwd", ""):
        assert call(f"{url}/api/view?path={unknown}")[0] == 404

    page = f"{url}/view?path=docs%2Fnotes.md"
    import urllib.request

    with urllib.request.urlopen(page, timeout=20) as reply:
        assert "script-src 'self';" in reply.headers["Content-Security-Policy"]


def test_a_link_opens_only_what_the_reader_may_use(tmp_path, model, serve):
    path = make_shared_agent(tmp_path, model)
    _, url = serve(path)
    theirs, other = f"{url}/api/view?path=legal/lease.pdf", f"{url}/api/view?path=docs/leave.pdf"
    assert call(theirs)[0] == 401
    assert call(theirs, headers=bearer(SAM))[0] == 200
    status, reply = call(other, headers=bearer(SAM))
    assert status == 404 and "Staff" not in str(reply)
    assert '"open document legal/lease.pdf"' in (tmp_path / "out/logs/access.jsonl").read_text()


@pytest.fixture
def proxied(tmp_path):
    seen = []

    async def agent(request):
        seen.append(request.headers.get("x-search-monkey-page"))
        return JSONResponse({})

    plane = Plane(tmp_path, Starlette(routes=[Route("/{path:path}", agent, methods=["GET", "POST"])]))
    plane.seen = seen
    return plane


def test_the_agent_hears_where_it_is_opened(proxied):
    agent = proxied.create()
    proxied.run(agent)
    client = proxied.client("operator")
    client.get(f"/agents/{agent}/api/view?path=a", headers={"x-search-monkey-page": "https://evil.example"})
    assert proxied.seen == [f"{URL}/agents/{agent}"]
    page = proxied.client().get(f"/agents/{agent}/view?path=a")
    assert page.status_code == 200 and "'unsafe-inline'" in page.headers["content-security-policy"]


def test_signing_in_leads_back_to_the_document(plane, issuer):  # noqa: F811
    def leads(to):
        client, _ = begin(plane, issuer)
        started = client.get("/auth/sign-in", params={"to": to})
        query = parse_qs(urlsplit(started.headers["location"]).query)
        issuer.nonce, issuer.challenge = query["nonce"][0], query["code_challenge"][0]
        return client.get(f"/auth/callback?code=c&state={query['state'][0]}").headers["location"]

    wanted = "/agents/a1b2/view?path=docs%2Fleave+plan.pdf&page=2"
    assert leads(wanted) == wanted
    for elsewhere in ("https://evil.example/", "//evil.example/view?x", "/agents/a/view?a\r\nb", "/agents/../view?x", "/"):
        assert leads(elsewhere) == "/"


def test_the_passage_that_the_answer_came_from_is_picked_out():
    lines = ["Leave", "Staff get 23 days of annual leave a year.", "Sick notes go to Human Resources.",
             "Revenue  4,120  3,900", "Costs  2,000  1,800"]
    record = {"answer": "Staff have **23 days** of leave [HR, p. 1]. Revenue was 4,120 [HR, p. 1].",
              "citations": [{"path": "a.pdf", "page": 1, "label": "HR", "place": "p. 1"}]}
    sentences = viewing.claims(record, "a.pdf", 1)
    assert sentences == ["Staff have 23 days of leave", "Revenue was 4,120"]
    assert viewing.passages(sentences, lines) == [1, 3]
    assert viewing.claims(record, "a.pdf", 2) == []
    assert viewing.passages(["Parking is free at weekends"], lines) == []


def test_marks_are_for_those_who_may_see_the_question(tmp_path, model, serve):
    path = make_agent(tmp_path, model)
    _, url = serve(path)
    answer = call(url + "/api/ask", {"question": "How much leave?"})[1]
    link = answer["citations"][0]["link"]
    found = call(link.replace("/view?", "/api/view?"))[1]
    assert found["boxes"] and all(0 <= n <= 1 for box in found["boxes"] for n in box) and found["marks"]
    plain = call(f"{url}/api/view?path=docs/leave.pdf&page=1&q=none")[1]
    assert plain["boxes"] == plain["marks"] == []
