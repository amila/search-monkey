"""Ways of cutting that a model works out: recipes, how they are judged, and the agent that uses them."""

import json
import time
from pathlib import Path

import pytest
from conftest import make_pdf
from test_ingestion import until
from test_meaning import conn, ours  # noqa: F401 (fixtures)

from search_monkey import chunks, meaning, store
from search_monkey.chunks import Recipe, by_recipe, recipe
from search_monkey.llm import LLMError, Reply
from search_monkey.server import designer
from search_monkey.server import ingestion as module
from search_monkey.server.agent_config import load_agent
from search_monkey.server.ingestion import Ingestion

TOPICS = [f"{a}{b}" for a in ("ab", "ec", "id", "of", "ug", "yk", "ar", "en",
                                "im", "ol", "ub", "yr", "as", "et", "iz", "op") for b in ("lom", "nat", "ped", "ris", "sut", "vag")]


def pages(topics):
    """Many entries on a page, each about one thing. And pages that only name a few of them, which are nearer to a
    question than a piece with many entries is."""
    named = [f"Annex. We thank all who helped with {a}, {b} and {c}. " + "It was a long year for everybody. " * 6
             for a, b, c in zip(topics[::3], topics[1::3], topics[2::3])]
    return named + ["\n".join(f"Entry {n + 1}\nThe {topic} is due in {n + 3} days, as the office for {topic} has decided. Whoever is late has to say why."
                      for n, topic in enumerate(topics[at : at + 6])) for at in range(0, len(topics), 6)]


class Embedder:
    """A piece is as close to a question as its share of the words. So the smaller the piece, the better."""

    def __init__(self):
        self.away = False

    def embed(self, texts, query=False):
        if self.away:
            raise LLMError("no such model")
        rows = []
        for text in texts:
            row = [0.01 + len(text) / 500] + [float(text.count(topic)) for topic in TOPICS]
            rows.append(row)
        return rows


class Model:
    model = "fake"

    def __init__(self, *recipes, quote=None):
        self.recipes, self.quote, self.proposals = list(recipes), quote, []

    def chat(self, messages, tools=None, schema=None):
        said = messages[1]["content"]
        if schema == designer.QUESTION_SCHEMA:
            if "Annex" in said:
                return Reply(json.dumps({"question": "", "quote": ""}))
            topic = said.split("The ")[1 + len(said) % 5].split()[0]
            return Reply(json.dumps({"question": f"When must I do the {topic}?", "quote": self.quote or f"The {topic} is due"}))
        if schema == designer.PROPOSE_SCHEMA:
            self.proposals.append(said)
            return Reply(json.dumps({"recipes": self.recipes}))
        return Reply(json.dumps({"title": "T", "doc_type": "", "doc_date": "", "summary": "S"}))


ENTRIES = {"size": 300, "overlap": 0, "unit": "sentences", "starts": ["Entry #"], "context": ["heading"], "reason": "One entry, one thing."}


def test_a_recipe_is_checked():
    assert recipe({"size": 500, "overlap": 0, "starts": ["Art. #", " Art. # "]}) == Recipe(500, 0, "sentences", ("Art. #",))
    for wrong in ([], {"size": 50}, {"size": True}, {"size": 400, "overlap": 300}, {"unit": "code"}, {"starts": "Q:"}, {"starts": [""]},
                  {"starts": ["x" * 61]}, {"starts": [1]}, {"context": ["title"]}, {"python": "import os"}):
        with pytest.raises(ValueError):
            recipe(wrong)


@pytest.mark.parametrize("like, yes, no", [
    ("Article #", ["Article 4", "Article 4.2: Leave", "Article  12)"], ["Article", "article 4", "See Article 4", "Article 4a"]),
    ("#.#", ["4.2 Scope", "4.2.1"], ["4 Scope", "2022", "x 4.2"]),
    ("Section @", ["Section B", "Section XIV: End"], ["Section Bee"]),
    ("Q:", ["Q: How?", "Q:how"], ["Q. How"]),
    ("CAPITALS", ["PART TWO: LEAVE"], ["Part Two", "A.", "12"]),
    ("a.c (*", ["a.c (*x"], ["abc (*"]),
])
def test_how_lines_begin(like, yes, no):
    start = chunks._start(like)
    assert [line for line in yes if not start(line)] == [] == [line for line in no if start(line)]


def test_no_beginning_takes_forever():
    for like in ("#.#" * 20, "# " * 30, "@" * 60, "#" * 60, " @ #" * 15):
        for line in ("1." * 20000, "1 " * 20000, "I" * 40000, " " * 40000):
            began = time.monotonic()
            chunks._start(like)(line)
            assert time.monotonic() - began < 1, like


def test_cutting_by_recipe():
    text = "RULES\nArticle 1\n" + "Staff may travel by train. " * 5 + "\nArticle 2\n" + "Meals are paid at noon. " * 30
    found = by_recipe(text, Recipe(400, 60, "sentences", ("Article #",)))
    assert text[found[0][0] : found[0][1]].startswith("RULES\nArticle 1") and "Article 2" not in text[: found[0][1]]
    assert [heading for *_, heading in found] == ["Article 1"] + ["Article 2"] * (len(found) - 1) and len(found) > 2
    assert all(stop - start <= 401 and text[stop - 1] == "." for start, stop, _ in found)
    assert found[2][0] < found[1][1]  # what is shared
    assert by_recipe(" \n ", Recipe(starts=("Article #",))) == []
    # What a model would leave out unasked is a piece of its own.
    figures = "1,234,567 " * 390
    assert len(by_recipe(figures, Recipe(4000, 0, "words"))) == 2
    # The model is told what the piece belongs to.
    made = Recipe(context=("opening", "heading"))
    assert chunks.before(made, "Handbook\n  of 2024", "Article 1") == "Handbook of 2024\nArticle 1\n"
    assert chunks.before(None, "Handbook") == "" and "Article #" in chunks.describe(Recipe(starts=("Article #",)))


