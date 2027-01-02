"""The three tools the LLM can call: list_docs, search and read_pages.

The functions return data and raise ToolError with a short readable message.
run_tool() is the boundary for the agent: it takes untrusted arguments and always
returns text, never an exception.
"""

import re
from dataclasses import dataclass

from . import meaning, store
from .config import Finding
from .llm import LLMError

MAX_READ_PAGES = 10
MAX_RESULTS = 50
# A catalogue longer than this leaves the summaries out, to save the model's context.
MAX_CATALOGUE_CHARS = 16000


def _spec(name: str, description: str, required: list[str], **properties: str) -> dict:
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": {key: {"type": kind} for key, kind in properties.items()},
            "required": required,
        },
    }


TOOL_SPECS = [
    _spec("list_docs", "The catalogue of all documents.", []),
    _spec(
        "search",
        "Keyword search for pages, best first. All words must be on the same page. "
        "Give doc_id to search one document. Set exact to true to find the query exactly as "
        "written: figures, codes, section numbers and phrases. Then * stands for any letters "
        "in a word.",
        ["query"],
        query="string",
        doc_id="integer",
        limit="integer",
        exact="boolean",
    ),
    _spec(
        "read_pages",
        f"Full text of pages start to end of one document, at most {MAX_READ_PAGES} pages.",
        ["doc_id", "start", "end"],
        doc_id="integer",
        start="integer",
        end="integer",
    ),
]


MEANING_SPECS = [
    _spec(
        "search",
        "Search by meaning: the pages closest to what the query says, best first, also when they use "
        "other words. Some pages always come back, even if none fits. Give doc_id to search one document.",
        ["query"],
        query="string",
        doc_id="integer",
        limit="integer",
    ) if tool["name"] == "search" else tool
    for tool in TOOL_SPECS
]


BOTH_SPECS = [
    _spec(
        "search",
        "Search by words and by meaning at once: pages with the query's words, and pages that say the same in other "
        "words, best first. Some pages always come back, even if none fits. Give doc_id to search one document. Set "
        "exact to true to find the query exactly as written: figures, codes, section numbers and phrases.",
        ["query"],
        query="string",
        doc_id="integer",
        limit="integer",
        exact="boolean",
    ) if tool["name"] == "search" else tool
    for tool in TOOL_SPECS
]


def specs(search: str) -> list[dict]:
    return {"meaning": MEANING_SPECS, "both": BOTH_SPECS}.get(search, TOOL_SPECS)


class ToolError(Exception):
    pass


@dataclass(frozen=True)
class Hit:
    doc_id: int
    title: str
    page: int
    snippet: str


@dataclass(frozen=True)
class Page:
    doc_id: int
    title: str
    page: int
    content: str


@dataclass(frozen=True)
class ToolResult:
    text: str
    # (doc_id, page) pairs returned by read_pages; only these may be cited.
    pages_read: tuple[tuple[int, int], ...] = ()
    # The same for the pages a search listed.
    found: tuple[tuple[int, int], ...] = ()
    remark: str = ""  # what it could not search


def _clamp(limit: int) -> int:
    return max(1, min(limit, MAX_RESULTS))


def _one_line(text: str) -> str:
    """Collapse whitespace and ruled lines so a snippet stays short."""
    return " ".join(re.sub(r"-{3,}", "-", text).split())


def _require_document(conn: store.Store, doc_id: int) -> dict:
    document = store.get_document(conn, doc_id)
    if document is None:
        raise ToolError(f"No document with id {doc_id}. Use list_docs to see the ids.")
    return document


def list_docs(conn: store.Store) -> list[dict]:
    return store.list_documents(conn)


# Anything but words, "phrases" and brackets: R&D, T4-A, property, plant & equipment.
PUNCTUATION = re.compile(r"[^\w\s()]")


def _plain(query: str) -> bool:
    """Whether the query is only words and phrases, all of which must then be on the page."""
    return not PUNCTUATION.search(re.sub(r'"[^"]*"', " ", query))


def quote_terms(query: str) -> str:
    """Turn any text into a safe search query: each term quoted, joined by OR."""
    return " OR ".join('"' + re.sub(r'([\\"])', r"\\\1", term) + '"' for term in query.split())


def _search_words(conn: store.Store, query: str, doc_id: int | None, limit: int) -> list[dict]:
    try:
        # A query with punctuation is seldom printed that way, so any of its words will do.
        text = query if _plain(query) else quote_terms(query)
        return store.search_pages(conn, text, doc_id, limit)
    except store.BadQuery:  # such as 147(5)
        return store.search_pages(conn, quote_terms(query), doc_id, limit)


OPERATORS = ("AND", "OR", "NOT")  # of a query, so not words to look for


