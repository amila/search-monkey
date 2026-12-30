"""Shows a cited document to someone who may use it, without handing out the file where that can be helped.

A citation names a page, not a passage. The passage that is marked is the one whose words are closest to
the sentence of the answer that cites the page: a good guess, made without asking a model again.

A PDF is drawn here, one page at a time, as a picture. A Word file is sent to the reader's browser, which
draws it, so whoever may read it could also save it. Of everything else, and of a file that cannot be
opened now, only the text that the agent read is shown.
"""

import base64
import ctypes
import io
import re
import threading
from pathlib import Path
from urllib.parse import urlencode

import pypdfium2
import pypdfium2.raw as pdfium

from .. import store
from ..config import Settings
from ..extract import place
from ..ingest import file_of
from ..remote import local

PAGE_HEADER = "x-search-monkey-page"  # from the control plane: where people open this agent's pages
MAX_WORD = 20 * 1024**2  # a larger file is shown as text, or the reply would not fit in an agent's memory
LONG_SIDE, MAX_SCALE = 1600, 3  # of a drawn page, in pixels, and times its size in points
_pdfium = threading.Lock()  # PDFium is not thread-safe


class Unknown(LookupError):
    """There is no such document among those that the reader may use."""


def link(base: str, citation: dict, question: str = "") -> str | None:
    """The address of the cited page, for someone to click. base is where the agent's pages are.

    With the id of the question, the passage can be marked. The answer itself stays out of the address.
    """
    if not citation.get("path"):
        return None
    wanted = {"path": citation["path"], "page": citation["page"]} | ({"q": question} if question else {})
    return f"{base.rstrip('/')}/view?{urlencode(wanted)}"


# A number with its separators, or a word.
TOKEN = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]{3,}")
COMMON = set("the and for are was were that this with from have has had not but they their them its it's can will would "
             "which what when how who all any per each than then there here also more most such into out about".split())
MOST_LINES = 3  # in a passage
ENOUGH = 0.3  # of the weight of a sentence's words has to be in a passage, or it is not marked


def _tokens(text: str) -> set[str]:
    found = set()
    for token in TOKEN.findall(text.lower()):
        if token[0].isdigit():
            found.add(token.replace(",", ""))
        elif token not in COMMON:
            found.add(token.removesuffix("s"))
    return found


def claims(record: dict, path: str, page: int) -> list[str]:
    """The sentences of an answer that cite this page."""
    answer = (record.get("answer") or "").replace("**", "")
    found = []
    for citation in record.get("citations") or []:
        if citation.get("path") != path or citation.get("page") != page:
            continue
        for before in answer.split(f"[{citation['label']}, {citation['place']}]")[:-1]:
            # Other citations may stand between the sentence and this one.
            before = re.sub(r"(\s*\[[^\[\]]*\])+\s*$", "", before).rstrip(" .:;,")
            sentence = re.split(r"(?<=[.!?])\s|\n|\]", before)[-1].strip(" -*#|")
            if sentence and sentence not in found:
                found.append(sentence)
    return found


def passages(sentences: list[str], lines: list[str]) -> list[int]:
    """Which lines to mark: for each sentence, the few in a row that have most of its words."""
    words = [_tokens(line) for line in lines]
    marked: set[int] = set()
    for sentence in sentences:
        wanted = _tokens(sentence)
        # A figure says more about where it came from than a word does.
        weight = {token: 3 if token[0].isdigit() else 1 for token in wanted}
        best, chosen = 0.0, []
        for size in range(1, MOST_LINES + 1):
            for start in range(len(lines) - size + 1):
                here = set().union(*words[start:start + size]) & wanted
                score = sum(weight[token] for token in here)
                if len(here) >= 2 and score > best:  # a longer passage only if it adds something
                    best, chosen = score, [i for i in range(start, start + size) if words[i] & wanted]
        if chosen and best >= ENOUGH * sum(weight.values()):
            marked.update(chosen)
    return sorted(marked)


