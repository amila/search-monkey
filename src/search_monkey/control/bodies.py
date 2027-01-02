"""What an agent may send to its model: what llm.py makes, and nothing else.

The providers offer more at the same address, such as tools of their own. Agents do not use those, so they do not pass.
A new field in llm.py needs an entry here, which tests/test_bodies.py notices.
"""

import json

ANTHROPIC_BETAS = ("server-side-fallback-2026-07-01",)
BLOCKS = ("text", "thinking", "redacted_thinking", "tool_use", "tool_result", "fallback", "connector_text")  # of a message to Claude
PARTS = ("functionCall", "functionResponse")  # of one to Gemini, that are more than a value


class NotAllowed(ValueError):
    """Told to the agent."""


def _only(found, names: str, what: str) -> dict:
    """An object with none but these fields."""
    if not isinstance(found, dict):
        raise NotAllowed(f"{what} must be an object.")
    if other := sorted(set(found) - set(names.split())):
        raise NotAllowed(f"Monkeys may not send {other[0][:60]!r} in {what}.")
    return found


def _each(found, what: str) -> list:
    if not isinstance(found, list):
        raise NotAllowed(f"{what} must be a list.")
    return found


def _text(found, what: str) -> None:
    if not isinstance(found, str | None):
        raise NotAllowed(f"{what} must be text.")


def _functions(body: dict) -> None:
    for tool in _each(body.get("tools", []), "tools"):
        if _only(tool, "type function", "a tool").get("type") != "function":
            raise NotAllowed("Monkeys may only use their own tools.")


def _ollama(body: dict) -> list:
    _only(body, "model messages stream think options format tools", "a question")
    _functions(body)
    for message in _each(body.get("messages", []), "messages"):
        _only(message, "role content tool_calls tool_name images", "a message")
        _text(message.get("content"), "content")
    return [body.get("model")]


def _openai(body: dict) -> list:
    _only(body, "model messages tools response_format", "a question")
    _functions(body)
    for message in _each(body.get("messages", []), "messages"):
        _only(message, "role content tool_calls tool_call_id", "a message")
        _text(message.get("content"), "content")
    return [body.get("model")]


def _anthropic(body: dict) -> list:
    _only(body, "model max_tokens messages system tools tool_choice output_config cache_control fallbacks", "a question")
    _text(body.get("system"), "system")
    if body.get("fallbacks", "default") != "default":
        raise NotAllowed("Monkeys may not choose the models that stand in.")
    _only(body.get("output_config", {}), "format", "output_config")
    for tool in _each(body.get("tools", []), "tools"):
        _only(tool, "name description input_schema", "a tool")
    for message in _each(body.get("messages", []), "messages"):
        content = _only(message, "role content", "a message").get("content")
        for block in [] if isinstance(content, str) else _each(content, "content"):
            if not isinstance(block, dict) or block.get("type") not in BLOCKS:
                raise NotAllowed("Monkeys may only send text, and the use of their own tools.")
            if block["type"] == "tool_result":
                _text(_only(block, "type tool_use_id content", "a result").get("content"), "a result")
    return [body.get("model")]


def _parts(content, what: str) -> None:
    for part in _each(_only(content, "role parts", what).get("parts", []), "parts"):
        # What Gemini wrote goes back to it as it came, so a new kind of value must not stop it. A file is an object.
        if not isinstance(part, dict) or any(isinstance(value, dict | list) and name not in PARTS for name, value in part.items()):
            raise NotAllowed("Monkeys may only send text, and the use of their own tools.")
        if "functionResponse" in part:
            _only(part["functionResponse"], "id name response", "a result")


def _gemini(body: dict) -> list:
    _only(body, "contents generationConfig systemInstruction tools", "a question")
    _only(body.get("generationConfig", {}), "maxOutputTokens responseMimeType responseJsonSchema", "generationConfig")
    for tool in _each(body.get("tools", []), "tools"):
        _only(tool, "functionDeclarations", "a tool")
    for content in _each(body.get("contents", []), "contents"):
        _parts(content, "a message")
    _parts(body.get("systemInstruction", {}), "systemInstruction")
    return []


def _gemini_vectors(body: dict) -> list:
    _only(body, "requests", "a request")
    models = []
    for one in _each(body.get("requests", []), "requests"):
        _only(one, "model outputDimensionality taskType content", "a request")
        _parts(one.get("content", {}), "content")
        models.append(str(one.get("model")).removeprefix("models/"))
    return models


def _plain(names: str):
    """For bodies that are only values, and lists of texts."""
    def check(body: dict) -> list:
        for name, value in _only(body, names, "a request").items():
            if isinstance(value, dict) or isinstance(value, list) and not all(isinstance(one, str) for one in value):
                raise NotAllowed(f"{name} must be text.")
        return [body.get("model")]

    return check


CHAT = {"ollama": _ollama, "gemini": _gemini, "openai": _openai, "anthropic": _anthropic, "cohere": _openai}
VECTORS = {"ollama": _plain("model input"), "gemini": _gemini_vectors, "openai": _plain("model input"),
           "cohere": _plain("model input_type texts embedding_types output_dimension")}
RERANK = _plain("model query documents top_n")


def checked(which: str, kind: str, path: str, body: bytes, models: set[str]) -> bytes:
    """The body as it goes to the provider. Raises NotAllowed.

    It is written again, so that the provider cannot read it in another way than we did."""
    try:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError
        check = RERANK if which == "rerank" else (VECTORS if which == "embedding" else CHAT)[kind]
        asked = check(data)
        written = json.dumps(data, allow_nan=False).encode()
    except NotAllowed:
        raise
    except (ValueError, RecursionError):
        raise NotAllowed("Send a JSON object.") from None
    if kind == "gemini":  # which has the model in the address
        asked = [*asked, path.rpartition("/")[2].partition(":")[0]]
    for model in asked:
        if model not in models:
            raise NotAllowed(f"This monkey may not use the model {str(model)[:200]}. An administrator can add it under Model providers.")
    return written
