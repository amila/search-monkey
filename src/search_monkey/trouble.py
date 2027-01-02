"""What goes wrong with a model, in words that anyone understands, and who hears of it while a question is answered.

Everything that fails on the way to an answer is told here, also what was put right by trying again: the same question can
otherwise get a worse answer without anyone knowing why.
"""

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

# What happened, what to do about it, and whether only those who run the agent can. {name} is the service.
KINDS = {
    "key": ("{name} did not accept the key", "The key may have been deleted or replaced. Put in a new one, then ask again.", True),
    "used up": ("The limit or credit of the key for {name} is used up",
                "A limit for the day starts again the next day. Until then, add credit or use another key.", True),
    "limit": ("{name} allows no more requests right now",
              "Too many were sent in a short time, and waiting did not help. Ask again in a minute.", False),
    "busy": ("{name} is busy", "It did not answer after several tries. Ask again in a few minutes.", False),
    "away": ("{name} cannot be reached", "It may be down, or this server has no connection to it. Ask again in a few minutes.", False),
    "model": ("{name} does not have the model", "It may have been withdrawn. Choose another one.", True),
    "tokens": ("This monkey has used its tokens for today", "It can answer again after 00:00 UTC, or once its limit is raised.", True),
    "declined": ("{name} declined to answer", "Its own rules did not allow it. Asking in other words can help.", False),
    "empty": ("{name} sent no answer", "It was asked several times. Ask again.", False),
    "preparing": ("The documents are not ready yet", "They are still being prepared for searching. Ask again in a while.", False),
    "": ("{name} could not handle the request", "Ask again. If it keeps happening, show the details to whoever runs this monkey.", False),
}
NO_MORE_TODAY = re.compile(r"per[ _]?day|insufficient_quota|credit balance|out of credit", re.I)
BAD_KEY = re.compile(r"API_KEY_INVALID|api key (?:not valid|expired)|invalid api key", re.I)


def title(kind: str, name: str) -> str:
    said = KINDS[kind][0].format(name=name)
    return said[0].upper() + said[1:]


def kind_of(status: int | None, body: str) -> str:
    """Of a reply that is an error. status: None if there was no reply."""
    if "tokens for today" in body:  # from our own gateway
        return "tokens"
    if status is None or status == 502 and "Cannot reach" in body:
        return "away"
    if status == 402 or status in (400, 403, 429) and NO_MORE_TODAY.search(body):
        return "used up"
    if status == 401 or BAD_KEY.search(body) or status == 403 and not _ours(body):
        return "key"
    if status == 429:
        return "limit"
    if status == 404:
        return "model"
    return "busy" if status >= 500 else ""


def _ours(body: str) -> bool:
    """Whether it has the form of our gateway's errors."""
    try:
        return isinstance(json.loads(body)["error"], str)
    except (ValueError, KeyError, TypeError):
        return False


def said_in(body: str) -> str:
    """The sentence in a service's error, without the JSON around it."""
    try:
        found = json.loads(body)
        found = found[0] if isinstance(found, list) else found
        found = found.get("error") or found.get("message") or found.get("detail")
        found = found.get("message") if isinstance(found, dict) else found
    except (ValueError, KeyError, IndexError, AttributeError):
        found = None
    return " ".join((found if isinstance(found, str) and found.strip() else body).split())[:400]


def explain(error: Exception) -> dict:
    """What a page shows instead of an answer. Anything that was not foreseen gets a plain sentence too."""
    detail, kind = str(error), getattr(error, "kind", None)
    if kind is None:
        return {"kind": "", "title": "Something went wrong, and your question was not answered", "text": KINDS[""][1],
                "detail": detail, "fix": False, "search": False}
    _, text, fix = KINDS[kind]
    search = getattr(error, "search", False)
    return {
        "kind": kind, "title": title(kind, error.name),
        "text": f"This monkey uses it to search its documents. {text}" if search else text,
        "detail": getattr(error, "detail", "") or detail, "fix": fix, "search": search,
    }


# --- what happens on the way to an answer

_LISTENER: ContextVar[Callable[[dict], None] | None] = ContextVar("listener", default=None)


@contextmanager
def heard_by(listener: Callable[[dict], None]) -> Iterator[None]:
    """listener gets all that is told in this thread meanwhile."""
    token = _LISTENER.set(listener)
    try:
        yield
    finally:
        _LISTENER.reset(token)


def tell(said: str, detail: str = "", wait: float = 0, matters: bool = False, bad: bool = True) -> None:
    """wait: seconds until it is tried again. matters: the answer may be worse for it. bad: something failed."""
    if listener := _LISTENER.get():
        listener({"said": said, "detail": detail, "wait": round(wait), "matters": matters, "bad": bad})
