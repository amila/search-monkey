"""Pictures in a PDF to text, read by a vision model: scanned pages, charts and diagrams.

The readings are kept in figures.json, apart from the index, because each one costs a call to
the model. On a page they stand after the page's own text, below NOTE.
"""

import base64
import io
import re
from dataclasses import dataclass, replace
from pathlib import Path

import pypdfium2
import pypdfium2.raw as pdfium
from PIL import Image

from . import office
from .config import Settings
from .llm import LLM

# Smaller pictures, as a share of the page, are mostly logos and icons.
MIN_AREA = 0.05
# A picture this large, on a page with this many letters, is a scan that has its text already.
SCAN_AREA = 0.5
SCAN_LETTERS = 400
MARGIN = 6  # points kept around the pictures
LONG_SIDE = 1700  # pixels
SMALLER_SIDE = 768  # for a second try, when a small model loses its place in a large picture
COUNTING = 15  # lines that each count one up from the one before: more than this and it is making them up
MAX_SCALE = 4
MIN_SIDE = 150  # pixels; a picture inside a Word or PowerPoint file that is smaller is an icon
MAX_PIXELS = 50_000_000
OFFICE = (".docx", ".pptx")  # whose pictures are files of their own inside them
MAX_TITLE = 200  # letters; anything longer is a paragraph

NOTE = (
    "[Read from a picture by a model; may contain mistakes. "
    "~ marks an approximate value, estimated from the chart.]"
)
# Asking for tables here made the model turn paragraphs into one, and lose text.
SCAN_PROMPT = "Copy out all the text on this page, in reading order. Add nothing."
FIGURE_PROMPT = """\
Write down what the pictures on this part of a page show, for someone who cannot see them.

- Chart, table or row of figures: a markdown table for each, with its title above it and its unit.
  Put the series in the first column and the dates or categories in the header row. Copy printed
  numbers exactly.
- Chart that prints no values: the same table, reading each point against the axis, with ~ before
  every number you estimate.
- Diagram, timeline or organisation chart: list each box or date with what it contains.

Skip ordinary paragraphs. Add no comments. If there is only a logo, a photo or decoration, answer: none."""
# Asked apart: as one more rule in FIGURE_PROMPT it made the model misread charts and invent text.
TITLE_PROMPT = """\
What is the large title at the top of this picture? Copy it on one line, with any line of text
right beside or below it. Answer with that text only. If there is no large title, answer: none."""
# PaddleOCR-VL is not told what to do in words: it knows these tasks, and nothing else.
OCR_TASK, CHART_TASK = "OCR:", "Chart Recognition:"
# Readings made with other instructions are not used. Raise this when the prompts or the
# choice of pages change.
VERSION = 2


@dataclass(frozen=True)
class Figure:
    """The part of a page that holds its pictures."""

    page: int
    is_scan: bool  # the page has almost no text of its own
    # What to cut off at the bottom and the top, in points. The full width is kept.
    below: float = 0
    above: float = 0
    # The page has little text of its own, so its title may be part of the picture.
    ask_title: bool = False
    files: tuple[str, ...] = ()  # the pictures inside a Word or PowerPoint file; page is then its slide or part


def reader_id(settings: Settings) -> str:
    return f"{settings.vision_model}/{VERSION}"


def is_complete(entry: dict | None, reader: str) -> bool:
    """Whether a figures.json entry has a reading of every picture page."""
    return bool(entry) and entry["reader"] == reader and len(entry["pages"]) == len(entry["found"])


def with_reading(content: str, reading: str) -> str:
    """The page's own text with this reading, in place of any earlier one."""
    text = own_text(content)
    return "\n\n".join(part for part in (text, f"{NOTE}\n{reading}" if reading else "") if part)


def own_text(content: str) -> str:
    return content.partition(NOTE)[0].rstrip()


def merge(pages: list[str], entry: dict | None, reader: str) -> list[str]:
    """Pages with the saved readings added, if this model and these instructions made them."""
    if not entry or entry["reader"] != reader:
        return pages
    readings = entry["pages"]
    return [with_reading(page, readings.get(str(n), "")) for n, page in enumerate(pages, start=1)]


