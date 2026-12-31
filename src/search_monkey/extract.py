"""A document to a list of plain texts, one for each page. The reader is chosen by file extension.

The reader of PDFs is here, the others are in formats.py and office.py.
"""

import re
from collections.abc import Callable
from ctypes import c_double
from dataclasses import dataclass
from pathlib import Path
from statistics import median

import pypdfium2
import pypdfium2.raw as pdfium

from .formats import read_html, read_markdown, read_text
from .office import read_docx, read_pptx
from .old_word import read_doc


def read_pdf(path: Path) -> list[str]:
    """One string per page, by 1-based position in the file, not the printed number.

    Raises if the file is damaged or needs a password. PDFium is not thread-safe.
    """
    pdf = pypdfium2.PdfDocument(path)
    try:
        return [_page_text(pdf, number) for number in range(len(pdf))]
    finally:
        pdf.close()


def _page_text(pdf: pypdfium2.PdfDocument, number: int) -> str:
    page = pdf[number]
    try:
        text_page = page.get_textpage()
        try:
            text = _spaced(text_page)
        finally:
            text_page.close()
    finally:
        page.close()
    return text.strip("\n").rstrip()


def _clean(text: str) -> str:
    """Keeps the length, because positions are looked up by character number."""
    # PDFium writes a hyphen at the end of a line as a control character.
    return text.replace("\x02", "-").replace("\ufffe", "-").replace("\xa0", " ")


@dataclass
class _Cell:
    """Words that stand together on a line, with their left and right edges on the page."""

    text: str
    left: float
    right: float
    bottom: float = 0


# A gap this many characters wide separates two table cells. Spaces between words are narrower,
# also in justified text.
CELL_GAP = 1.8
# A line with a single cell is still part of a table when it is this close to a row of one.
NEAR_TABLE = 3
# Blank columns that run down a whole table are cut to this many spaces.
COLUMN_SPACES = 2
# A lone cell that starts this many characters in is a heading above columns, not a row label.
HEADING_INDENT = 12
# Words whose lowest points differ by less than this many characters are on one line.
LINE_HEIGHT = 1.5
# Some PDFs put every cell on a line of its own. Spacing makes such a page many times longer, so a
# page longer than this keeps its spacing only if that did not triple it.
LONG_PAGE = 8000
CURRENCY = ("$", "€", "£", "($", "(")


def _spaced(text_page: pypdfium2.PdfTextPage) -> str:
    """The page's text, with table cells set under each other by spaces.

    PDFium gives a table row as "Total $ 19,845 $ 17,012", which does not show which column a
    figure is in when a cell is empty or a heading spans several columns.
    """
    text = _clean(text_page.get_text_range())
    letters = sum(len(w) == 1 and w.isalpha() for w in text.split())
    if letters > len(text.split()) / 2:  # "D e l a w a r e": this call puts such words together
        return "\n".join(_clean(text_page.get_text_bounded()).splitlines())
    lines, words = [], []
    start = 0
    for line in re.split("(\r\n|\r|\n)", text):
        if not line.strip("\r\n"):
            if not line:
                lines.append([])
            start += len(line)
            continue
        found = [
            _Cell(m.group(), *_edges(text_page, start + m.start(), start + m.end() - 1))
            for m in re.finditer(r"\S+", line)
        ]
        lines.append(found)
        words += found
        start += len(line)
    widths = [(w.right - w.left) / len(w.text) for w in words if len(w.text) > 1]
    unit = median(widths) if widths else 0
    if unit <= 0:
        return "\n".join(" ".join(w.text for w in line) for line in lines)

    rows = [_cells(_in_order(line, unit), unit) for line in lines]
    margin = min(w.left for w in words)
    in_table = [number for number, row in enumerate(rows) if len(row) > 1]
    near = {n + d for n in in_table for d in range(-NEAR_TABLE, NEAR_TABLE + 1)}
    # Headings stacked over several lines can be further away, but stand out to the right.
    near |= {n for n, row in enumerate(rows) if row and row[0].left - margin >= HEADING_INDENT * unit}
    out: list[str] = []
    table: list[tuple[str, bool]] = []
    for number, row in enumerate(rows):
        if number in near:
            line = _place(row, margin, unit)
            indent = len(line) - len(line.lstrip())
            table.append((line, len(row) > 1 or indent >= HEADING_INDENT))
        else:
            out += _narrow(table) + [" ".join(c.text for c in row)]
            table = []
    spaced = "\n".join(out + _narrow(table))
    plain = "\n".join(" ".join(c.text for c in row) for row in rows)
    return plain if len(spaced) > max(LONG_PAGE, 3 * len(plain)) else spaced


def _narrow(table: list[tuple[str, bool]]) -> list[str]:
    """Cut the blank columns that every aligned line shares, so that they stay aligned."""
    aligned = [line for line, is_aligned in table if is_aligned]
    width = max((len(line) for line in aligned), default=0)
    used = [False] * width
    for line in aligned:
        for match in re.finditer(r"\S+", line):
            used[match.start() : match.end()] = [True] * len(match.group())
    keep, blanks = [], 0
    for column in range(width):
        blanks = 0 if used[column] else blanks + 1
        if blanks <= COLUMN_SPACES:
            keep.append(column)
    return [
        "".join(line[c] for c in keep if c < len(line)).rstrip() if is_aligned else line
        for line, is_aligned in table
    ]


