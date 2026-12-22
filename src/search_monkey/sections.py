"""Split text that has no pages into page-sized parts, so citations stay specific."""

import re

SECTION_CHARS = 3000

_TABLE_RULE = re.compile(r"^\|[\s:|-]+\|$")


def split_sections(markdown: str, size: int = SECTION_CHARS) -> list[str]:
    """Break at blank lines, preferring headings. A long table repeats its header."""
    parts: list[str] = []
    current = ""
    for block in (b.strip() for b in re.split(r"\n\s*\n", markdown)):
        if not block:
            continue
        for piece in _fit(block, size):
            new_topic = piece.startswith("#") and len(current) >= size // 2
            if current and (new_topic or len(current) + len(piece) + 2 > size):
                parts.append(current)
                current = ""
            current = f"{current}\n\n{piece}" if current else piece
    if current:
        parts.append(current)
    return parts


def _fit(block: str, size: int) -> list[str]:
    """Cut an oversized block between lines, or inside a line that is itself too long."""
    if len(block) <= size:
        return [block]
    lines = block.split("\n")
    header: list[str] = []
    if len(lines) > 2 and lines[0].startswith("|") and _TABLE_RULE.match(lines[1]):
        header, lines = lines[:2], lines[2:]
    pieces: list[str] = []
    rows: list[str] = []
    for line in lines:
        for start in range(0, len(line), size):
            chunk = line[start : start + size]
            if rows and len("\n".join([*header, *rows, chunk])) > size:
                pieces.append("\n".join([*header, *rows]))
                rows = []
            rows.append(chunk)
    if rows:
        pieces.append("\n".join([*header, *rows]))
    return pieces
