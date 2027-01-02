"""What the date and time is where the person is. A model knows neither, and guesses a year from what it was trained on."""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

HEADER = "x-time-zone"  # from our web pages, or any program that asks: a name such as America/Toronto
CITED = re.compile(r"[ \t]*\[clock\]", re.I)

PROMPT = """
Date and time now: {now}.
- Work out from it what "today", "this year", "last month", "latest" or "overdue" mean, and how old a document is. Never
  guess the date, and never take it from a document.
- It is the one thing you may state without a page. If the question is only about the date or time, answer it without
  searching, and cite it as [clock]. Everything else still needs a page.
"""
NOT_THEIRS = " This is the time where you run. The person's own time zone is not known, so name the time zone if you state the time"


def valid(name: str | None) -> str | None:
    """The name, if there is such a time zone. Windows has no list of them, but there the app runs where the person is."""
    try:
        return ZoneInfo(name).key if name and len(name) <= 64 else None
    except (ValueError, OSError, LookupError):  # not found is a LookupError
        return None


def at(zone: str | None = None) -> datetime:
    """Now in that time zone, or in that of this computer."""
    zone = valid(zone)
    return datetime.now(ZoneInfo(zone)) if zone else datetime.now().astimezone()


def words(now: datetime) -> str:
    """Such as: Saturday, 2 January 2027, 08:25 (America/Toronto, UTC-05:00)"""
    offset = now.strftime("%z")
    zone = getattr(now.tzinfo, "key", None)
    said = f"{now:%A}, {now.day} {now:%B} {now.year}, {now:%H:%M} ({f'{zone}, ' if zone else ''}UTC{offset[:3]}:{offset[3:5]})"
    return said if zone else f"{said}.{NOT_THEIRS}"


def without_mark(text: str) -> tuple[str, bool]:
    """The answer without the mark for what came from the clock, and whether it had one."""
    rest = CITED.sub("", text)
    return rest, rest != text
