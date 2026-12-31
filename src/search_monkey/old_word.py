"""Reads Word files of the older kind, .doc (Word 97 to 2003).

The text lies in pieces, which a table in the file lists. Headings are not told apart from other paragraphs, and headers,
footers and comments are left out. The format is described in Microsoft's [MS-DOC].
"""

import struct
from collections.abc import Iterator
from pathlib import Path

import olefile

from .formats import Block, parts, rows
from .office import read_docx

DAMAGED = "This Word file is damaged and cannot be read. Open it in Word and save it again"
FIELD_BEGIN, FIELD_SEPARATOR, FIELD_END = "\x13", "\x14", "\x15"
CELL, PARAGRAPH = "\x07", "\r"
AS = str.maketrans({"\x0b": "\n", "\x0c": PARAGRAPH, "\x1e": "-", "\x1f": "", "\xa0": " "} | {
    chr(code): "" for code in range(32) if chr(code) not in "\t\n\x07\x0b\x0c\r\x1e\x1f"})


def read_doc(path: Path) -> list[str]:
    with path.open("rb") as file:
        start = file.read(8)
    if start.startswith(b"PK"):  # a newer file under the older name
        return read_docx(path)
    if not olefile.isOleFile(str(path)):
        raise ValueError("This is not a Word file, whatever its name says. Save it as .docx")
    try:
        with olefile.OleFileIO(str(path)) as package:
            word = package.openstream("WordDocument").read()
            text = decode(word, lambda name: package.openstream(name).read())
    except (OSError, struct.error, IndexError) as exc:
        raise ValueError(DAMAGED) from exc
    return parts(blocks(text))


def decode(word: bytes, stream) -> str:
    """The text of the document and its footnotes. word is the main stream, and stream(name) gives another one."""
    mark, version = struct.unpack_from("<HH", word, 0)
    flags = struct.unpack_from("<H", word, 0x0A)[0]
    if mark != 0xA5EC or version < 0xC0:
        raise ValueError("This Word file is from before Word 97. Save it as .docx")
    if flags & 0x0100:
        raise ValueError("This Word file has a password. Save it again without one")
    length, notes = struct.unpack_from("<II", word, 0x4C)
    where, size = struct.unpack_from("<II", word, 0x1A2)
    listed = stream("1Table" if flags & 0x0200 else "0Table")[where:where + size]
    at = 0
    while listed[at] == 1:  # formatting, which comes first
        at += 3 + struct.unpack_from("<H", listed, at + 1)[0]
    if listed[at] != 2:
        raise ValueError(DAMAGED)
    size = struct.unpack_from("<I", listed, at + 1)[0]
    table = listed[at + 5:at + 5 + size]
    count = (len(table) - 4) // 12
    ends = struct.unpack_from(f"<{count + 1}I", table)
    found, wanted = [], length + notes
    for number in range(count):
        chars = min(ends[number + 1], wanted) - ends[number]
        if chars <= 0:
            break
        place = struct.unpack_from("<I", table, 4 * (count + 1) + 8 * number + 2)[0]
        if place & 0x40000000:  # one byte for each character
            begin = (place & 0x3FFFFFFF) // 2
            found.append(word[begin:begin + chars].decode("cp1252", "replace"))
        else:
            found.append(word[place:place + 2 * chars].decode("utf-16-le", "replace"))
    return _without_codes("".join(found)).translate(AS)


def _without_codes(text: str) -> str:
    """A field, such as a link or a page number, is a code and what it shows. Only what it shows is kept."""
    kept, fields = [], []  # for each field that is open: whether its code is still going on
    for char in text:
        if char == FIELD_BEGIN:
            fields.append(True)
        elif char == FIELD_SEPARATOR and fields:
            fields[-1] = False
        elif char == FIELD_END and fields:
            fields.pop()
        elif not any(fields):
            kept.append(char)
    return "".join(kept)


def blocks(text: str) -> Iterator[Block]:
    """A cell ends with a mark, and a row with one more."""
    table, row, held = [], [], ""
    for char in text:
        if char == CELL:
            if held or not row:
                row.append(held)
            else:
                table.append(row)
                row = []
            held = ""
        elif char == PARAGRAPH:
            if not row and (table or held):
                yield from rows(table)
                table = []
                yield Block(held)
                held = ""
            else:
                held += " "  # another paragraph of a cell
        else:
            held += char
    yield from rows(table + ([row] if row else []))
    yield Block(held)
