"""Writes a job from what someone says it should do.

A model fills in the draft that the page makes jobs from, and nothing it says is trusted: make() of the shelf decides
whether that is a job. The result is a draft on the canvas. A person looks at it, tries it and saves it.
The model gets the description and the job that is on the canvas: no documents.
"""

import json
import re

from .. import recipes
from ..llm import LLM
from .recipe_shelf import MOST_INPUTS, MOST_SKILLS, make

MAX_DESCRIPTION = 4000

FORM = """You write jobs for an assistant that reads documents, for people who do not program. Fill in the form from their description.

{"cannot": "", "title": "", "summary": "", "limits": "",
 "inputs": [{"label": "", "kind": "document"}],
 "steps": [{"does": "", "todo": "", "uses": ["i0"], "each": "", "gives": "fields", "fields": ["Answer"]}]}

"inputs" is what a person chooses each time they use the job: "document" (one), "documents" (several) or "text" (they type it).
"steps" run in order. The first input is "i0", the next "i1". What the first step gives is "s0", the next "s1".
- "does" is a short name of the step. "todo" says in full what to do in it, as instructions to the assistant.
- "uses" lists the inputs and earlier steps that the step reads.
- "each" repeats the step, once for every document of a "documents" input, or once for every item of a step that gives a list. It is one of "uses", or "".
- "gives" is "list" (points, one item each), "verdict" (meets, does not, or cannot tell, and why) or "fields" (the facts named in "fields").
Every step but the last must be read by a later step: the last one is what the person sees.
- "title" is a short name of two to five words, "summary" one sentence on what the job is for, "limits" one sentence on what it cannot do.
- A job only reads the documents that are chosen and answers. It cannot send e-mails or messages, search the web, change files or run at set times.
  "cannot" tells the person in one or two short sentences, in the language of the description, what they asked for that a job cannot do.
  Still write the rest. If all is possible, it is "".
- Write in the language of the description.

Reply with only the JSON."""

CHANGE = """
The person has a job already. What they write now says what to change in it. Reply with the whole form of the changed job, and keep what
they did not ask to change."""

TEXT = {"type": "string"}


def _form(**properties) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties)}


def _list(items: dict) -> dict:
    return {"type": "array", "items": items}


SHAPE = _form(
    cannot=TEXT, title=TEXT, summary=TEXT, limits=TEXT,
    inputs=_list(_form(label=TEXT, kind={"type": "string", "enum": list(recipes.KINDS)})),
    steps=_list(_form(does=TEXT, todo=TEXT, uses=_list(TEXT), each=TEXT,
                      gives={"type": "string", "enum": ["fields", "list", "verdict"]}, fields=_list(TEXT))),
)


def question(description: str, current: dict | None = None) -> list[dict]:
    now = f"The job now: {json.dumps(current, ensure_ascii=False)}\nWhat to change: " if current else "Description: "
    return [{"role": "system", "content": FORM + (CHANGE if current else "")}, {"role": "user", "content": now + description}]


def read(reply: str) -> dict:
    """The draft in a reply: {"draft", "cannot"}. Raises ValueError, with words for the model."""
    text = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL)
    try:
        form = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except (ValueError, RecursionError):
        raise ValueError("it is not JSON") from None
    try:
        inputs = [{"label": str(one["label"]).strip(), "kind": one["kind"]} for one in form["inputs"]][:MOST_INPUTS]
        steps = []
        for one in form["steps"][:MOST_SKILLS]:
            uses = list(dict.fromkeys(str(use) for use in one["uses"]))
            each = one.get("each") or None
            if each and each not in uses:
                uses.append(each)
            fields = [str(field).strip() for field in one.get("fields") or [] if str(field).strip()]
            steps.append({"does": str(one["does"]).strip(), "todo": str(one["todo"]).strip(), "uses": uses, "each": each,
                          "gives": one["gives"], "fields": list(dict.fromkeys(fields)) if one["gives"] == "fields" else []})
        draft = {key: " ".join(str(form.get(key) or "").split()) for key in ("title", "summary", "limits")}
        draft |= {"inputs": inputs, "steps": steps}
        cannot = " ".join(str(form.get("cannot") or "").split())[:500]
    except (KeyError, TypeError, AttributeError):
        raise ValueError("it does not fill in the form") from None
    make(draft)  # says what is wrong
    read_later = {use for step in steps for use in step["uses"]}
    if any(f"s{number}" not in read_later for number in range(len(steps) - 1)):
        raise ValueError("every step but the last must be read by a later step")
    return {"draft": draft, "cannot": cannot}


def draw(llm: LLM, description, current=None) -> dict:
    """current: the draft on the canvas, finished or not. Raises ValueError, and LLMError if the model is not there."""
    if not isinstance(description, str) or not 0 < len(description.strip()) <= MAX_DESCRIPTION:
        raise ValueError(f"Say in up to {MAX_DESCRIPTION:,} characters what the job should do.")
    if current is not None and (not isinstance(current, dict) or len(json.dumps(current)) > recipes.MAX_ITEMS * 500):
        raise ValueError("That is not a job.")
    said = question(description.strip(), current)
    for last in (False, True):
        reply = llm.chat(said, schema=SHAPE).content
        try:
            return read(reply)
        except ValueError as exc:
            if last:
                raise ValueError("The model did not manage to write this job. Say it in other words, or make it yourself.") from None
            said = [*said, {"role": "assistant", "content": reply or "{}"},
                    {"role": "user", "content": f"That is not right: {exc}. Reply with the whole form again, as only JSON."}]
