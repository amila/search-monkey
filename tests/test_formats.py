import pytest

from search_monkey.ingest import find_documents

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def extract():
    from search_monkey.extract import DoclingExtractor

    return DoclingExtractor()


def test_word_and_html_are_split_into_parts(extract, tmp_path):
    from docx import Document

    word = Document()
    word.add_heading("Alpha", 1)
    word.add_paragraph("R&D spending rose")
    word.save(tmp_path / "a.docx")
    (tmp_path / "b.html").write_text("<h1>Beta</h1><p>R&amp;D spending fell</p>")

    assert "R&D spending rose" in extract(tmp_path / "a.docx")[0]
    assert "R&D spending fell" in extract(tmp_path / "b.html")[0]


def test_slides_are_pages(extract, tmp_path):
    from pptx import Presentation

    deck = Presentation()
    for title in ("First slide", "Second slide"):
        deck.slides.add_slide(deck.slide_layouts[1]).shapes.title.text = title
    deck.save(tmp_path / "c.pptx")

    pages = extract(tmp_path / "c.pptx")
    assert len(pages) == 2
    assert "Second slide" in pages[1]


def test_each_sheet_is_labelled(extract, tmp_path):
    from openpyxl import Workbook

    book = Workbook()
    book.active.title = "Revenue"
    book.active.append(["year", "revenue"])
    book.active.append([2022, 10])
    costs = book.create_sheet("Costs")
    costs.append(["year", "cost"])
    costs.append([2022, 7])
    book.save(tmp_path / "d.xlsx")

    pages = extract(tmp_path / "d.xlsx")
    assert [page.splitlines()[0] for page in pages] == ["## Sheet: Revenue", "## Sheet: Costs"]


def test_unsupported_and_lock_files_are_ignored(tmp_path):
    for name in ("a.PDF", "b.docx", "~$b.docx", ".hidden.md", "c.zip", "d.png"):
        (tmp_path / name).write_text("x")
    assert list(find_documents(tmp_path)) == ["a.PDF", "b.docx"]
