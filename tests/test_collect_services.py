"""What a connector's container does with the documents of a service, which is only pretended here; test_layer.py has the library."""

import json
import sys
from email.message import EmailMessage

import pytest
from test_collect import Sites

from search_monkey.formats import OURS
from search_monkey_connectors import collect, reach, texts
from search_monkey_connectors.collect import Collector, Refused, look
from search_monkey_connectors.flow import check, simple

DAY = "Tue, 29 Dec 2026 10:00:00 GMT"


class Entry:
    def __init__(self, path, content=b"%PDF x", mark="", id="1", size=0, url="", more=()):
        self.path, self.content, self.mark, self.id, self.url, self.more = path, content, mark, id, url, more
        self.size, self.modified = size or len(content or b""), DAY


class Pretended:
    host_key = "key"

    def __init__(self, *found, breaks=False):
        self.found, self.breaks, self.fetched, self.cleared = found, breaks, [], 0

    def __call__(self, name, below, room):
        self.room, self.below = room, below
        return self.kind, self

    kind = "sftp"

    def entries(self):
        yield from self.found
        if self.breaks:
            raise Refused("It did not answer in time")

    def get(self, entry):
        self.fetched.append(entry.path)
        if entry.content is None:
            raise Refused("There is no such document", gone=True)
        self.room.mkdir(exist_ok=True)
        files = []
        for i, (path, content) in enumerate([(entry.path, entry.content), *entry.more]):
            (self.room / str(i)).write_bytes(content)
            files.append((path, self.room / str(i)))
        return files

    def clear(self):
        self.cleared += 1


def run(out, service, known=None, folder="", **storage):
    drawn = check(simple([{"kind": "service", "service": "office", "folder": folder}], **storage))
    out.mkdir(exist_ok=True)
    return Collector({"flow": drawn, "known": known or {}}, out, Sites({}).fetcher(), service).run()


def names(found):
    return sorted(one["name"] for one in found["files"].values())


@pytest.fixture
def out(tmp_path):
    return tmp_path / "out"


def test_files_come_with_their_folders(out):
    service = Pretended(Entry("2026/Plan #1.pdf"), Entry("photo.jpg"), Entry("Notes.MD", b"# Hi"), Entry("empty.txt", b""), Entry("huge.pdf", size=collect.MAX_FILE + 1),
                        Entry("gone.pdf", None), Entry("Plan 2.0", b"x"))
    found = run(out, service, folder="a/b")
    assert names(found) == ["office/2026/Plan #1.pdf", "office/Notes.md"] and service.below == "a/b" and service.cleared
    assert set(found["files"]) == {"sftp://office/2026/Plan%20%231.pdf", "sftp://office/Notes.MD"}
    assert (out / "000001").read_bytes() == b"%PDF x" and found["host_keys"] == {"office": "key"}
    assert found["left_out"] == {".jpg": 1, "empty files": 1, "other files": 1} and "photo.jpg" not in service.fetched
    assert set(found["failed"].values()) == {"It is larger than 200 MB", "There is no such document"} and found["whole"] is False


def test_only_what_has_changed_is_fetched_again(out):
    entries = [Entry("a.pdf", mark="1"), Entry("b.pdf")]
    first = run(out, Pretended(*entries))
    service = Pretended(*entries, Entry("c.pdf"))
    second = run(out, service, first["files"])
    assert service.fetched == ["b.pdf", "c.pdf"]  # of b, nobody says whether it has changed
    assert [one["file"] is None for one in second["files"].values()] == [True, True, False] and second["whole"]
    third = run(out, Pretended(Entry("a.pdf", b"%PDF new", mark="2")), second["files"])
    assert third["files"]["sftp://office/a.pdf"]["file"] and len(third["files"]) == 1 and third["whole"]


def test_a_list_that_breaks_off_does_not_mean_that_the_rest_is_gone(out):
    found = run(out, Pretended(Entry("a.pdf"), breaks=True))
    assert names(found) == ["office/a.pdf"] and found["whole"] is False and found["failed"] == {"office": "It did not answer in time"}

    def shut(name, below, room):
        raise Refused("It did not accept the key")

    assert run(out, shut)["failed"] == {"office": "It did not accept the key"}


def test_two_of_one_name_and_what_belongs_to_one(out):
    found = run(out, Pretended(Entry("a.pdf", id="1"), Entry("a.pdf", id="2"), Entry("t.txt", b"x", mark="1", more=[("t/more.pdf", b"%PDF y"), ("t/p.png", b"x")])))
    assert names(found) == ["office/a-2.pdf", "office/a.pdf", "office/t.txt", "office/t/more.pdf"]
    assert found["files"]["sftp://office/t.txt"]["etag"] == ""  # or a new attachment would go unseen


def test_pages_are_called_by_their_title(out):
    service = Pretended(Entry("HR/12345.html", b"<h1>Holiday &amp; <b>leave</b></h1><p>25 days.</p>", url="https://wiki.example/12345"),
                        Entry("HR/9.html", b"<div></div>"), Entry("C1-2-3.xml", b"<messages><message><text>Hello &lt;reply&gt; Hi</text></message></messages>"))
    service.kind = "confluence"
    found = run(out, service)
    assert names(found) == ["office/C1-2-3.md", "office/HR/Holiday & leave.html"]
    page = (out / "000001").read_text()
    assert page.startswith("<!-- search-monkey-source: https://wiki.example/12345 -->") and "<title>Holiday &amp; leave</title>" in page
    assert (out / "000002").read_text() == "- Hello\n  - Hi\n" and found["left_out"] == {"pages without text": 1}


