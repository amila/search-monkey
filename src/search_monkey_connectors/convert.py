"""Turns documents into Markdown, also scanned ones. Runs in a container of its own, without a network, after the documents were collected.

It reads job/convert.json, which lists the documents in out/, and writes made/NUMBER for each, and made/result.json as it goes. If a document
takes the container down with it, the next container leaves that one out. Docling does the work. Nothing outside this file knows that.
"""

import json
import re
import sys
import time
from pathlib import Path

CONVERTED = {".pdf": "page", ".docx": "", ".pptx": "slide", ".html": "", ".htm": ""}  # and what its pages are called; others are text already
SECONDS = 6 * 3600  # what is left then, the next run does
FILE_SECONDS = 1800
MODELS = Path("/models")
SOURCE = re.compile(r"\A(?:<!--[^\n]*?-->\n)+")  # what collect.py wrote in front of a web page


def write_json(path: Path, data: dict) -> None:
    new = path.with_suffix(".new")
    new.write_text(json.dumps(data), encoding="utf-8")
    new.replace(path)


def with_pages(pages: list[str], word: str) -> str:
    """One text, in which the reader of Markdown finds the pages again."""
    return "\n\n".join(f"<!-- search-monkey-{word}: {number} -->\n\n{text.strip()}".strip() for number, text in enumerate(pages, 1))


def source_of(address: str) -> str:
    return f"<!-- search-monkey-source: {re.sub('--+', lambda run: '%2D' * len(run[0]), address)} -->\n\n"


def run(root: Path, read, clock=time.monotonic) -> None:
    """read(path, suffix) gives the pages of a document, or one text if it has none."""
    began, made = clock(), root / "made"
    job = json.loads((root / "job" / "convert.json").read_text(encoding="utf-8"))["files"]
    try:
        before = json.loads((made / "result.json").read_text(encoding="utf-8"))
        done, failed = before["done"], before["failed"]
        if before["now"]:
            failed[before["now"]] = "It could not be converted to Markdown. It may be too large"
    except (OSError, ValueError, KeyError):
        done, failed = [], {}

    def tell(now: str = "", over: bool = False) -> None:
        write_json(made / "result.json", {"done": done, "failed": failed, "now": now, "over": over})

    for one in job:
        file, suffix = one["file"], one["suffix"]
        if file in failed or file in done:
            continue
        if clock() - began > SECONDS:
            break
        tell(file)
        link = made / f"part{suffix}"  # a reader goes by the ending
        try:
            link.unlink(missing_ok=True)  # from a container that was cut short
            link.symlink_to(root / "out" / file)
            pages = read(link, suffix)
            text = with_pages(pages, CONVERTED[suffix]) if CONVERTED[suffix] else "\n\n".join(pages).strip()
            if not any(page.strip() for page in pages):
                raise ValueError("no text")
            (made / file).write_text(source_of(one["address"]) + text + "\n", encoding="utf-8", errors="replace")
            done.append(file)
        except Exception as exc:  # whatever is wrong with one, the others go on
            print(f"{file}: {type(exc).__name__}: {str(exc)[:300]}", file=sys.stderr, flush=True)
            failed[file] = "There is no text in it" if str(exc) == "no text" else "It could not be converted to Markdown. It may be damaged or need a password"
        finally:
            for left in made.glob("part*"):
                left.unlink()
    tell(over=True)


def docling(models: Path = MODELS, threads: int = 2):
    """The reader of run(). It loads its models when the first document needs them."""
    import rapidocr
    from docling.datamodel.base_models import ConversionStatus, InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    seeing = Path(rapidocr.__file__).parent / "models"  # these come inside the package
    options = PdfPipelineOptions(artifacts_path=models, document_timeout=FILE_SECONDS)
    options.accelerator_options.num_threads = threads
    options.ocr_options = RapidOcrOptions(
        det_model_path=str(seeing / "PP-OCRv6_det_small.onnx"), rec_model_path=str(seeing / "PP-OCRv6_rec_small.onnx"),
        cls_model_path=str(seeing / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"))
    converter = DocumentConverter(
        allowed_formats=[InputFormat.PDF, InputFormat.DOCX, InputFormat.PPTX, InputFormat.HTML],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})

    def read(path: Path, suffix: str) -> list[str]:
        if suffix in (".html", ".htm"):
            path = _bare(path)
        found = converter.convert(path)
        if found.status != ConversionStatus.SUCCESS:
            raise ValueError(f"only in part: {found.status}")
        document, how = found.document, {"image_placeholder": "", "compact_tables": True, "escape_underscores": False}
        if not CONVERTED[suffix] or not document.pages:
            return [document.export_to_markdown(**how)]
        return [document.export_to_markdown(page_no=number, **how) if number in document.pages else "" for number in range(1, max(document.pages) + 1)]

    return read


def _bare(path: Path) -> Path:
    """A web page without the lines that collect.py wrote in front."""
    bare = path.with_name("part-bare.html")
    bare.write_text(SOURCE.sub("", path.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
    return bare


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    run(folder, docling())