def search_some_words(conn: store.Store, query: str, doc_id: int | None, limit: int, beside: list[Hit]) -> list[Hit]:
    """Pages with any of the words, best first, up to limit of them. Those of beside are left out."""
    words = " ".join(word for word in re.findall(r"\w+", query) if word not in OPERATORS)
    if not words or limit < 1:
        return []
    known = {(hit.doc_id, hit.page) for hit in beside}
    rows = store.search_pages(conn, quote_terms(words), doc_id, limit + len(known))
    hits = [Hit(r["doc_id"], r["title"], r["page"], _one_line(r["snippet"])) for r in rows]
    return [hit for hit in hits if (hit.doc_id, hit.page) not in known][:limit]


def search_almost(conn: store.Store, query: str, doc_id: int | None, limit: int) -> list[Hit]:
    """Pages with all the words, or words a letter away from them, as after a typing mistake."""
    words = re.findall(r"\w+", query)
    # A short word a letter away is another word.
    if not any(len(word) >= 5 for word in words) or {"AND", "OR", "NOT"} & set(words):
        return []
    rows = store.search_pages(conn, " ".join(words), doc_id, limit, fuzzy=True)
    return [Hit(r["doc_id"], r["title"], r["page"], _one_line(r["snippet"])) for r in rows]


def search(
    conn: store.Store,
    query: str,
    doc_id: int | None = None,
    limit: int = 10,
    exact: bool = False,
) -> list[Hit]:
    if not query.strip():
        raise ToolError("The search query is empty.")
    if doc_id is not None:
        _require_document(conn, doc_id)
    try:
        if exact:
            rows = store.search_exact(conn, query, doc_id, _clamp(limit))
        else:
            rows = _search_words(conn, query, doc_id, _clamp(limit))
    except ValueError as exc:
        raise ToolError(f"Search failed: {exc}") from exc
    return [Hit(r["doc_id"], r["title"], r["page"], _one_line(r["snippet"])) for r in rows]


def search_meaning(
    conn: store.Store, by_meaning: meaning.Search, query: str, doc_id: int | None = None, limit: int = 10
) -> tuple[list[Hit], str]:
    """The pages, and a remark if some documents could not be searched yet."""
    if not query.strip():
        raise ToolError("The search query is empty.")
    if doc_id is not None:
        _require_document(conn, doc_id)
    rows, waiting = by_meaning.pages(conn, query, doc_id, _clamp(limit))
    remark = ""
    if waiting:
        some = ", ".join(f"doc {number}" for number in waiting[:10]) + (" and others" if len(waiting) > 10 else "")
        remark = f"(Not searched in full, because they are still being prepared: {some}. Say so if it matters.)"
    return [Hit(r["doc_id"], r["title"], r["page"], _one_line(r["snippet"])) for r in rows], remark


def read_pages(conn: store.Store, doc_id: int, start: int, end: int) -> list[Page]:
    """Full text of pages start to end inclusive.

    A longer range is cut to the first MAX_READ_PAGES rather than refused: a refusal
    costs the model one of its tool calls and gives it nothing.
    """
    document = _require_document(conn, doc_id)
    page_count = document["page_count"]
    if start < 1 or end < start:
        raise ToolError("Pages are numbered from 1, and end must not be before start.")
    if start > page_count:
        raise ToolError(f"Document {doc_id} has only {page_count} pages.")
    end = min(end, start + MAX_READ_PAGES - 1, page_count)
    return [
        Page(doc_id, document["title"], row["page"], row["content"])
        for row in store.page_range(conn, doc_id, start, end)
    ]


def _format_catalogue(documents: list[dict], summaries: bool = True) -> str:
    if not documents:
        return "No documents are indexed."
    lines = []
    for doc in documents:
        stem = doc["path"].rsplit(".", 1)[0]
        name = doc["title"] if doc["title"] == stem else f"{doc['title']} ({stem})"
        details = [name, doc["doc_type"], doc["doc_date"], f"{doc['page_count']} pages"]
        lines.append(f"{doc['doc_id']}: " + " | ".join(d for d in details if d))
        if summaries and doc["summary"]:
            lines.append(f"    {doc['summary']}")
    text = "\n".join(lines)
    if summaries and len(text) > MAX_CATALOGUE_CHARS:
        return _format_catalogue(documents, summaries=False)
    return text


def format_hits(hits: list[Hit]) -> str:
    return "\n".join(f"doc {h.doc_id}, p. {h.page} ({h.title}): {h.snippet}" for h in hits)


def _integer(args: dict, name: str, default: int | None = None) -> int | None:
    value = args.get(name)
    if value is None:
        return default
    try:
        number = int(value)
        if isinstance(value, bool) or (isinstance(value, float) and number != value):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise ToolError(f"{name} must be a whole number.") from None
    if abs(number) >= 2**63:
        raise ToolError(f"{name} is out of range.")
    return number


def _required(args: dict, name: str):
    if args.get(name) is None:
        raise ToolError(f"Missing argument: {name}.")
    return args[name]


def _text(args: dict, name: str) -> str:
    value = _required(args, name)
    if not isinstance(value, str):
        raise ToolError(f"{name} must be text.")
    return value


def _flag(args: dict, name: str) -> bool:
    value = args.get(name)
    if value is None or isinstance(value, bool):
        return bool(value)
    if str(value).lower() in ("true", "false"):  # small models quote it
        return str(value).lower() == "true"
    raise ToolError(f"{name} must be true or false.")


