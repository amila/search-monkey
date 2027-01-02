"""Adding a model provider: the check of a key, and finding and setting up an Ollama."""

import json
import time

import httpx
import pytest
from control_fakes import Plane

from search_monkey.config import KNOWN_ANSWER_MODELS
from search_monkey.control import first_run

KEY = "sk-very-secret"


class World:
    """What answers outside: by method, host and path. Anything else cannot be reached."""

    def __init__(self, **answers):
        self.answers, self.asked = {}, []

    def __call__(self, request):
        self.asked.append(request)
        found = self.answers.get(f"{request.method} {request.url.host}{request.url.path}")
        if found is None:
            raise httpx.ConnectError("no")
        return httpx.Response(200, json=found) if isinstance(found, dict | list) else found

    def ollama(self, host, *models):
        self.answers[f"GET {host}/api/tags"] = {"models": [{"name": name} for name in models]}


@pytest.fixture
def world():
    return World()


@pytest.fixture
def plane(tmp_path, world):
    return Plane(tmp_path, upstream=world)


def check(plane, kind, key=KEY, **more):
    return plane.client("admin").post("/api/provider-check", json={"kind": kind, "key": key} | more)


def test_a_key_is_checked_and_nothing_is_saved(plane, world):
    world.answers["GET generativelanguage.googleapis.com/v1beta/models"] = {"models": [
        {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-3-pro-image", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-embedding-2", "supportedGenerationMethods": ["embedContent"]}]}
    world.answers["GET api.cohere.com/v1/models"] = {"models": [
        {"name": "command-a", "endpoints": ["chat"]}, {"name": "embed-v5.0-fast", "endpoints": ["embed"]}, {"name": "old", "endpoints": []}]}
    world.answers["GET api.anthropic.com/v1/models"] = {"data": [{"id": "claude-opus-5-6"}]}
    found = check(plane, "gemini").json()
    assert found["works"] and found["models"] == [
        {"name": "gemini-3.8-flash", "for": "answers"}, {"name": "gemini-embedding-2", "for": "search"}]
    assert world.asked[-1].headers["x-goog-api-key"] == KEY and KEY not in str(world.asked[-1].url)
    assert [one["for"] for one in check(plane, "cohere").json()["models"]] == ["answers", "search"]
    assert check(plane, "anthropic").json()["works"]
    assert world.asked[-1].headers["x-api-key"] == KEY
    assert [one["name"] for one in plane.client("admin").get("/api/providers").json()["providers"]] == ["ollama"]
    assert not any(KEY in str(one) for one in plane.db.rows("SELECT * FROM audit"))


@pytest.mark.parametrize("kind, where, reply", [
    ("gemini", "generativelanguage.googleapis.com/v1beta/models", httpx.Response(400, json={"error": {"message": f"API key not valid: {KEY}"}})),
    ("openai", "api.openai.com/v1/models", httpx.Response(401, json={"error": {"message": f"Incorrect API key {KEY}"}})),
    ("cohere", "api.cohere.com/v1/models", httpx.Response(401, json={"message": "invalid api token"})),
    ("anthropic", "api.anthropic.com/v1/models", httpx.Response(403, text="<h1>")),
])
def test_a_refused_key_is_told_apart_and_never_repeated(plane, world, kind, where, reply):
    world.answers[f"GET {where}"] = reply
    said = check(plane, kind)
    assert said.status_code == 200 and not said.json()["works"] and KEY not in said.text


def test_trouble_that_is_not_the_keys_is_said(plane, world):
    assert "cannot be reached" in check(plane, "openai").json()["error"]
    for status, words in ((429, "Wait a minute"), (503, "problem of its own"), (404, "Is the address right")):
        world.answers["GET api.openai.com/v1/models"] = httpx.Response(status, json={"error": {"message": KEY}})
        said = check(plane, "openai")
        assert said.status_code == 502 and words in said.json()["error"] and KEY not in said.text
    for wrong in ({"kind": "none"}, {"kind": "ollama"}, {"kind": "openai", "base_url": "file:///etc"}, {"kind": "openai", "base_url": "http://[x"},
                  {"kind": "openai", "key": "a\nb"}, {"kind": "openai", "key": 5}, {"kind": "openai", "name": "x"}, []):
        assert plane.client("admin").post("/api/provider-check", json=wrong).status_code == 400, wrong


