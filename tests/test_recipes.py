import json
import shutil
from pathlib import Path

import pytest

from search_monkey import recipes, store
from search_monkey.llm import Reply

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "recipes" / "check-a-contract"


class Model:
    def __init__(self, *replies):
        self.replies = [Reply(json.dumps(one), [], 1, 1) for one in replies]

    def chat(self, messages, tools=None, schema=None):
        return self.replies.pop(0)


@pytest.fixture
def docs(conn):
    store.replace_document(conn, store.Document("rules.md", "1", "Rules"), ["Pay within 30 days. Cap liability."])
    store.replace_document(conn, store.Document("new.md", "2", "New"), ["Payment is due in 90 days."])
    return conn


def rule(text, quote):
    return {"text": text, "quote": quote, "page": 1}


def verdict(word, quote, page):
    return {"verdict": word, "why": "because", "quote": quote, "page": page}


def test_every_rule_is_judged_and_quotes_are_checked(docs):
    model = Model(
        {"items": [rule("Cap liability", "Cap liability"), rule("Pay in 30 days", "Pay within 30 days")]},
        verdict("meets", "Liability is capped.", 1),
        verdict("does not", "due in  90 days", 1),
    )
    recipe = recipes.load(EXAMPLE)

    found = recipes.run(recipe, docs, model, {"contract": "new.md", "rules": "rules.md"}, 8192)

    assert [(one["verdict"], one["proven"]) for one in found] == [("does not", True), ("meets", False)]
    assert "Check this one yourself" in recipes.report(recipe, found)


def test_a_long_document_is_refused_and_not_cut(docs):
    with pytest.raises(recipes.RecipeError, match="too long"):
        recipes.run(recipes.load(EXAMPLE), docs, Model(), {"contract": "new.md", "rules": "rules.md"}, 8)


@pytest.mark.parametrize(("old", "new"), [
    ("call: use-skill:1.0.0@default\n      with", "run: {shell: {command: ls}}\n      with"),
    ("skill: list-the-rules", "skill: ../../secret"),
    ("answers: [meets, does not, cannot tell]", "answers: [meets]\n              also: this"),
])
def test_only_what_search_monkey_runs_is_loaded(tmp_path, old, new):
    folder = shutil.copytree(EXAMPLE, tmp_path / "recipe")
    text = (folder / "recipe.yaml").read_text()
    (folder / "recipe.yaml").write_text(text.replace(old, new, 1))
    with pytest.raises(recipes.RecipeError):
        recipes.load(folder)
