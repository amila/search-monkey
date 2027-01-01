"""How pages are cut into the pieces that search by meaning compares with a question.

Three ways suit most documents: passages, whole sentences and whole pages. A recipe is a way of its own for one set of
documents, which server/designer.py can work out. A recipe is only data, so that a model can propose one: it cannot
hold code, nor a pattern that takes forever.
"""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path

PIECE_CHARS = 1200  # about a third of a full page
OVERLAP_CHARS = 200
PAGE_TOKENS = 1800  # the most in one piece; small models read 2,048 tokens and leave out the rest unasked
CUTS = {  # part of what the vectors are kept by, so give a way of cutting another name when it changes
    "passages": f"{PIECE_CHARS}-{OVERLAP_CHARS}", "sentences": f"sentences-{PIECE_CHARS}", "pages": f"pages-{PAGE_TOKENS}",
    "custom": "custom-1",
}
DESIGN = "chunking.json"  # in the workspace: what was worked out for its documents
UNITS = ("words", "sentences", "lines")
CONTEXT = ("opening", "heading")
CAPITALS = "CAPITALS"
MIN_SIZE, MAX_SIZE = 200, 4000
MAX_STARTS, MAX_START = 20, 60
MIN_SECTION = 80  # a shorter one, such as a lone heading, goes with the next
CONTEXT_CHARS = 150  # of each


@dataclass(frozen=True)
class Recipe:
    size: int = PIECE_CHARS  # the most characters of a piece, about
    overlap: int = OVERLAP_CHARS  # how many of them are also in the next
    unit: str = "sentences"  # what is never cut, one of UNITS
    starts: tuple[str, ...] = ()  # a line that begins like one of these begins a piece: see _start
    context: tuple[str, ...] = ()  # of CONTEXT: what is put before each piece for the embedding model

    def as_dict(self) -> dict:
        return {name: list(value) if isinstance(value, tuple) else value for name, value in asdict(self).items()}


def recipe(given) -> Recipe:
    """From a settings file or a model. Raises ValueError, with what is wrong."""
    if not isinstance(given, dict):
        raise ValueError("a recipe must be a list of 'key: value' lines")
    usual = Recipe().as_dict()
    if unknown := sorted(str(name) for name in set(given) - set(usual)):
        raise ValueError(f"unknown in a recipe: {', '.join(unknown)}")
    found = usual | given
    size, overlap, starts, context = found["size"], found["overlap"], found["starts"], found["context"]
    if type(size) is not int or not MIN_SIZE <= size <= MAX_SIZE:
        raise ValueError(f"size must be a whole number from {MIN_SIZE} to {MAX_SIZE}")
    if type(overlap) is not int or not 0 <= overlap <= size // 2:
        raise ValueError("overlap must be a whole number from 0 to half of size")
    if found["unit"] not in UNITS:
        raise ValueError(f"unit must be one of: {', '.join(UNITS)}")
    if not isinstance(starts, (list, tuple)) or len(starts) > MAX_STARTS or not all(
        isinstance(one, str) and 0 < len(one.strip()) <= MAX_START and one.isprintable() for one in starts
    ):
        raise ValueError(f"starts must be a list of up to {MAX_STARTS} texts of up to {MAX_START} characters")
    if not isinstance(context, (list, tuple)) or not all(one in CONTEXT for one in context):
        raise ValueError(f"context may have: {', '.join(CONTEXT)}")
    return Recipe(size, overlap, found["unit"], tuple(dict.fromkeys(one.strip() for one in starts)),
                  tuple(one for one in CONTEXT if one in context))


def describe(made: Recipe) -> str:
    """In plain words."""
    said = []
    if made.starts:
        said.append(f"Begins a piece at each line that starts like {', '.join(f'“{one}”' for one in made.starts)}.")
    said.append(f"Pieces have up to {made.size:,} characters, of whole {made.unit}"
                + (f", and share about {made.overlap:,} with the next." if made.overlap else ", and share nothing."))
    if made.context:
        named = {"opening": "how its document begins", "heading": "the heading it is under"}
        said.append(f"With each piece goes {' and '.join(named[one] for one in made.context)}.")
    return " ".join(said)


