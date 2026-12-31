"""Addresses and names of files, for all that collects and all that checks it."""

import re
import unicodedata
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

KINDS = {".pdf", ".docx", ".doc", ".pptx", ".html", ".htm", ".md", ".markdown", ".txt"}  # what is kept: all that agents read


def plain(address: str) -> str:
    """One way to write each address. Raises ValueError for what is not a web address."""
    parts = urlsplit(address.strip())
    host = (parts.hostname or "").rstrip(".")
    if parts.scheme not in ("http", "https") or not host or "@" in parts.netloc:
        raise ValueError("not a web address")
    host = f"[{host}]" if ":" in host else host.encode("idna").decode() if not host.isascii() else host
    if not re.fullmatch(r"[a-z0-9._-]+|\[[0-9a-f:.]+\]", host):
        raise ValueError("not a web address")
    port = parts.port
    usual = port in (None, 443 if parts.scheme == "https" else 80)
    query = parts.query
    if "utm_" in query:  # says only where a visitor came from
        query = urlencode([(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if not k.startswith("utm_")])
    safe = "/:@!$&'()*+,;=-._~%"
    return urlunsplit((parts.scheme, host if usual else f"{host}:{port}", quote(parts.path, safe=safe) or "/",
                       quote(query, safe=safe + "?"), ""))


def part(text: str, most: int = 150) -> str:
    text = "".join(c if c.isprintable() and c not in '\\/:*?"<>|' else "-" for c in unicodedata.normalize("NFC", text))
    text = text.strip().lstrip(".~").strip()
    while len(text.encode()) > most:
        text = text[:-1]
    return text.strip()


def folder_part(text: str) -> str:
    """Never one that looks like a document, which could have the same name."""
    text = part(text) or "-"
    stem, dot, end = text.rpartition(".")
    return f"{stem}-{end}" if dot and f".{end.lower()}" in {*KINDS, ".htm"} else text
