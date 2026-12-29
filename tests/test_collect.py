"""What a connector's container does, with pretended sites."""

import hashlib
import json
import re
from pathlib import Path

import httpx
import pytest

from search_monkey_connectors import collect
from search_monkey_connectors.collect import Collector, Fetcher, Refused, file_name, look, plain, public
from search_monkey_connectors.flow import check, simple

WORDS = "<p>" + "Houses may be two storeys high in this part of the town. " * 3 + "</p>"


def page(body="", title="Planning"):
    return 200, {"content-type": "text/html; charset=utf-8"}, f"<html><title>{title}</title>{WORDS}{body}</html>".encode()


PDF = (200, {"content-type": "application/pdf", "etag": '"1"'}, b"%PDF-1.7 the plan")


class Sites:
    """Answers by address. Notes what was asked, and at which IP."""

    def __init__(self, pages, ips=None):
        self.pages, self.ips, self.asked, self.now = pages, ips or {}, [], 0.0

    def __call__(self, request):
        host = request.headers["host"]
        address = f"{request.url.scheme}://{host}{request.url.raw_path.decode()}"
        self.asked.append((address, request.url.host, request.headers))
        status, headers, content = self.pages.get(address, (404, {}, b""))
        if status == 200 and headers.get("etag") and request.headers.get("if-none-match") == headers["etag"]:
            return httpx.Response(304)
        return httpx.Response(status, headers=headers, content=content)

    def fetcher(self):
        def wait(seconds):
            self.now += seconds

        return Fetcher(httpx.MockTransport(self), lambda host, port: self.ips.get(host, ["93.184.215.14"]), wait, lambda: self.now)

    def addresses(self):
        return [address for address, _, _ in self.asked if not address.endswith("robots.txt")]


def run(sites, out, *sources, known=None):
    return Collector({"flow": simple(list(sources)), "known": known or {}}, out, sites.fetcher()).run()


def links(*addresses):
    return {"kind": "links", "addresses": list(addresses)}


def website(address):
    return {"kind": "website", "address": address}


TOWN = "https://town.example"


@pytest.fixture
def town():
    return Sites({
        f"{TOWN}/planning/": page('<a href="houses">Houses</a> <a href="/files/plan.pdf">Plan</a> <a href="/news/">News</a>'
                                  '<a href="https://other.example/planning/x.pdf">Elsewhere</a> <a href="mailto:a@b">Write</a>'
                                  '<a href="budget.docx">Budget</a> <a href="photo.jpg">Photo</a>'),
        f"{TOWN}/planning/houses": page('<a href="./#top">Back</a> <a href="gone">Gone</a>', "Houses"),
        f"{TOWN}/files/plan.pdf": PDF,
        f"{TOWN}/news/": page(),
        f"{TOWN}/planning/budget.docx": (200, {"content-type": "application/octet-stream"}, b"PK"),
    })


def test_a_website_is_followed_below_its_address(town, tmp_path, monkeypatch):
    monkeypatch.setattr(collect, "KINDS", {".pdf", ".html"})
    monkeypatch.setattr(collect, "OFFICE", {".docx"})
    found = run(town, tmp_path, website(f"{TOWN}/planning/"))
    assert {one["name"] for one in found["files"].values()} == {
        "town.example/planning.html", "town.example/planning/houses.html", "town.example/files/plan.pdf"}
    assert found["whole"] and not found["failed"] and sum(found["left_out"].values()) == 1
    assert f"{TOWN}/news/" not in town.addresses() and not any("other.example" in one for one in town.addresses())
    houses = found["files"][f"{TOWN}/planning/houses"]
    text = (tmp_path / houses["file"]).read_text().splitlines()
    assert text[0] == f"<!-- search-monkey-source: {TOWN}/planning/houses -->"
    assert text[1] == f"<!-- search-monkey-fetched: {houses['fetched']} -->" and text[2].startswith("<html>")
    assert town.now >= 0.5 * (len(town.addresses()) - 1)  # it takes its time


