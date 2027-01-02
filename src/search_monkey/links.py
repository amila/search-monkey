"""Web addresses in an answer: only those that a page, the person or the agent's own settings gave.

Programs that show an answer may fetch its pictures, or make links of its addresses. So a picture becomes its words, a
link shows where it leads, and an address that the model made up is left out.
"""

import re

LEFT_OUT = "(address left out)"
TAGS = re.compile(r"</?(?:img|picture|source|a|area|base|iframe|frame|embed|object|video|audio|track|link|meta|svg|image|form|input|button|script|style)\b(?:\"[^\"]*\"|'[^']*'|[^'\"<>])*>", re.I)
LINK = re.compile(r"\[([^\[\]]*)\]\(\s*<?([^\s()<>]*(?:\([^\s()<>]*\)[^\s()<>]*)*)>?(?:\s+[\"'(][^)\n]*)?\s*\)")
ODD_LINK = re.compile(r"\]\(\s*<?[^)\s]*[:\\&][^)]*\)|\]\(\s*<?//[^)]*\)")  # written so that the one above does not see it
ODD_PLACE = re.compile(r"^([ \t>]*\[[^\]\n]+\]):\s*<?(?:[a-z][a-z0-9+.-]*(?:\\|&)|//|\\)\S*.*$", re.I | re.M)  # [1]: address, for a link elsewhere
ADDRESS = re.compile(r"(?:\b[a-z][a-z0-9+.-]*://|(?<![\w./@-])www\.)[^\s<>\"'`|\[\]{}()]*(?:\([^\s<>\"'`|\[\]{}()]*\)[^\s<>\"'`|\[\]{}()]*)*", re.I)
CITED = re.compile(r",\s*(?:pages?|parts?|slides?|pp?\.?)\s*\d", re.I)


def _plain(text: str) -> str:
    """Without what the lines of a page or the marks of an answer put into an address."""
    return re.sub(r"\s+", "", text)


def clean(text: str, given) -> str:
    """given: gives the texts with the addresses that may be there. Only asked if there is an address."""
    known: list[str] = []

    def may_be_there(address: str) -> bool:
        if not known:
            known.append(_plain(" ".join(given())))
        return bool(address) and address in known[0]

    def link(found: re.Match) -> str:
        words, address = found[1], found[2]
        shown = f"[{words}]" if CITED.search(words) else words
        if address == words or not may_be_there(address) or not ADDRESS.fullmatch(address) and not address.startswith("mailto:"):
            return shown
        return f"{shown} ({address})"

    def address(found: re.Match) -> str:
        whole = found[0]
        bare = whole.rstrip(".,;:!?*_~\\")
        return whole if may_be_there(bare) else LEFT_OUT + whole[len(bare):]

    while "![" in text:
        text = text.replace("![", "[")
    text = TAGS.sub("", text)
    text = ODD_PLACE.sub(r"\1", ODD_LINK.sub("]", LINK.sub(link, text)))
    return ADDRESS.sub(address, text)