def find_figures(path: Path, min_page_chars: int) -> list[Figure]:
    """The pages worth showing to the model. PDFium is not thread-safe."""
    if path.suffix.lower() in OFFICE:
        found = (
            Figure(number, False, files=tuple(name for name in names if _open(path, name)))
            for number, names in sorted(office.pictures(path).items())
        )
        return [figure for figure in found if figure.files]
    pdf = pypdfium2.PdfDocument(path)
    try:
        return [f for n in range(len(pdf)) if (f := _figure(pdf, n, min_page_chars))]
    finally:
        pdf.close()


def _figure(pdf: pypdfium2.PdfDocument, number: int, min_page_chars: int) -> Figure | None:
    page = pdf[number]
    try:
        width, height = page.get_size()
        boxes = _pictures(page, width, height)
        if not boxes:
            return None
        text_page = page.get_textpage()
        try:
            letters = sum(char.isalnum() for char in text_page.get_text_range())
            largest = max((r - l) * (t - b) for l, b, r, t in boxes) / (width * height)
            if largest >= SCAN_AREA and letters >= SCAN_LETTERS:
                return None
            if letters < min_page_chars or page.get_rotation():
                return Figure(number + 1, letters < min_page_chars)
            bottom, top = _whole_lines(
                text_page, page.get_cropbox()[1],
                min(box[1] for box in boxes) - MARGIN, max(box[3] for box in boxes) + MARGIN,
            )
            return Figure(
                number + 1, False, max(bottom, 0), max(height - top, 0), letters < SCAN_LETTERS
            )
        finally:
            text_page.close()
    finally:
        page.close()


def _pictures(page: pypdfium2.PdfPage, width: float, height: float) -> list[tuple]:
    """Left, bottom, right and top of each sizeable picture, from the visible page's corner."""
    x, y = page.get_cropbox()[:2]
    turned = page.get_rotation() in (90, 270)
    if turned:
        width, height = height, width
    found = []
    for item in page.get_objects(filter=[pdfium.FPDF_PAGEOBJ_IMAGE]):
        box = item.get_bounds()
        while item := item.container:  # its position is relative to the form that holds it
            box = item.get_matrix().on_rect(*box)
        left, right = max(box[0] - x, 0), min(box[2] - x, width)
        bottom, top = max(box[1] - y, 0), min(box[3] - y, height)
        if left < right and bottom < top and (right - left) * (top - bottom) >= MIN_AREA * width * height:
            found.append((left, bottom, right, top))
    return found


def _whole_lines(
    text_page: pypdfium2.PdfTextPage, y: float, bottom: float, top: float
) -> tuple[float, float]:
    """Move the edges so that they cut through no line of text: a model makes up what is missing."""
    lines = []
    for index in range(text_page.count_rects()):
        _, low, _, high = text_page.get_rect(index)
        lines.append((low - y, high - y))
    for low, high in sorted(lines, reverse=True):
        if low < bottom < high:
            bottom = low - 1
    for low, high in sorted(lines):
        if low < top < high:
            top = high + 1
    return bottom, top


def picture(path: Path, figure: Figure, side: int = LONG_SIDE) -> str:
    """The figure as a base64 PNG."""
    if figure.files:
        image = _open(path, figure.files[0])
        image.thumbnail((side, side))
        return _png(image)
    pdf = pypdfium2.PdfDocument(path)
    try:
        page = pdf[figure.page - 1]
        width, height = page.get_size()
        long_side = max(width, height - figure.below - figure.above)
        bitmap = page.render(
            scale=min(side / long_side, MAX_SCALE), crop=(0, figure.below, 0, figure.above)
        )
        return _png(bitmap.to_pil())
    finally:
        pdf.close()


def _png(image: Image.Image) -> str:
    out = io.BytesIO()
    image.convert("RGB").save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


def _open(path: Path, name: str) -> Image.Image | None:
    """A picture inside a file, if it is one that can be drawn and large enough to say something."""
    data = office.picture_bytes(path, name)
    if data is None:
        return None
    try:
        image = Image.open(io.BytesIO(data))  # says its size before it is unpacked
        if min(image.size) < MIN_SIDE or image.width * image.height > MAX_PIXELS:
            return None
        image.load()
        if image.mode in ("RGBA", "LA", "P"):  # see-through parts would turn black
            image = image.convert("RGBA")
            return Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
        return image
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None  # a drawing of a kind that is not opened, such as EMF