def test_companies_that_speak_openais_language(plane, world):
    def models(*names):
        return {"data": [{"id": name} for name in names]}

    world.answers["GET api.mistral.ai/v1/models"] = models("ministral-8b-latest", "mistral-small-latest", "mistral-embed", "mistral-ocr-latest")
    found = check(plane, "openai", base_url="https://api.mistral.ai/v1/").json()
    assert found["suited"] == {"answer": ["mistral-small-latest"], "embedding": ["mistral-embed"]}
    assert "mistral-ocr-latest" not in [one["name"] for one in found["models"]]

    # Its list is open to all, so the key has to be asked about.
    world.answers["GET openrouter.ai/api/v1/models"] = models("openrouter/free", "x/y")
    world.answers["GET openrouter.ai/api/v1/key"] = httpx.Response(401, json={"error": {"message": "no"}})
    assert not check(plane, "openai", base_url="https://openrouter.ai/api/v1").json()["works"]
    world.answers["GET openrouter.ai/api/v1/key"] = {"data": {}}
    assert check(plane, "openai", base_url="https://openrouter.ai/api/v1").json()["suited"]["answer"] == ["openrouter/free"]

    # A server of one's own, which may need no key and may not say what it has.
    world.answers["GET gpu.lan/v1/models"] = models("our-model", "our-embedder", "our-reranker")
    found = check(plane, "openai", "", base_url="http://gpu.lan/v1").json()
    assert found["suited"] == {"answer": [], "embedding": ["our-embedder"]}
    assert [one["for"] for one in found["models"]] == ["answers", "search", "rerank"]
    assert "authorization" not in world.asked[-1].headers
    world.answers["GET gpu.lan/v1/models"] = httpx.Response(404, text="Not found")
    found = check(plane, "openai", "", base_url="http://gpu.lan/v1").json()
    assert (found["works"], found["lists"], found["models"]) == (True, False, [])


