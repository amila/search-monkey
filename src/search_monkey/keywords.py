"""Extra search terms, so that finding a page does not depend on the question's own words.

The model is asked once per question for the words a document would use. The code then
searches for them itself, rather than hoping the model tries them.
"""

import json
import re

from . import tools
from .llm import LLM, Reply

PROMPT = (
    "You help search financial filings by keyword. For the question, list 8 to 12 short "
    "search terms (1 to 4 words) as a filing itself would print them: financial statement "
    "line items, statement and section headings, and synonyms. If the question asks for a "
    "ratio or measure, list the line items needed to compute it. Do not include company "
    "names or years."
)
SCHEMA = {
    "type": "object",
    "properties": {"terms": {"type": "array", "items": {"type": "string"}}},
    "required": ["terms"],
}
# For any documents, when a search found nothing with all its words.
RELATED_PROMPT = (
    "Someone searched a set of documents and no page had all their words. For their question, list 8 to 12 short "
    "search terms (1 to 4 words) that the documents would more likely use: synonyms, formal names and headings. "
    "Do not include names of companies, people or years."
)
MAX_TERMS = 12
RESULTS = 10

# Words that say nothing about which page is wanted.
STOPWORDS = frozenset(
    "a an the of in on at to for and or is are was were be been by with as from that this "
    "these those what which how did does do has have had it its if then than not between "
    "using use used based answer question please company information data fy round units "
    "percent decimal places".split()
)


def generate(llm: LLM, question: str, prompt: str = PROMPT) -> tuple[list[str], Reply]:
    """Terms for the question, and the reply so that its tokens can be counted."""
    reply = llm.chat(
        [{"role": "system", "content": prompt}, {"role": "user", "content": question}],
        schema=SCHEMA,
    )
    try:
        terms = json.loads(reply.content)["terms"]
        found = [t.strip() for t in terms if isinstance(t, str) and t.strip()]
    except (ValueError, KeyError, TypeError):
        found = []  # the search carries on with the model's own words
    return found[:MAX_TERMS], reply


def any_word_query(question: str, terms: list[str]) -> str:
    """A search query matching any meaningful word of the question or the terms."""
    text = " ".join([question, *terms])
    words = re.findall(r"[A-Za-z][A-Za-z&'-]+|\d{4}", text)
    unique = dict.fromkeys(w.lower() for w in words if w.lower() not in STOPWORDS)
    return tools.quote_terms(" ".join(unique))


def extra_results(conn, query: str, doc_id: int, shown: str) -> str:
    """Matching pages of one document that are not already in the text shown."""
    hits = [
        hit
        for hit in tools.search(conn, query, doc_id, RESULTS)
        if f"doc {hit.doc_id}, p. {hit.page} (" not in shown
    ]
    if not hits:
        return ""
    return "Other pages in this document that match related terms:\n" + tools.format_hits(hits)
