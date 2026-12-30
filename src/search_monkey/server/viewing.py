"""Shows a cited document to someone who may use it, without handing out the file where that can be helped.

A PDF is drawn here, one page at a time, as a picture. A Word file is sent to the reader's browser, which
draws it, so whoever may read it could also save it. Of everything else, and of a file that cannot be
opened now, only the text that the agent read is shown.
"""

import base64
import io
import threading
from pathlib import Path
from urllib.parse import urlencode

import pypdfium2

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


def link(base: str, citation: dict) -> str | None:
    """The address of the cited page, for someone to click. base is where the agent's pages are."""
    if not citation.get("path"):
        return None
    return f"{base.rstrip('/')}/view?{urlencode({'path': citation['path'], 'page': citation['page']})}"


def _picture(path: Path, number: int) -> str:
    with _pdfium:
        pdf = pypdfium2.PdfDocument(path)
        try:
            page = pdf[number - 1]
            bitmap = page.render(scale=min(LONG_SIDE / max(page.get_size()), MAX_SCALE))
            out = io.BytesIO()
            bitmap.to_pil().convert("RGB").save(out, "PNG")
        finally:
            pdf.close()
    return base64.b64encode(out.getvalue()).decode()


def show(settings: Settings, conn: store.Store, path: str, number: int) -> dict:
    """One page of a document, or a Word file whole. conn holds only what the reader may use.

    Raises Unknown.
    """
    doc = next((doc for doc in store.list_documents(conn) if doc["path"] == path), None)
    if doc is None:
        raise Unknown("There is no such document, or you may not open it. It may have been deleted or renamed.")
    pages = {row["page"]: row["content"] for row in store.iter_pages(conn, doc["doc_id"])}
    if number not in pages:
        number = min(pages, default=1)
    text = pages.get(number, "")
    suffix = Path(path).suffix.lower()
    shown = {
        "title": doc["title"] or Path(path).stem, "name": path.rpartition("/")[2], "address": doc.get("address"),
        "kind": "text", "page": number, "pages": max(pages, default=1), "place": place(path, number, text),
        "text": text,
    }
    if suffix not in (".pdf", ".docx"):
        return shown
    try:
        file = local(file_of(settings, path))
        if suffix == ".pdf":
            shown |= {"image": _picture(file, number), "kind": "pdf"}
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