def read(llm: LLM, path: Path, figure: Figure) -> str:
    """What the pictures show, or nothing for a logo or decoration. Raises LLMError."""
    if len(figure.files) > 1:
        readings = (read(llm, path, replace(figure, files=(name,))) for name in figure.files)
        return "\n\n".join(text for text in readings if text)
    image = picture(path, figure)
    if "paddleocr" in llm.model.lower():
        return _read_paddle(llm, path, figure, image)
    text = without_loop(_ask(llm, SCAN_PROMPT if figure.is_scan else FIGURE_PROMPT, image))
    if not text or is_invented(text):
        return ""
    title = " ".join(_ask(llm, TITLE_PROMPT, image).split()) if figure.ask_title else ""
    if not title or len(title) > MAX_TITLE or _letters(title) in _letters(text):
        return text
    return f"# {title}\n\n{text}"


def _read_paddle(llm: LLM, path: Path, figure: Figure, image: str) -> str:
    """The text on the picture. For a chart, a table of its values instead, if one comes out that can be right."""
    if not figure.is_scan:
        table = _without_run(without_loop(_ask(llm, CHART_TASK, image)))
        if is_table(table) and not is_invented(table):
            return table
    text = _without_run(without_loop(_ask(llm, OCR_TASK, image)))
    if without_counting(text) == text:
        return text
    again = _without_run(without_loop(_ask(llm, OCR_TASK, picture(path, figure, SMALLER_SIDE))))
    return without_counting(again)


def is_table(text: str) -> bool:
    """Whether a reading of a chart has the shape of its values. For a pie chart, or a chart with one series, the
    model tends to make up a table: with figures as the names of rows, or the same names across and down."""
    rows = [[cell.strip() for cell in line.split("|")] for line in text.split("\n") if "|" in line]
    if len(rows) < 3 or len({len(row) for row in rows}) > 1:
        return False
    names = [row[0] for row in rows[1:]]
    if all(re.fullmatch(r"[~$€£]?\d[\d.,]*\s*%", name) for name in names):
        return False
    return rows[0][1:] != names


def _without_run(text: str) -> str:
    """Cut off where the model got stuck on one character, which it can do until it runs out of space."""
    return re.split(r"([^\s\-=_.*|])\1{40,}", text)[0].rstrip()


def _ask(llm: LLM, prompt: str, image: str) -> str:
    message = {"role": "user", "content": prompt, "images": [image]}
    text = llm.chat([message]).content.replace(NOTE, "").strip()
    return "" if text.strip(" .*`\n").lower() == "none" else text


def _letters(text: str) -> str:
    return "".join(char for char in text.lower() if char.isalnum())


def is_invented(text: str, times: int = 8) -> bool:
    """Whether estimates climb or fall in equal steps, as when the model counts instead of reading."""
    values = [float(v.replace(",", "")) for v in re.findall(r"~\s*\$?(\d[\d,]*(?:\.\d+)?)", text)]
    steps = [round(b - a, 2) for a, b in zip(values, values[1:])]
    return any(
        steps[n] and len(set(steps[n : n + times - 1])) == 1
        for n in range(len(steps) - times + 2)
    )


def without_counting(text: str) -> str:
    """Cut off where the model carried on counting, such as the years along a chart to the end of the century."""
    lines = text.split("\n")
    start, last = 0, None
    for at, line in enumerate(lines):
        number = int(line) if line.strip().isdigit() else None
        if number is None or last is None or number != last + 1:
            start = at
        elif at - start >= COUNTING:
            return "\n".join(lines[:start]).rstrip()
        last = number
    return text


def without_loop(text: str, longest: int = 40, times: int = 4) -> str:
    """Cut off the end of a reading where the model repeats itself until it runs out of space."""
    lines = text.split("\n")
    for skip in (0, 1):  # the last line is often cut short
        body = lines[: len(lines) - skip]
        for size in range(1, min(longest, len(body) // times) + 1):
            block = body[-size:]
            start = len(body)
            while start >= size and body[start - size : start] == block:
                start -= size
            if (len(body) - start) // size >= times and any(line.strip() for line in block):
                return "\n".join(body[: start + size]).rstrip()
    return text
