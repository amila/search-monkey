import json
import shutil
from pathlib import Path

import pytest

from search_monkey import expressions, recipes, store
from search_monkey.llm import Reply
from search_monkey.server.job_drawer import draw
from search_monkey.server.recipe_shelf import Shelf, draft_of, make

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


def test_an_expression_opens_no_file(tmp_path, monkeypatch):
    (tmp_path / "x.json").write_text('{"found": 1}')
    (tmp_path / "x.jq").write_text('def f: {"found": 1};')
    place = '{search: "%s"}' % tmp_path
    for start in ("", '# "\n', '# \\\n" \n', '"" as $a | # "\n'):
        for program in (f'{start}import "x" as $x {place}; $x::x', f'{start}include "x" {place}; f'):
            with pytest.raises(expressions.ExpressionError):
                expressions.evaluate(program, {}, {})
    monkeypatch.setattr(expressions, "FILES", expressions.re.compile("(?!)"))  # and if a word slips through
    with pytest.raises(expressions.ExpressionError):
        expressions.evaluate(f'import "x" as $x {place}; $x::x', {}, {})
    assert expressions.evaluate('"import # this" # a note\n| length', {}, {}) == 13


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


def draft(inputs, *steps):
    return {"title": "Due dates", "summary": "When things are due.", "limits": "Only dates.",
            "inputs": [{"label": label, "kind": kind} for label, kind in inputs], "steps": list(steps)}


def step(does, uses, gives="fields", each=None):
    return {"does": does, "todo": "Find it.", "uses": uses, "each": each, "gives": gives, "fields": ["due"]}


ONE = draft([("Contract", "document")], step("Read", ["i0"]))


def test_a_job_with_its_own_steps_runs_can_be_edited_and_shared(docs, tmp_path):
    made = draft([("Contracts to include", "documents"), ("Rules", "document")],
                 step("List the rules", ["i1"], "list"),
                 step("Judge each contract", ["i0", "s0"], "verdict", each="i0"),
                 step("Sum up", ["s1"]))
    shelf = Shelf(tmp_path / "mine")
    added = shelf.add(make(made))
    model = Model({"items": [rule("Pay", "Pay within 30 days")]}, verdict("does not", "due in 90 days", 1),
                  {"due": "90 days", "quote": "due in 90 days", "page": 1})
    seen = []
    chat = model.chat
    model.chat = lambda messages, tools=None, schema=None: seen.append(messages[1]["content"]) or chat(messages)

    found = recipes.run(shelf.load(added["id"]), docs, model, {"i0": ["new.md"], "i1": "rules.md"}, 8192)

    assert found[0]["due"] == "90 days" and found[0]["proven"]
    assert "document (new.md)" in seen[1] and "Pay within 30 days" in seen[1] and "does not" in seen[2]
    assert draft_of(shelf.file(added["id"])) == made
    assert shelf.add(make(made | {"title": "Renamed"}, added["id"]))["id"] == added["id"]
    other = Shelf(tmp_path / "theirs")
    assert other.add(shelf.file(added["id"]))["title"] == "Renamed"
    assert other.remove(added["id"]) and not other.remove("check-a-contract")


def test_a_draft_that_does_not_match_what_runs_is_not_offered_for_editing():
    file = make(ONE)
    file["skills"]["step-1"] += "Also something else."
    assert draft_of(file) is None


@pytest.mark.parametrize("changed", [
    step("Read", []), step("Read", ["s0"]), step("Read", ["i0"], each="i0"), step("Read", ["i0"], "other"),
])
def test_a_step_that_cannot_run_is_said_when_saving(changed):
    with pytest.raises(recipes.RecipeError):
        make(draft([("Contract", "document")], changed))


@pytest.mark.parametrize("name", ["../../etc", "check-a-contract"])
def test_an_added_recipe_stays_in_its_own_folder(tmp_path, name):
    file = make(ONE)
    file["recipe"] = file["recipe"].replace("name: due-dates", f"name: {name}")
    with pytest.raises(recipes.RecipeError):
        Shelf(tmp_path).add(file)


# --- a job written from a description

FILLED = {"cannot": "", "title": "Check a lease", "summary": "Checks a lease.", "limits": "No legal advice.",
          "inputs": [{"label": "Lease", "kind": "document"}],
          "steps": [{"does": "List", "todo": "List the terms.", "uses": ["i0"], "each": "", "gives": "list", "fields": ["x"]},
                    {"does": "Judge", "todo": "Judge each.", "uses": ["i0"], "each": "s0", "gives": "verdict", "fields": []}]}


class Writer:
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def chat(self, messages, tools=None, schema=None):
        self.asked.append(messages)
        return Reply(json.dumps(self.replies.pop(0)), [], 1, 1)


def test_a_model_writes_a_job_that_the_shelf_accepts():
    model = Writer(FILLED)
    found = draw(model, "Check our leases")
    assert found["draft"]["steps"][1]["uses"] == ["i0", "s0"] and found["draft"]["steps"][0]["fields"] == []
    assert make(found["draft"]) and "Description: Check our leases" in model.asked[0][1]["content"]


def test_a_wrong_reply_is_told_to_the_model_once():
    loose = FILLED | {"steps": [FILLED["steps"][0], FILLED["steps"][1] | {"each": ""}]}  # nothing reads the first step
    model = Writer(loose, FILLED)
    assert draw(model, "Check", {"title": "Old"})["draft"]["title"] == "Check a lease"
    assert "read by a later step" in model.asked[1][-1]["content"] and "The job now" in model.asked[1][1]["content"]
    with pytest.raises(ValueError, match="did not manage"):
        draw(Writer({}, {}), "Check")
    with pytest.raises(ValueError, match="Say in up to"):
        draw(Writer(), " ")
