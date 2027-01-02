"""Word, PowerPoint, web pages, Markdown and text: divided into parts, with where each is."""

import io
import zipfile

import pytest

from search_monkey import agent, store
from search_monkey.config import Settings
from search_monkey.extract import READERS, check_start, extract, place
from search_monkey.formats import MAX_PART, web_address
from search_monkey.ingest import ingest, read_pictures

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'
P = ('xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
     'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
KIND = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"


def rels(**targets: str) -> str:
    listed = "".join(f'<Relationship Id="{key}" Type="{KIND}{value.split(" ")[0]}" Target="{value.split(" ")[1]}"/>'
                     for key, value in targets.items())
    return f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{listed}</Relationships>'


def packed(files: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as made:
        for name, text in files.items():
            made.writestr(name, text)
    return out.getvalue()


STYLES = f"""<w:styles {W}>
<w:style w:styleId="Titel"><w:name w:val="Title"/></w:style>
<w:style w:styleId="berschrift1"><w:name w:val="heading 1"/><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr></w:style>
<w:style w:styleId="berschrift2"><w:name w:val="heading 2"/><w:pPr><w:numPr><w:ilvl w:val="1"/><w:numId w:val="1"/></w:numPr></w:pPr></w:style>
<w:style w:styleId="Clause"><w:name w:val="Our clause"/><w:basedOn w:val="berschrift2"/></w:style>
</w:styles>"""
NUMBERING = f"""<w:numbering {W}><w:abstractNum w:abstractNumId="0">
<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl>
<w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1.%2"/></w:lvl>
<w:lvl w:ilvl="2"><w:start w:val="1"/><w:numFmt w:val="lowerLetter"/><w:lvlText w:val="(%3)"/></w:lvl>
</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>"""


def para(text: str, style: str = "", more: str = "") -> str:
    style = f'<w:pStyle w:val="{style}"/>' if style else ""
    return f"<w:p><w:pPr>{style}{more}</w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>"


def make_docx(body: str) -> bytes:
    return packed({
        "_rels/.rels": rels(a="officeDocument word/document.xml"),
        "word/_rels/document.xml.rels": rels(a="styles styles.xml", b="numbering numbering.xml", c="footnotes footnotes.xml"),
        "word/styles.xml": STYLES, "word/numbering.xml": NUMBERING,
        "word/footnotes.xml": f'<w:footnotes {W}><w:footnote w:id="2">{para("Except in July.")}</w:footnote></w:footnotes>',
        "word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>",
    })


def read(tmp_path, name: str, data: bytes | str) -> list[str]:
    file = tmp_path / name
    file.write_bytes(data.encode() if isinstance(data, str) else data)
    return extract(file)


def test_word_has_headings_numbers_tables_and_notes(tmp_path):
    filler = para("Nothing of note. " * 70)
    pages = read(tmp_path, "a.docx", make_docx(
        para("Contract", "Titel") + para("Definitions", "berschrift1") + filler
        + para("Leave", "berschrift1") + para("Holidays", "Clause") + para("Staff get 23 days")
        + para("part-time staff, by share", more='<w:numPr><w:ilvl w:val="2"/><w:numId w:val="1"/></w:numPr>')
        + '<w:p><w:r><w:t>Ask first</w:t></w:r><w:r><w:footnoteReference w:id="2"/></w:r>'
          "<w:del><w:r><w:delText>gone</w:delText></w:r></w:del><w:moveFrom><w:r><w:t>moved</w:t></w:r></w:moveFrom>"
          "<mc:AlternateContent><mc:Choice><w:r><w:t> in writing</w:t></w:r></mc:Choice><mc:Fallback><w:r><w:t>twice</w:t></w:r></mc:Fallback>"
          "</mc:AlternateContent></w:p>"
        + f"<w:tbl><w:tr><w:tc>{para('Year')}</w:tc><w:tc>{para('Days')}</w:tc></w:tr>"
          f"<w:tr><w:tc>{para('2025')}</w:tc><w:tc>{para('23')}</w:tc></w:tr></w:tbl>"
        + f"<w:sdt><w:sdtContent>{para('In a control')}</w:sdtContent></w:sdt>"))
    assert len(pages) == 2 and pages[0].startswith("Contract > 1. Definitions\n\nNothing")
    assert pages[1] == (
        "Contract > 2. Leave > 2.1 Holidays\n\nStaff get 23 days\n\n(a) part-time staff, by share\n\n"
        "Ask first (note 1) in writing\n\nNote 1: Except in July.\n\nYear  |  Days\n2025  |  23\n\nIn a control")


def test_word_files_that_cannot_be_read_say_why(tmp_path):
    with pytest.raises(ValueError, match="password"):
        read(tmp_path, "a.docx", b"\xd0\xcf\x11\xe0 and more")
    with pytest.raises(ValueError, match="no text"):
        read(tmp_path, "b.docx", make_docx("<w:p/>"))
    with pytest.raises(ValueError, match="damaged"):
        read(tmp_path, "c.docx", packed({"x": ""}))
    with pytest.raises(ValueError, match="damaged"):
        read(tmp_path, "d.docx", packed({
            "_rels/.rels": rels(a="officeDocument d.xml"),
            "d.xml": '<!DOCTYPE d [<!ENTITY a "aaaa">]><d>&a;</d>'}))


def test_a_small_zip_with_a_great_deal_in_it_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr("search_monkey.office.MAX_XML", 10_000)
    with pytest.raises(ValueError, match="too much text"):
        read(tmp_path, "a.docx", make_docx(para("a" * 20_000)))


def test_powerpoint_has_a_page_for_each_slide_in_their_order(tmp_path):
    def slide(*shapes: str) -> str:
        return f"<p:sld {P}><p:cSld><p:spTree>{''.join(shapes)}</p:spTree></p:cSld></p:sld>"

    def shape(text: str, holds: str = "body") -> str:
        return (f'<p:sp><p:nvSpPr><p:nvPr><p:ph type="{holds}"/></p:nvPr></p:nvSpPr>'
                f"<p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>")

    def cell(text: str) -> str:
        return f"<a:tc><a:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></a:txBody></a:tc>"

    pages = read(tmp_path, "a.pptx", packed({
        "_rels/.rels": rels(a="officeDocument ppt/presentation.xml"),
        "ppt/presentation.xml": f'<p:presentation {P}><p:sldIdLst><p:sldId id="256" r:id="r2"/><p:sldId id="257" r:id="r1"/>'
                                '<p:sldId id="258" r:id="r3"/></p:sldIdLst></p:presentation>',
        "ppt/_rels/presentation.xml.rels": rels(r1="slide slides/slide1.xml", r2="slide slides/slide2.xml", r3="slide slides/slide3.xml"),
        "ppt/slides/slide1.xml": slide(
            "<p:grpSp>" + shape("Costs") + "</p:grpSp>",
            f"<p:graphicFrame><a:tbl><a:tr>{cell('Rent')}{cell('900')}</a:tr></a:tbl></p:graphicFrame>"),
        "ppt/slides/_rels/slide1.xml.rels": rels(a="notesSlide ../notesSlides/n1.xml"),
        "ppt/notesSlides/n1.xml": slide(shape("Say this slowly"), shape("7", "sldNum")),
        "ppt/slides/slide2.xml": slide(shape("Welcome", "title"), shape("1", "sldNum")),
        "ppt/slides/slide3.xml": slide(),
    }))
    assert pages == ["Welcome", "Costs\n\nRent  |  900\n\nSpeaker notes:\nSay this slowly", ""]


def test_a_web_page_is_read_without_its_menus(tmp_path):
    pages = read(tmp_path, "a.html", """<!doctype html><title>Leave - Acme</title><script>var a = "<p>no</p>"</script>
        <body><nav><ul><li>Home<li>Jobs</ul></nav><main><h1>Leave</h1><p>Staff get <b>23</b> days &amp; more.
        <p>Ask<br>first<ul><li><p>in writing</p><li>early</ul>
        <table><tr><th colspan=2>Year<th>Days<tr><td rowspan=2>2025<td>a<td>23<tr><td>b<td>5</table>
        <pre>  a
    b</pre></main><footer>Cookies</footer>""")
    assert pages == ["Leave\n\nStaff get 23 days & more.\n\nAsk\nfirst\n\n- in writing\n\n- early\n\n"
                     "Year  |    |  Days\n2025  |  a  |  23\n  |  b  |  5\n\n  a\n    b"]


def test_parts_of_a_web_page_that_are_named_as_menus_are_left_out(tmp_path):
    text = "<h2>Leave</h2><p>Staff get 23 days, and part-time staff by their share of the week.</p>"
    around = ('<div class="SideBar">Latest news</div><div id="cookie-banner">Accept</div><div role="navigation">Home</div>'
              '<aside>Popular</aside>')
    kept = ["Leave\n\nStaff get 23 days, and part-time staff by their share of the week."]
    assert read(tmp_path, "a.html", f"<body>{around}{text}") == kept
    # A layout that is named after its sidebar holds the text too.
    assert read(tmp_path, "b.html", f'<div class="layout sidebar-right">{text}{around}</div>') == kept


def test_text_is_not_taken_for_a_menu_because_of_its_heading(tmp_path):
    filler = f"<p>{'Something else. ' * 20}</p>"
    [page] = read(tmp_path, "a.html", f"""<main>{filler}<section id="using-cookies"><h2>Using cookies</h2><p>One</p></section>
        <div id="login"><h2>Login</h2><p>Two</p></div><aside class="starlight-aside note"><p>Three</p></aside></main>""")
    assert all(one in page for one in ("One", "Two", "Three"))


def test_a_long_paragraph_marked_as_a_heading_is_kept_whole(tmp_path):
    words = " ".join(f"word{n}" for n in range(60))
    assert words in read(tmp_path, "a.html", f"<h1>{words}</h1><p>End")[0]
    assert words in read(tmp_path, "b.md", f"# A\n\n{'Text. ' * 200}\n\n## {words}\n\nEnd")[1]


def test_a_web_page_without_order_is_read_too(tmp_path):
    only_menu = "<title>Sites</title><nav><a>One</a></nav>"
    assert read(tmp_path, "a.htm", only_menu) == ["Sites\n\nOne"]
    layout = "<table><tr><td><h2>News</h2>Open on Monday<td><table><tr><td>x<td>y</table></table>"
    assert read(tmp_path, "b.html", layout) == ["News\n\nOpen on Monday\n\nx  |  y"]
    assert read(tmp_path, "c.html", "<div>" * 5000 + "deep")[0] == "deep"
    old = "<meta charset=iso-8859-1><p>caf\xe9".encode("latin-1")
    assert read(tmp_path, "d.html", old) == ["café"]


def test_markdown_is_divided_at_its_headings(tmp_path):
    pages = read(tmp_path, "a.md", "---\ntitle: x\n---\n# The *Guide*\n\n" + "Word. " * 200 + "\n\nSetup\n-----\n\n```\n# no heading\n\n"
                 "x = 1\n```\n\n### Next\n\n| a | b |\n|---|---|\n| 1 | 2 |\n")
    assert pages[0].startswith("title: x\n\nThe Guide\n\nWord.")
    assert pages[1] == "The Guide > Setup, Next\n\n```\n# no heading\n\nx = 1\n```\n\nNext\n\n| a | b |\n|---|---|\n| 1 | 2 |"


def test_long_text_is_cut_and_loses_nothing(tmp_path):
    words = [f"word{n}" for n in range(3000)]
    pages = read(tmp_path, "a.txt", " ".join(words))
    assert " ".join(pages).split() == words and max(map(len, pages)) <= MAX_PART
    assert read(tmp_path, "b.txt", "caf\xe9".encode("utf-16")) == ["café"]
    rows = "\n".join(f"| {n} | {'x' * 50} |" for n in range(200))
    pages = read(tmp_path, "c.md", f"# T\n\n| Name | Value |\n{rows}")
    assert len(pages) > 2 and pages[1].startswith("T (continued)\n\n| Name | Value |\n| ")


def test_headings_with_nothing_below_them_are_kept(tmp_path):
    assert read(tmp_path, "a.md", "# A\n## Sick leave\n## Holidays\n23 days\n## Later") == [
        "A > Holidays, Later\n\nSick leave\n\n23 days\n\nLater"]


SOURCE = "<!-- search-monkey-source: https://example.com/leave?a=1 -->\n<!-- search-monkey-fetched: 2026-12-28T23:00:00Z -->\n"


@pytest.mark.parametrize("text, address", [
    (SOURCE + "<!doctype html><p>x", "https://example.com/leave?a=1"),
    ("<!DOCTYPE html>\n<!-- saved from url=(0020)https://example.com/ -->\n<html>", "https://example.com/"),
    ("<p>x</p><!-- search-monkey-source: https://example.com/ -->", None),
    ("<!-- search-monkey-source: javascript:alert(1) -->", None),
    ("<!-- search-monkey-source: https://a@example.com/ -->", None),
    ('<link rel="canonical" href="https://example.com/">', None),
])
def test_the_address_of_a_saved_web_page(tmp_path, text, address):
    file = tmp_path / "a.html"
    file.write_text(text)
    assert web_address(file) == address


def test_a_citation_says_where_in_the_document(index_path, settings):
    conn = store.connect(index_path)  # of either kind of agent
    (settings.pdf_dir / "leave.html").write_text(SOURCE + "<h1>Leave</h1><h2>Holidays [all]</h2><p>23 days")
    (settings.pdf_dir / "notes.docx").write_bytes(make_docx(para("Hello")))
    report = ingest(conn, settings, extract)
    assert not report.failed and all(not doc.low_text_pages for doc in report.documents)
    documents = store.list_documents(conn)
    assert documents[0]["address"] == "https://example.com/leave?a=1" and documents[1]["address"] is None

    text, [cited, other] = agent.check_citations(
        "23 [doc 1, p. 1]. [doc 2, part 7]", documents, {(1, 1)}, lambda doc_id, page: store.page_range(conn, doc_id, page, page)[0]["content"])
    assert text == "23 [leave, part 1: Leave > Holidays all]. [notes, part 7] (unverified)"
    assert (cited.place, cited.address) == ("part 1: Leave > Holidays all", "https://example.com/leave?a=1")
    conn.close()
    assert not other.verified and agent.CITATION.match(text.split("[")[2].split("]")[0])


def test_pictures_are_looked_for_only_in_pdfs(conn, settings):
    (settings.pdf_dir / "a.txt").write_text("Hello")
    ingest(conn, settings, extract)
    assert read_pictures(conn, Settings(**{**vars(settings), "vision_model": "v"}), None) == {}


def test_places():
    assert place("a.md", 3, f"{'Long title ' * 9}> Pay > Bonus (continued)\n\nx") == "part 3: Pay > Bonus"
    assert [place(name, 2, "Pay\nmore") for name in ("a.pdf", "a.PPTX", "a.docx", "")] == ["p. 2", "slide 2", "part 2: Pay", "p. 2"]


@pytest.mark.parametrize("name, start, good", [
    ("a.pdf", b"%PDF-1.7", True), ("a.pdf", b"PK", False), ("a.docx", b"PK\x03\x04", True), ("a.docx", b"\xd0\xcf\x11\xe0", False),
    ("a.pptx", b"%PDF-", False), ("a.txt", b"hello", True), ("a.txt", b"MZ\0\0", False), ("a.md", b"", False),
    ("a.txt", b"\xff\xfeh\0", True), ("a.HTML", b"<p>", True),
])
def test_uploads_are_what_their_name_says(name, start, good):
    assert set(READERS) >= {".pdf", ".docx", ".pptx", ".html", ".md", ".txt"}
    if good:
        check_start(name, start)
    else:
        with pytest.raises(ValueError):
            check_start(name, start)


C = ('xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
     'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"')
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def points(values) -> str:
    return "".join(f'<c:pt idx="{at}"><c:v>{value}</c:v></c:pt>' for at, value in enumerate(values))


CHART = f"""<c:chartSpace {C}><c:chart><c:title><c:tx><c:rich><a:p><a:r><a:t>Units sold</a:t></a:r></a:p></c:rich></c:tx></c:title>
<c:plotArea><c:barChart><c:ser><c:tx><c:strRef><c:strCache>{points(["North"])}</c:strCache></c:strRef></c:tx>
<c:cat><c:strRef><c:strCache>{points(["Q1", "Q2"])}</c:strCache></c:strRef></c:cat>
<c:val><c:numRef><c:numCache>{points([10, 0.30000000000000004])}</c:numCache></c:numRef></c:val></c:ser></c:barChart></c:plotArea></c:chart></c:chartSpace>"""


def picture(width: int, height: int) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(out, "PNG")
    return out.getvalue()


def illustrated_docx() -> bytes:
    drawing = (f'<w:p><w:r><w:drawing {R} {C}><c:chart r:id="c"/><a:blip r:embed="p"/><a:blip r:embed="i"/>'
               "</w:drawing></w:r></w:p>")
    return packed({
        "_rels/.rels": rels(a="officeDocument word/document.xml"),
        "word/_rels/document.xml.rels": rels(c="chart charts/chart1.xml", p="image media/big.png", i="image media/icon.png"),
        "word/charts/chart1.xml": CHART, "word/media/big.png": picture(400, 300), "word/media/icon.png": picture(40, 40),
        "word/document.xml": f"<w:document {W}><w:body>{para('Sales by region')}{drawing}</w:body></w:document>",
    })


def test_the_numbers_of_a_chart_are_read_from_the_file(tmp_path):
    page = read(tmp_path, "a.docx", illustrated_docx())[0]
    assert "Units sold  |  North\nQ1  |  10\nQ2  |  0.3" in page


def test_pictures_inside_a_word_file_are_read_by_a_model(tmp_path, monkeypatch):
    from search_monkey import figures

    (tmp_path / "a.docx").write_bytes(illustrated_docx())
    found = figures.find_figures(tmp_path / "a.docx", 100)
    assert [(one.page, one.files) for one in found] == [(1, ("word/media/big.png",))]  # the icon is too small
    assert figures.picture(tmp_path / "a.docx", found[0])
    settings = Settings(pdf_dir=tmp_path, index_path=str(tmp_path / "index"), catalogue_path=tmp_path / "c.json",
                        vision_model="eyes")
    conn = store.connect(settings.index_path)
    ingest(conn, settings, extract)
    monkeypatch.setattr(figures, "read", lambda llm, path, figure: "A map of the regions")
    assert read_pictures(conn, settings, None) == {}
    assert "A map of the regions" in store.page_range(conn, store.list_documents(conn)[0]["doc_id"], 1, 1)[0]["content"]
    conn.close()


def test_a_picture_used_on_several_slides_is_read_once(tmp_path):
    from search_monkey import office

    slide = f"<p:sld {P}><p:cSld><p:spTree/></p:cSld></p:sld>"
    listed = "".join(f'<p:sldId id="{256 + n}" r:id="s{n}"/>' for n in (1, 2, 3))
    files = {
        "_rels/.rels": rels(a="officeDocument ppt/presentation.xml"),
        "ppt/presentation.xml": f"<p:presentation {P}><p:sldIdLst>{listed}</p:sldIdLst></p:presentation>",
        "ppt/_rels/presentation.xml.rels": rels(**{f"s{n}": f"slide slides/slide{n}.xml" for n in (1, 2, 3)}),
        "ppt/media/logo.png": picture(400, 300),
    }
    for n in (1, 2, 3):
        files[f"ppt/slides/slide{n}.xml"] = slide
        files[f"ppt/slides/_rels/slide{n}.xml.rels"] = rels(p="image ../media/logo.png")
    (tmp_path / "a.pptx").write_bytes(packed(files))
    assert office.pictures(tmp_path / "a.pptx") == {1: ["ppt/media/logo.png"]}
