"""Draws a flow from what someone says it should do.

A model fills in a form, and nothing it says is trusted: check() of the connectors decides whether that is a flow, and an
address that is not in the description is left empty. The result is a draft on the canvas. A person looks at it and starts it.
The model gets the description, the kinds of step and the names of storage: no documents, no passwords, no other flows.
"""

import json
import re

from search_monkey_connectors import flow

MAX_DESCRIPTION = 4000
TOLD = 500  # of what the model says that it left out
UNSET = "https://not-set.example.com/"  # stands in for an address that people still have to enter
UNSET_ON = {"address": "not-set.example.com", "user": "not-set", "bucket": "not-set", "key_id": "not-set"}  # the same for a server or a bucket
UNSET_DRIVE = {"google": {"address": "https://drive.google.com/drive/folders/not-set-yet", "user": "not@set.example.com"},
               "microsoft": {"address": "https://not-set.sharepoint.com", "user": "00000000-0000-0000-0000-000000000000", "tenant": "not-set.example.com"}}

FORM = """You draw flows that collect documents, for people who do not program. Fill in the form from their description, with these steps.

Start, exactly one:
{"id", "kind": "timed", "every": "hour" or "day" or "week" or "month", "at": "03:00", "day"}
  "day" is 0 (Monday) to 6 (Sunday) for week, and 1 to 28 for month. Leave it out for hour and day.
{"id", "kind": "appears"} runs within minutes after a new file appears. Only if all sources are "sftp", "bucket" or "drive", and the description asks for that.
{"id", "kind": "called"} runs whenever another system or program calls an address. Only if the description asks for that.
{"id", "kind": "asked"} runs once, and then only when a person asks.
Source, one or more:
{"id", "kind": "website", "address", "next"} takes all pages below the address, and the documents they link to.
{"id", "kind": "links", "addresses": [], "next"} takes exactly these files and pages.
{"id", "kind": "sftp", "address", "user", "folder", "next"} takes the documents in a folder of an SFTP server, and in the folders below it.
  "address" is the name of the server, "user" the user name to sign in with, and "folder" such as "/reports". The person enters the password later.
{"id", "kind": "bucket", "service", "bucket", "folder", "next"} takes the documents out of a bucket or container in the cloud, but only if the
  description says that they come from there. "service" is "amazon" (S3), "azure" (Blob Storage), "google" (Cloud Storage) or "other". "folder" may be "".
  The person enters the key later. A bucket where the documents are to be kept is a storage step and not this.
{"id", "kind": "drive", "service", "address", "next"} takes the documents in a folder of a cloud drive, and in the folders below it. "service" is
  "google" (Google Drive) or "microsoft" (OneDrive, SharePoint, Teams). "address" is the link to the folder. The person enters the key later.
On the way, only if the description asks for it:
{"id", "kind": "keep", "kinds": [], "words": "", "next"} lets only the documents through that fit, and drops all others.
{"id", "kind": "sort", "kinds": [], "words": "", "fits", "others"} drops nothing: those that fit go to the step "fits", the rest to the step "others".
{"id", "kind": "markdown", "next"} converts documents to Markdown and reads the text of scanned ones.
  "kinds" are of: pdf, word, slides, pages (web pages), text. "words" are separated by commas, and one of them is enough: "safety, audit".
Storage, one or more:
{"id", "kind": "storage", "store"} where "store" is one of STORES. Use the first unless the description names another.

"next", "fits" and "others" are ids of steps in the form. A start and a storage have none.

Rules:
- Never invent an address, a server or a user name. If the description gives none for a source, use "" or [].
- If the description gives no time, use every week, day 0, at 03:00.
- If some documents go to one place and the rest to another, use one sort and two storage steps. Do not use keep for that.
- Only if the description says how files are to be named, a storage step also has "pattern", made of {year} {month} {day} {site} {folder} {title}
  {name} {number}, with other words and slashes for folders between them. Only if it says what to do when two files have the same name, the
  step also has "same": "number", "replace" (keep the newer), "skip" (keep the first) or "stop".
- "cannot" comes first. In it, tell the person in one or two short sentences, in the language of the description, what they asked for that these
  steps cannot do. Not possible are: sending e-mails or messages, plain FTP, shared folders of an office, Dropbox and other drives, websites with a sign-in, noticing
  at once when a website changes, some weekdays only, and translating or summarising documents. Still draw the rest. If all is possible, it is "".
- "title" is a short name of two to five words.

Example 1. Every night get the PDFs from town.example/plans, and put those about housing in the bucket Homes.
{"cannot": "", "title": "Town plans", "steps": [
 {"id": "start", "kind": "timed", "every": "day", "at": "03:00"},
 {"id": "town", "kind": "website", "address": "town.example/plans", "next": "pdfs"},
 {"id": "pdfs", "kind": "keep", "kinds": ["pdf"], "words": "", "next": "housing"},
 {"id": "housing", "kind": "sort", "kinds": [], "words": "housing", "fits": "homes", "others": "rest"},
 {"id": "homes", "kind": "storage", "store": "Homes"},
 {"id": "rest", "kind": "storage", "store": "Search Monkey"}]}

Example 2. Get the news of our club and mail it to me.
{"cannot": "It cannot send e-mails. The news are collected, and you find them here.", "title": "Club news", "steps": [
 {"id": "start", "kind": "timed", "every": "week", "at": "03:00", "day": 0},
 {"id": "club", "kind": "website", "address": "", "next": "kept"},
 {"id": "kept", "kind": "storage", "store": "Search Monkey"}]}

Reply with only the JSON."""
SERVER = "Search Monkey"  # what people call the storage on this server