PADDING = re.compile(r" {4,}")


def text_size(text: str) -> int:
    """Characters, with each run of spaces counted as three at most.

    The spaces that line up table columns can double a page's length but add few tokens.
    """
    return len(PADDING.sub("   ", text))


def _format_pages(pages: list[Page], max_chars: int | None) -> ToolResult:
    """Whole pages up to max_chars. Only pages actually returned count as read."""
    blocks: list[str] = []
    shown: list[Page] = []
    size = 0
    for page in pages:
        body = page.content or "(no text on this page)"
        block = f"=== doc {page.doc_id}, p. {page.page} ({page.title}) ===\n{body}"
        if max_chars is not None and size + text_size(block) > max_chars:
            if shown:
                blocks.append(
                    f"(Stopped before p. {page.page} to save space. Read it separately.)"
                )
                break
            block = block[:max_chars] + "\n(page cut short here)"
        blocks.append(block)
        shown.append(page)
        size += text_size(block)
    return ToolResult("\n\n".join(blocks), tuple((p.doc_id, p.page) for p in shown))


def _dispatch(
    conn: store.Store, name: str, args: dict, max_read_chars: int | None, by_meaning: meaning.Search | None,
    finding: Finding,
) -> ToolResult:
    if name == "search":
        limit = _clamp(max(_integer(args, "limit", 10), finding.results))

    if name == "list_docs":
        return ToolResult(_format_catalogue(list_docs(conn)))

    if name == "search" and by_meaning and not (by_meaning.words and _flag(args, "exact")):
        hits, remark = search_meaning(
            conn, by_meaning, _text(args, "query"), _integer(args, "doc_id"), limit
        )
        text = format_hits(hits) or "No pages to search."
        return ToolResult(f"{text}\n{remark}".rstrip(), remark=remark, found=tuple((h.doc_id, h.page) for h in hits))

    if name == "search":
        exact = _flag(args, "exact")
        hits = search(
            conn, _text(args, "query"), _integer(args, "doc_id"), limit, exact
        )
        if not hits and exact:
            # Models ask for "capital expenditure" where the page says "expenditures".
            longer = f"{_text(args, 'query').rstrip()}*"
            if longer[-2].isalpha():
                hits = search(
                    conn, longer, _integer(args, "doc_id"), limit, exact
                )
            if not hits:
                return ToolResult("No exact matches. Try a shorter text, or search without exact.")
            text = f"No exact matches. Matches for {longer}:\n{format_hits(hits)}"
        else:
            text = format_hits(hits)
            if not exact and not hits and finding.widen:
                if hits := search_almost(conn, _text(args, "query"), _integer(args, "doc_id"), limit):
                    text = f"No page has the words as written. Pages with words spelled almost like them:\n{format_hits(hits)}"
            if not exact and (finding.widen == "fill" or finding.widen == "empty" and not hits):
                some = search_some_words(conn, _text(args, "query"), _integer(args, "doc_id"), limit - len(hits), hits)
                if some:
                    said = "Pages with only some of the words:" if hits else (
                        "No page has all the words. Pages with some of them:")
                    text = f"{text}\n{said}\n{format_hits(some)}".lstrip()
                    hits += some
            text = text or "No matches. Try other words or synonyms."
        return ToolResult(text, found=tuple((h.doc_id, h.page) for h in hits))

    if name == "read_pages":
        for required in ("doc_id", "start", "end"):
            _required(args, required)
        pages = read_pages(
            conn, _integer(args, "doc_id"), _integer(args, "start"), _integer(args, "end")
        )
        result = _format_pages(pages, max_read_chars)
        requested = _integer(args, "end")
        following = pages[-1].page + 1
        # If the size limit already stopped the read, its own note says where.
        if requested >= following and len(result.pages_read) == len(pages) == MAX_READ_PAGES:
            note = (
                f"(Only {MAX_READ_PAGES} pages can be read per call. "
                f"For more, read from p. {following}.)"
            )
            return ToolResult(f"{result.text}\n\n{note}", result.pages_read)
        return result

    raise ToolError(f"Unknown tool: {name}.")


def run_tool(
    conn: store.Store,
    name: str,
    args: dict,
    max_read_chars: int | None = None,
    by_meaning: meaning.Search | None = None,
    finding: Finding = Finding(),
) -> ToolResult:
    """by_meaning replaces the search by words. Raises LLMError if its model, or what was read, cannot be used: the
    answer would be a "Not found" that is not true."""
    try:
        return _dispatch(conn, name, args, max_read_chars, by_meaning, finding)
    except LLMError:
        raise
    except store.IndexUnusable as exc:
        raise LLMError(str(exc)) from exc
    except ToolError as exc:
        return ToolResult(f"Error: {exc}")
    except Exception as exc:  # the question loop must survive any tool failure
        return ToolResult(f"Error: {name} failed ({type(exc).__name__}: {exc}).")
