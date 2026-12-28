"""Word documents and PowerPoint presentations to text. Both are a zip of XML files, so this needs no other package.

Names are compared without their namespace, because there are two sets of those for the same elements.
"""

import io
import posixpath
import re
import zipfile
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from xml.etree import ElementTree
from xml.etree.ElementTree import Element

from .formats import Block, NoText, parts, rows

MAX_XML = 64 * 1024**2  # bytes unpacked, of one file inside: a small zip can hold a great deal
MAX_TOTAL = 256 * 1024**2


def _name(element: Element) -> str:
    return element.tag.rpartition("}")[2] if isinstance(element.tag, str) else ""


def _get(element: Element | None, name: str, default: str = "") -> str:
    """An attribute."""
    if element is not None:
        for key, value in element.attrib.items():
            if key.rpartition("}")[2] == name:
                return value
    return default


def _child(element: Element | None, *names: str) -> Element | None:
    for name in names:
        element = next((one for one in element if _name(one) == name), None) if element is not None else None
    return element


def _is_on(element: Element | None) -> bool:
    return element is not None and _get(element, "val", "1") not in ("0", "false", "off")


class _Package:
    def __init__(self, path: Path):
        try:
            self._zip = zipfile.ZipFile(path)
        except zipfile.BadZipFile as exc:
            raise ValueError("The file is damaged, has a password, or is of an older kind. Save it again without a "
                             "password, as .docx or .pptx") from exc
        self._left = MAX_TOTAL

    def close(self) -> None:
        self._zip.close()

    def bytes(self, name: str) -> bytes | None:
        try:
            about = self._zip.getinfo(name)
        except KeyError:
            return None
        self._left -= about.file_size
        if about.file_size > MAX_XML or self._left < 0:
            raise ValueError("The file has too much text. Divide it into smaller ones")
        data = self._zip.read(about)
        if b"<!DOCTYPE" in data:  # never in these files, and it can make a small one endless
            raise ValueError("The file is damaged")
        return data

    def xml(self, name: str | None) -> Element | None:
        data = self.bytes(name) if name else None
        return None if data is None else ElementTree.fromstring(data)

    def related(self, name: str = "") -> list[tuple[str, str, str]]:
        """id, kind and name of the files that one refers to."""
        folder, _, file = name.rpartition("/")
        found = self.xml(posixpath.join(folder, "_rels", f"{file}.rels"))
        return [] if found is None else [
            (_get(one, "Id"), _get(one, "Type").rpartition("/")[2],
             posixpath.normpath(posixpath.join("/", folder, _get(one, "Target"))).lstrip("/"))
            for one in found if _get(one, "TargetMode") != "External"
        ]

    def first(self, kind: str, name: str = "") -> str | None:
        return next((target for _, found, target in self.related(name) if found == kind), None)

    def main(self) -> str:
        if (name := self.first("officeDocument")) is None:
            raise ValueError("The file is damaged")
        return name


# --- Word


def read_docx(path: Path) -> list[str]:
    package = _Package(path)
    try:
        return parts(_Word(package).blocks())
    finally:
        package.close()


# Removed text that is still in the file, and a second copy of the same for older versions.
LEFT_OUT = {"del", "moveFrom", "Fallback", "instrText", "delText", "pPr", "rPr"}