def test_what_has_not_changed_is_not_fetched_or_written_again(town, tmp_path):
    first = run(town, tmp_path, website(f"{TOWN}/planning/"))["files"]
    known = {address: {k: v for k, v in one.items() if k != "file"} for address, one in first.items()}
    town.pages[f"{TOWN}/planning/houses"] = page('<a href="./#top">Back</a> <a href="gone">Gone</a><script>now = 5</script>', "Houses")
    again = run(town, tmp_path, website(f"{TOWN}/planning/"), known=known)
    assert set(again["files"]) == set(first) and all(one["file"] is None for one in again["files"].values())
    town.pages[f"{TOWN}/planning/houses"] = page("Three storeys", "Houses")
    changed = run(town, tmp_path, website(f"{TOWN}/planning/"), known=known)["files"]
    assert [address for address, one in changed.items() if one["file"]] == [f"{TOWN}/planning/houses"]
    assert changed[f"{TOWN}/planning/houses"]["name"] == first[f"{TOWN}/planning/houses"]["name"]


def test_links_are_fetched_and_what_goes_wrong_is_said(tmp_path):
    sites = Sites({
        "https://a.example/get?id=5": (200, {"content-type": "application/pdf",
                                             "content-disposition": 'attachment; filename="Budget 2026.pdf"'}, b"%PDF-1"),
        "https://a.example/old.pdf": (302, {"location": "https://b.example/new.pdf"}, b""),
        "https://b.example/new.pdf": PDF,
        "https://a.example/private.pdf": page(),
        "https://a.example/broken.pdf": (500, {}, b""),
    })
    asked = [f"https://a.example/{name}" for name in ("get?id=5", "old.pdf", "private.pdf", "broken.pdf", "none.pdf")]
    found = run(sites, tmp_path, links(*asked))
    assert {address: one["name"] for address, one in found["files"].items()} == {
        asked[0]: "a.example/Budget 2026.pdf", asked[1]: "a.example/old.pdf"}
    assert "sign-in" in found["failed"][asked[2]] and "500" in found["failed"][asked[3]] and "no such" in found["failed"][asked[4]]
    assert found["whole"] is False
    assert found["files"][asked[0]]["digest"] == hashlib.sha256(b"%PDF-1").hexdigest()


@pytest.mark.parametrize("ip", ["10.0.0.1", "127.0.0.1", "169.254.169.254", "192.168.1.1", "100.64.0.1", "0.0.0.0", "::1",
                                "fd00::1", "fe80::1%eth0", "::ffff:10.0.0.1", "64:ff9b::a00:1", "2002:a00:1::", "224.0.0.1"])
def test_private_addresses_are_refused(ip, tmp_path):
    assert not public(ip)
    sites = Sites({"https://inside.example/a.pdf": PDF}, {"inside.example": ["93.184.215.14", ip]})
    found = run(sites, tmp_path, links("https://inside.example/a.pdf"))
    assert "private network" in found["failed"]["https://inside.example/a.pdf"] and not sites.asked


def test_a_redirect_cannot_lead_inside(tmp_path):
    sites = Sites({"https://a.example/a.pdf": (302, {"location": "http://169.254.169.254/latest"}, b"")})
    sites.ips["169.254.169.254"] = ["169.254.169.254"]
    found = run(sites, tmp_path, links("https://a.example/a.pdf"))
    assert "private network" in found["failed"]["https://a.example/a.pdf"]
    assert {ip for _, ip, _ in sites.asked} == {"93.184.215.14"}


def test_the_connection_goes_to_the_address_that_was_checked():
    assert public("93.184.215.14") and public("2606:4700::1111")
    sites = Sites({"https://a.example/": page()})
    with sites.fetcher().open("https://a.example/") as (response, _):
        assert response.status_code == 200
    assert all(ip == "93.184.215.14" and headers["host"] == "a.example" for _, ip, headers in sites.asked)