@pytest.fixture
def library(conn):  # noqa: F811
    for n in range(4):
        store.replace_document(conn, store.Document(f"d/{n}.pdf", f"h{n}", str(n)), pages(TOPICS[n * 24 : n * 24 + 24]))
    return conn


def test_the_best_way_wins_on_questions_the_model_never_saw(library):
    model = Model({"size": 3}, ENTRIES)
    found = designer.Design(library, model, Embedder()).run()
    assert found["way"]["recipe"]["starts"] == ["Entry #"] and found["custom"]["reason"] == "One entry, one thing."
    assert found["verdict"] == "better" and found["custom"]["first"] == found["held_back"] == 8
    assert "size must be" in model.proposals[1]  # it is told what was not usable
    hidden = [one["question"] for one in found["questions"] if one["held_back"]]
    shown = [one["question"] for one in found["questions"] if not one["held_back"]]
    assert len(hidden) == found["held_back"]
    assert not any(question in text for text in model.proposals for question in set(hidden) - set(shown))


def test_a_way_that_is_no_better_is_not_used(library):
    class Same(Embedder):
        def embed(self, texts, query=False):
            return [[1.0, 0.0]] * len(texts)

    found = designer.Design(library, Model(ENTRIES), Same()).run()
    assert found["verdict"] == "no" and found["way"]["recipe"] is None


def test_what_cannot_be_judged_is_said(library):
    with pytest.raises(ValueError, match="usable questions"):  # none of them is about what is there
        designer.Design(library, Model(ENTRIES, quote="made up"), Embedder()).run()
    with pytest.raises(ValueError, match="no usable way"):
        designer.Design(library, Model({"python": "import os"}), Embedder()).run()

    def stop():
        raise designer.Stopped

    with pytest.raises(designer.Stopped):
        designer.Design(library, Model(ENTRIES), Embedder(), stop).run()


def test_an_agent_works_out_its_own_way(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    docs.mkdir()
    for n in range(4):
        (docs / f"{n}.pdf").write_bytes(make_pdf([page.split("\n") for page in pages(TOPICS[n * 24 : n * 24 + 24])] + [[str(n)]]))
    path = tmp_path / "agent.yaml"
    path.write_text("datasources: [docs]\nagent_workspace: out\nsearch: {by: meaning, chunks: custom}\ningest: {summaries: false, watch_minutes: 0.005}\n")
    config, embedder, seen = load_agent(path), Embedder(), []

    class Watched(Model):
        def chat(self, *args, **options):
            # It answers meanwhile, with passages.
            rows, waiting = meaning.Search(config.settings, embedder).pages(store.snapshot(config.settings.index_path), TOPICS[0], None, 3)
            seen.append((len(rows), waiting, chunks.settled(config.settings).chunks))
            return super().chat(*args, **options)

    monkeypatch.setattr(module, "build_embedder", lambda settings: embedder)
    ingestion = Ingestion(config, Watched(ENTRIES))
    monkeypatch.setattr(ingestion, "_new_files", lambda since: False)
    ingestion.start()
    try:
        done = until(lambda: (found := ingestion.design()["design"]) and found["use"] and not found["next"] and found)
        assert done["use"]["recipe"]["starts"] == ["Entry #"] and done["count"] == 4
        assert seen and all(one == (3, [], "passages") for one in seen)
        settings = chunks.settled(config.settings)
        assert settings.recipe.starts == ("Entry #",) and "custom" in meaning.model_id(config.settings)
        until(lambda: len(list(Path(tmp_path / "out" / "lancedb").glob("m*.lance"))) == 1)  # those of before are gone
        rows, waiting = meaning.Search(config.settings, embedder).pages(store.snapshot(settings.index_path), TOPICS[0], None, 1)
        assert waiting == [] and "Entry 1" in rows[0]["snippet"] and "Entry 2" not in rows[0]["snippet"]
        # Not again by itself, but when asked. If it fails, the way of before stays.
        calls = len(seen)
        time.sleep(1)
        assert len(seen) == calls
        ingestion._llm.quote = "made up"
        ingestion.redesign()
        until(lambda: "note" in ingestion.design()["design"] and not ingestion.design()["design"]["next"])
        assert chunks.settled(config.settings) == settings
    finally:
        ingestion.stop()


def test_a_damaged_design_is_as_good_as_none(ours, tmp_path):  # noqa: F811
    from dataclasses import replace

    custom = replace(ours, chunks="custom", data_dir=tmp_path)
    assert chunks.settled(custom).chunks == "passages"
    for text in ("{", "[]", '{"use": {"chunks": "x"}}', '{"use": {"chunks": "custom", "recipe": {"size": 1}}}'):
        (tmp_path / chunks.DESIGN).write_text(text)
        assert chunks.settled(custom).chunks == "passages"
