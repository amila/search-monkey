"""Looks for search settings with which the agent answers its check questions better, and proves that they do.

Nobody has to know these settings. The tuner tries each on the searches of the last check, which takes no answers from
a model, and has the agent answer in full only with the best of them. Half of the check questions are held back: they
play no part until the end, and then decide whether the winner is better. Code decides that, not a model. A person applies
it, and can go back.

What was applied is kept in the history, as the agent may not write its own agent.yaml, and it needs no restart.
"""

import hashlib
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import asdict, replace
from datetime import datetime, timezone

from .. import meaning, store
from ..config import Finding, Settings
from ..llm import LLMError
from . import search_score
from .checks import WAIT_SECONDS, CheckConflict, Checks, side_by_side
from .history import History
from .jobs import Questions

FEWEST = 20  # check questions; with fewer, chance decides
FEWEST_KNOWN = 10  # of them with the pages that hold the answer, without which a search cannot be judged
CONFIRMED = 2  # ways that are answered in full
SPARE = 2  # it ends after so many times the tokens that it should take
# By kind of search. The cheaper ones first, since the first wins when two do equally well.
WAYS = {
    "words": (
        Finding(), Finding(widen="empty"), Finding(widen="fill"), Finding(results=20),
        Finding(results=20, widen="empty"), Finding(results=20, widen="fill"),
    ),
    "meaning": (Finding(), Finding(results=20), Finding(results=30)),
}
WIDEN = {
    "empty": "also show pages with only some of the words when no page has them all",
    "fill": "always add pages with only some of the words below those that have them all",
}
CAUSES = {
    "not_found": "searching never found the page with the answer",
    "not_opened": "the page was found but not opened",
    "misread": "the page was read, and the answer was still wrong",
    "invented": "it answered although the documents do not say",
    "other": "no page is named, so the cause is not known",
}
SAVE_SECONDS = 5  # how much of the log may be lost if the agent dies
STOPPED = "The monkey stopped during the tuning. Nothing was changed."


class _Stopped(Exception):
    """Ended before there was a result, for the reason given, or because someone asked."""


def say(finding: Finding) -> str:
    """A way of searching, for people who know nothing about it."""
    parts = [f"list {finding.results} pages for each search instead of 10"] if finding.results else []
    parts += [WIDEN[finding.widen]] if finding.widen else []
    text = ", and ".join(parts) or "search as a new monkey does"
    return text[0].upper() + text[1:]


def settled(settings: Settings, history: History) -> Settings:
    """With what was applied, unless the agent searches in another way since."""
    kept = history.fact("tuned")
    if not kept or kept["search"] != settings.search:
        return settings
    try:
        return replace(settings, finding=Finding(**kept["finding"]))
    except TypeError:  # from another version
        return settings


def cause(result: dict) -> str:
    """Why an answer is wrong, as far as the pages tell."""
    if not result["answerable"]:
        return "invented"
    if not result.get("sources") or result.get("steps") is None:
        return "other"
    if result.get("page_found"):
        return "misread"
    return "not_opened" if search_score.rank(result["steps"], result["sources"]) else "not_found"