def _in_order(words: list[_Cell], unit: float) -> list[_Cell]:
    """Left to right. A PDF can store the cells of a row in another order."""
    heights = [w.bottom for w in words]
    if words and max(heights) - min(heights) < LINE_HEIGHT * unit:
        return sorted(words, key=lambda w: w.left)
    return words  # PDFium has joined several lines, so left to right would mix them


def _edges(text_page: pypdfium2.PdfTextPage, first: int, last: int) -> tuple[float, float, float]:
    left, right, bottom, top = (c_double() for _ in range(4))
    pdfium.FPDFText_GetCharBox(text_page.raw, first, left, right, bottom, top)
    start = left.value
    pdfium.FPDFText_GetCharBox(text_page.raw, last, left, right, bottom, top)
    return start, right.value, bottom.value


def _cells(words: list[_Cell], unit: float) -> list[_Cell]:
    cells: list[_Cell] = []
    for word in words:
        previous = cells[-1] if cells else None
        gap = (word.left - previous.right) / unit if previous else 0
        new_amount = previous and word.text in CURRENCY and previous.text[-1] in "0123456789)%—-"
        if previous and (
            (-1 <= gap < CELL_GAP and not new_amount)
            or previous.text in CURRENCY  # printed away from its figure
            or word.text in ("%", ")", ")%")
        ):
            cells[-1] = _Cell(f"{previous.text} {word.text}", previous.left, word.right)
        else:
            cells.append(word)
    return cells


def _place(cells: list[_Cell], margin: float, unit: float) -> str:
    """Figures are lined up on the right, as they are printed; headings on their middle."""
    line = ""
    for number, cell in enumerate(cells):
        size = len(cell.text)
        start = (cell.left - margin) / unit
        if number == 0 and start < HEADING_INDENT:  # a row label
            column = start
        elif cell.text[-1:].isdigit() or cell.text[-1:] in ")%":
            column = (cell.right - margin) / unit - size
        else:
            column = ((cell.left + cell.right) / 2 - margin) / unit - size / 2
        gap = round(column) - len(line)
        line += " " * max(gap, 2 if line else 0) + cell.text
    return line


READERS: dict[str, Callable[[Path], list[str]]] = {
    ".pdf": read_pdf, ".docx": read_docx, ".doc": read_doc, ".pptx": read_pptx, ".html": read_html, ".htm": read_html,
    ".md": read_markdown, ".markdown": read_markdown, ".txt": read_text,
}
KINDS = "PDF, Word (.docx, .doc), PowerPoint (.pptx), web pages (.html), Markdown (.md) and text (.txt)"  # for people
MAX_PLACE = 80


def is_pdf(path: Path | str) -> bool:
    return Path(path).suffix.lower() == ".pdf"


def place(path: str, number: int, text: str = "") -> str:
    """Where a page is, as people can find it. text is what is on it: the first line of a part has its headings."""
    kind = Path(path).suffix.lower()
    if kind == ".pptx":
        return f"slide {number}"
    if kind not in READERS or kind == ".pdf":
        return f"p. {number}"
    # Without what would end the brackets of a citation, or make it two.
    first = " ".join(re.sub(r"[\[\];*]", " ", text.lstrip().partition("\n")[0]).split()).removesuffix(" (continued)")
    while len(first) > MAX_PLACE and " > " in first:  # the nearest heading says the most
        first = first.partition(" > ")[2]
    if len(first) > MAX_PLACE:
        first = f"{first[: MAX_PLACE - 1].rstrip()}…"
    return f"part {number}: {first}" if first else f"part {number}"


def check_start(name: str, start: bytes) -> None:
    """Raises ValueError if the first bytes of a file show that it is not what its name says."""
    kind = Path(name).suffix.lower()
    if kind == ".pdf":
        if b"%PDF-" not in start:
            raise ValueError("This is not a PDF, whatever its name says.")
    elif kind == ".doc":
        if not start.startswith((b"\xd0\xcf\x11\xe0", b"PK")):
            raise ValueError("This is not a Word file, whatever its name says.")
    elif kind in (".docx", ".pptx"):
        if start.startswith(b"\xd0\xcf\x11\xe0"):
            raise ValueError("This file has a password or is of an older kind. Save it again without a password, "
                             f"as {kind}.")
        if not start.startswith(b"PK"):
            raise ValueError(f"This is not a {'Word' if kind == '.docx' else 'PowerPoint'} file, whatever its name says.")
    elif not start:
        raise ValueError("This file is empty.")
    elif b"\0" in start and not start.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ValueError("This is not a text file, whatever its name says.")


def extract(path: Path) -> list[str]:
    reader = READERS.get(path.suffix.lower())
    if reader is None:
        raise ValueError(f"{path.suffix or 'this kind of'} files are not supported")
    return reader(path)
