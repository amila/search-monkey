"""A document to a list of per-page markdown, using Docling."""

from pathlib import Path

from docling.datamodel.base_models import ConversionStatus, InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption

from .sections import split_sections

FORMATS = [
    InputFormat.PDF,
    InputFormat.DOCX,
    InputFormat.PPTX,
    InputFormat.XLSX,
    InputFormat.HTML,
    InputFormat.MD,
    InputFormat.CSV,
]


class DoclingExtractor:
    """Create once and reuse: the layout models load on the first PDF."""

    def __init__(self, ocr: bool = False):
        options = PdfPipelineOptions(do_ocr=ocr, do_table_structure=True)
        self._converter = DocumentConverter(
            allowed_formats=FORMATS,
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)},
        )

    def __call__(self, path: Path) -> list[str]:
        result = self._converter.convert(path)
        # A partial conversion would silently leave pages out of the index.
        if result.status != ConversionStatus.SUCCESS:
            reasons = "; ".join(error.error_message for error in result.errors)
            raise RuntimeError(f"conversion {result.status.value}: {reasons or 'no detail'}")
        document = result.document

        def markdown(page: int | None = None) -> str:
            # Escaping would turn "R&D" into "R&amp;D", which exact matching would miss.
            return document.export_to_markdown(
                page_no=page, escape_html=False, escape_underscores=False
            ).strip()

        suffix = path.suffix.lower()
        if suffix == ".pdf":
            # page_no is the 1-based position in the file, not the printed number.
            return [markdown(n) for n in range(1, result.input.page_count + 1)]
        if suffix == ".pptx":  # one page per slide
            return [markdown(n) for n in range(1, max(document.pages, default=0) + 1)]
        if suffix == ".xlsx":
            return _sheets(path, [markdown(n) for n in sorted(document.pages)])
        return split_sections(markdown())


def _sheets(path: Path, sheets: list[str]) -> list[str]:
    """Each sheet starts a new part, labelled with its name; long sheets are split."""
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True)
    names = workbook.sheetnames
    workbook.close()
    if len(names) != len(sheets):  # cannot tell which name goes with which sheet
        names = [""] * len(sheets)
    return [
        f"## Sheet: {name}\n\n{part}" if name else part
        for name, sheet in zip(names, sheets)
        for part in split_sections(sheet)
    ]