def _lines(page: pypdfium2.PdfPage, text_page) -> list[tuple[str, list[list[float]]]]:
    """The lines of a PDF page, and where each is: left, top, width and height, as parts of the picture."""
    wide, high = (round(side * 10) for side in page.get_size())
    x, y = ctypes.c_int(), ctypes.c_int()

    def place_of(px: float, py: float) -> tuple[float, float]:  # also right on a page that is turned
        pdfium.FPDF_PageToDevice(page.raw, 0, 0, wide, high, 0, px, py, ctypes.byref(x), ctypes.byref(y))
        return x.value / wide, y.value / high

    found = []
    for match in re.finditer(r"[^\r\n]+", text_page.get_text_range()):
        boxes = []
        for i in range(text_page.count_rects(match.start(), len(match[0]))):
            left, bottom, right, top = text_page.get_rect(i)
            (x1, y1), (x2, y2) = place_of(left, top), place_of(right, bottom)
            boxes.append([round(n, 4) for n in (min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))])
        found.append((match[0], boxes))
    return found


def _picture(path: Path, number: int, sentences: list[str]) -> tuple[str, list[list[float]]]:
    """A page as a PNG, and the boxes to mark on it."""
    with _pdfium:
        pdf = pypdfium2.PdfDocument(path)
        try:
            page = pdf[number - 1]
            bitmap = page.render(scale=min(LONG_SIDE / max(page.get_size()), MAX_SCALE))
            out = io.BytesIO()
            bitmap.to_pil().convert("RGB").save(out, "PNG")
            boxes = []
            if sentences:
                lines = _lines(page, page.get_textpage())
                boxes = [box for i in passages(sentences, [text for text, _ in lines]) for box in lines[i][1]]
        finally:
            pdf.close()
    return base64.b64encode(out.getvalue()).decode(), boxes


def show(settings: Settings, conn: store.Store, path: str, number: int, record: dict | None = None) -> dict:
    """One page of a document, or a Word file whole. conn holds only what the reader may use.

    record is the question whose answer cited it, if the reader may see that. Raises Unknown.
    """
    doc = next((doc for doc in store.list_documents(conn) if doc["path"] == path), None)
    if doc is None:
        raise Unknown("There is no such document, or you may not open it. It may have been deleted or renamed.")
    pages = {row["page"]: row["content"] for row in store.iter_pages(conn, doc["doc_id"])}
    if number not in pages:
        number = min(pages, default=1)
    text = pages.get(number, "")
    suffix = Path(path).suffix.lower()
    sentences = claims(record or {}, path, number)
    lines = text.split("\n")
    shown = {
        "title": doc["title"] or Path(path).stem, "name": path.rpartition("/")[2], "address": doc.get("address"),
        "kind": "text", "page": number, "pages": max(pages, default=1), "place": place(path, number, text),
        "text": text, "marks": [lines[i] for i in passages(sentences, lines)], "boxes": [],
    }
    if suffix not in (".pdf", ".docx"):
        return shown
    try:
        file = local(file_of(settings, path))
        if suffix == ".pdf":
            image, boxes = _picture(file, number, sentences)
            shown |= {"image": image, "boxes": boxes, "kind": "pdf"}
        elif file.stat().st_size <= MAX_WORD:
            shown |= {"file": base64.b64encode(file.read_bytes()).decode(), "kind": "word"}
        else:
            shown["note"] = "This file is too large to draw, so here is the text that the monkey read."
    # A file that was moved, damaged or cannot be fetched still has the text that was read from it.
    except Exception as exc:
        print(f"  cannot open {path}: {type(exc).__name__}: {exc}", flush=True)
        shown["note"] = "The file cannot be opened right now, so here is the text that the monkey read."
    return shown


def base_of(request, public_url: str = "") -> str:
    """Where the person who asks opens this agent's pages. The request has passed Guard."""
    return request.headers.get(PAGE_HEADER) or public_url or str(request.base_url).rstrip("/")
