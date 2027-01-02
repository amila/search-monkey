"""Looks at a model provider before it is added: whether its key works, which models it has, and where an Ollama is.

Nothing is saved here. What a provider says about itself is only shown, and never has the key in it.
"""

import asyncio
import json
import re
import shutil

import httpx

from ..config import KNOWN_ANSWER_MODELS
from .db import Database
from .first_run import MODELS, FirstRun, suggested
from .gateway import KINDS, NoReply, installed_models, with_key
from .settings import ControlSettings

LOOK_TIMEOUT = 20
NEAR_TIMEOUT = 4  # for each place where an Ollama may be; all are asked at once
MOST_MODELS = 1000
# Where the Ollama of ./monkey up --with-ollama is: with Docker, and with Kubernetes.
OURS = ("http://ollama:11434", "http://ollama.search-monkey-ollama.svc.cluster.local:11434")
LISTS = {"ollama": "", "gemini": "v1beta/models?pageSize=1000", "openai": "models", "anthropic": "v1/models?limit=1000",
         "cohere": "v1/models?page_size=1000"}
# Companies that speak OpenAI's language, by the host of their address: which of their models suit a monkey, best first.
SUITED = {
    "api.openai.com": (("gpt-6.1-terra", "gpt-6-luna"), None),  # None: those known for the kind
    "api.mistral.ai": (("mistral-large-latest", "mistral-small-latest"), ("mistral-embed",)),
    "openrouter.ai": (("openrouter/free",), ()),
    "api.deepseek.com": (("deepseek-flash", "deepseek-v4-pro"), ()),
    "api.grok.com": (("grok-4.7",), ()),
}
# By their names, models that neither answer nor search.
OTHER_WORK = re.compile(r"image|imagine|audio|whisper|tts|speech|transcri|voxtral|dall-e|moderation|realtime|video|sora|ocr|guard", re.I)


def _purpose(name: str) -> str | None:
    """What a model is for, where only its name tells."""
    if re.search(r"embed|^bge-", name, re.I):
        return "search"
    if re.search(r"rerank", name, re.I):
        return "rerank"
    return None if OTHER_WORK.search(name) else "answers"


def _listed(kind: str, data) -> list[dict]:
    """The models in a reply, with what each is for. Raises if it is no list of models."""
    if kind == "gemini":
        can = [(one["name"].removeprefix("models/"), one.get("supportedGenerationMethods") or ()) for one in data["models"]]
        found = [(name, "search" if "embedContent" in does else _purpose(name) if "generateContent" in does else None) for name, does in can]
    elif kind == "cohere":
        uses = (("chat", "answers"), ("embed", "search"), ("rerank", "rerank"))
        found = [(one["name"], next((use for does, use in uses if does in (one.get("endpoints") or ())), None)) for one in data["models"]]
    else:
        found = [(one["id"], _purpose(one["id"])) for one in data["data"]]
    return [{"name": name, "for": use} for name, use in found[:MOST_MODELS] if use]


def _words(response: httpx.Response, key: str) -> str:
    """What the provider itself says about a refusal, without the key."""
    try:
        data = response.json()
        why = data.get("error") or data.get("message") or data.get("detail")
        why = why.get("message") if isinstance(why, dict) else why
    except (ValueError, AttributeError):
        why = None
    if not isinstance(why, str):
        return ""
    return (why.replace(key, "***") if key else why)[:300]


async def look_up(http: httpx.AsyncClient, kind: str, address: str, key: str) -> dict:
    """Whether the key works, and the models. lists is False for a server that does not say which it has.
    Raises NoReply if nobody answers, never with the key in it."""
    base = (address or KINDS[kind][0]).rstrip("/")
    if kind == "ollama":
        return {"works": True, "said": "", "lists": True, "models": await installed_models(http, base), "suited": None}
    headers = with_key(kind, key) | ({"anthropic-version": "2023-06-01"} if kind == "anthropic" else {})

    async def ask(path: str) -> httpx.Response:
        try:
            return await http.get(f"{base}/{path}", headers=headers, timeout=httpx.Timeout(LOOK_TIMEOUT, connect=10))
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise NoReply(f"It cannot be reached ({type(exc).__name__}).") from None

    host = httpx.URL(base).host
    response = await ask("key") if kind == "openai" and host == "openrouter.ai" else None  # it lists its models to anyone
    if response is None or response.is_success:
        response = await ask(LISTS[kind])
    if response.status_code in (401, 403) or response.status_code == 400 and "key" in _words(response, key).lower():
        return {"works": False, "said": _words(response, key), "lists": False, "models": [], "suited": None}
    if response.status_code == 429:
        raise NoReply("It was asked too much in a short time. Wait a minute, and try again.")
    if response.status_code >= 500:
        raise NoReply(f"It has a problem of its own at the moment (status {response.status_code}). Try again in a few minutes.")
    try:
        if not response.is_success:
            raise ValueError
        models = _listed(kind, response.json())
    except (ValueError, KeyError, TypeError, AttributeError):
        if kind != "openai" or host in SUITED:
            raise NoReply("Something answers there, but not as expected. Is the address right?") from None
        return {"works": True, "said": "", "lists": False, "models": [], "suited": None}  # not every server has a list
    return {"works": True, "said": "", "lists": True, "models": models, "suited": _suited(host, models) if kind == "openai" else None}


def _suited(host: str, models: list[dict]) -> dict:
    """The lists to begin with, of the models that are really there. Empty: a person has to choose."""
    there = {one["name"]: one["for"] for one in models}
    answers, searches = SUITED.get(host) or ((), [name for name, use in there.items() if use == "search"][:10])
    return {"answer": [name for name in answers if name in there],
            "embedding": None if searches is None else [name for name in searches if name in there]}


# --- Ollama


async def near(http: httpx.AsyncClient, settings: ControlSettings, db: Database) -> dict | None:
    """The first Ollama that answers where one may be: at the addresses in use, the usual one, and our own."""
    known = [one["base_url"] for one in db.rows("SELECT base_url FROM providers WHERE kind = 'ollama' ORDER BY rowid")]
    places = list(dict.fromkeys(one.rstrip("/") for one in (*known, settings.ollama_url, *(() if settings.desktop else OURS)) if one))

    async def ask(address: str) -> dict | None:
        try:
            return {"address": address, "models": await asyncio.wait_for(installed_models(http, address), NEAR_TIMEOUT)}
        except (NoReply, TimeoutError):
            return None

    return next((one for one in await asyncio.gather(*map(ask, places)) if one), None)


def computer(settings: ControlSettings, first_run: FirstRun | None) -> dict:
    """What matters for Ollama. On a server only its models: we run in a container there, which does not see the computer."""
    offers = [{"model": model, "size_gb": size, "memory_gb": memory} for memory, model, size in MODELS]
    if first_run is None:
        return {"installs": False, "offers": offers}
    found = suggested(first_run.memory)
    return {
        "installs": first_run.can_install(), "program": first_run.has_program(),
        "memory_gb": first_run.memory, "free_gb": round(shutil.disk_usage(settings.data_dir).free / 1e9),
        "offers": [one for one in offers if found and one["model"] == found[0]],
    }


def with_model(listed: list[str], stored: str, model: str, keep: set[str]) -> str:
    """The answer models of an Ollama with this one first, as they are stored. Those that an administrator chose stay, and those of the
    usual list only if they are there or in use."""
    chosen = listed if stored else [one for one in listed if one in keep]
    now = [model, *(one for one in chosen if one != model)]
    return "" if now == list(KNOWN_ANSWER_MODELS["ollama"]) else json.dumps(now)
