"""Flows that a model draws from a description. What it says is data, and may be wrong."""

import json

import httpx
import pytest
from control_fakes import Plane

from search_monkey.control import draw
from search_monkey_connectors import flow

TOWN = "Every night get the PDFs from www.town.example/plans, and put those about housing in Homes"
FORM = {"title": "Town plans", "steps": [
    {"id": "Start", "kind": "timed", "every": "day", "at": "02:00", "day": None},
    {"id": "town", "kind": "website", "address": "https://town.example/plans", "next": "pdfs"},
    {"id": "pdfs", "kind": "keep", "kinds": ["pdf"], "words": "", "next": "which"},
    {"id": "which", "kind": "sort", "kinds": [], "words": "housing", "fits": "homes", "others": "rest"},
    {"id": "homes", "kind": "storage", "store": "homes"},
    {"id": "rest", "kind": "storage", "store": "Search Monkey"}], "cannot": ""}


def read(form=FORM, description=TOWN, places=("Homes",)):
    return draw.read(json.dumps(form), description, list(places), "America/Toronto")


def small(source, **storage):
    return {"steps": [{"id": "s", "kind": "asked"}, {"id": "a", "next": "z", **source}, {"id": "z", "kind": "storage", **storage}]}


def test_a_form_becomes_a_flow_that_can_be_saved():
    found = read()
    drawn = found["flow"]
    assert flow.check(drawn) == drawn and (found["title"], found["cannot"]) == ("Town plans", "")
    assert drawn["steps"][0] | {"x": 0, "y": 0} == {"id": "step-1", "kind": "timed", "every": "day", "at": "02:00", "day": None,
                                                    "zone": "America/Toronto", "x": 0, "y": 0}
    assert [one["store"] for one in drawn["steps"] if one["kind"] == "storage"] == ["Homes", ""]
    assert {"from": "step-1", "to": "step-2", "way": ""} in drawn["lines"]
    assert {"from": "step-4", "to": "step-6", "way": "others"} in drawn["lines"]


@pytest.mark.parametrize("said, given, kept", [
    ("from town.example/plans.", "https://www.town.example/plans/", "https://www.town.example/plans/"),
    ("the plans on town.example", "https://town.example/city/plans", "https://town.example/"),  # the rest is a guess
    ("the plans of our town", "https://town.example/plans", ""),
    ("the plans on mytown.example", "town.example", ""),
    ("the plans of our town", None, ""),
])
def test_an_address_comes_from_the_person_and_not_from_the_model(said, given, kept):
    assert read(small({"kind": "website", "address": given}), said)["flow"]["steps"][1]["address"] == kept
    links = read(small({"kind": "links", "addresses": [given, "https://made-up.example/a.pdf"]}), said)["flow"]["steps"][1]["addresses"]
    assert links == ([given] if kept == given else [])


@pytest.mark.parametrize("said, server, kept", [
    ("reports from files.town.example as ana, folder /reports/2026", ("sftp://ana@files.town.example/x", "ana", "/reports/2026/"), ("files.town.example", "ana", "/reports/2026")),
    ("what is on files.town.example:2222", ("files.town.example:2222", "admin", "/home"), ("files.town.example:2222", "", "/")),
    ("our SFTP server", (None, None, None), ("", "", "/")), ("our SFTP server", ("sftp.example.com", 5, []), ("", "", "/"))])
def test_a_server_comes_from_the_person_too(said, server, kept):
    drawn = read(small({"kind": "sftp"} | dict(zip(("address", "user", "folder"), server))), said)["flow"]["steps"][1]
    assert (drawn["address"], drawn["user"], drawn["folder"]) == kept


@pytest.mark.parametrize("said, given, kept", [
    ("what is in the Amazon bucket town-reports, folder 2026", {"service": "amazon", "bucket": "town-reports", "folder": "/2026/", "key_id": "AKIA"}, ("amazon", "town-reports", "2026", "")),
    ("our Azure container", {"service": "azure", "bucket": "docs", "address": "contoso"}, ("azure", "", "", "")),
    ("our storage", {"service": "other"}, ("other", "", "", "")), ("a bucket", {"service": "x", "bucket": 5}, ("amazon", "", "", ""))])
