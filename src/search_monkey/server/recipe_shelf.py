"""The recipes an agent has: the built-in ones, and those added to it, from a file or made step by step.

A recipe file, to add or to share, is JSON: {"recipe": "<the text of recipe.yaml>", "skills": {"name": "<SKILL.md>"}}.
"""

import json
import re
import shutil
import tempfile
from pathlib import Path

from .. import recipes

LIBRARY = Path(__file__).resolve().parent.parent / "recipe_library"
MOST = 30  # recipes added to one agent
MOST_SKILLS = 20
MOST_INPUTS = 6
RESERVED = {"quote", "page", "document", "point", "skill", "returns"}
LARGEST = 100 * 1024  # characters in one file of a recipe


class Shelf:
    def __init__(self, folder: Path):
        self._folder = folder

    def _folders(self) -> dict[str, Path]:
        """By id. A built-in one cannot be replaced by one that was added."""
        added = self._folder.glob("*/recipe.yaml") if self._folder.is_dir() else []
        return {path.parent.name: path.parent for path in [*added, *LIBRARY.glob("*/recipe.yaml")]}

    def load(self, name: str) -> recipes.Recipe | None:
        folder = self._folders().get(name)
        return recipes.load(folder) if folder else None

    def list(self) -> list[dict]:
        found = []
        for name, folder in sorted(self._folders().items()):
            try:
                found.append(_told(name, recipes.load(folder), folder.parent == LIBRARY))
            except recipes.RecipeError:
                continue  # made for another version
        return found

    def added(self, name: str) -> bool:
        folder = self._folders().get(name)
        return folder is not None and folder.parent != LIBRARY

    @staticmethod
    def name_of(file: dict) -> str:
        import yaml

        return yaml.safe_load(file["recipe"])["document"]["name"]

    def file(self, name: str) -> dict | None:
        folder = self._folders().get(name)
        if folder is None:
            return None
        return {"recipe": (folder / "recipe.yaml").read_text(encoding="utf-8"),
                "skills": {one.parent.name: one.read_text(encoding="utf-8") for one in folder.glob("skills/*/SKILL.md")}}

    def tried(self, file: dict) -> recipes.Recipe:
        """A recipe that is not saved, to try it."""
        with tempfile.TemporaryDirectory() as work:
            _write(Path(work), file["recipe"], file["skills"])
            return recipes.load(Path(work))

    def add(self, given: dict) -> dict:
        """Checked as a whole before it is kept. One with the same name is replaced."""
        import yaml

        text, skills = given.get("recipe"), given.get("skills")
        if not isinstance(text, str) or not isinstance(skills, dict) or not 0 < len(skills) <= MOST_SKILLS:
            raise recipes.RecipeError("This is not a recipe file")
        if not all(recipes.NAME.fullmatch(name) and isinstance(one, str) for name, one in skills.items()):
            raise recipes.RecipeError("Each skill needs a plain name and its instructions")
        if max(map(len, [text, *skills.values()])) > LARGEST:
            raise recipes.RecipeError("The recipe is too large")
        try:
            name = str(yaml.safe_load(text)["document"]["name"])
        except (yaml.YAMLError, KeyError, TypeError):
            raise recipes.RecipeError("The recipe needs document.name") from None
        if not recipes.NAME.fullmatch(name):
            raise recipes.RecipeError("document.name may have small letters, digits and hyphens")
        if (LIBRARY / name).exists():
            raise recipes.RecipeError("A built-in recipe has this name. Give yours another.")
        self._folder.mkdir(parents=True, exist_ok=True)
        if name not in self._folders() and len(list(self._folder.iterdir())) >= MOST:
            raise recipes.RecipeError(f"There can be at most {MOST} added recipes. Remove one first.")
        with tempfile.TemporaryDirectory(dir=self._folder) as work:
            new = Path(work) / name
            _write(new, text, skills)
            recipe = recipes.load(new)
            shutil.rmtree(self._folder / name, ignore_errors=True)
            new.rename(self._folder / name)
        return _told(name, recipe, False)

    def remove(self, name: str) -> bool:
        folder = self._folders().get(name)
        if folder is None or folder.parent == LIBRARY:
            return False
        shutil.rmtree(folder)
        return True


def _write(folder: Path, text: str, skills: dict[str, str]) -> None:
    for skill, instructions in skills.items():
        (folder / "skills" / skill).mkdir(parents=True)
        (folder / "skills" / skill / "SKILL.md").write_text(instructions, encoding="utf-8")
    (folder / "recipe.yaml").write_text(text, encoding="utf-8")


def _told(name: str, recipe: recipes.Recipe, builtin: bool) -> dict:
    return {"id": name, "title": recipe.title, "summary": recipe.summary, "limits": recipe.limits, "builtin": builtin,
            "inputs": [{"name": key} | value for key, value in recipe.inputs.items()],
            "steps": [step["says"] for step in recipe.steps]}


def _words(given, what: str) -> str:
    found = str(given or "").strip()
    if not found:
        raise recipes.RecipeError(f"Say {what}")
    return found


def make(draft: dict, name: str = "") -> dict:
    """A recipe file from a draft made on the web page. name: of the job that is edited, which keeps it.

    A draft: title, summary, limits, inputs [{label, kind}] and steps [{does, todo, uses, each, gives, fields}]. uses and
    each name an input, as "i0", or what an earlier step gave, as "s0". each, if set, repeats the step for every
    document of that input, or every item of that list. gives is "fields", "list" or "verdict".
    """
    import yaml

    try:
        title, summary, limits = (_words(draft.get(key), what) for key, what in (
            ("title", "what the job is called"), ("summary", "what it is for"), ("limits", "what it cannot do")))
        asked, todo = list(draft["inputs"]), list(draft["steps"])
        if not 0 < len(asked) <= MOST_INPUTS or not 0 < len(todo) <= MOST_SKILLS:
            raise recipes.RecipeError(f"A job takes 1 to {MOST_INPUTS} things and has 1 to {MOST_SKILLS} steps")
        return _build(title, summary, limits, asked, todo, name, draft, yaml)
    except (KeyError, TypeError, AttributeError):
        raise recipes.RecipeError("This job is not complete") from None


