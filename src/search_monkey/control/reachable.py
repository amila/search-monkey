"""Says whether the control plane can reach its models. ./monkey status runs it."""

import json
import sys
import urllib.request

from .db import Database
from .settings import load_settings


def about(provider: dict, open_url=urllib.request.urlopen) -> str:
    """In a sentence. A hosted provider is not asked, since that would need a real call."""
    name = provider["name"]
    if provider["kind"] != "ollama":
        return f"{name}: a hosted model, {'with' if provider['key'] else 'without'} a key"
    try:
        with open_url(f"{provider['base_url'].rstrip('/')}/api/tags", timeout=5) as response:
            models = sorted(model["name"] for model in json.load(response)["models"])
    except (OSError, ValueError, KeyError, TypeError):
        return (f"{name}: no Ollama answers at {provider['base_url']}. Start one there, change the address under "
                "Model providers, or add a hosted model there")
    return f"{name}: {', '.join(models) if models else 'it answers, but has no models yet'}"


def main() -> int:
    print("Models:")
    for provider in Database(load_settings().db_path).rows("SELECT * FROM providers ORDER BY name"):
        print(f"  {about(provider)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