def test_a_bucket_comes_from_the_person_too(said, given, kept):
    drawn = read(small({"kind": "bucket"} | given), said)["flow"]["steps"][1]
    assert (drawn["service"], drawn["bucket"], drawn["folder"], drawn["key_id"]) == kept and drawn["address"] == "" and drawn["open"] is False


@pytest.mark.parametrize("wrong", [
    "I cannot do that", "{", '{"steps": 3}', '{"steps": [1]}', "[" * 100_000 + "{}",
    json.dumps({"steps": FORM["steps"][:1]}),  # only a start
    json.dumps({"steps": [*FORM["steps"], {"id": "again", "kind": "asked"}, {"id": "b", "kind": "website", "next": "again"}, 7]}),
    json.dumps({"steps": [*FORM["steps"], FORM["steps"][-1]]}),
    json.dumps(small({"kind": "ftp", "address": "a"})),
    json.dumps({"steps": [{"id": "a", "kind": "website", "next": "b"}, {"id": "b", "kind": "keep", "next": "b"}]}),  # round and round
    json.dumps({"steps": [{"id": "a", "kind": "website", "next": "b"}, {"id": "b", "kind": "keep", "words": "x", "next": "b"}]}),
    json.dumps(small({"kind": "website", "address": "", "password": "x"})),
    json.dumps(small({"kind": "website", "address": ""}, store="Secret")),
    json.dumps(small({"kind": "website", "address": ""}, pattern="{secret}")),
])
def test_what_is_not_a_flow_is_refused(wrong):
    with pytest.raises(ValueError):
        draw.read(wrong, TOWN, ["Homes"], "UTC")


def test_what_a_small_model_forgets_is_filled_in():
    """As Qwen3.5 4B answered: two ways where one is right, a step without conditions, and a step that nothing leads to."""
    drawn = read({"steps": [{"id": "source", "kind": "website", "address": "", "next": "housing,rest"},
                            {"id": "housing", "kind": "sort", "kinds": [], "words": "housing", "fits": "Homes", "others": "rest"},
                            {"id": "rest", "kind": "sort", "kinds": [], "words": "", "fits": "nowhere", "others": "rest"},
                            {"id": "lost", "kind": "keep", "kinds": ["pdf"], "next": "h"},
                            {"id": "here", "kind": "storage"}, {"id": "h", "kind": "storage", "store": "Homes", "pattern": ""}]})["flow"]
    kinds = {one["id"]: one.get("store", one["kind"]) for one in drawn["steps"]}
    assert drawn["steps"][0]["every"] == "week" and drawn["steps"][1]["address"] == ""
    assert [(kinds[one["from"]], one["way"], kinds[one["to"]]) for one in drawn["lines"]] == [
        ("timed", "", "website"), ("website", "", "sort"), ("sort", "fits", "Homes"), ("sort", "others", "")]
    alone = read({"steps": [{"id": "a", "kind": "links"}]})["flow"]
    assert [one["kind"] for one in alone["steps"]] == ["timed", "links", "storage"] and alone["steps"][1]["addresses"] == []


def test_thinking_and_fences_around_the_form_are_left_out():
    assert draw.read(f"<think>{{hm}}</think>```json\n{json.dumps(FORM)}\n```", TOWN, ["Homes"], "UTC")["title"] == "Town plans"


