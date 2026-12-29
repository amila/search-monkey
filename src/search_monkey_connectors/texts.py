"""Makes text that agents can read out of what some services give: tables, emails and lists of messages."""

import csv
import html
import io
import re
import xml.etree.ElementTree as ElementTree
from email import message_from_bytes, policy
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

MOST = 20 * 1024**2  # of what is turned into text here
MADE = {".csv": ".md", ".eml": ".md", ".xml": ".md"}


class _Words(HTMLParser):
    BREAKS = {"p", "br", "div", "tr", "li", "h1", "h2", "h3", "h4", "table", "ul", "ol", "blockquote"}

    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.found, self._silent = [], 0
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        self._silent += tag in ("script", "style", "template", "title")
        if tag in self.BREAKS:
            self.found.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template", "title"):
            self._silent = max(0, self._silent - 1)

    def handle_data(self, data):
        if not self._silent:
            self.found.append(data)


def _tidy(text: str) -> str:
    lines = [" ".join(line.split()) for line in text.replace("\r\n", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def words_of(page: str) -> str:
    return _tidy("".join(_Words(page).found))


def decoded(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1252", errors="replace")


def table(content: bytes) -> tuple[str, str]:
    """Each row on its own, with the names of the columns in it, so that it means something without the rows above it."""
    text = decoded(content)
    try:
        kind = csv.Sniffer().sniff(text[:10_000], ",;\t|")
    except csv.Error:
        kind = csv.excel
    rows = csv.reader(io.StringIO(text), kind)
    names, made = [one.strip() for one in next(rows, [])], []
    for number, row in enumerate(rows):
        cells = [(names[i] if i < len(names) else "", " ".join(cell.split())) for i, cell in enumerate(row)]
        said = "; ".join(f"{name}: {cell}" if name else cell for name, cell in cells if cell and (name or cell != str(number)))  # a column without a name that only counts
        if said:
            made.append(f"- {said}")
    return "", "\n".join(made)


def email(content: bytes) -> tuple[str, str]:
    """Its subject, and what is written in it with who wrote it to whom. Attachments stay out."""
    found = message_from_bytes(content, policy=policy.default)

    def head(name: str) -> str:
        try:
            return " ".join(str(found.get(name, "")).split())
        except (ValueError, LookupError, IndexError, AttributeError):  # one that the reader of Python cannot make sense of
            return ""

    body = ""
    try:
        if part := found.get_body(("plain", "html")):
            body = part.get_content()
            body = words_of(body) if part.get_content_type() == "text/html" else _tidy(body)
    except (LookupError, ValueError, AttributeError):
        body = _tidy(decoded(content))
    when = head("date")
    try:
        when = parsedate_to_datetime(when).strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        pass
    title = head("subject")
    heads = "\n".join(f"- {label}: {value}" for label, value in (("From", head("from")), ("To", head("to")), ("Date", when)) if value)
    return title, "\n\n".join(filter(None, (heads, body)))


def records(content: bytes) -> tuple[str, str]:
    """XML in which a service gives messages or the fields of a record."""
    root = ElementTree.fromstring(content)
    if root.tag == "messages":  # of Slack: a message, with the answers to it
        said = [_tidy(one.findtext("text") or "") for one in root.iter("message")]
        return "", "\n\n".join("\n  - ".join([f"- {first}", *answers]) for one in said if one
                               for first, *answers in [[" ".join(part.split()) for part in one.split("<reply>")]])
    lines = []
    for one in root.iter():
        text = " ".join((one.text or "").split())
        if text:
            lines.append(f"- {re.sub(r'^{.*}', '', one.tag)}: {html.unescape(text)}")
    return "", "\n".join(lines)


def made(content: bytes, suffix: str) -> tuple[str, str]:
    """Its title, if it has one, and its text as Markdown. Raises ValueError."""
    try:
        return {".csv": table, ".eml": email, ".xml": records}[suffix](content)
    except (csv.Error, ElementTree.ParseError, RecursionError) as exc:
        raise ValueError(type(exc).__name__) from None


def heading(page: str) -> str:
    """What a web page without a head is called."""
    for tag in ("title", "h1"):
        if found := re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", page, re.I | re.S):
            if text := " ".join(words_of(re.sub(r"</?title[^>]*>", "", found[0])).split()):
                return text[:200]
    return ""