def _build(title, summary, limits, asked, todo, name, draft, yaml) -> dict:
    name = name or re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60].strip("-") or "recipe"
    text = {"type": "string"}
    proof = {"quote": text, "page": {"type": "integer"}}

    def form(**properties) -> dict:
        return {"type": "object", "properties": properties}

    def free(label: str, taken: set) -> str:
        """A name the model reads, not yet used."""
        found, number = label, 1
        while found in taken or found in RESERVED:
            number += 1
            found = f"{label} {number}"
        taken.add(found)
        return found

    # key: the label, what it is, and where its value is.
    known: dict[str, tuple[str, str, str]] = {}
    inputs: dict[str, dict] = {}
    labels: set[str] = set()
    for number, one in enumerate(asked):
        label, kind = _words(one.get("label"), "what each thing is that people give"), one.get("kind")
        if kind not in recipes.KINDS:
            raise recipes.RecipeError("Each thing people give is a document, several documents or text")
        key = f"i{number}"
        inputs[key] = ({"type": "array"} if kind == "documents" else {"type": "string"}) | {"title": label, "x-kind": kind}
        known[key] = (free(label, labels), kind, f"$workflow.input.{key}")

    steps, skills, verdicts = [], {}, False
    for number, one in enumerate(todo):
        key, skill = f"s{number}", f"step-{number + 1}"
        does, what = _words(one.get("does"), "what each step does"), _words(one.get("todo"), "what to do in each step")
        uses, each, gives = list(one.get("uses") or []), one.get("each") or None, one.get("gives")
        if each and each not in uses:
            uses.append(each)
        if not uses or not set(uses) <= set(known):
            raise recipes.RecipeError(f"{does}: choose what this step reads, from what comes before it")
        if each and known[each][1] not in ("documents", "list"):
            raise recipes.RecipeError(f"{does}: it can only repeat over several documents or a list")
        if gives == "fields":
            fields = [str(field).strip() for field in one.get("fields") or [] if str(field).strip()]
            if not 0 < len(fields) <= 20 or len(set(fields)) != len(fields) or set(fields) & RESERVED:
                raise recipes.RecipeError(
                    f"{does}: name 1 to 20 different things to get back, other than {', '.join(sorted(RESERVED))}")
            returns = form(**{field: text for field in fields}, **proof)
        elif gives == "list":
            returns = form(items={"type": "array", "items": form(text=text, **proof)})
        elif gives == "verdict":
            verdicts = True
            returns = form(verdict={"type": "string", "enum": ["meets", "does not", "cannot tell"]}, why=text, **proof)
        else:
            raise recipes.RecipeError(f"{does}: choose what it gives back")
        item = "document" if each and known[each][1] == "documents" else "point"
        given, used = {}, set()
        for use in uses:
            label, _, place = known[use]
            label = free(label if use != each else item, used) if use != each else item
            given[label] = "${ $item }" if use == each else "${ " + place + " }"
        work = {"call": recipes.USE_SKILL, "with": {"skill": skill, **given, "returns": returns}}
        if each:
            added = "{" + json.dumps(item) + ": $item} + ."
            work["export"] = {"as": "${ $context + {" + f"{key}: ($context.{key} + [{added}])" + "} }"}
            task = {"metadata": {"says": does}, "for": {"each": "item", "in": "${ " + known[each][2] + " }"},
                    "do": [{"work": {"metadata": {"says": does}, **work}}]}
        else:
            found = ".items" if gives == "list" else "."
            work["export"] = {"as": "${ $context + {" + f"{key}: {found}" + "} }"}
            task = {"metadata": {"says": does}, **work}
        steps.append({f"step{number + 1}": task})
        skills[skill] = (f"---\nname: {skill}\ndescription: {json.dumps(does)}\n---\n{what}\n"
                         "Copy the words of the document that you took this from exactly, and give their page. "
                         "If there are no such words, leave the quote empty and the page 0.\n")
        known[key] = (does, "list" if each or gives == "list" else "fields", f"$context.{key}")

    recipe = {
        "document": {"dsl": "1.1.0", "namespace": "added", "name": name, "version": "1.0.0", "title": title,
                     "summary": summary,
                     "metadata": {"limits": limits, "draft": draft} | ({"show": {"first": "does not"}} if verdicts else {})},
        "input": {"schema": {"document": {"type": "object", "required": list(inputs), "properties": inputs}}},
        "do": steps,
        "output": {"as": "${ $context.s" + str(len(todo) - 1) + " }"},
    }
    # Used twice, an object would be written as an alias, which a recipe may not have.
    dumper = type("Plain", (yaml.SafeDumper,), {"ignore_aliases": lambda self, data: True})
    return {"recipe": yaml.dump(recipe, Dumper=dumper, sort_keys=False, allow_unicode=True), "skills": skills}


def draft_of(file: dict) -> dict | None:
    """What a recipe file was made from, to edit it. Only if it still makes exactly this file, so that what is shown
    is what runs."""
    import yaml

    try:
        document = yaml.safe_load(file["recipe"])["document"]
        draft = document["metadata"]["draft"]
        return draft if make(draft, document["name"]) == file else None
    except (yaml.YAMLError, recipes.RecipeError, KeyError, TypeError):
        return None