def question(description: str, places: list[str]) -> list[dict]:
    return [{"role": "system", "content": FORM.replace("STORES", json.dumps([SERVER, *places], ensure_ascii=False))},
            {"role": "user", "content": f"Description: {description}"}]


def described(given) -> str:
    if not isinstance(given, str) or not 0 < len(given.strip()) <= MAX_DESCRIPTION:
        raise ValueError(f"Say in up to {MAX_DESCRIPTION:,} characters what to collect.")
    return given.strip()


async def draw(ask, description: str, places: list[str], zone: str) -> dict:
    """ask: gives the reply to a list of messages. Raises ValueError if the model fills in the form wrongly twice."""
    said = question(description, places)
    for last in (False, True):
        reply = await ask(said)
        try:
            return read(reply, description, places, zone)
        except ValueError as exc:
            if last:
                raise ValueError("The model did not manage to draw this. Say it in other words, or choose the steps yourself.") from None
            said = [*said, {"role": "assistant", "content": reply or "{}"},
                    {"role": "user", "content": f"That is not right: {exc}. Reply with the whole form again, as only JSON."}]


def read(reply: str, description: str, places: list[str], zone: str) -> dict:
    """The draft in a reply: {"title", "flow", "cannot"}. Raises ValueError, with words for the model.

    Small models forget parts of the form. What is missing gets its usual setting or is left empty, since a person looks at all of it."""
    form = _form(reply)
    steps = [_step(one, description, places, zone) for one in form["steps"]]
    by_id = {one["id"]: one for one in steps}
    if len(by_id) != len(steps):
        raise ValueError("two steps have the same id")
    if not any(flow.role(one["kind"]) != "start" for one in steps):
        raise ValueError("it needs a source and a storage")
    for role, usual in (("start", {"kind": "timed", "every": "week", "at": "03:00", "day": 0, "zone": zone}),
                        ("source", {"kind": "website", "address": ""}), ("storage", {"kind": "storage", "store": ""})):
        if not any(flow.role(one["kind"]) == role for one in steps):
            by_id[f"usual {role}"] = usual | {"id": f"usual {role}"}
            steps.append(by_id[f"usual {role}"])

    def onward(one: dict, way: str, passed=()) -> str:
        """Where a way out leads. A step without conditions sends all documents on, so it is left out."""
        to = _meant(one.get(way or "next"), by_id) or next(other["id"] for other in steps if other["kind"] == "storage")
        if by_id[to]["kind"] in ("keep", "sort") and not by_id[to].get("kinds") and not by_id[to].get("words"):
            if to in passed:
                raise ValueError("a flow cannot go in a circle")
            return onward(by_id[to], flow.ways_out(by_id[to]["kind"])[0], (*passed, to))
        return to

    start = next(one for one in steps if flow.role(one["kind"]) == "start")
    sources = [one for one in steps if flow.role(one["kind"]) == "source"]
    cannot = _said(form.get("cannot"), TOLD)
    if start["kind"] == "appears" and any(one["kind"] not in flow.WATCHED for one in sources):
        start = by_id[start["id"]] = {"id": start["id"], "kind": "timed", "every": "hour", "zone": zone}  # the most often that a website is asked
        cannot = cannot or "It cannot notice at once when a website changes, so it looks every hour."
    waiting = [one["id"] for one in sources]
    lines, used = [{"from": start["id"], "to": one, "way": ""} for one in waiting], [start["id"]]
    while waiting:  # only what documents reach
        if (now := waiting.pop(0)) in used:
            continue
        used.append(now)
        for way in flow.ways_out(by_id[now]["kind"]):
            to = onward(by_id[now], way)
            lines.append({"from": now, "to": to, "way": way})
            waiting.append(to)
    # What the steps are called does not matter to people, and models use all sorts of letters.
    ids = {name: f"step-{i}" for i, name in enumerate(used, 1)}
    unset = [(ids[name], key) for name in used for key in ("address", "addresses", "user", "tenant", "bucket", "key_id") if by_id[name].get(key) in ("", [])]
    given = [{key: value for key, value in by_id[name].items() if key not in ("next", "fits", "others")} | {"id": ids[name]} for name in used]
    for one in given:
        for key in (key for step, key in unset if step == one["id"]):
            one[key] = UNSET_DRIVE[one["service"]][key] if one["kind"] == "drive" else "notset" if one.get("service") == "azure" else UNSET_ON[key] if one["kind"] in ("sftp", "bucket") else UNSET if key == "address" else [UNSET]
    drawn = flow.check({"steps": given, "lines": [line | {"from": ids[line["from"]], "to": ids[line["to"]]} for line in lines]})
    for one in drawn["steps"]:
        for key in (key for step, key in unset if step == one["id"]):
            one[key] = [] if key == "addresses" else ""
    return {"title": _said(form.get("title"), 100), "flow": drawn, "cannot": cannot}