def test_cohere_answers_too(plane, world):
    admin = plane.client("admin")
    world.answers["POST api.cohere.com/compatibility/v1/chat/completions"] = {
        "choices": [{"message": {"content": "OK"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 4}}
    admin.put("/api/providers/cohere", json={"kind": "cohere", "key": KEY})
    usual = KNOWN_ANSWER_MODELS["cohere"][0]
    assert admin.post("/api/providers/cohere/test").json() == {"said": f"{usual} answered."}
    assert json.loads(world.asked[-1].content)["model"] == usual
    from search_monkey.control.gateway import tokens_of
    assert tokens_of("cohere", b"{}", json.dumps(world.answers["POST api.cohere.com/compatibility/v1/chat/completions"]).encode()) == (3, 4)


# --- Ollama


def until_done(admin):
    ends = time.monotonic() + 10
    while (doing := admin.get("/api/ollama").json()["doing"])["state"] == "getting":
        assert time.monotonic() < ends
        time.sleep(0.02)
    return doing


def test_an_ollama_is_found_where_it_may_be(plane, world):
    admin = plane.client("admin")
    seen = admin.get("/api/ollama").json()
    assert (seen["installs"], seen["found"], seen["doing"]) == (False, None, None)
    assert [one["model"] for one in seen["offers"]] == ["qwen3.5:9b", "qwen3.5:4b"]
    assert {"host.docker.internal", "ollama"} <= {one.url.host for one in world.asked}
    world.ollama("ollama", "qwen3.5:4b")
    assert admin.get("/api/ollama").json()["found"] == {
        "address": "http://ollama:11434", "models": [{"name": "qwen3.5:4b", "for": "answers"}]}


def test_the_one_listed_from_the_start_takes_the_address(plane, world):
    """It leads nowhere on Kubernetes, and people should not get two."""
    admin = plane.client("admin")
    world.ollama("ollama", "qwen3.5:4b", "gemma4:4b")
    said = admin.post("/api/ollama", json={"model": "gemma4:4b", "base_url": "http://ollama:11434"})
    assert said.status_code == 202 and said.json() == {"provider": "ollama", "model": "gemma4:4b", "doing": None}
    found = admin.get("/api/providers").json()["providers"]
    assert [(one["name"], one["base_url"], one["answer_models"]) for one in found] == [("ollama", "http://ollama:11434", ["gemma4:4b"])]

    # Once a monkey uses it, or if it answers, another one is added instead.
    plane.create(model="gemma4:4b")
    world.ollama("other.lan", "qwen3.5:9b")
    del world.answers["GET ollama/api/tags"]
    assert admin.post("/api/ollama", json={"model": "qwen3.5:9b", "base_url": "http://other.lan:11434"}).json()["provider"] == "ollama-2"
    found = {one["name"]: one for one in admin.get("/api/providers").json()["providers"]}
    assert found["ollama"]["base_url"] == "http://ollama:11434" and found["ollama-2"]["answer_models"] == ["qwen3.5:9b"]
    # A second time changes the same one, and keeps what people chose.
    world.ollama("other.lan", "qwen3.5:9b", "b")
    admin.put("/api/providers/ollama-2", json={"answer_models": ["mine", "qwen3.5:9b"]})
    assert admin.post("/api/ollama", json={"model": "b", "base_url": "http://other.lan:11434"}).json()["provider"] == "ollama-2"
    assert next(one for one in admin.get("/api/providers").json()["providers"] if one["name"] == "ollama-2")["answer_models"] == ["b", "mine", "qwen3.5:9b"]


def test_an_ollama_that_works_is_not_moved(plane, world):
    world.ollama("host.docker.internal", "a")
    world.ollama("other.lan", "b")
    said = plane.client("admin").post("/api/ollama", json={"model": "b", "base_url": "http://other.lan:11434"}).json()
    assert said["provider"] == "ollama-2"


def test_a_missing_model_is_downloaded(plane, world):
    admin = plane.client("admin")
    world.ollama("ollama")
    world.answers["POST ollama/api/pull"] = httpx.Response(200, text='{"digest": "a", "total": 9, "completed": 9}\n{"status": "success"}\n')
    asked = {"model": "qwen3.5:4b", "base_url": "http://ollama:11434"}
    with admin:  # one loop, in which the download goes on
        admin.post("/api/ollama", json=asked)
        done = until_done(admin)
        assert (done["state"], done["done"], done["total"], done["provider"], done["pauses"]) == ("done", 9, 9, "ollama", False)
        world.answers["POST ollama/api/pull"] = httpx.Response(200, text='{"error": "no space"}\n')
        admin.post("/api/ollama", json=asked | {"model": "qwen3.5:9b"})
        assert "free space" in until_done(admin)["said"]


def test_what_cannot_be_set_up_is_refused(plane, world):
    admin = plane.client("admin")
    assert admin.post("/api/ollama", json={"model": "m"}).status_code == 409  # there is no installing on a server
    assert admin.post("/api/ollama", json={"model": "m", "base_url": "http://away.lan"}).status_code == 502
    for wrong in ({}, {"model": ""}, {"model": "../x y"}, {"model": "m", "base_url": "x"}, {"model": "m", "key": "k"}):
        assert admin.post("/api/ollama", json=wrong).status_code == 400, wrong
    assert [one["base_url"] for one in admin.get("/api/providers").json()["providers"]] == ["http://host.docker.internal:11434"]


def test_the_app_installs_it(tmp_path, world, monkeypatch):
    """The download itself is tested in test_first_run.py."""
    monkeypatch.setattr(first_run, "memory_gb", lambda: 8)
    monkeypatch.setattr(first_run, "installed_program", lambda: None)
    monkeypatch.setattr(first_run.sys, "platform", "darwin")
    begun = []
    monkeypatch.setattr(first_run.FirstRun, "_start", lambda self, model: (begun.append(model), self.download.update(state="getting")))
    plane = Plane(tmp_path, upstream=world, first_run=first_run.FirstRun, desktop=True, ollama_url="http://127.0.0.1:11434")
    admin = plane.client("admin")
    seen = admin.get("/api/ollama").json()
    assert (seen["installs"], seen["program"], seen["memory_gb"], seen["found"]) == (True, False, 8, None)
    assert [one["model"] for one in seen["offers"]] == ["qwen3.5:4b"] and seen["free_gb"] >= 0
    assert {one.url.host for one in world.asked} == {"127.0.0.1"}  # not where only a server would have one
    assert admin.post("/api/ollama", json={"model": "qwen3.5:9b"}).status_code == 400 and not begun  # too large for it
    said = admin.post("/api/ollama", json={"model": "qwen3.5:4b"}).json()
    assert begun == ["qwen3.5:4b"]
    assert (said["provider"], said["doing"]["state"], said["doing"]["provider"], said["doing"]["pauses"]) == ("ollama", "getting", "ollama", True)
    assert admin.get("/api/providers").json()["providers"][0]["answer_models"] == ["qwen3.5:4b"]
    assert admin.get("/api/me").json()["first_run"]["runs"]
    assert admin.post("/api/first-run", json={"pause": False}).status_code == 200 and len(begun) == 2
