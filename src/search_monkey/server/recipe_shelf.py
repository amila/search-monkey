"""The recipes an agent has: the built-in ones, and those added to it, from a file or made step by step.

A recipe file, to add or to share, is JSON: {"recipe": "<the text of recipe.yaml>", "skills": {"name": "<SKILL.md>"}}.
"""

import re
import shutil
import tempfile
from pathlib import Path

from .. import recipes

LIBRARY = Path(__file__).resolve().parent.parent / "recipe_library"
MOST = 30  # recipes added to one agent
MOST_SKILLS = 20
LARGEST = 100 * 1024  # characters in one file of a recipe
SHAPES = ("one", "each", "against")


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

    def file(self, name: str) -> dict | None:
        folder = self._folders().get(name)
        if folder is None:
            return None
        return {"recipe": (folder / "recipe.yaml").read_text(encoding="utf-8"),
                "skills": {one.parent.name: one.read_text(encoding="utf-8") for one in folder.glob("skills/*/SKILL.md")}}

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
            for skill, instructions in skills.items():
                (new / "skills" / skill).mkdir(parents=True)
                (new / "skills" / skill / "SKILL.md").write_text(instructions, encoding="utf-8")
            (new / "recipe.yaml").write_text(text, encoding="utf-8")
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


def _told(name: str, recipe: recipes.Recipe, builtin: bool) -> dict:
    return {"id": name, "title": recipe.title, "summary": recipe.summary, "limits": recipe.limits, "builtin": builtin,
            "inputs": [{"name": key} | value for key, value in recipe.inputs.items()],
            "steps": [step["says"] for step in recipe.steps]}


def make(answers: dict) -> dict:
    """A recipe file from the answers of someone who made one step by step.

    shape: "one" asks about one document, "each" the same of several documents (a table), "against" checks a
    document against the points listed in another.
    """
    import yaml

    said = lambda key: str(answers.get(key) or "").strip()
    title, summary, limits, todo, shape = (said(key) for key in ("title", "summary", "limits", "todo", "shape"))
    fields = [str(one).strip() for one in answers.get("fields") or [] if str(one).strip()]
    if not (title and summary and limits and todo and shape in SHAPES):
        raise recipes.RecipeError("Answer every question first")
    if shape != "against" and not fields:
        raise recipes.RecipeError("Name at least one thing to get back")
    if len(fields) > 20 or len(set(fields)) != len(fields) or {"quote", "page", "document"} & set(fields):
        raise recipes.RecipeError("Name up to 20 different things, other than quote, page and document")
    name = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60].strip("-") or "recipe"

    text = {"type": "string"}
    proof = {"quote": text, "page": {"type": "integer"}}

    def form(**properties) -> dict:
        return {"type": "object", "properties": properties}

    def step(says: str, skill: str, returns: dict, **given) -> dict:
        return {"metadata": {"says": says}, "call": recipes.USE_SKILL,
                "with": {"skill": skill, **given, "returns": returns}}

    def loop(says: str, each: str, over: str, inner: dict) -> dict:
        kept = "${ $context + {rows: ($context.rows + [{" + each + ": $" + each + "} + .])} }"
        return {"metadata": {"says": says}, "for": {"each": each, "in": over}, "output": {"as": "${ $context.rows }"},
                "do": [{"work": inner | {"export": {"as": kept}}}]}

    def skill(skill_name: str, instructions: str) -> str:
        return (f"---\nname: {skill_name}\ndescription: {summary!r}\n---\n{instructions}\n"
                "Copy the words of the document that you took this from exactly, and give their page. "
                "If there are no such words, leave the quote empty and the page 0.\n")

    def document(label: str) -> dict:
        return {"type": "string", "title": label, "x-kind": "document"}

    answer = form(**{field: text for field in fields}, **proof)
    skills = {"do-the-job": skill("do-the-job", todo)}
    if shape == "one":
        inputs = {"document": document("The document")}
        steps = [{"read": step("Reading the document", "do-the-job", answer, document="${ .document }")}]
    elif shape == "each":
        inputs = {"documents": {"type": "array", "title": "The documents", "x-kind": "documents"}}
        steps = [{"readEach": loop("Reading each document", "document", "${ .documents }",
                                   step("Reading", "do-the-job", answer, document="${ $document }"))}]
    else:
        inputs = {"document": document("The document to check"), "points": document("What to check it against")}
        skills["list-the-points"] = skill(
            "list-the-points", "List every point that another document has to keep, one item for each, "
            "each said so that it can be understood alone.")
        judged = form(verdict={"type": "string", "enum": ["meets", "does not", "cannot tell"]}, why=text, **proof)
        steps = [
            {"listPoints": step("Reading what to check against", "list-the-points",
                                form(items={"type": "array", "items": form(text=text, **proof)}), points="${ .points }")},
            {"checkEach": loop("Checking each point", "point", "${ .items }",
                               step("Judging one point", "do-the-job", judged, point="${ $point }",
                                    document="${ $workflow.input.document }"))},
        ]
    recipe = {
        "document": {"dsl": "1.1.0", "namespace": "added", "name": name, "version": "1.0.0", "title": title,
                     "summary": summary,
                     "metadata": {"limits": limits} | ({"show": {"first": "does not"}} if shape == "against" else {})},
        "input": {"schema": {"document": {"type": "object", "required": list(inputs), "properties": inputs}}},
        "do": steps,
    }
    # Dumped twice used objects would become aliases, which a recipe may not have.
    dumper = type("Plain", (yaml.SafeDumper,), {"ignore_aliases": lambda self, data: True})
    return {"recipe": yaml.dump(recipe, Dumper=dumper, sort_keys=False, allow_unicode=True), "skills": skills}
