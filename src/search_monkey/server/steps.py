"""What a long piece of work did, step by step, for people to read while it runs and afterwards."""

import threading
import time
from collections.abc import Callable, Iterable
from datetime import datetime, timezone

from .history import History

SAVE_SECONDS = 5  # how much may be lost if the agent dies


class Steps:
    """The log of the last tuning or test. It is kept in the history, under a name of its own."""

    def __init__(self, history: History, name: str):
        self._history, self._name = history, name
        self._lock = threading.Lock()
        self._entries: list[dict] = history.fact(name) or []
        self._saved = 0.0

    def read(self, after: int = 0) -> dict:
        """From that entry on. With another start, it is another log."""
        with self._lock:
            return {"started_at": self._entries[0]["at"] if self._entries else None, "entries": self._entries[after:],
                    "total": len(self._entries)}

    def clear(self) -> None:
        with self._lock:
            self._entries = []

    def say(self, text: str, tone: str = "", save: bool = False, **more) -> None:
        """tone: good, bad or step, which begins a new part."""
        with self._lock:
            self._entries.append({"at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "text": text, "tone": tone} | more)
            if save or time.monotonic() - self._saved > SAVE_SECONDS:
                self._history.set_fact(self._name, self._entries)
                self._saved = time.monotonic()

    def reused(self, run: dict) -> None:
        self.say(f"Nothing has changed since the last check, so its answers are used: {run['correct']} of {run['total']} right")

    def sum_up(self, before: int, after: int, questions: int, better: int, worse: int) -> None:
        self.say(f"{before} → {after} of {questions} right: {better or 'none'} got better, {worse or 'none'} got worse",
                 "good" if better > worse else "")

    def answers(self, questions: list[dict], before: Iterable[dict] = ()) -> Callable[[str, dict], None]:
        """For Checks.perform: says how each question went, and how it went in the results before, if there are any."""
        texts = {q["id"]: q["question"] for q in questions}
        was = {r["id"]: r["correct"] for r in before}
        asked: set[str] = set()

        def tell(run_id: str, result: dict) -> None:
            number, asked_before = result["id"], result["id"] in asked
            asked.add(number)
            tone = "bad"
            if "error" in result:
                said = f"no answer: {result['error']}"
            else:
                right = result["correct"]
                tone = "good" if right else "bad"
                said = "right" if right else "wrong"
                if number in was:
                    said += ", as before" if was[number] is right else f", was {'right' if was[number] else 'wrong'}"
            place = "Asked once more" if asked_before else f"Question {len(asked)} of {len(questions)}"
            self.say(f"{place}: {said}", tone, question=texts[number], id=number, run=run_id)

        return tell
