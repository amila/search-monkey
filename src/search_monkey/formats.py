"""Files without pages to text: plain text, Markdown and web pages. office.py reads those of Word and PowerPoint.

Answers cite a page, so a file without any is divided into parts of about a page, at its headings where it has some. The first
line of a part says which headings it is under. That is what people see in a citation, and it helps both kinds of search.
"""

import codecs
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

MIN_PART = 1000  # characters; a section shorter than this shares its part with the next
MAX_PART = 4000
MAX_HEADING = 100
MAX_TEXT = 50 * 1024**2  # bytes; an agent has 1 GB of memory
GAP = "  |  "  # between the cells of a row. chunks.py takes two spaces inside a line for a table


class NoText(ValueError):
    pass


@dataclass(frozen=True)
class Block:
    """A paragraph, a heading or a row of a table."""

    text: str
    level: int = 0  # of a heading, from 1
    row_of: str = ""  # for a row: the first row of its table, which is repeated where a part ends inside the table


def parts(blocks: Iterable[Block]) -> list[str]:
    """Raises NoText if there is nothing to read."""
    found: list[str] = []
    above: list[tuple[int, str]] = []  # the headings that the present place is under
    title, names, body, size, table = "", [], [], 0, ""  # table: the row_of of the last block

    def begin(continued: bool = False) -> None:
        nonlocal title, names, body, size, table
        title = " > ".join(name for _, name in above) + (" (continued)" if continued and above else "")
        names, body, size, table = [], [], 0, ""

    def end() -> None:
        if body:
            first = _short(", ".join([title, *names]), 2 * MAX_HEADING) if title else ""
            found.append(f"{first}\n\n{''.join(body)}".strip())

    begin()
    for block in blocks:
        text = block.text.strip("\n").rstrip()
        if not text.strip():
            continue
        if block.level:
            name = _short(text, MAX_HEADING)
            ended = []
            while above and above[-1][0] >= block.level:
                ended.insert(0, above.pop()[1])
            above.append((block.level, name))
            if not body:
                begin()
                if ended:  # with nothing below it, but people may look for it
                    body = [" > ".join(ended)]
                continue
            if size >= MIN_PART:
                end()
                begin()
                continue
            if title:
                names.append(name)
        for piece in _pieces(text):
            if body and size + len(piece) > MAX_PART:
                end()
                begin(continued=True)
                if block.row_of and block.row_of != piece:
                    head = block.row_of[: MAX_PART // 4]
                    body, size, table = [head], len(head), block.row_of
            body.append(("" if not body else "\n" if block.row_of and block.row_of == table else "\n\n") + piece)
            size += len(piece)
            table = block.row_of
    if not body and title:  # a last heading, or nothing but headings
        body = [title]
        title = ""
    end()
    if not found:
        raise NoText("There is no text in this file")
    return found


def _short(text: str, most: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= most else f"{text[: most - 1].rstrip()}…"


def _pieces(text: str) -> Iterator[str]:
    """A paragraph longer than a part, cut after a line, a sentence or a word, whichever comes last."""
    while len(text) > MAX_PART:
        start = text[:MAX_PART]
        at = max(start.rfind("\n"), start.rfind(". ") + 1)
        if at < MAX_PART // 2:
            at = start.rfind(" ")
        if at < MAX_PART // 2:
            at = MAX_PART
        yield text[:at].rstrip()
        text = text[at:].lstrip()
    if text:
        yield text


def rows(table: list[list[str]]) -> Iterator[Block]:
    """One block for each row. Columns that are empty all the way down only space out a page."""
    width = max(map(len, table), default=0)
    table = [[" ".join(cell.split()) for cell in row] + [""] * (width - len(row)) for row in table]
    used = [n for n in range(width) if any(row[n] for row in table)]
    lines = [GAP.join(row[n] for n in used).rstrip() for row in table if any(row)]
    for line in lines:
        yield Block(line, row_of=lines[0])


# --- plain text and Markdown


def decoded(path: Path) -> str:
    if path.stat().st_size > MAX_TEXT:
        raise ValueError(f"The file has more than {MAX_TEXT // 1024**2} MB of text. Divide it into smaller ones")
    data = path.read_bytes()
    for mark, name in ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16")):
        if data.startswith(mark):
            return _lines(data.decode(name, "replace"))
    try:
        return _lines(data.decode())
    except UnicodeDecodeError:
        pass
    # Only now what a web page says of itself: it is often wrong, and hardly any other text is valid UTF-8.
    said = re.search(rb"""<meta[^>]{0,200}charset=["']?([\w-]{1,40})""", data[:4096], re.I)
    try:
        return _lines(data.decode(said[1].decode() if said else "cp1252", "replace"))
    except LookupError:
        return _lines(data.decode("cp1252", "replace"))


def _lines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\0", "").replace("\ufeff", "").replace("\xa0", " ")


def _paragraphs(text: str) -> Iterator[Block]:
    for paragraph in re.split(r"\n[ \t]*\n", text):
        yield Block(paragraph)


def read_text(path: Path) -> list[str]:
    return parts(_paragraphs(decoded(path)))


def read_markdown(path: Path) -> list[str]:
    return parts(_markdown(decoded(path)))


def _markdown(text: str) -> Iterator[Block]:
    lines = text.split("\n")
    held: list[str] = []
    fence = ""

    def paragraph() -> Iterator[Block]:
        said = [line for line in held if line.strip()]
        if len(said) > 1 and all(line.lstrip().startswith("|") for line in said):
            for line in said:
                yield Block(line, row_of=said[0])
        elif said:
            yield Block("\n".join(held))
        held.clear()

    start = 0
    if lines[0].strip() == "---":  # what some tools write at the top about the file
        end = next((n for n, line in enumerate(lines[1:200], 1) if line.strip() == "---"), 0)
        if end:
            yield Block("\n".join(lines[1:end]))
            start = end + 1
    for line in lines[start:]:
        mark = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if fence:
            held.append(line)
            if mark and mark[1].startswith(fence):
                fence = ""
        elif mark:
            fence = mark[1]
            held.append(line)
        elif found := re.match(r" {0,3}(#{1,6})[ \t]+(.*)", line):
            yield from paragraph()
            yield Block(_plain(re.sub(r"[ \t]#+[ \t]*$", "", found[2])), level=len(found[1]))
        elif len(held) == 1 and re.fullmatch(r" {0,3}(=+|-{2,})[ \t]*", line) and not held[0].lstrip().startswith(("|", "-", ">")):
            yield Block(_plain(held.pop()), level=1 if "=" in line else 2)
        elif line.strip():
            held.append(line)
        else:
            yield from paragraph()
    yield from paragraph()


def _plain(heading: str) -> str:
    return re.sub(r"[*`]", "", re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)).strip()


# --- web pages

VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
SKIPPED = frozenset("script style noscript template svg math iframe object button select textarea head title".split())
AROUND = frozenset(("nav", "footer"))  # the same on every page of a site
HEADINGS = {f"h{n}": n for n in range(1, 7)}
BLOCKS = frozenset(
    "address article aside blockquote body dd details dialog div dl dt fieldset figcaption figure footer form header hr html "
    "legend li main nav ol p pre section summary table ul".split()) | set(HEADINGS)
# What a tag ends if it was left open, and where that stops. Browsers do the same.
ENDS = {
    "li": ({"li"}, {"ul", "ol"}), "dt": ({"dt", "dd"}, {"dl"}), "dd": ({"dt", "dd"}, {"dl"}),
    "td": ({"td", "th"}, {"tr", "table"}), "th": ({"td", "th"}, {"tr", "table"}), "tr": ({"tr"}, {"table"}),
    "tbody": ({"tr", "thead", "tbody"}, {"table"}), "tfoot": ({"tr", "thead", "tbody"}, {"table"}),
}
MAX_DEPTH = 200


class _Node:
    __slots__ = ("tag", "attrs", "inside")

    def __init__(self, tag: str, attrs: dict | None = None):
        self.tag, self.attrs, self.inside = tag, attrs, []

    def all(self) -> Iterator["_Node"]:
        for one in self.inside:
            if isinstance(one, _Node):
                yield one
                yield from one.all()


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("")
        self._open = [self.root]

    def _close(self, tags: set[str], stop: set[str]) -> None:
        for at in range(len(self._open) - 1, 0, -1):
            if self._open[at].tag in tags:
                del self._open[at:]
                return
            if self._open[at].tag in stop:
                return

    def handle_starttag(self, tag, attrs):
        if tag in ENDS:
            self._close(*ENDS[tag])
        elif tag in BLOCKS:
            self._close({"p"}, BLOCKS - {"p"} | {"td", "th"})
        node = _Node(tag, {k: v or "" for k, v in attrs if k in ("role", "colspan", "rowspan")} or None)
        self._open[-1].inside.append(node)
        if tag not in VOID and len(self._open) < MAX_DEPTH:
            self._open.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in ("svg", "math") and self._open[-1].tag == tag:  # only there does the slash end it
            self._open.pop()

    def handle_endtag(self, tag):
        self._close({tag}, {"table"} if tag != "table" and tag not in BLOCKS else set())

    def handle_data(self, data):
        self._open[-1].inside.append(data)


def read_html(path: Path) -> list[str]:
    tree = _Tree()
    tree.feed(decoded(path))
    tree.close()
    root = tree.root
    nodes = list(root.all())
    title = next((_said(node) for node in nodes if node.tag == "title"), "")
    main = next((n for n in nodes if n.tag == "main" or (n.attrs or {}).get("role") == "main"), None)
    blocks: list[Block] = []
    # Menus would be found in every search, so they count only if there is nothing else.
    for place, skipped in ((main, SKIPPED | {"nav"}), (root, SKIPPED | AROUND), (root, SKIPPED)):
        blocks = [block for block in _Walk(skipped).blocks(place) if block.text.strip()] if place else []
        if any(not block.level for block in blocks):
            break
    if title.strip() and not any(block.level == 1 for block in blocks):
        blocks.insert(0, Block(title, level=1))
    return parts(blocks)


def _said(node: _Node) -> str:
    return "".join(one if isinstance(one, str) else _said(one) for one in node.inside)


class _Walk:
    def __init__(self, skipped: frozenset[str]):
        self._skipped = skipped
        self._found: list[Block] = []
        self._line: list[str] = []

    def blocks(self, node: _Node) -> list[Block]:
        self._inside(node)
        self._flush()
        return self._found

    def _flush(self, level: int = 0) -> None:
        lines = (" ".join(line.split()) for line in "".join(self._line).split("\n"))
        text = "\n".join(line for line in lines if line)
        if text == "-":  # of a list, with its text in a paragraph of its own
            return
        self._line = []
        if text:
            self._found.append(Block(text.replace("\n", " ") if level else text, level))

    def _inside(self, node: _Node) -> None:
        for one in node.inside:
            if isinstance(one, str):
                self._line.append(re.sub(r"\s+", " ", one))
                continue
            tag = one.tag
            if tag in self._skipped:
                continue
            if tag == "br":
                self._line.append("\n")
            elif tag == "pre":
                self._flush()
                self._found.append(Block(_said(one)))
            elif tag == "table" and not self._is_layout(one):
                self._flush()
                self._found += rows(self._cells(one))
            elif tag in BLOCKS or tag in ("tr", "td", "th", "caption"):
                self._flush()
                if tag == "li":
                    self._line.append("- ")
                self._inside(one)
                if tag == "li" and "".join(self._line).strip() == "-":
                    self._line = []
                self._flush(HEADINGS.get(tag, 0))
            else:
                self._inside(one)

    @staticmethod
    def _is_layout(table: _Node) -> bool:
        """Whether it only arranges the page, as on older sites."""
        return any(node.tag == "table" or node.tag in HEADINGS for node in table.all())

    def _cells(self, table: _Node) -> list[list[str]]:
        found: list[list[str]] = []
        taken: dict[int, int] = {}  # columns that a cell further up reaches into, and for how many rows
        captions = [" ".join(_said(one).split()) for one in table.all() if one.tag == "caption"]
        for row in (one for one in table.all() if one.tag == "tr"):
            cells: list[str] = []
            below: dict[int, int] = {}
            for cell in (one for one in row.inside if isinstance(one, _Node) and one.tag in ("td", "th")):
                while taken.get(len(cells)):
                    cells.append("")
                wide, high = (_number((cell.attrs or {}).get(name, "")) for name in ("colspan", "rowspan"))
                for column in range(len(cells), len(cells) + wide):
                    below[column] = high
                cells += [" ".join(b.text for b in _Walk(self._skipped).blocks(cell)), *[""] * (wide - 1)]
            taken = {c: n - 1 for c, n in taken.items() if n > 1} | {c: n - 1 for c, n in below.items() if n > 1}
            found.append(cells)
        self._found += [Block(caption) for caption in captions if caption]
        return found


def _number(text: str) -> int:
    return min(max(int(text), 1), 100) if text.isascii() and text.isdigit() and len(text) < 6 else 1


# What a connector writes at the top of a page that it saves, and what browsers write.
SAVED_FROM = re.compile(r"<!--\s*(?:search-monkey-source:|saved from url=\(\d+\))\s*(\S{1,2000})\s*-->")


def web_address(path: Path) -> str | None:
    """Where a saved web page is from. Not what the page says of itself, which could be any address."""
    if path.suffix.lower() not in (".html", ".htm"):
        return None
    with path.open("rb") as file:
        start = file.read(4096).decode("utf-8", "replace").lstrip("\ufeff \r\n\t")
    # Only comments before the page itself count, since its own could hold anything.
    head = re.match(r"(?:\s*(?:<!--.*?-->|<!doctype[^>]*>))*", start, re.S | re.I)[0]
    found = SAVED_FROM.search(head)
    if not found:
        return None
    address = found[1]
    try:
        split = urlsplit(address)
        good = split.scheme in ("http", "https") and split.hostname and "@" not in split.netloc
    except ValueError:
        return None
    return address if good and address.isprintable() and not re.search(r"""[<>"'\[\]]""", address) else None
