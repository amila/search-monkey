"""Turning documents into Markdown. The library that reads them is only pretended: it is in the converter's image alone."""

import json

import pytest

from search_monkey import formats
from search_monkey_connectors import convert


@pytest.fixture
def root(tmp_path):
    for part in ("job", "out", "made"):
        (tmp_path / part).mkdir()
    return tmp_path


def ask(root, *documents):
    """documents: their addresses. Their content is the address too."""
    files = []
    for i, address in enumerate(documents):
        (root / "out" / f"{i:06d}").write_text(address)
        files.append({"file": f"{i:06d}", "suffix": "." + address.rpartition(".")[2], "address": address})
    (root / "job" / "convert.json").write_text(json.dumps({"files": files, "tries": 1}))


def reader(answers):
    asked = []

    def read(path, suffix):
        address = path.read_text()
        assert path.suffix == suffix
        asked.append(address)
        answer = answers[address]
        if isinstance(answer, BaseException):
            raise answer
        return answer

    read.asked = asked
    return read


def result(root):
    return json.loads((root / "made" / "result.json").read_text())


def test_pages_of_the_original_are_what_an_agent_cites(root, tmp_path):
    ask(root, "https://town.example/a--b.pdf")
    convert.run(root, reader({"https://town.example/a--b.pdf": ["# Homes\n\nOne", "", "Two"]}))
    file = root / "made" / "000000"
    assert result(root) == {"done": ["000000"], "failed": {}, "now": "", "over": True}
    made = file.rename(tmp_path / "a.md")
    assert formats.read_markdown(made) == ["Page 1\n\n# Homes\n\nOne", "", "Page 3 > Homes\n\nTwo"]
    assert formats.web_address(made) == "https://town.example/a%2D%2Db.pdf"


def test_a_document_without_pages_and_slides(root, tmp_path):
    ask(root, "a.docx", "b.pptx")
    convert.run(root, reader({"a.docx": ["# Homes\n\nOne"], "b.pptx": ["One"]}))
    assert "search-monkey-page" not in (root / "made" / "000000").read_text()
    assert formats.read_markdown((root / "made" / "000001").rename(tmp_path / "b.md")) == ["Slide 1\n\nOne"]


def test_one_that_fails_does_not_stop_the_others(root, capsys):
    ask(root, "a.pdf", "b.pdf", "c.pdf")
    convert.run(root, reader({"a.pdf": RuntimeError("bad"), "b.pdf": ["  ", ""], "c.pdf": ["C"]}))
    found = result(root)
    assert found["done"] == ["000002"] and "damaged" in found["failed"]["000000"] and "no text" in found["failed"]["000001"]
    assert sorted(one.name for one in (root / "made").iterdir()) == ["000002", "result.json"]
    assert "RuntimeError: bad" in capsys.readouterr().err


def test_the_one_that_ended_the_container_is_left_out_by_the_next(root):
    ask(root, "a.pdf", "b.pdf", "c.pdf")
    with pytest.raises(KeyboardInterrupt):  # as good as being killed
        convert.run(root, reader({"a.pdf": ["A"], "b.pdf": KeyboardInterrupt()}))
    assert result(root) == {"done": ["000000"], "failed": {}, "now": "000001", "over": False}
    again = reader({"c.pdf": ["C"]})
    convert.run(root, again)
    assert again.asked == ["c.pdf"] and result(root)["done"] == ["000000", "000002"] and "too large" in result(root)["failed"]["000001"]


def test_it_stops_when_the_time_is_over(root):
    ask(root, "a.pdf", "b.pdf")
    times = iter([0, 1, convert.SECONDS + 2])
    convert.run(root, reader({"a.pdf": ["A"]}), lambda: next(times))
    assert result(root) == {"done": ["000000"], "failed": {}, "now": "", "over": True}


def test_what_the_collector_wrote_in_front_of_a_page_is_not_text(tmp_path):
    page = tmp_path / "part.html"
    page.write_text("<!-- search-monkey-source: https://town.example/ -->\n<!-- search-monkey-fetched: now -->\n<html><!-- x -->Hi</html>")
    assert convert._bare(page).read_text() == "<html><!-- x -->Hi</html>"