class _Word:
    def __init__(self, package: _Package):
        self._package = package
        self._main = package.main()
        lists = package.xml(package.first("numbering", self._main))
        self._lists = _Lists(lists)
        # The level of a heading's list is often said only in the list.
        self._linked = {
            _get(_child(level, "pStyle"), "val"): _get(level, "ilvl")
            for level in (lists.iter() if lists is not None else ()) if _name(level) == "lvl"
        }
        self._levels, self._style_lists = self._styles()
        self._notes = {
            f"{kind}:{_get(note, 'id')}": " ".join(self._text(note).split())
            for kind in ("footnote", "endnote")
            if (found := package.xml(package.first(f"{kind}s", self._main))) is not None
            for note in found
        }
        self._noted: list[str] = []  # those of the present paragraph
        self._count = 0

    def _styles(self) -> tuple[dict[str, int], dict[str, tuple[str, str]]]:
        """The heading level of each style, below the title's, and its list with the level there. A style can take them from another."""
        found = self._package.xml(self._package.first("styles", self._main))
        styles = {_get(one, "styleId"): one for one in (found if found is not None else ()) if _name(one) == "style"}
        levels, lists = {}, {}
        for key in styles:
            at, seen = key, set()
            number, depth = "", ""
            while at in styles and at not in seen:
                seen.add(at)
                style, about = styles[at], _child(styles[at], "pPr")
                called = re.fullmatch(r"heading ([1-9])", _get(_child(style, "name"), "val").lower())
                outline = _get(_child(about, "outlineLvl"), "val")
                if key not in levels:
                    if called:
                        levels[key] = int(called[1]) + 1
                    elif _get(_child(style, "name"), "val").lower() == "title":
                        levels[key] = 1
                    elif outline.isdigit():
                        levels[key] = int(outline) + 2 if int(outline) < 9 else 0
                number = number or _get(_child(about, "numPr", "numId"), "val")
                depth = depth or _get(_child(about, "numPr", "ilvl"), "val")
                at = _get(_child(style, "basedOn"), "val")
            if number:
                lists[key] = number, depth or self._linked.get(key, "0")
        return levels, lists

    def blocks(self) -> Iterator[Block]:
        data = self._package.bytes(self._main)
        if data is None:
            raise ValueError("The file is damaged")
        # Piece by piece, because the whole tree of a long document takes many times its size in memory.
        open_: list[Element] = []
        for event, element in ElementTree.iterparse(io.BytesIO(data), events=("start", "end")):
            if event == "start":
                open_.append(element)
                continue
            open_.pop()
            if open_ and _name(open_[-1]) == "body":
                yield from self._block(element)
                open_[-1].clear()

    def _block(self, element: Element) -> Iterator[Block]:
        kind = _name(element)
        if kind == "p":
            yield from self._paragraph(element)
        elif kind == "tbl":
            yield from rows([list(self._row(row)) for row in self._within(element, "tr")])
            yield from self._notes_here()
        elif kind in ("sdt", "sdtContent", "customXml", "ins", "moveTo", "smartTag"):
            for one in element:
                yield from self._block(one)

    def _within(self, element: Element, kind: str) -> Iterator[Element]:
        for one in element:
            if _name(one) == kind:
                yield one
            elif _name(one) in ("sdt", "sdtContent", "customXml", "ins"):
                yield from self._within(one, kind)

    def _row(self, row: Element) -> Iterator[str]:
        for cell in self._within(row, "tc"):
            yield self._text(cell)
            wide = _get(_child(cell, "tcPr", "gridSpan"), "val", "1")
            yield from [""] * (min(int(wide), 100) - 1 if wide.isdigit() else 0)

    def _paragraph(self, element: Element) -> Iterator[Block]:
        about = _child(element, "pPr")
        style = _get(_child(about, "pStyle"), "val")
        outline = _get(_child(about, "outlineLvl"), "val")
        level = int(outline) + 2 if outline.isdigit() and int(outline) < 9 else self._levels.get(style, 0)
        text = self._text(element).strip()
        number, depth = self._style_lists.get(style, ("", ""))
        number = _get(_child(about, "numPr", "numId"), "val") or number
        depth = _get(_child(about, "numPr", "ilvl"), "val") or depth or "0"
        if text:  # Word counts only those that have some
            mark = self._lists.next(number, depth)
            text = f"{mark} {text}" if mark and not (level and mark == "-") else text
            yield Block(" ".join(text.split()) if level else text, level)
        yield from self._notes_here()

    def _notes_here(self) -> Iterator[Block]:
        for note in self._noted:
            yield Block(note)
        self._noted = []

    def _text(self, element: Element) -> str:
        said: list[str] = []
        self._collect(element, said)
        return "".join(said)

    def _collect(self, element: Element, said: list[str]) -> None:
        for one in element:
            kind = _name(one)
            if kind in LEFT_OUT:
                continue
            if kind == "t":
                said.append(one.text or "")
            elif kind == "tab":
                said.append("  ")
            elif kind in ("br", "cr"):
                said.append("\n")
            elif kind == "noBreakHyphen":
                said.append("-")
            elif kind in ("footnoteReference", "endnoteReference"):
                key = f"{kind.removesuffix('Reference')}:{_get(one, 'id')}"
                if note := self._notes.get(key):
                    self._count += 1
                    said.append(f" (note {self._count})")
                    self._noted.append(f"Note {self._count}: {note}")
            else:
                self._collect(one, said)
                if kind in ("p", "tr"):  # in a cell, or a box beside the text
                    said.append("\n")
                elif kind == "tc":
                    said.append("  ")