def test_robots_txt(town, tmp_path):
    town.pages[f"{TOWN}/robots.txt"] = (200, {}, b"User-agent: *\nCrawl-delay: 3\nDisallow: /files/")
    found = run(town, tmp_path, website(f"{TOWN}/planning/"))
    assert not any("files" in one for one in found["files"]) and f"{TOWN}/files/plan.pdf" not in town.addresses()
    assert town.now >= 3 * (len(town.addresses()) - 1)
    town.pages[f"{TOWN}/robots.txt"] = (503, {}, b"")
    found = run(town, tmp_path, website(f"{TOWN}/planning/"))
    assert not found["files"] and "in trouble" in found["failed"][f"{TOWN}/planning/"]


def test_a_page_that_fails_makes_the_run_incomplete(town, tmp_path):
    town.pages[f"{TOWN}/planning/houses"] = (500, {}, b"")
    assert run(town, tmp_path, website(f"{TOWN}/planning/"))["whole"] is False


def test_a_website_that_moved_is_followed(tmp_path):
    sites = Sites({"http://a.example/docs": (301, {"location": "https://www.a.example/docs/"}, b""),
                   "https://www.a.example/docs/": page('<a href="one.html">One</a><a href="/away">Away</a>'),
                   "https://www.a.example/docs/one.html": page()})
    found = run(sites, tmp_path, website("http://a.example/docs"))
    assert set(found["files"]) == {"https://www.a.example/docs/", "https://www.a.example/docs/one.html"}


def test_limits(town, tmp_path, monkeypatch):
    monkeypatch.setattr(collect, "MAX_FILES", 1)
    found = run(town, tmp_path, website(f"{TOWN}/planning/"))
    assert len(found["files"]) == 1 and not found["whole"] and "stopped at 1" in found["stopped"]
    monkeypatch.setattr(collect, "MAX_FILE", 5)
    found = run(town, tmp_path, links(f"{TOWN}/files/plan.pdf"))
    assert "larger" in found["failed"][f"{TOWN}/files/plan.pdf"]


def test_an_empty_page_is_left_out(tmp_path):
    sites = Sites({"https://a.example/": (200, {"content-type": "text/html"}, b"<div id=app></div><script>go()</script>")})
    found = run(sites, tmp_path, website("https://a.example/"))
    assert not found["files"] and "only in a browser" in next(iter(found["left_out"]))


def test_a_look_keeps_nothing(town, tmp_path):
    found = look({"flow": simple([website(f"{TOWN}/planning/"), links("https://a.example/none.pdf")]), "look": True}, tmp_path, town.fetcher())
    assert found["count"] >= 3 and found["kinds"][".html"] == 2 and found["kinds"][".pdf"] == 1
    first = {one["name"]: (one["kind"], one["saved"]) for one in found["first"]}
    assert first["Houses"] == (".html", "town.example/planning/houses.html") and first["plan.pdf"] == (".pdf", "town.example/files/plan.pdf")
    assert found["stores"] == {"": found["count"]} and found["filtered"] == found["clashes"] == 0
    assert f"{TOWN}/files/plan.pdf" not in town.addresses()
    assert "https://a.example/none.pdf" in found["failed"]


def test_names_and_addresses():
    assert plain(" HTTPS://Town.Example:443/a b?utm_source=x&id=1#top") == "https://town.example/a%20b?id=1"
    for bad in ("ftp://a.example/x", "javascript:alert(1)", "https://user:pw@a.example/", "https://", "https://a b/"):
        with pytest.raises(ValueError):
            plain(bad)
    assert file_name("https://a.example/x/%2e%2e%2f..%2fetc/a.pdf", ".pdf") == "a.example/x/-..-etc/a.pdf"
    assert file_name("https://a.example/", ".html") == "a.example/index.html"
    assert file_name("https://a.example/a.pdf/b.html", ".html") == "a.example/a-pdf/b.html"
    assert file_name("https://a.example/p?id=1", ".html") != file_name("https://a.example/p?id=2", ".html")
    assert len(file_name("https://a.example/" + "x/" * 40 + "é" * 300, ".html").split("/")) <= 10
    assert b"a%2D%2D%2Db" in collect.with_source("", "https://a.example/a---b", "now")


