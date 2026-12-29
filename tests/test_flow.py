"""Flows: which are refused, how files are named, which way documents go, and what happens if two have one name."""

import copy
from datetime import datetime

import pytest
from test_collect import PDF, TOWN, Sites, links, page, website

from search_monkey_connectors.collect import Collector, look
from search_monkey_connectors.flow import USUAL, Way, check, check_pattern, due, fits, named, simple

FACTS = {"year": "2026", "month": "12", "day": "29", "site": "town.example", "folder": "planning/houses", "title": "Rules for houses",
         "name": "rules", "number": "007"}
SITE = website(f"{TOWN}/planning")


def flow(*middle, lines, storages=({},), sources=(SITE,)):
    """With steps between the source s0 and the storages t0, t1. The lines after the start are given as "from to way"."""
    steps = [{"id": "start", "kind": "timed"}, *({"id": f"s{i}"} | one for i, one in enumerate(sources)), *middle,
             *({"id": f"t{i}", "kind": "storage"} | one for i, one in enumerate(storages))]
    drawn = [dict(zip(("from", "to", "way"), line.split())) for line in lines]
    return {"steps": steps, "lines": [{"from": "start", "to": f"s{i}"} for i in range(len(sources))] + drawn}


SORTED = flow({"id": "k", "kind": "keep", "kinds": ["pdf", "word"]}, {"id": "p", "kind": "sort", "words": "housing, homes"},
              lines=["s0 k", "k p", "p t0 fits", "p t1 others"], storages=({"store": "homes"}, {"store": "rest"}))


def test_a_flow_is_kept_whole():
    kept = check(SORTED)
    assert check(kept) == kept and check(simple([SITE])) == simple([SITE | {"address": f"{TOWN}/planning"}])
    storage = next(one for one in kept["steps"] if one["id"] == "t0")
    assert storage == {"id": "t0", "kind": "storage", "store": "homes", "pattern": USUAL, "same": "number", "second": "", "x": 0, "y": 0}


def change(what):
    given = copy.deepcopy(SORTED)
    what(given)
    return given


@pytest.mark.parametrize("given, why", [
    (None, "steps"), ({"steps": []}, "steps"), ({"steps": [], "lines": []}, "how it starts"),
    (change(lambda f: f["steps"].append({"id": "x", "kind": "asked"})), "how it starts"),
    (change(lambda f: f["steps"].append({"id": "k", "kind": "keep", "words": "x"})), "same id"),
    (change(lambda f: f["steps"].append({"id": "x", "kind": "keep", "words": "x"})), "not connected"),
    (change(lambda f: f["lines"].pop()), "not connected"),
    (change(lambda f: f["lines"].append({"from": "k", "to": "t0"})), "more than one line"),
    (change(lambda f: f["lines"].append({"from": "t0", "to": "k"})), "cannot lead"),
    (change(lambda f: f["lines"].append({"from": "start", "to": "k"})), "cannot lead"),
    (change(lambda f: f["lines"].append({"from": "p", "to": "t0", "way": "up"})), "no such way"),
    (change(lambda f: f["lines"].append({"from": "p", "to": "gone"})), "not there"),
    (change(lambda f: f["steps"].append({"id": "x", "kind": "script"})), "must be one of"),
    (change(lambda f: f["steps"].append({"id": "x", "kind": ["keep"]})), "must be one of"),
    (change(lambda f: f["steps"][2].update(kinds=["exe"])), "kinds of document"),
    (change(lambda f: f["steps"][2].update(kinds=[], words=" , ")), "Say which"),
    (change(lambda f: f["steps"][2].update(code="x")), "does not know"),
    (change(lambda f: f["steps"][0].update(every="minute")), "every must"),
    (change(lambda f: f["steps"][0].update(at="25:00")), "time must"),
    (change(lambda f: f["steps"][0].update(every="month", day=31)), "day must"),
    (change(lambda f: f["steps"][0].update(zone="../../etc/passwd")), "time zone"),
    (change(lambda f: f["steps"][1].update(address="file:///etc/passwd")), "not the address"),
    (change(lambda f: f["steps"][4].update(same="shout")), "same must"),
    (change(lambda f: f["steps"][4].update(same="pattern")), "how files are named"),
    (change(lambda f: f["steps"][1].update(x=-1)), "canvas"),
    (flow({"id": "a", "kind": "sort", "words": "x"}, {"id": "b", "kind": "keep", "words": "x"},
          lines=["s0 a", "a b fits", "b a", "a t0 others"]), "circle"),
])
def test_flows_that_are_refused(given, why):
    with pytest.raises(ValueError, match=why):
        check(given)