class _Lists:
    """The numbers of lists and headings, such as 4.2 and (a). Word stores only how to count them, and people ask for them."""

    def __init__(self, found: Element | None):
        found = found if found is not None else Element("none")
        kinds = {_get(one, "abstractNumId"): self._read(one) for one in found if _name(one) == "abstractNum"}
        self._kinds: dict[str, tuple[str, dict]] = {}
        for one in found:
            if _name(one) != "num":
                continue
            kind = _get(_child(one, "abstractNumId"), "val")
            levels = dict(kinds.get(kind, {}))
            key = kind
            for change in one:
                if _name(change) != "lvlOverride":
                    continue
                key = f"{kind}/{_get(one, 'numId')}"  # counts by itself
                depth = _get(change, "ilvl")
                if (other := _child(change, "lvl")) is not None:
                    levels[depth] = self._level(other)
                if depth in levels and (first := _get(_child(change, "startOverride"), "val")).isdigit():
                    levels[depth] = (*levels[depth][:2], int(first), levels[depth][3])
            self._kinds[_get(one, "numId")] = key, levels
        self._counts: dict[str, dict[int, int]] = defaultdict(dict)

    def _read(self, kind: Element) -> dict:
        return {_get(one, "ilvl"): self._level(one) for one in kind if _name(one) == "lvl"}

    @staticmethod
    def _level(level: Element) -> tuple[str, str, int, bool]:
        """How it is written, its text, its first number, and whether the levels above are written as plain numbers."""
        first = _get(_child(level, "start"), "val", "0")
        return (_get(_child(level, "numFmt"), "val", "decimal"), _get(_child(level, "lvlText"), "val"),
                int(first) if first.isdigit() else 0, _is_on(_child(level, "isLgl")))

    def next(self, number: str, depth: str) -> str:
        key, levels = self._kinds.get(number, ("", {}))
        if depth not in levels:
            return ""
        written, text, first, plain = levels[depth]
        at = int(depth)
        counts = self._counts[key]
        counts[at] = counts[at] + 1 if at in counts else first
        for deeper in [one for one in counts if one > at]:
            del counts[deeper]
        if written == "bullet":
            return "-"
        if written == "none":
            return ""

        def put(match: re.Match) -> str:
            other = int(match[1]) - 1
            how, _, start, _ = levels.get(str(other), ("decimal", "", 1, False))
            return _written(counts.get(other, start), "decimal" if plain else how)

        return re.sub(r"%([1-9])", put, text).strip()


def _written(number: int, how: str) -> str:
    if how in ("lowerLetter", "upperLetter") and number > 0:
        letter = chr(ord("a") + (number - 1) % 26) * min((number - 1) // 26 + 1, 10)
        return letter.upper() if how == "upperLetter" else letter
    if how in ("lowerRoman", "upperRoman") and 0 < number < 4000:
        said = ""
        for value, sign in zip((1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1),
                               "m cm d cd c xc l xl x ix v iv i".split()):
            said += sign * (number // value)
            number %= value
        return said.upper() if how == "upperRoman" else said
    return f"{number:02}" if how == "decimalZero" else "" if how == "none" else str(number)


# --- PowerPoint


def read_pptx(path: Path) -> list[str]:
    """One text for each slide, by its place in the file, with the speaker's notes."""
    package = _Package(path)
    try:
        main = package.main()
        listed = _child(package.xml(main), "sldIdLst")
        # The entry has an id of its own too, so the one that names a file is told by its value.
        files = {key: target for key, kind, target in package.related(main) if kind == "slide"}
        slides = [
            _slide(package, files[value])
            for one in (listed if listed is not None else ())
            for key, value in one.attrib.items() if key.endswith("}id") and value in files
        ]
    finally:
        package.close()
    if not any(slides):
        raise NoText("There is no text in this file")
    return slides


def _slide(package: _Package, name: str) -> str:
    said = list(_shapes(package.xml(name)))
    for _, kind, target in package.related(name):
        if kind == "diagramData":  # the text of a SmartArt drawing
            said += _paragraphs(package.xml(target))
        elif kind == "notesSlide":
            notes = list(_shapes(package.xml(target), only="body"))
            said += [f"Speaker notes:\n{chr(10).join(notes)}"] if notes else []
    return "\n\n".join(said)


def _shapes(element: Element | None, only: str = "") -> Iterator[str]:
    for one in element if element is not None else ():
        kind = _name(one)
        if kind == "sp":
            holds = next((_get(found, "type", "body") for found in one.iter() if _name(found) == "ph"), "")
            if holds in ("sldNum", "dt", "ftr", "hdr") or only and holds != only:
                continue
            if text := "\n".join(_paragraphs(_child(one, "txBody"))):
                yield text
        elif kind == "tbl":
            table = [[" ".join(_paragraphs(cell)) for cell in row if _name(cell) == "tc"] for row in one if _name(row) == "tr"]
            if text := "\n".join(block.text for block in rows(table)):
                yield text
        elif kind != "Fallback":
            yield from _shapes(one, only)


def _paragraphs(element: Element | None) -> Iterator[str]:
    for one in element.iter() if element is not None else ():
        if _name(one) == "p":
            text = "".join(
                "\n" if _name(run) == "br" else run.text or "" for run in one.iter() if _name(run) in ("t", "br"))
            if text.strip():
                yield text.strip()