REPLIES = {
    "ollama": lambda text: {"message": {"content": text}, "prompt_eval_count": 900, "eval_count": 100},
    "gemini": lambda text: {"candidates": [{"content": {"parts": [{"text": "hm", "thought": True}, {"text": text}]}}],
                            "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 100}},
    "openai": lambda text: {"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 900, "completion_tokens": 100}},
    "anthropic": lambda text: {"content": [{"type": "text", "text": text}], "usage": {"input_tokens": 900, "output_tokens": 100}},
}


def drawn_by(tmp_path, kind, *texts):
    """A plane whose only model says these texts, one after the other; and what it was asked."""
    asked, left = [], list(texts)

    def upstream(request):
        asked.append(request)
        return httpx.Response(200, json=REPLIES[kind](left.pop(0)))

    plane = Plane(tmp_path, upstream=upstream)
    if kind != "ollama":
        made = plane.client("admin").put(f"/api/providers/{kind}", json={"kind": kind, "key": "sk-secret", **({"answer_models": ["gpt-x"]} if kind == "openai" else {})})
        assert made.status_code == 200, made.text
    return plane, asked


@pytest.mark.parametrize("kind", REPLIES)
def test_each_kind_of_provider_can_draw(tmp_path, kind):
    places = [{**one, **({"store": "Search Monkey"} if one["id"] == "homes" else {})} for one in FORM["steps"]]
    plane, asked = drawn_by(tmp_path, kind, "Sorry", json.dumps(FORM | {"steps": places}))
    client = plane.client("operator")
    found = client.post("/api/drawings", json={"description": TOWN, "zone": "Europe/Berlin"})
    assert found.status_code == 200 and found.json()["title"] == "Town plans"
    assert found.json()["flow"]["steps"][0]["zone"] == "Europe/Berlin"
    assert len(asked) == 2 and TOWN in json.loads(f'"{asked[0].content.decode().split("Description: ")[-1].split(chr(34))[0]}"')
    assert client.get("/api/drawings").json()["provider"] == kind
    logged = plane.db.rows("SELECT * FROM audit WHERE action = 'draw flow'")
    assert len(logged) == 1 and logged[0]["detail"].endswith(", 2000 tokens") and "town" not in logged[0]["detail"]
    assert client.get("/api/connectors").json()["connectors"] == []  # a draft, and nothing else


def test_the_model_is_told_only_of_storage_that_the_person_may_use(tmp_path):
    plane, asked = drawn_by(tmp_path, "gemini", json.dumps(small({"kind": "website", "address": ""})))
    plane.connectors.places = lambda groups=None: ["Homes"]
    assert plane.client("operator").post("/api/drawings", json={"description": TOWN}).status_code == 200
    sent = asked[0].content.decode()
    assert "Homes" in sent and "sk-secret" not in sent and asked[0].headers["x-goog-api-key"] == "sk-secret"


def test_when_it_does_not_work(tmp_path):
    plane, _ = drawn_by(tmp_path, "gemini", "no", "no", "no")
    client = plane.client("operator")
    ask = lambda **data: client.post("/api/drawings", json=data)  # noqa: E731
    failed = ask(description=TOWN)
    assert failed.status_code == 400 and "other words" in failed.json()["error"]
    for wrong in ({}, {"description": " "}, {"description": "x" * 5000}, {"description": TOWN, "zone": "Mars"}, {"description": 3},
                  {"description": TOWN, "provider": "nobody"}, {"description": TOWN, "flow": "x"}):
        assert ask(**wrong).status_code == 400, wrong
    plane.http._transport = httpx.MockTransport(lambda request: httpx.Response(400, json={"error": {"message": "bad key sk-secret"}}))
    failed = ask(description=TOWN)
    assert failed.status_code == 502 and "sk-secret" not in failed.text
    assert plane.client("viewer").post("/api/drawings", json={"description": TOWN}).status_code == 403


def test_it_uses_search_monkeys_own_model(tmp_path):
    plane, asked = drawn_by(tmp_path, "openai", json.dumps(small({"kind": "website", "address": ""})))
    admin, operator = plane.client("admin"), plane.client("operator")
    admin.put("/api/providers/anthropic", json={"kind": "anthropic", "key": "k"})
    for name in ("One", "Two"):
        plane.create(name=name, provider="anthropic", model="claude-opus-5-6")
    own = lambda: operator.get("/api/providers").json()["own_model"]  # noqa: E731
    first = {"provider": "openai", "model": "gpt-x"}
    # The first that was added, whatever agents use or is added later.
    assert own() == {"chosen": None, "usual": first} and operator.get("/api/drawings").json() == first

    chosen = {"provider": "ollama", "model": "qwen3.5:9b"}
    assert admin.put("/api/own-model", json=chosen).json() == {"chosen": chosen, "usual": first}
    assert own()["chosen"] == chosen and operator.get("/api/drawings").json() == chosen
    assert plane.db.rows("SELECT detail FROM audit WHERE action = 'set own model'") == [{"detail": "qwen3.5:9b of ollama"}]
    # It cannot be taken away unnoticed.
    kept = admin.put("/api/providers/ollama", json={"answer_models": ["other"]})
    assert kept.status_code == 409 and "own work" in kept.json()["error"]
    assert admin.delete("/api/providers/ollama").status_code == 409

    for wrong in ({}, {"provider": "ollama"}, {"provider": "ollama", "model": None}, {"provider": "nobody", "model": "m"},
                  {"provider": "ollama", "model": "gpt-x"}, chosen | {"key": "k"}):
        assert admin.put("/api/own-model", json=wrong).status_code == 400, wrong
    assert own()["chosen"] == chosen
    assert operator.put("/api/own-model", json=chosen).status_code == 403

    admin.put("/api/own-model", json=first)
    assert operator.post("/api/drawings", json={"description": TOWN}).status_code == 200 and json.loads(asked[0].content)["model"] == "gpt-x"
    assert admin.put("/api/own-model", json={"provider": None, "model": None}).json() == {"chosen": None, "usual": first}
    assert admin.delete("/api/providers/openai").status_code == 200
    assert operator.get("/api/drawings").json()["provider"] == "anthropic"


def test_a_choice_stays_when_a_later_version_no_longer_lists_it(tmp_path):
    plane, _ = drawn_by(tmp_path, "ollama")
    plane.db.write("INSERT INTO choices VALUES ('own_model', ?)", json.dumps({"provider": "ollama", "model": "old"}))
    assert "old" in plane.client("operator").get("/api/providers").json()["providers"][0]["answer_models"]
    assert plane.client("operator").get("/api/drawings").json() == {"provider": "ollama", "model": "old"}


def test_a_step_that_converts():
    drawn = read(small({"kind": "website", "address": ""}) | {"steps": [
        {"id": "a", "kind": "website", "address": "", "next": "b"}, {"id": "b", "kind": "markdown", "next": "c"}, {"id": "c", "kind": "storage"}]})["flow"]
    assert [one["kind"] for one in drawn["steps"]] == ["timed", "website", "markdown", "storage"] and len(drawn["lines"]) == 3


def test_a_start_by_an_event():
    def drawn(start, source):
        found = draw.read(json.dumps({"steps": [{"id": "s", "kind": start}, source | {"id": "a", "next": "z"}, {"id": "z", "kind": "storage"}]}),
                          "files.example.com and a.example", [], "UTC")
        return found["flow"]["steps"][0]["kind"], found["flow"]["steps"][0].get("every"), found["cannot"]

    server, site = {"kind": "sftp", "address": "files.example.com", "user": ""}, {"kind": "website", "address": "a.example"}
    assert drawn("appears", server) == ("appears", None, "") and drawn("called", site) == ("called", None, "")
    kind, every, cannot = drawn("appears", site)
    assert (kind, every) == ("timed", "hour") and "every hour" in cannot


@pytest.mark.parametrize("said, given, kept", [
    ("Get the files in https://drive.google.com/drive/folders/1AbC_d-EfGh", {"address": "https://drive.google.com/drive/folders/1AbC_d-EfGh"},
     ["google", "https://drive.google.com/drive/folders/1AbC_d-EfGh", "", ""]),
    ("Get our files from Google Drive", {"address": "https://drive.google.com/drive/folders/made-up-one"}, ["google", "", "", ""]),
    ("Get our files from SharePoint", {"service": "microsoft", "address": ""}, ["microsoft", "", "", ""]),
])
def test_a_drive_comes_from_the_person_too(said, given, kept):
    source = read(small({"kind": "drive", **given}), said)["flow"]["steps"][1]
    assert [source[key] for key in ("service", "address", "user", "tenant")] == kept