@pytest.mark.parametrize("pattern, name", [
    (USUAL, "town.example/planning/houses/rules.pdf"),
    ("{year}/{site}/{title}", "2026/town.example/Rules for houses.pdf"),
    ("{year}-{month}-{day} {title|upper}", "2026-12-29 RULES FOR HOUSES.pdf"),
    ("Council/{name}-{number}", "Council/rules-007.pdf"),
    ("../../{name}", "-/-/rules.pdf"),
    ("{folder}", "planning/houses.pdf"),
])
def test_names(pattern, name):
    assert named(check_pattern(pattern), FACTS, ".pdf") == name


def test_names_with_parts_that_are_not_there():
    facts = FACTS | {"folder": "", "title": "a/b: c"}
    assert named(USUAL, facts, ".pdf") == "town.example/rules.pdf"
    assert named("{folder}-{title}", facts, ".html") == "a-b- c.html" and named("{title} - {folder}", facts, ".html") == "a-b- c.html"
    assert named("{title|short}", FACTS | {"title": "word " * 20}, ".pdf") == "word word word word word word word word.pdf"
    assert len(named("/".join(["{folder}"] * 9), FACTS, ".pdf").split("/")) <= 10
    for bad in ("", "/", "all", "{size}", "{title|shout}", "{title", "{{title}}", "a\nb{title}", 5):
        with pytest.raises(ValueError):
            check_pattern(bad)


def test_what_fits():
    words = {"kinds": [], "words": "Housing plan, home"}
    for title, fit in (("The housing plan", True), ("housing_PLAN-2", True), ("Homes", True), ("Biochrome", False), ("Housing", False)):
        assert fits(words, {"title": title}, ".pdf") is fit, title
    assert fits(words, {"folder": "a/homes"}, ".pdf") and not fits(words | {"kinds": ["word"]}, {"folder": "a/homes"}, ".pdf")


def test_the_way_of_a_document():
    way = Way(check(SORTED))
    assert way.end("s0", FACTS | {"folder": "homes"}, ".pdf")[0]["store"] == "homes"
    assert way.end("s0", FACTS, ".docx")[0]["store"] == "rest" and way.end("s0", FACTS, ".html")[0] is None


def collected(flow, sites, out, known=None):
    out.mkdir(exist_ok=True)
    found = Collector({"flow": check(flow), "known": known or {}}, out, sites.fetcher()).run()
    return found, {address.rpartition("/")[2]: (one["store"], one["name"]) for address, one in found["files"].items()}


def test_documents_go_their_way(tmp_path):
    sites = Sites({f"{TOWN}/planning": page('<a href="planning/homes/a.pdf">A</a><a href="planning/b.pdf">B</a>'),
                   f"{TOWN}/planning/homes/a.pdf": PDF, f"{TOWN}/planning/b.pdf": PDF})
    found, where = collected(SORTED, sites, tmp_path)
    assert where == {"a.pdf": ("homes", "town.example/planning/homes/a.pdf"), "b.pdf": ("rest", "town.example/planning/b.pdf")}
    assert found["filtered"] == 1 and found["whole"]  # the page
    only = flow({"id": "k", "kind": "keep", "words": "homes"}, lines=["s0 k", "k t0"])
    sites.asked.clear()
    assert set(collected(only, sites, tmp_path)[1]) == {"a.pdf"}
    assert f"{TOWN}/planning/b.pdf" not in sites.addresses()  # its address says enough
    seen = look({"flow": check(SORTED), "look": True}, tmp_path, sites.fetcher())
    assert seen["stores"] == {"homes": 1, "rest": 1} and seen["filtered"] == 1
    assert [one["store"] for one in seen["first"]][-1] is None


def dated(text, day):
    return 200, {"content-type": "application/pdf", "last-modified": f"{day} Dec 2026 00:00:00 GMT"}, b"%PDF-" + text


@pytest.fixture
def twins():
    """Two documents that the pattern {name} gives one name, of which the first is the newer."""
    return Sites({"https://a.example/1/x.pdf": dated(b"1", "Tue, 29"), "https://a.example/2/X.pdf": dated(b"2", "Mon, 28")})


def named_same(same, **more):
    return simple([links("https://a.example/1/x.pdf", "https://a.example/2/X.pdf")], pattern="{name}", same=same, **more)