def test_tables_and_emails_become_text(out):
    mail = EmailMessage()
    mail["Subject"], mail["From"], mail["To"], mail["Date"] = "Offer", "Ana <ana@x.example>", "ben@x.example", DAY
    mail.set_content("<p>We <b>agree</b>.</p><style>x</style>", subtype="html")
    found = run(out, Pretended(Entry("prices.csv", "\ufeffItem;Price\nDoor;90\n;\nRoof;700\n".encode()), Entry("offer.eml", bytes(mail), url="https://m.example/1"), Entry("any.xml", b"<a/>")))
    assert names(found) == ["office/offer.md", "office/prices.md"] and found["left_out"] == {".xml": 1}
    assert (out / "000001").read_text() == "- Item: Door; Price: 90\n- Item: Roof; Price: 700\n"
    text = (out / "000002").read_text()
    assert OURS.match(text) and text.endswith("# Offer\n\n- From: Ana <ana@x.example>\n- To: ben@x.example\n- Date: 2026-12-29 10:00\n\nWe agree.\n")


def test_what_is_damaged_is_said_and_not_the_end(out):
    assert texts.table(b",Name\n0,Ana\n1,Ben") == ("", "- Name: Ana\n- Name: Ben")  # as Airtable gives it
    assert texts.email(b"To: a@b.example\nFrom: c@d.example\nSubject: Hi\nThe words")[1].endswith("The words")  # as Salesforce does
    service = Pretended(Entry("a.xml", b"<messages><mess"), Entry("b.txt", b"x"))
    service.kind = "slack"
    found = run(out, service)
    assert names(found) == ["office/b.txt"] and list(found["failed"].values()) == ["It is damaged, or not what its name says"]


def test_a_step_on_the_way_leaves_out_without_fetching(out):
    drawn = simple([{"kind": "service", "service": "office", "folder": ""}])
    drawn["steps"].insert(2, {"id": "keep", "kind": "keep", "kinds": ["pdf"], "words": "", "x": 1, "y": 1})
    drawn["lines"][-1]["to"] = "keep"
    drawn["lines"].append({"from": "keep", "to": "storage", "way": ""})
    out.mkdir()
    service = Pretended(Entry("a.pdf"), Entry("b.docx"))
    found = Collector({"flow": check(drawn)}, out, Sites({}).fetcher(), service).run()
    assert names(found) == ["office/a.pdf"] and service.fetched == ["a.pdf"] and found["filtered"] == 1


def test_a_look_only_lists(out, monkeypatch):
    monkeypatch.setattr(collect, "LOOK_ENTRIES", 3)
    out.mkdir()
    service = Pretended(Entry("a.pdf"), Entry("x.csv"), Entry("b.png"), Entry("c.pdf"))
    found = look({"flow": check(simple([{"kind": "service", "service": "office", "folder": ""}]))}, out, Sites({}).fetcher(), service)
    assert (found["count"], found["more"], found["left_out"], service.fetched) == (2, True, {".png": 1}, []) and found["host_keys"]
    assert [one["saved"] for one in found["first"]] == ["office/a.pdf", "office/x.md"]


def test_which_addresses_may_be_reached(monkeypatch):
    assert reach.near("192.168.1.5") and reach.near("10.0.0.1") and reach.near("fd00::1")
    assert not any(map(reach.near, ("127.0.0.1", "169.254.169.254", "::1", "0.0.0.0", "8.8.8.8", "224.0.0.1")))
    assert reach.own(["a", "b"], lambda host, port: {"a": ["192.168.1.5", "127.0.0.1"], "b": ["8.8.8.8"]}[host]) == {"192.168.1.5"}
    guards = []
    monkeypatch.setattr(sys, "addaudithook", guards.append)  # a real one could not be taken away again
    guard = reach.Guard()
    guard.allowed = {"192.168.1.5"}
    for good in (("8.8.8.8", 443), ("192.168.1.5", 22), ("2606:4700::1111", 443, 0, 0)):
        guards[0]("socket.connect", (None, good))
    guards[0]("open", ("x",))
    for bad in (("127.0.0.1", 80), ("10.0.0.1", 80), ("169.254.169.254", 80), ("::ffff:10.0.0.1", 80, 0, 0), ("localhost", 80), "/run/docker.sock"):
        with pytest.raises(PermissionError):
            guards[0]("socket.connect", (None, bad))
    assert guard.held_back == 6


def test_what_a_service_needs_is_put_together_from_the_job(monkeypatch, tmp_path):
    made = []

    class Service:
        def __init__(self, *given):
            made.append(given)

    monkeypatch.setitem(sys.modules, "search_monkey_connectors.layer", type("layer", (), {"Service": Service}))
    monkeypatch.setattr(collect, "own", lambda hosts: {f"address of {one}" for one in hosts})
    guard = type("Guard", (), {"allowed": set()})()
    given = {"url": "https://wiki.lan:8443/x"}
    opened = collect.opener({"wiki": {"kind": "confluence", "given": given, "near": True}, "far": {"kind": "confluence", "given": given, "near": False}}, guard)
    assert opened("far", "", tmp_path)[0] == "confluence" and not guard.allowed
    opened("wiki", "x", tmp_path)
    assert guard.allowed == {"address of wiki.lan"} and made[1] == ("confluence", given, tmp_path, "x", "", guard)
    with pytest.raises(Refused, match="no longer"):
        opened("gone", "", tmp_path)
    assert json.dumps(given)  # nothing was added to it