def _step(given, description: str, places: list[str], zone: str) -> dict:
    if not isinstance(given, dict) or not isinstance(given.get("id"), str) or not isinstance(given.get("kind"), str) or given["kind"] not in flow.CALLED:
        raise ValueError("each step needs an id and one of the kinds")
    step = {key: value for key, value in given.items() if value not in (None, "")}
    if step["kind"] == "timed":
        step["zone"] = zone
    elif step["kind"] == "website":
        step["address"] = _address(step.get("address"), description)
    elif step["kind"] == "links":
        links = step.get("addresses")
        step["addresses"] = [one for one in links if isinstance(one, str) and _says(description, one)] if isinstance(links, list) else []
    elif step["kind"] == "sftp":
        server = re.sub(r"^sftp://([^/@]*@)?", "", step["address"].strip()).split("/")[0] if isinstance(step.get("address"), str) else ""
        said = {"address": server, "user": step.get("user"), "folder": step.get("folder")}
        step |= {key: _said_by(description, one) for key, one in said.items()}
        step["folder"] = "/" + step["folder"].strip("/ ")
    elif step["kind"] == "bucket":
        service = step["service"] if step.get("service") in flow.SERVICES else "amazon"
        step = {"id": step["id"], "kind": "bucket", "next": step.get("next"), "service": service, "address": "", "key_id": "", "open": False,
                "bucket": _said_by(description, step.get("bucket")), "folder": _said_by(description, str(step.get("folder") or "").strip("/ "))}
    elif step["kind"] == "drive":
        service, link = "microsoft" if step.get("service") == "microsoft" else "google", _said_by(description, step.get("address"))
        try:
            flow.drive_folder(service, link)
        except ValueError:
            link = ""
        step = {"id": step["id"], "kind": "drive", "next": step.get("next"), "service": service, "address": link, "user": ""} | (
            {"tenant": ""} if service == "microsoft" else {})
    elif step["kind"] == "storage":
        step["store"] = _store(step.get("store", SERVER), places)
    return step


def _meant(to, by_id: dict) -> str | None:
    """The step that a model leads to. Some name two, of which the first is meant, or the store in place of its step."""
    for name in (to, *to.split(",")) if isinstance(to, str) else ():
        for one in by_id.values():
            if name.strip().casefold() in (one["id"].casefold(), one.get("store", "").casefold() or None) and flow.role(one["kind"]) in ("middle", "storage"):
                return one["id"]
    return None


def _form(reply: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL)
    try:
        form = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except (ValueError, RecursionError):
        raise ValueError("it is not JSON") from None
    if not isinstance(form, dict) or not isinstance(form.get("steps"), list) or len(form["steps"]) > flow.MAX_STEPS:
        raise ValueError('it needs "steps", a list')
    return form


def _said(given, most: int) -> str:
    return " ".join(given.split())[:most] if isinstance(given, str) else ""


def _short(address: str) -> str:
    return re.sub(r"^(https?://)?(www\.)?", "", address.strip().lower()).rstrip("/")


def _says(description: str, address: str) -> bool:
    """Whether someone wrote this address, with or without https:// and www. in front."""
    short = _short(address)
    return bool(short) and re.search(rf"(?<![\w.-])(www\.)?{re.escape(short)}(?![\w-])", description.lower()) is not None


def _said_by(description: str, given) -> str:
    """What the model says, if the person wrote it."""
    return given.strip() if isinstance(given, str) and _says(description, given) else ""


def _address(given, description: str) -> str:
    """As the person wrote it, or only the site if the model guessed the rest, or nothing."""
    if not isinstance(given, str):
        return ""
    site = re.sub(r"^((?:https?://)?[^/]*).*$", r"\1", given.strip(), flags=re.DOTALL)
    return next((one for one in (given.strip(), site) if _says(description, one)), "")


def _store(given, places: list[str]) -> str:
    if not isinstance(given, str) or given.casefold() in ("", SERVER.casefold()):
        return ""
    found = next((one for one in places if one.casefold() == given.casefold()), None)
    if found is None:
        raise ValueError(f"there is no store {given[:50]}")
    return found
