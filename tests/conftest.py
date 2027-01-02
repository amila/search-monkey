from pathlib import Path

import pytest

from search_monkey import agent, store
from search_monkey.config import LANCEDB, MEMORY_INDEX, Settings


LITTLE_FOUND = agent.LITTLE_FOUND


@pytest.fixture(autouse=True)
def no_other_words(monkeypatch):
    """A search that finds little asks the model for other words, which the pretended models do not expect."""
    monkeypatch.setattr(agent, "LITTLE_FOUND", ())


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    return Settings(pdf_dir=pdf_dir, catalogue_path=tmp_path / "catalogue.json", index_path=MEMORY_INDEX)


@pytest.fixture
def conn(settings: Settings):
    connection = store.connect(settings.index_path)
    yield connection
    connection.close()


@pytest.fixture(params=["words", "meaning"])
def index_path(request, tmp_path: Path) -> str:
    """Where an agent of each kind keeps what it read. Both have to behave the same."""
    return str(tmp_path / "index") if request.param == "words" else f"{LANCEDB}{tmp_path / 'lancedb'}"


def make_pdf(pages: list[list[str | list[tuple[int, str]]]]) -> bytes:
    """A minimal text PDF: one list of lines per page. An empty list is a blank page.

    A line is text, or for a table row a list of (distance from the left edge, text).
    """
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for lines in pages:
        text = b"".join(
            b"BT /F1 12 Tf %d %d Td (%s) Tj ET\n"
            % (x, 720 - 30 * i, text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("latin-1"))
            for i, line in enumerate(lines)
            for x, text in ([(72, line)] if isinstance(line, str) else line)
        )
        page_number = len(objects) + 1
        kids.append(b"%d 0 R" % page_number)
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % (page_number + 1)
        )
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text))
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(kids), len(kids))

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)