def hold_back(questions: list[dict], known: dict[str, bool]) -> dict[str, bool]:
    """By id, whether a question is held back. One keeps its side for good, and new ones even out the two.

    Each kind is split by itself, so that both sides ask for the same things.
    """
    def kind(question: dict) -> tuple[bool, bool]:
        return question["answerable"], bool(question["sources"])

    sides = dict(known)
    counts = Counter((kind(q), sides[q["id"]]) for q in questions if q["id"] in sides)
    for question in sorted(questions, key=lambda q: hashlib.sha256(q["id"].encode()).hexdigest()):
        if question["id"] not in sides:
            held = counts[kind(question), True] < counts[kind(question), False]
            sides[question["id"]] = held
            counts[kind(question), held] += 1
    return sides


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Tuner:
    """At most one tuning at a time, in a thread of its own. Checks ask the questions for it."""

    def __init__(self, settings: Settings, history: History, checks: Checks, questions: Questions, editable: bool,
                 busy: Callable[[], bool]):
        """settings are those in force. busy tells whether there is other work, which goes first."""
        self._settings, self._history, self._checks, self._questions = settings, history, checks, questions
        self._busy, self.editable = busy, editable
        self._lock = threading.RLock()
        self._stopping = threading.Event()
        self._running: dict | None = None
        self._left: float = float("inf")  # tokens
        self._log: list[dict] = history.fact("tuning_log") or []  # of the last tuning, for people to read
        self._saved = 0.0
        report = history.fact("tuning")
        if report and report["status"] == "running":  # it died with the agent
            history.set_fact("tuning", report | {"status": "stopped", "error": STOPPED})
            self._say(STOPPED, "bad", save=True)

    # --- what others ask

    def log(self, after: int = 0) -> dict:
        """What the last tuning did, from that entry on. With another start, it is another log."""
        with self._lock:
            return {"started_at": self._log[0]["at"] if self._log else None, "entries": self._log[after:], "total": len(self._log)}

    def _say(self, text: str, tone: str = "", save: bool = False, **more) -> None:
        """Adds to the log. tone: good, bad or step, which begins a new part."""
        with self._lock:
            self._log.append({"at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "text": text, "tone": tone} | more)
            if save or time.monotonic() - self._saved > SAVE_SECONDS:
                self._history.set_fact("tuning_log", self._log)
                self._saved = time.monotonic()

    def state(self) -> dict:
        questions = self._checks.questions()
        with self._lock:
            running, report, kept = self._running, self._history.fact("tuning"), self._history.fact("tuned")
            now = self._settings.finding
            in_force = bool(kept) and kept["search"] == self._settings.search
            return {
                "editable": self.editable,
                "missing": self._missing(questions),
                "estimate": self._estimate(questions),
                "running": running and running | {"stopping": self._stopping.is_set()},
                "report": report if report and report["status"] != "running" else None,
                "can_apply": self._can_apply(report),
                "now": say(now),
                "tuned": now != Finding(),
                "applied_at": kept["at"] if in_force else None,
                "can_undo": in_force and kept["previous"] is not None and not running,
            }

    @staticmethod
    def _missing(questions: list[dict]) -> str:
        """What tuning needs first. Empty if nothing."""
        known = sum(bool(q["sources"]) for q in questions)
        if len(questions) < FEWEST:
            return (f"Tuning needs at least {FEWEST} check questions, and there are {len(questions)}. "
                    "With fewer, a better score would mostly be luck.")
        if known < FEWEST_KNOWN:
            return (f"Tuning needs at least {FEWEST_KNOWN} check questions that say which pages hold the answer, and "
                    f"{known} do. Drafted questions always say it.")
        return ""

    def _estimate(self, questions: list[dict]) -> dict:
        """The most it asks, and what that takes if the questions are like those of the last check."""
        half = (len(questions) + 1) // 2
        asked = CONFIRMED * half + len(questions) - half
        last = next((r for r in self._checks.list_runs(30, trials=False)[0] if r["outcome"] == "finished"), None)
        # Without a check of the agent as it is now, that comes first.
        most = asked + len(questions)
        return {
            "questions": most,
            "tokens": round(last["avg_tokens"] * most) if last and last["avg_tokens"] else None,
            "seconds": round(last["avg_seconds"] * most) if last and last["avg_seconds"] else None,
        }

    def _can_apply(self, report: dict | None) -> bool:
        return bool(
            report and report["status"] == "done" and report["verdict"] in ("better", "maybe") and not self._running
            and report["search"] == self._settings.search and report["from"] == asdict(self._settings.finding))

    # --- what people decide

    def start(self) -> None:
        """Raises CheckConflict if it cannot."""
        with self._lock:
            if self._running:
                raise CheckConflict("The monkey is being tuned already.")
            if missing := self._missing(self._checks.questions()):
                raise CheckConflict(missing)
            self._running = {"step": "Starting", "waiting": False}
            self._left = float("inf")
            self._stopping.clear()
            self._log = []
            self._report = {
                "status": "running", "started_at": _now(), "search": self._settings.search,
                "from": asdict(self._settings.finding), "spent": 0,
            }
            self._history.set_fact("tuning", self._report)
        threading.Thread(target=self._run, name="tuner", daemon=True).start()

    def stop(self) -> None:
        """After the question being asked."""
        with self._lock:
            if self._running and not self._stopping.is_set():
                self._say("Asked to stop")
        self._stopping.set()

    def apply(self) -> None:
        """Use what the last tuning found, from the next question on."""
        with self._lock:
            report = self._history.fact("tuning")
            if not self._can_apply(report):
                raise CheckConflict("There is no result that fits how the monkey searches now. Tune it again.")
            self._use(Finding(**report["finding"]), self._settings.finding)
            self._say(f"Applied. From now on: {report['text']}.", "good", save=True)

    def undo(self) -> None:
        """Back to what was in force before the last apply."""
        with self._lock:
            kept = self._history.fact("tuned")
            if self._running:
                raise CheckConflict("Wait until the tuning has ended, or stop it.")
            if not kept or kept["search"] != self._settings.search or kept["previous"] is None:
                raise CheckConflict("There is nothing to go back to.")
            self._use(Finding(**kept["previous"]), None)
            self._say(f"Went back. From now on: {say(self._settings.finding)}.", save=True)

    def _use(self, finding: Finding, previous: Finding | None) -> None:
        self._history.set_fact("tuned", {
            "search": self._settings.search, "finding": asdict(finding), "previous": previous and asdict(previous),
            "at": _now(),
        })
        for user in (self, self._questions, self._checks):
            user.change(finding=finding)

    def change(self, **values) -> None:
        """What the live agent has from now on."""
        with self._lock:
            self._settings = replace(self._settings, **values)

    # --- the work

    def _note(self, step: str) -> None:
        with self._lock:
            self._running = {"step": step, "waiting": False}
        self._say(step, "step")

    def _halt(self, spent: int) -> bool:
        return self._stopping.is_set() or spent > self._left

    def _give_way(self) -> None:
        while self._busy() and not self._stopping.is_set():
            with self._lock:
                self._running = self._running | {"waiting": True}
            self._stopping.wait(WAIT_SECONDS)
        with self._lock:
            self._running = self._running | {"waiting": False}
        if self._stopping.is_set():
            raise _Stopped("")

    def _run(self) -> None:
        try:
            self._report |= self._tune() | {"status": "done"}
        except _Stopped as exc:
            self._report |= {"status": "stopped", "error": str(exc)}
        except LLMError as exc:
            self._report |= {"status": "failed", "error": str(exc)}
        except Exception as exc:  # the page has to hear of it, whatever it is
            self._report |= {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
        with self._lock:
            try:
                self._history.set_fact("tuning", self._report | {"finished_at": _now()})
                self._say(*self._ending(), save=True)
            except Exception as exc:  # the next start says that it was cut short
                print(f"  could not save the tuning: {exc}", file=sys.stderr, flush=True)
            self._running = None

    def _ending(self) -> tuple[str, str]:
        report = self._report
        if report["status"] != "done":
            return f"Ended without a result. {report['error'] or 'It was stopped.'} Nothing was changed.", "bad"
        return {
            "better": ("Done. The new way is better. Nothing is changed until someone chooses Apply.", "good"),
            "maybe": ("Done. The new way may be better, but this could be chance. Nothing is changed until someone chooses Apply.", "good"),
            "nothing_wrong": ("Done. There is nothing to improve.", ""),
        }.get(report["verdict"], ("Done. No improvement was found, so the monkey stays as it is.", ""))

    def _ask(self, questions: list[dict], finding: Finding | None = None, name: str = "",
             before: Iterable[dict] = ()) -> tuple[dict, list[dict]]:
        """A finished run with this way of searching, or with the present one as an ordinary check, and its results.

        before has the results to compare each answer with, in the log only."""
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
            self._say(f"{place}: {said}", tone, question=texts[number], id=number, run=run_id)

        if self._checks.busy():
            self._say("Waiting for another check to end")
        run = self._checks.perform(
            questions, self._halt, None if finding is None else replace(self._settings, finding=finding), name, tell)
        if run is None:
            raise _Stopped("")
        results = self._checks.results(run["id"])
        spent = sum(r["tokens"] or 0 for r in results)
        self._report["spent"] += spent
        self._left -= spent
        if run["outcome"] != "finished":
            if not self._stopping.is_set() and self._left < 0:
                raise _Stopped(f"It took more than {SPARE} times the tokens that it should have, so it was stopped.")
            raise _Stopped("" if self._stopping.is_set() else run["error"] or "")
        return run, results

    def _tune(self) -> dict:
        """The report. Raises _Stopped or LLMError."""
        questions = self._checks.questions()
        sides = hold_back(questions, self._history.fact("held_back") or {})
        self._history.set_fact("held_back", sides)
        practice, held = ([q for q in questions if sides[q["id"]] is side] for side in (False, True))

        self._note("Seeing how the monkey does now")
        base = self._checks.baseline()
        if base:
            before = self._checks.results(base["id"])
            self._say(f"Nothing has changed since the last check, so its answers are used: {base['correct']} of {base['total']} right")
        else:
            self._say("There is no check of the monkey as it is now, so all check questions are asked first")
            base, before = self._ask(questions)
        tokens = [r["tokens"] for r in before if r["tokens"]]
        if tokens:  # else the first run would say too little
            most = CONFIRMED * len(practice) + len(held)
            self._left = SPARE * most * sum(tokens) / len(tokens)
        by_id = {r["id"]: r for r in before}
        practised, unseen = ([by_id[q["id"]] for q in side if q["id"] in by_id] for side in (practice, held))
        if len(practised) + len(unseen) < len(questions):
            raise _Stopped("The check questions were changed meanwhile. Start again.")

        wrong = [r for r in practised if not r["correct"]]
        causes = Counter(cause(r) for r in wrong)
        report = {
            "run": base["id"], "practised": len(practised), "held_back": len(unseen), "wrong": len(wrong),
            "causes": [{"cause": name, "text": text, "count": causes[name]} for name, text in CAUSES.items() if causes[name]],
            "tried": [], "confirmed": [], "verdict": "none",
        }
        self._say(f"{len(unseen)} questions are held back until the end. Of the other {len(practised)}, {len(wrong)} were answered wrongly")
        for one in report["causes"]:
            self._say(f"{one['count']} of these: {one['text']}")
        if not wrong:
            return report | {"verdict": "nothing_wrong"}

        self._note("Trying other ways of searching")
        report["tried"], best = self._screen(practised)
        chosen, most_gained = None, 0
        for number, finding in enumerate(best, start=1):
            self._note(f"Answering with the best ways, {number} of {len(best)}")
            self._say(say(finding))
            run, after = self._ask(practice, finding, f"Tuning, way {number}", practised)
            self._same_documents(base, run)
            found = side_by_side(practised, after)
            report["confirmed"].append(self._numbers(finding, run, found))
            self._sum_up(report["confirmed"][-1])
            if found["better"] - found["worse"] > most_gained:
                chosen, most_gained, practised_after = finding, found["better"] - found["worse"], after
        if chosen is None:
            if best:
                self._say("Neither gave more right answers" if len(best) > 1 else "It did not give more right answers")
            return report

        self._note("Proving it on the questions held back")
        self._say(f"Chosen: {say(chosen)}")
        run, after = self._ask(held, chosen, "Tuning, questions held back", unseen)
        self._same_documents(base, run)
        found = side_by_side(unseen, after)
        report["proof"] = self._numbers(chosen, run, found)
        self._sum_up(report["proof"])
        if found["better"] <= found["worse"]:
            return report
        whole = side_by_side(practised + unseen, practised_after + after)["totals"]
        return report | {
            "verdict": "maybe" if found["could_be_chance"] else "better",
            "finding": asdict(chosen), "text": say(chosen),
            "cost": {name: self._change(whole["before"][name], whole["after"][name]) for name in ("avg_tokens", "avg_seconds")},
        }

    def _sum_up(self, numbers: dict) -> None:
        self._say(f"{numbers['before']} → {numbers['after']} of {numbers['questions']} right: {numbers['better'] or 'none'} got better, "
                  f"{numbers['worse'] or 'none'} got worse", "good" if numbers["better"] > numbers["worse"] else "")

    @staticmethod
    def _change(before: float | None, after: float | None) -> int | None:
        """In percent."""
        return round(100 * (after - before) / before) if before and after is not None else None

    @staticmethod
    def _numbers(finding: Finding, run: dict, found: dict) -> dict:
        totals = found["totals"]
        return {
            "text": say(finding), "run": run["id"], "questions": len(found["questions"]),
            "before": totals["before"]["correct"], "after": totals["after"]["correct"],
            "better": found["better"], "worse": found["worse"], "could_be_chance": found["could_be_chance"],
        }

    def _same_documents(self, base: dict, run: dict) -> None:
        if self._checks.documents(base) != self._checks.documents(run):
            raise _Stopped("Documents were added, changed or deleted meanwhile, so the results cannot be compared. Start again.")

    def _screen(self, results: list[dict]) -> tuple[list[dict], list[Finding]]:
        """How well each way finds the pages in the searches that were recorded, and the best that beat the present one."""
        present = self._settings.finding
        ways = [present, *(way for way in WAYS[self._settings.search] if way != present)]
        conn = store.snapshot(self._settings.index_path)
        try:
            by_meaning, scores = meaning.build_search(self._settings), []
            for way in ways:
                self._give_way()
                scores.append(score := search_score.score(search_score.again(conn, results, by_meaning, way)))
                if score:
                    self._say(f"{say(way)}{' (as now)' if way == present else ''}: finds the page with the answer for "
                              f"{score['found']} of {score['questions']}")
        finally:
            conn.close()
        if scores[0] is None:  # no question of this side did a search
            self._say("The monkey did not search for any question whose page is known, so there is nothing to compare")
            return [], []
        ranked = sorted(zip(ways[1:], scores[1:]), key=lambda one: (-one[1]["found"], -one[1]["score"]))  # keeps the cheaper first
        present_score = (scores[0]["found"], scores[0]["score"])
        better = [way for way, score in ranked if (score["found"], score["score"]) > present_score]
        tried = [{"text": say(way), "present": way == present} | score for way, score in zip(ways, scores)]
        if better:
            self._say(f"{len(better)} of {len(ways) - 1} other ways find more pages, or find them higher up. "
                      f"{'The best two answer' if len(better) > 1 else 'It answers'} the questions in full")
        else:
            self._say("No other way finds more pages, or finds them higher up")
        return tried, better[:CONFIRMED]
