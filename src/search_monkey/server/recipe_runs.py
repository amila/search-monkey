"""Runs an agent's recipes for the web page, one at a time, and keeps the latest result of each person in memory."""

import threading
import uuid
from collections.abc import Callable

from .. import recipes, store
from ..config import Settings
from ..llm import LLM, LLMError
from .access import Access, Principal

class Busy(RuntimeError):
    pass


def _whose(principal: Principal) -> str:
    return f"{principal.identity.provider}\n{principal.identity.user}" if principal.identity else ""


class RecipeRuns:
    def __init__(self, settings: Settings, llm: Callable[[], LLM], access: Access | None = None):
        self._settings, self._llm, self._access = settings, llm, access
        self._lock = threading.Lock()
        self._runs: dict[str, dict] = {}  # by id
        self._owners: dict[str, str] = {}

    def start(self, recipe: recipes.Recipe, given: dict, principal: Principal, zone: str | None = None) -> dict:
        if not self._documents(recipe, given) <= self._visible(principal):
            raise recipes.RecipeError("There is no such document. Choose it from the list.")
        with self._lock:
            if any(run["status"] == "running" for run in self._runs.values()):
                raise Busy("Another recipe is running. Try again when it has ended.")
            owner = _whose(principal)
            for old in [key for key, name in self._owners.items() if name == owner]:
                del self._runs[old], self._owners[old]
            run = {"id": uuid.uuid4().hex, "status": "running", "progress": "Reading the documents",
                   "given": given, "documents": sorted(self._documents(recipe, given)), "results": [],
                   "error": None}
            self._runs[run["id"]], self._owners[run["id"]] = run, owner
        if self._access:
            self._access.audit.write(f"run {recipe.title}: {', '.join(sorted(self._documents(recipe, given)))}"[:300], principal)
        threading.Thread(target=self._work, args=(recipe, run, principal.datasources, zone), daemon=True).start()
        return dict(run)

    def _work(self, recipe: recipes.Recipe, run: dict, datasources, zone: str | None) -> None:
        try:
            # Only what this person may use, so another path is not found.
            conn = store.snapshot(self._settings.index_path, datasources)
            try:
                run["results"] = recipes.run(
                    recipe, conn, self._llm(), run["given"], self._settings.num_ctx,
                    lambda text: run.update(progress=text), zone,
                )
            finally:
                conn.close()
            run["status"] = "done"
        except (recipes.RecipeError, LLMError, store.IndexUnusable) as exc:
            run.update(status="failed", error=str(exc))
        except Exception:
            run.update(status="failed", error="The recipe stopped unexpectedly.")
            raise

    def get(self, run_id: str, principal: Principal) -> dict | None:
        """Only for whoever started it, and only while they may still use both documents."""
        run = self._runs.get(run_id)
        if run is None or self._owners.get(run_id) != _whose(principal):
            return None
        return dict(run) if set(run["documents"]) <= self._visible(principal) else None

    @staticmethod
    def _documents(recipe: recipes.Recipe, given: dict) -> set[str]:
        """The paths among what was given."""
        return {
            str(path) for name, value in given.items()
            if recipe.inputs.get(name, {}).get("kind", "text") != "text"
            for path in (value if isinstance(value, list) else [value])
        }

    def _visible(self, principal: Principal) -> set[str]:
        conn = store.snapshot(self._settings.index_path, principal.datasources)
        try:
            return {one["path"] for one in store.list_documents(conn)}
        finally:
            conn.close()