def test_main(town, tmp_path, monkeypatch):
    for part in ("job", "out"):
        (tmp_path / part).mkdir()
    (tmp_path / "job" / "job.json").write_text(json.dumps({"flow": simple([links(f"{TOWN}/files/plan.pdf")])}))
    monkeypatch.setattr(collect, "Fetcher", town.fetcher)
    monkeypatch.setattr("sys.argv", ["collect", str(tmp_path)])
    collect.main()
    assert len(json.loads((tmp_path / "out" / "result.json").read_text())["files"]) == 1


def test_a_site_that_is_not_there_is_asked_once(tmp_path):
    asked = []

    def nobody(host, port):
        asked.append(host)
        raise Refused(f"There is no site called {host}")

    fetcher = Fetcher(httpx.MockTransport(lambda request: None), nobody, lambda seconds: None)
    found = Collector({"flow": simple([links("https://a.example/1.pdf", "https://a.example/2.pdf")])}, tmp_path, fetcher).run()
    assert len(found["failed"]) == 2 and len(asked) == 1 and not found["whole"]


def test_an_agent_can_read_a_saved_page_and_cite_its_address(town, tmp_path):
    from search_monkey.extract import READERS
    from search_monkey.formats import web_address

    found = run(town, tmp_path, website(f"{TOWN}/planning/"))["files"][f"{TOWN}/planning/houses"]
    saved = tmp_path / "houses.html"
    (tmp_path / found["file"]).rename(saved)
    assert "two storeys high" in "\n".join(READERS[".html"](saved))
    assert web_address(saved) == f"{TOWN}/planning/houses"


def test_the_title_is_the_first_one():
    found = collect.Page("<title>About</title><svg><title>Home</title></svg><p>Text<script>x</script>", "https://a.example/")
    assert (found.title, found.text) == ("About", "Home Text")


def test_the_package_stands_alone():
    """Its image has neither search_monkey nor what that needs."""
    root = Path(__file__).parents[1]
    code = "".join(path.read_text(encoding="utf-8") for path in (root / "src/search_monkey_connectors").rglob("*.py"))
    assert not re.search(r"^\s*(from|import) +(\.\.|search_monkey\b)", code, re.M)
    ours, theirs = ({line for line in (root / name).read_text().splitlines() if "==" in line}
                    for name in ("deploy/connectors/requirements.txt", "requirements.txt"))
    named = {line.partition("==")[0] for line in theirs}
    assert all(line in theirs for line in ours if line.partition("==")[0] in named)


def test_it_keeps_what_agents_read():
    from search_monkey.extract import READERS
    assert collect.KINDS == set(READERS)


def test_a_step_that_converts_names_them_markdown(town, tmp_path):
    drawn = {"steps": [{"id": "a", "kind": "asked"}, website(f"{TOWN}/planning/") | {"id": "b"}, {"id": "c", "kind": "markdown"},
                       {"id": "d", "kind": "keep", "kinds": ["text"]}, {"id": "e", "kind": "storage"}],
             "lines": [{"from": one, "to": two} for one, two in ("ab", "bc", "cd", "de")]}
    found = Collector({"flow": check(drawn), "known": {}}, tmp_path, town.fetcher()).run()["files"]
    assert found[f"{TOWN}/files/plan.pdf"]["name"] == "town.example/files/plan.md" and found[f"{TOWN}/files/plan.pdf"]["was"] == ".pdf"
    houses = found[f"{TOWN}/planning/houses"]  # its links are followed all the same
    assert houses["name"].endswith("houses.md") and houses["was"] == ".html" and "<html>" in (tmp_path / houses["file"]).read_text()
