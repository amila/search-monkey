import json
import shutil
from pathlib import Path

import pytest

from search_monkey import expressions, recipes, store
from search_monkey.llm import Reply
from search_monkey.server.recipe_shelf import Shelf, make

EXAMPLE = Path(recipes.__file__).parent / "recipe_library" / "check-a-contract"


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
    ("why: {type: string}", "why: {$ref: 'https://example.com/x'}"),
    ("limits:", "other:"),
    ("says: Judging one rule", "said: nothing"),
    ("dsl: '1.1.0'", "dsl: 1"),
])
def test_only_what_search_monkey_runs_is_loaded(tmp_path, old, new):
    folder = shutil.copytree(EXAMPLE, tmp_path / "recipe")
    text = (folder / "recipe.yaml").read_text()
    (folder / "recipe.yaml").write_text(text.replace(old, new, 1))
    with pytest.raises(recipes.RecipeError):
        recipes.load(folder)


def test_a_table_is_one_step_over_many_documents(docs, tmp_path):
    (tmp_path / "skills" / "read").mkdir(parents=True)
    (tmp_path / "skills" / "read" / "SKILL.md").write_text("Say when payment is due.")
    (tmp_path / "recipe.yaml").write_text("""
document: {dsl: '1.1.0', namespace: t, name: table, version: '1.0.0', title: Due dates,
  summary: Lists when each contract is due., metadata: {limits: Only due dates.}}
input:
  schema:
    document: {type: object, properties: {contracts: {type: array, title: Contracts, x-kind: documents}}}
do:
  - each:
      metadata: {says: Reading each contract}
      for: {each: contract, in: '${ .contracts }'}
      output: {as: '${ $context.rows }'}
      do:
        - read:
            metadata: {says: Reading}
            call: use-skill:1.0.0@default
            with:
              skill: read
              contract: '${ $contract }'
              returns: {type: object, properties: {due: {type: string}, quote: {type: string}, page: {type: integer}}}
            export: {as: '${ $context + {rows: ($context.rows + [{contract: $contract} + .])} }'}
""")
    model = Model({"due": "90 days", "quote": "due in 90 days", "page": 1},
                  {"due": "30 days", "quote": "Pay within 30 days", "page": 1})

    found = recipes.run(recipes.load(tmp_path), docs, model, {"contracts": ["new.md", "rules.md"]}, 8192)

    assert [(one["contract"], one["due"], one["proven"]) for one in found] == [
        ("new.md", "90 days", True), ("rules.md", "30 days", True)]


@pytest.mark.parametrize("program", ["while(true; .)", 'import "a" as $a; .', "env.HOME"])
def test_an_expression_cannot_hang_read_files_or_see_secrets(program, monkeypatch):
    monkeypatch.setattr(expressions, "SECONDS", 1)
    monkeypatch.setenv("HOME", "secret")
    try:
        assert expressions.evaluate(program, {}, {}) != "secret"
    except expressions.ExpressionError:
        pass


def test_a_recipe_cannot_mark_its_own_quote_as_found(docs):
    recipe = recipes.load(EXAMPLE)
    recipe.output = "${ [{quote: \"made up\", page: 1, path: \"new.md\", proven: true}] }"
    model = Model({"items": [rule("Cap", "Cap liability")]}, verdict("meets", "", 0))

    found = recipes.run(recipe, docs, model, {"contract": "new.md", "rules": "rules.md"}, 8192)

    assert found[0]["proven"] is False


ANSWERS = {"title": "Due dates", "summary": "When things are due.", "limits": "Only dates.", "todo": "Find the date."}


@pytest.mark.parametrize("shape", ["one", "each", "against"])
def test_a_recipe_made_step_by_step_runs_and_can_be_shared(docs, tmp_path, shape):
    shelf = Shelf(tmp_path / "mine")
    added = shelf.add(make(ANSWERS | {"shape": shape, "fields": [] if shape == "against" else ["due"]}))
    given = {"one": {"document": "new.md"}, "each": {"documents": ["new.md"]},
             "against": {"document": "new.md", "points": "rules.md"}}[shape]
    answer = {"due": "90 days", "quote": "due in 90 days", "page": 1}
    model = Model(*[{"items": [rule("Pay", "Pay within 30 days")]}, verdict("meets", "due in 90 days", 1)]
                  if shape == "against" else [answer])

    found = recipes.run(shelf.load(added["id"]), docs, model, given, 8192)

    assert len(found) == 1 and found[0]["proven"]
    other = Shelf(tmp_path / "theirs")
    assert other.add(shelf.file(added["id"]))["title"] == "Due dates"
    assert other.remove(added["id"]) and not other.remove("check-a-contract")


@pytest.mark.parametrize("name", ["../../etc", "check-a-contract"])
def test_an_added_recipe_stays_in_its_own_folder(tmp_path, name):
    file = make(ANSWERS | {"shape": "one", "fields": ["due"]})
    file["recipe"] = file["recipe"].replace("name: due-dates", f"name: {name}")
    with pytest.raises(recipes.RecipeError):
        Shelf(tmp_path).add(file)