def test_two_documents_with_one_name(twins, tmp_path):
    def names(same, **more):
        found, _ = collected(named_same(same, **more), twins, tmp_path)
        return [one["name"] for one in found["files"].values()], found["clashes"]

    assert names("number") == (["x.pdf", "X-2.pdf"], 0)
    assert names("pattern", second="{folder}-{name}") == (["x.pdf", "2-X.pdf"], 0)
    assert names("skip") == (["x.pdf"], 1) and names("replace") == (["x.pdf"], 1)  # the newer one, though it came first
    twins.pages["https://a.example/2/X.pdf"] = dated(b"2", "Wed, 30")
    assert names("replace") == (["X.pdf"], 1)
    found, _ = collected(named_same("stop"), twins, tmp_path)
    assert not found["files"] and "the name X.pdf" in found["clash"]
    seen = look({"flow": named_same("skip"), "look": True}, tmp_path, twins.fetcher())
    assert seen["clashes"] == 1


@pytest.mark.parametrize("same", ["number", "skip", "replace"])
def test_names_stay_from_run_to_run(twins, tmp_path, same):
    first, _ = collected(named_same(same), twins, tmp_path)
    known = {address: {k: v for k, v in one.items() if k != "file"} for address, one in first["files"].items()}
    again, _ = collected(named_same(same), twins, tmp_path, known)
    assert {a: one["name"] for a, one in again["files"].items()} == {a: one["name"] for a, one in first["files"].items()}
    assert all(one["file"] is None for one in again["files"].values())
    # A new version is not another document.
    twins.pages["https://a.example/1/x.pdf"] = dated(b"new", "Thu, 31")
    changed, _ = collected(named_same(same), twins, tmp_path, known)
    one = changed["files"]["https://a.example/1/x.pdf"]
    assert one["name"] == "x.pdf" and (tmp_path / one["file"]).read_bytes() == b"%PDF-new"


def test_numbers_go_on(twins, tmp_path):
    numbers = simple([links("https://a.example/1/x.pdf", "https://a.example/2/X.pdf")], pattern="{number}")
    first, _ = collected(numbers, twins, tmp_path)
    known = {a: {k: v for k, v in one.items() if k != "file"} for a, one in first["files"].items()}
    del known["https://a.example/1/x.pdf"]
    again, _ = collected(numbers, twins, tmp_path, known)
    assert sorted(one["name"] for one in again["files"].values()) == ["002.pdf", "003.pdf"]


UTC = {"kind": "timed", "zone": "UTC"}


@pytest.mark.parametrize("start, after, then", [
    ({"every": "day", "at": "03:00"}, "2026-12-29T01:00", "2026-12-29T03:00"),
    ({"every": "day", "at": "03:00"}, "2026-12-29T03:00", "2026-12-30T03:00"),
    ({"every": "week", "at": "03:00", "day": 0}, "2026-12-29T12:00", "2027-01-04T03:00"),  # from a Tuesday to a Monday
    ({"every": "month", "at": "23:30", "day": 28}, "2026-12-29T12:00", "2027-01-28T23:30"),
    ({"every": "hour", "at": ""}, "2026-12-29T12:10", "2026-12-29T13:10"),
    ({"every": "week", "at": ""}, "2026-12-29T12:00", "2027-01-05T12:00"),
    ({"every": "day", "at": "03:00", "zone": "America/Toronto"}, "2026-12-29T12:00", "2026-12-30T08:00"),
    ({"every": "day", "at": "03:00", "zone": "America/Toronto"}, "2026-03-07T12:00", "2026-03-08T07:00"),  # summer time began
])
def test_when_it_starts(start, after, then):
    def seconds(text):
        return datetime.fromisoformat(f"{text}+00:00").timestamp()

    assert due(UTC | {"day": None} | start, seconds(after)) == seconds(then)
    assert due({"kind": "asked"}, 0) is None and due({"kind": "called"}, 0) is None and due({"kind": "appears"}, 60) == 360


def test_only_servers_and_buckets_are_watched_for_files():
    server = {"kind": "sftp", "address": "files.example.com", "user": "ana"}
    assert check(simple([server], {"kind": "appears"}))["steps"][0] == {"id": "start", "kind": "appears", "x": 24, "y": 120}
    with pytest.raises(ValueError, match="choose “On a schedule”"):
        check(simple([server, {"kind": "website", "address": "a.example"}], {"kind": "appears"}))