def name(chunks: str, made: Recipe | None) -> str:
    """What vectors are kept by. Another for every way that gives other pieces."""
    if chunks != "custom" or made is None:
        return CUTS[chunks]
    return f"{CUTS[chunks]}-{hashlib.sha256(json.dumps(made.as_dict(), sort_keys=True).encode()).hexdigest()[:16]}"


def pieces(text: str, chunks: str = "passages") -> list[tuple[int, int]]:
    """Where each piece starts and stops, for all but recipes."""
    # Without the spaces that line up columns, or a table would make many nearly empty pieces.
    words = [found.span() for found in re.finditer(r"\S{1,100}", text)]
    if chunks == "sentences":
        return _whole(text, words, SENTENCE_END, PIECE_CHARS, OVERLAP_CHARS)
    if chunks == "pages" and sum(_tokens(text[start:stop]) for start, stop in words) <= PAGE_TOKENS:
        return [(words[0][0], words[-1][1])] if words else []
    if chunks == "pages":
        return _packed(words, [_tokens(text[start:stop]) for start, stop in words], PAGE_TOKENS, PAGE_TOKENS // 8)
    return _packed(words, [stop - start + 1 for start, stop in words], PIECE_CHARS, OVERLAP_CHARS)


def _packed(spans: list[tuple[int, int]], sizes: list[int], most: int, overlap: int) -> list[tuple[int, int]]:
    """As many as fit in each piece. The next one repeats at least overlap, so that nothing is only ever cut."""
    found, first = [], 0
    while first < len(spans):
        size, last = 0, first
        while last < len(spans) and size < most:
            size += sizes[last]
            last += 1
        found.append((spans[first][0], spans[last - 1][1]))
        if last == len(spans):
            break
        back, first = 0, last
        while back < overlap:
            first -= 1
            back += sizes[first]
    return found


def _tokens(word: str) -> int:
    """A careful guess. Figures and signs, and letters of other scripts, can take one each."""
    letters = len(re.findall("[A-Za-z]", word))
    return len(word) - letters + (letters + 3) // 4


# After a full stop and the like, or at the end of a table row, which has wide gaps and seldom a full stop.
SENTENCE_END = re.compile(r"""[.!?]["'”’)\]]*(?=\s)|[。！？]|\S {2,}\S.*$|\n(?=[ \t]*\n)""", re.MULTILINE)
LINE_END = re.compile("\n")


def _whole(
    text: str, words: list[tuple[int, int]], end: re.Pattern, most: int, overlap: int
) -> list[tuple[int, int]]:
    """Whole sentences or lines, as many as fit. The next piece repeats the last ones, about as much as overlap."""
    units: list[list[tuple[int, int]]] = [[]]
    ends = iter([found.end() for found in end.finditer(text)])
    at = next(ends, None)
    for word in words:
        while at is not None and at <= word[0]:
            at = next(ends, None)
            if units[-1]:
                units.append([])
        units[-1].append(word)
    found: list[tuple[int, int]] = []
    held: list[tuple[int, int, int]] = []  # start, stop and size of what goes in the next piece
    fresh = False  # whether any of it is not in an earlier piece
    for unit in filter(None, units):
        sizes = [stop - start + 1 for start, stop in unit]
        size = sum(sizes)
        if fresh and sum(one[2] for one in held) + size > most:
            found.append((held[0][0], held[-1][1]))
            again, back = [], 0
            for one in reversed(held[1:]):
                if back >= overlap or back + one[2] > 2 * overlap:
                    break
                again.insert(0, one)
                back += one[2]
            held, fresh = again, False
        if size > most:  # or it may be no sentence at all
            found += _packed(unit, sizes, most, overlap)
            held, fresh = [], False
            continue
        held.append((unit[0][0], unit[-1][1], size))
        fresh = True
    if fresh:
        found.append((held[0][0], held[-1][1]))
    return found


def _start(like: str) -> Callable[[str], bool]:
    """Whether a line begins like this. # is a number such as 4 or 4.2, #.# one with a dot at least, @ a letter or a
    Roman numeral, and CAPITALS any line in capitals. The rest is as written."""
    if like == CAPITALS:
        return lambda line: line.isupper() and len(line) <= 100 and sum(c.isalpha() for c in line) >= 4
    parts = []
    for part in re.findall(r"#+(?:\.#+)*|@+|\s+|.", like):  # nothing here can be tried in more than one way
        if part[0] == "#":
            parts.append(rf"(?>\d+(?:\.\d+){{{part.count('.')},}})")
        elif part[0] == "@":
            parts.append("(?>[IVXLCDM]+|[A-Za-z])")
        else:
            parts.append(r"\s++" if part.isspace() else re.escape(part))
    after = r"(?!\w)" if re.search(r"[\w#@]$", like) else ""
    return lambda line, found=re.compile("".join(parts) + after): bool(found.match(line))


def by_recipe(text: str, made: Recipe) -> list[tuple[int, int, str]]:
    """Where each piece starts and stops, and the heading it is under."""
    starts = [_start(one) for one in made.starts]
    sections = [(0, "")]  # where each starts, and its first line
    for line in re.finditer(r"[^\n]+", text):
        said = line.group().strip()
        if said and any(start(said) for start in starts):
            begun, heading = sections[-1]
            if len(" ".join(text[begun : line.start()].split())) < MIN_SECTION:
                sections[-1] = (begun, f"{heading} {said}".strip())
            else:
                sections.append((line.start(), said))
    found = []
    for (begin, heading), (end, _) in zip(sections, [*sections[1:], (len(text), "")]):
        words = [(begin + word.start(), begin + word.end()) for word in re.finditer(r"\S{1,100}", text[begin:end])]
        if made.unit == "words":
            spans = _packed(words, [stop - start + 1 for start, stop in words], made.size, made.overlap)
        else:
            spans = _whole(text, words, SENTENCE_END if made.unit == "sentences" else LINE_END, made.size, made.overlap)
        for start, stop in spans:
            inside = [word for word in words if start <= word[0] < stop]
            sizes = [_tokens(text[one:other]) for one, other in inside]
            within = [(start, stop)] if sum(sizes) <= PAGE_TOKENS else _packed(inside, sizes, PAGE_TOKENS, 0)
            found += [(*span, _short(heading)) for span in within]
    return found


def _short(text: str) -> str:
    return " ".join(text.split())[:CONTEXT_CHARS]


def cut(text: str, chunks: str, made: Recipe | None = None) -> list[tuple[int, int, str]]:
    """Where each piece starts and stops, and the heading it is under if a recipe asks for that."""
    if chunks == "custom" and made:
        return by_recipe(text, made)
    return [(start, stop, "") for start, stop in pieces(text, chunks)]


def before(made: Recipe | None, opening: str, heading: str = "") -> str:
    """What goes before a piece for the embedding model. opening: the text of the document's first page."""
    context = made.context if made else ()
    said = [_short(opening[:1000]) if "opening" in context else "", heading if "heading" in context else ""]
    return "".join(f"{one}\n" for one in said if one)


def read_design(folder: Path) -> dict:
    """use: the way that is in use. next: one that takes its place once its vectors are complete. And how it was found."""
    try:
        found = json.loads((folder / DESIGN).read_text(encoding="utf-8"))
        for one in ("use", "next"):
            if found.get(one):
                _way(found[one])
        return found
    except (OSError, ValueError, KeyError, TypeError, AttributeError):  # it can be made again
        return {}


def write_design(folder: Path, design: dict) -> None:
    new = folder / f"{DESIGN}.new"
    new.write_text(json.dumps(design, ensure_ascii=False), encoding="utf-8")
    new.replace(folder / DESIGN)


def _way(way: dict) -> dict:
    if way["chunks"] not in CUTS:
        raise ValueError("no such way")
    return {"chunks": way["chunks"], "recipe": recipe(way["recipe"]) if way["chunks"] == "custom" else None}


def settled(settings, which: str = "use"):
    """The settings with the way of cutting that is in use: for custom, passages until there is another. And for
    passages, of the size that tuning chose."""
    if settings.chunks == "passages" and (size := settings.finding.size):
        return replace(settings, chunks="custom", recipe=Recipe(size, size // 6, "words"))
    if settings.chunks != "custom" or settings.recipe:
        return settings
    way = read_design(settings.data_dir).get(which)
    return replace(settings, **(_way(way) if way else {"chunks": "passages"}))
