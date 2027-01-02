"""Test questions: when they are asked, how the agent did, and what that says about its health."""

import difflib
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
import threading
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .. import agent, evaluate, store, tracking
from ..config import Settings
from ..llm import LLM, LLMError, build_llm
from .agent_config import AgentConfig, ConfigError, _flag, _number, _section, _text
from .history import History
from . import search_score
from .jobs import MAX_QUESTION_CHARS

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# Written by hand, asked by a user, drafted by a model and approved by a person, or added by the agent itself.
ORIGINS = ("", "user", "drafted", "agent")
NOTICES = ("never", "when_not_healthy", "always")
INTERVAL = re.compile(r"(\d{1,5})\s*([mhd])")
UNITS = {"m": "minutes", "h": "hours", "d": "days"}
SHORTEST = timedelta(minutes=5)
MAX_QUESTIONS = 500
RUNS_SHOWN = 30  # those in the chart; the rest are listed page by page
MAX_NAME, MAX_NOTE = 100, 2000
STOPPED = "The agent stopped during this check."
CANCELLED = "It was stopped from the page."
MODEL_NAME = re.compile(r"[\w@][\w.:/@+-]{0,199}")  # some providers have it in the address
MAX_PROMPT = 50_000
POLL_SECONDS = 30  # how often the file and the clock are looked at
WAIT_SECONDS = 1  # how often to see whether users' questions are done

HEADER = """\
# Questions with known answers, asked on a schedule to see how well the agent does.
# Changes apply without a restart. The agent's web page can change this file too, and
# then keeps only the comments at the top.
#
# every: day, a weekday such as monday, an interval such as 6h, or off
# at: the time on this machine, such as "02:00"; not used with an interval
# only_after_changes: true to leave out a check if nothing changed since the last one
# Without every, both are as usual: every day, only after changes.
# healthy, deteriorating: the lowest % of correct answers for each; below both is poor
# tell_users: never, when_not_healthy or always; adds the health to REST and MCP answers
# keep_runs: all, or a number of days such as 365d, after which a run is deleted for good
#
# Each question needs either expected, or not_in_documents: true when the right reply is
# that the documents do not say. sources is optional: [{path: docs/a.pdf, pages: [1]}]
# origin is optional too: user if somebody really asked it, drafted if a model wrote it, and
# agent if the agent added it by itself, without a person reading it.
# skill is the number of the skill that the question tests. The page sets it.
"""


class CheckConflict(RuntimeError):
    """The request does not fit the present state, such as a file changed by someone else."""


class _Interrupted(Exception):
    pass


@dataclass(frozen=True)
class CheckConfig:
    every: str = "day"
    at: str = "02:00"
    only_after_changes: bool = True
    healthy: float = 80
    deteriorating: float = 60
    tell_users: str = "when_not_healthy"
    keep_runs: str = "all"
    questions: tuple[dict, ...] = ()

    @property
    def interval(self) -> timedelta | None:
        match = INTERVAL.fullmatch(self.every)
        return timedelta(**{UNITS[match[2]]: int(match[1])}) if match else None

    @property
    def keep_for(self) -> timedelta | None:
        return None if self.keep_runs == "all" else timedelta(days=int(self.keep_runs[:-1]))

    @property
    def schedule(self) -> str:
        """The same text for as long as the same schedule is in force."""
        return self.every if self.every == "off" or self.interval else f"{self.every} {self.at}"


def _clock(value) -> str:
    # YAML reads an unquoted 14:30 as a number in base 60.
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 24 * 60:
        return f"{value // 60:02}:{value % 60:02}"
    match = re.fullmatch(r"(\d{1,2}):(\d\d)", value.strip()) if isinstance(value, str) else None
    if not match or int(match[1]) > 23 or int(match[2]) > 59:
        raise ConfigError('at must be a time such as "02:00"')
    return f"{int(match[1]):02}:{match[2]}"


def _every(value) -> str:
    if value is None or value is False:  # YAML reads off as false
        return "off"
    text = value.strip().lower() if isinstance(value, str) else ""
    match = INTERVAL.fullmatch(text)
    if match and timedelta(**{UNITS[match[2]]: int(match[1])}) >= SHORTEST:
        return "".join(match.groups())
    if text not in ("off", "day", *WEEKDAYS):
        raise ConfigError(
            "every must be day, a weekday such as monday, an interval such as 6h (5m or more), or off"
        )
    return text


def _percent(section: dict, key: str, default: float) -> float:
    value = _number(section, key, default, kind=float)
    if not value <= 100:  # also refuses .nan
        raise ConfigError(f"{key} must be 100 or less")
    return value


def _question(raw, number: int) -> dict:
    try:
        raw = _section(raw, "checks.questions")
        question = _text(raw, "question")
        if not question:
            raise ConfigError("question is missing")
        if len(question) > MAX_QUESTION_CHARS:
            raise ConfigError(f"question is longer than {MAX_QUESTION_CHARS} characters")
        expected = raw.get("expected")
        if isinstance(expected, (int, float, date)) and not isinstance(expected, bool):
            expected = str(expected)
        if isinstance(expected, bool):
            raise ConfigError('expected is read as true or false; put it in quotes, as in "Yes"')
        expected = _text({"expected": expected}, "expected")
        missing = _flag(raw, "not_in_documents", False)
        if missing and expected:
            raise ConfigError("give expected or not_in_documents, not both")
        if not missing and not expected:
            raise ConfigError("expected is missing (or set not_in_documents: true)")
        sources = raw.get("sources") or []
        if not isinstance(sources, list) or (missing and sources):
            raise ConfigError("sources must be a list, and only for a question with an answer")
        checked = []
        for source in sources:
            source = _section(source, "checks.questions.sources")
            path, pages = _text(source, "path"), source.get("pages")
            whole = isinstance(pages, list) and pages and all(type(p) is int and p > 0 for p in pages)
            if not path or not whole:
                raise ConfigError("every source needs a path and a list of pages")
            checked.append({"path": path, "pages": pages})
        origin = _text(raw, "origin")
        if origin not in ORIGINS:
            raise ConfigError("origin must be user, drafted or agent, or left out")
        skill = _text(raw, "skill")
        if len(skill) > 40:
            raise ConfigError("skill must be the number of a skill, or left out")
    except ConfigError as exc:
        raise ConfigError(f"question {number}: {exc}") from None
    return {
        "question": question, "expected": expected, "not_in_documents": missing, "sources": checked,
        "origin": origin,
    } | ({"skill": skill} if skill else {})


def parse(data) -> CheckConfig:
    data = _section(data, "checks")
    raw = data.get("questions") or []
    if not isinstance(raw, list) or len(raw) > MAX_QUESTIONS:
        raise ConfigError(f"questions must be a list of at most {MAX_QUESTIONS}")
    questions = tuple(_question(item, number) for number, item in enumerate(raw, start=1))
    seen: set[str] = set()
    for item in questions:
        if item["question"] in seen:
            raise ConfigError(f"this question is there twice: {item['question'][:80]}")
        seen.add(item["question"])
    healthy = _percent(data, "healthy", CheckConfig.healthy)
    deteriorating = _percent(data, "deteriorating", min(CheckConfig.deteriorating, healthy * 0.75))
    if deteriorating >= healthy:
        raise ConfigError("deteriorating must be lower than healthy")
    tell_users = _text(data, "tell_users", CheckConfig.tell_users)
    if tell_users not in NOTICES:
        raise ConfigError(f"tell_users must be one of: {', '.join(NOTICES)}")
    keep_runs = _text(data, "keep_runs", CheckConfig.keep_runs).lower()
    if keep_runs != "all" and not re.fullmatch(r"[1-9]\d{0,4}d", keep_runs):
        raise ConfigError("keep_runs must be all, or a number of days such as 365d")
    return CheckConfig(
        every=_every(data.get("every", CheckConfig.every)),
        at=_clock(data.get("at", CheckConfig.at)),
        only_after_changes=_flag(data, "only_after_changes", "every" not in data and CheckConfig.only_after_changes),
        healthy=healthy,
        deteriorating=deteriorating,
        tell_users=tell_users,
        keep_runs=keep_runs,
        questions=questions,
    )


def _as_yaml(config: CheckConfig) -> str:
    import yaml  # part of the 'serve' extra

    data = {
        "every": config.every, "at": config.at,
        **({"only_after_changes": True} if config.only_after_changes else {}),  # earlier versions do not know it
        "healthy": config.healthy,
        "deteriorating": config.deteriorating, "tell_users": config.tell_users,
        "keep_runs": config.keep_runs,
        # Only what was given: no empty fields.
        "questions": [{k: v for k, v in q.items() if v} for q in config.questions],
    }
    return HEADER + "\n" + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)


class ChecksFile:
    """The checks file, read again whenever it changes. It need not exist."""

    def __init__(self, path: Path):
        """Raises ConfigError if the file cannot be used."""
        self.path = path
        self.config = CheckConfig()
        self.version = ""  # of the text last looked at; empty without a file
        self.error: str | None = None  # why that text is not in use
        self._lock = threading.RLock()
        self.refresh()
        if self.error:
            raise ConfigError(self.error)

    def _load(self, text: bytes) -> CheckConfig:
        import yaml

        try:
            return parse(yaml.safe_load(text.decode("utf-8")))
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            where = f" at line {mark.line + 1}" if mark else ""
            raise ConfigError(f"{self.path} is not valid YAML{where}") from None
        except (ConfigError, ValueError) as exc:
            raise ConfigError(f"{self.path}: {exc}") from None

    def refresh(self) -> CheckConfig:
        """A file that cannot be used leaves the last good one in force."""
        with self._lock:
            try:
                text = self.path.read_bytes()
            except FileNotFoundError:
                self.config, self.version, self.error = CheckConfig(), "", None
                return self.config
            except OSError as exc:
                self.error = f"Cannot read {self.path}: {exc.strerror}"
                return self.config
            version = hashlib.sha256(text).hexdigest()[:16]
            if version != self.version or self.error:
                self.version = version
                try:
                    self.config, self.error = self._load(text), None
                except ConfigError as exc:
                    self.error = str(exc)
            return self.config

    def add(self, question: dict) -> None:
        """Raises as save does."""
        with self._lock:
            questions = [*self.refresh().questions, question]
            self.save(self.version, {"questions": questions})

    def save(self, version: str, changes: dict) -> None:
        """Raises ConfigError if the changes are wrong, CheckConflict if the file moved on."""
        with self._lock:
            self.refresh()
            if version != self.version:
                raise CheckConflict("The checks file has changed since this was opened. Open it again and repeat the change.")
            if self.error:
                raise CheckConflict(f"Correct the file by hand first. {self.error}")
            wanted = parse(changes)
            config = replace(self.config, **{name: getattr(wanted, name) for name in changes})
            text = _as_yaml(config).encode("utf-8")
            self._load(text)  # what is written must be readable again
            target = self.path.resolve()  # keeps a link a link
            temporary = target.with_name(target.name + ".tmp")
            try:
                temporary.write_bytes(text)
                if target.exists():
                    shutil.copymode(target, temporary)
                    shutil.copy2(target, target.with_name(target.name + ".bak"))
                os.replace(temporary, target)
            except OSError as exc:
                raise CheckConflict(f"Cannot write {target}: {exc.strerror}") from exc
            self.refresh()


def _origins(questions: Iterable[dict]) -> dict:
    """How many come from where. Drafts borrow words from the documents, so real questions say more."""
    counts = Counter(q["origin"] for q in questions)
    return {"written": counts[""], "user": counts["user"], "drafted": counts["drafted"], "agent": counts["agent"]}


def next_due(config: CheckConfig, last_start: datetime | None, since: datetime) -> datetime | None:
    """When to run next; in the past if that was missed. since is when this schedule began."""
    if config.every == "off":
        return None
    if config.interval:
        return last_start + config.interval if last_start else since
    after = max(last_start, since) if last_start else since
    after = after.astimezone().replace(tzinfo=None)  # this machine's time
    hour, minute = map(int, config.at.split(":"))
    due = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
    while due <= after or (config.every != "day" and WEEKDAYS[due.weekday()] != config.every):
        due += timedelta(days=1)
    return due.astimezone()


def status_of(config: CheckConfig, correct: int, total: int) -> str:
    # Not from the rounded score, so that 79.6% does not count as 80.
    if correct * 100 >= config.healthy * total:
        return "healthy"
    return "deteriorating" if correct * 100 >= config.deteriorating * total else "poor"


def health(config: CheckConfig, run: dict | None) -> dict:
    """What the last finished run says, by the present thresholds."""
    if run is None:
        return {
            "status": "unknown", "score": None, "correct": None, "total": None, "checked_at": None,
            "message": "This agent's health has not been checked yet.",
        }
    correct, total = run["correct"], run["total"]
    status = status_of(config, correct, total)
    when = datetime.fromisoformat(run["finished_at"]).astimezone()
    return {
        "status": status,
        "score": 100 * correct // total,
        "correct": correct,
        "total": total,
        "checked_at": run["finished_at"],
        "message": f"This agent's health is {status}: {correct} of {total} test questions "
        f"correct on {when.day} {when:%b %Y}.",
    }


def _identity(question: str) -> str:
    return hashlib.sha256(question.encode()).hexdigest()[:12]


# What may differ between two runs, by its name in _conditions.
CONDITIONS = {
    "model": ("provider", "model", "think", "num_ctx"),
    "prompt": ("prompt", "instructions"),
    "notes": ("about", "notes"),
    "skills": ("skills",),
    "documents": ("documents",),
    "picture reading": ("pictures",),
    "search": ("search", "results", "widen", "size"),
    "search-monkey itself": ("code_sha",),
}


# From tracking.parameters: about the questions, or kept in full instead of as a fingerprint.
NOT_SETTINGS = ("questions_sha", "subset_sha", "questions", "prompt_sha", "corpus_sha", "documents")


def compare(old: list[dict], new: list[dict], old_params: dict, new_params: dict) -> dict:
    """How each question went before and now, in four groups, and what else changed."""
    before = {r["id"]: r for r in old}
    groups: dict[str, list] = {
        name: [] for name in ("right_right", "right_wrong", "wrong_right", "wrong_wrong", "added")
    }
    for result in new:
        entry = {"id": result["id"], "question": result["question"]}
        if (previous := before.pop(result["id"], None)) is None:
            groups["added"].append(entry)
            continue
        entry["expected_changed"] = previous["expected"] != result["expected"]
        words = ["right" if r["correct"] else "wrong" for r in (previous, result)]
        groups["_".join(words)].append(entry)
    groups["removed"] = [{"id": r["id"], "question": r["question"]} for r in before.values()]
    changed = [
        name for name, keys in CONDITIONS.items()
        if any(old_params.get(key) != new_params.get(key) for key in keys)
    ]
    return groups | {"conditions": changed}


def could_be_chance(worse: int, better: int) -> bool:
    """Whether answers that flipped this way could well have done so with nothing changed.

    An exact sign test (McNemar's) at the usual 5%: at least six flips, all one way, pass it.
    """
    flips = worse + better
    return 2 * sum(math.comb(flips, n) for n in range(min(worse, better) + 1)) / 2**flips >= 0.05


def _words(old: str, new: str) -> list[list[str]] | None:
    """The words kept, removed and added, or None if there is no difference."""
    if old == new:
        return None
    before, after = (re.findall(r"\s+|\S+\s*", text) for text in (old, new))
    parts = []
    for kind, a, b, c, d in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if kind == "equal":
            parts.append(["same", "".join(before[a:b])])
            continue
        if b > a:
            parts.append(["removed", "".join(before[a:b])])
        if d > c:
            parts.append(["added", "".join(after[c:d])])
    return parts


def _agent_lines(live: Settings, settings: dict, instructions: str) -> str:
    """What to change in the agent file for the live agent to become like a trial. Empty if nothing."""
    import yaml  # part of the 'serve' extra

    class Dumper(yaml.SafeDumper):
        pass

    Dumper.add_representer(str, lambda dumper, text: dumper.represent_scalar(
        "tag:yaml.org,2002:str", text, style="|" if "\n" in text else None
    ))
    changes = {}
    if settings["model"] != live.model:
        changes["llm"] = {"model": settings["model"]}
    if instructions.strip() != live.instructions.strip():
        changes["meta_prompt"] = instructions
    return yaml.dump(changes, Dumper=Dumper, sort_keys=False, allow_unicode=True, width=10**6) if changes else ""


def _setup_changes(old: dict, new: dict) -> dict:
    was, now = old["settings"], new["settings"]
    before, after = ({d["path"]: d["sha256"] for d in s["documents"]} for s in (old, new))
    return {
        "settings": [
            {"name": name, "before": was.get(name), "after": now.get(name)}
            for name in dict.fromkeys([*was, *now]) if was.get(name) != now.get(name)
        ],
        "instructions": _words(old["instructions"], new["instructions"]),
        "prompt": _words(old["prompt"], new["prompt"]),
        "documents": {
            "added": [path for path in after if path not in before],
            "removed": [path for path in before if path not in after],
            "changed": [path for path in after if path in before and after[path] != before[path]],
        },
    }


def side_by_side(old: list[dict], new: list[dict]) -> dict:
    """Two runs on the questions they share. One whose expected answer changed is not shared."""
    before, questions, left_out = {r["id"]: r for r in old}, [], []
    for result in new:
        previous = before.pop(result["id"], None)
        if previous is None:
            left_out.append({"question": result["question"], "why": "Only in the second run"})
        elif (previous["expected"], previous["answerable"]) != (result["expected"], result["answerable"]):
            left_out.append({"question": result["question"], "why": "Its expected answer was changed"})
        else:
            questions.append({
                "id": result["id"], "question": result["question"], "expected": result["expected"],
                "answerable": result["answerable"], "before": previous, "after": result,
            })
    left_out += [{"question": r["question"], "why": "Only in the first run"} for r in before.values()]

    def totals(side: str) -> dict:
        shown = [q[side] for q in questions if q[side]["answer"] is not None]
        return {"correct": sum(q[side]["correct"] for q in questions)} | {
            f"avg_{name}": round(sum(r[name] or 0 for r in shown) / len(shown), 1) if shown else None
            for name in ("seconds", "tokens")
        }

    flips = [(q["before"]["correct"], q["after"]["correct"]) for q in questions]
    worse, better = flips.count((True, False)), flips.count((False, True))
    return {
        "questions": questions, "left_out": left_out, "worse": worse, "better": better,
        "could_be_chance": could_be_chance(worse, better),
        "totals": {"before": totals("before"), "after": totals("after")},
    }


def _written(questions: list[dict], folder: Path) -> Path:
    path = folder / "questions.jsonl"
    path.write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in questions), encoding="utf-8")
    return path


def _setup(settings: Settings, asked: Path, questions: list[dict], documents: list[dict]) -> tuple[dict, str, str, list[dict]]:
    """What decides the answers: the settings, the prompt, the instructions and the documents."""
    params = tracking.parameters(settings, asked, [doc["sha256"] for doc in documents], [q["id"] for q in questions])
    return (
        {k: v for k, v in params.items() if k not in NOT_SETTINGS}, agent.system_prompt(settings.search),
        settings.instructions, [{"path": doc["path"], "sha256": doc["sha256"]} for doc in documents],
    )


def _never(spent: int) -> bool:
    return False


class Checks:
    """One background thread that asks the test questions when they are due."""

    def __init__(self, config: AgentConfig, llm: LLM, file: ChecksFile, history: History,
                 busy: Callable[[], bool]):
        """busy tells whether there is other work, which goes first."""
        self._settings, self._llm, self._busy = config.settings, llm, busy
        self.file, self.editable = file, config.page_edits
        self.skills: Callable[[], dict[str, str]] = dict  # the names of those in force, by their ids
        self._history = history
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._requested = False
        self._trial: Settings | None = None  # what the requested run tries, if it is a trial
        self._cancelled = threading.Event()
        self._halt: Callable[[int], bool] = _never  # whether the tuner wants its run to end
        self._spent = 0  # tokens, by the present run
        self._current: dict | None = None  # the run in progress
        self._progress = {"position": 0, "waiting": False}
        self._problem: str | None = None  # why runs cannot be started or saved
        self._runs = {run["id"]: run for run in history.runs()}  # oldest first
        for run in self._runs.values():
            if run["outcome"] == "running":  # it died with the agent
                run |= {"outcome": "stopped", "error": STOPPED}
                history.change_run(run["id"], outcome=run["outcome"], error=run["error"])
        self._since = self._schedule_start()

    def _schedule_start(self) -> datetime:
        """When the present schedule came into force, remembered over restarts.

        So a time missed while the agent was off is noticed, but a new schedule does not
        count times from before it existed.
        """
        self._schedule = wanted = self.file.config.schedule
        known = self._history.fact("schedule")
        if known and known["schedule"] == wanted:
            return datetime.fromisoformat(known["since"])
        now = datetime.now(timezone.utc)
        self._history.set_fact("schedule", {"schedule": wanted, "since": now.isoformat()})
        return now

    # --- what others ask

    def _last_finished(self) -> dict | None:
        """What the health comes from."""
        return next((r for r in self._live() if r["outcome"] == "finished"), None)

    def _live(self) -> list[dict]:
        """The runs of the agent as it is, newest first."""
        return [r for r in reversed(self._runs.values()) if not r["trial"]]

    def busy(self) -> bool:
        """Whether a check is running or about to."""
        with self._lock:
            return bool(self._current or self._requested)

    def health(self) -> dict:
        with self._lock:
            return health(self.file.refresh(), self._last_finished())

    def notice(self) -> dict | None:
        """The health, if users of the agent are to be told."""
        tell = self.file.refresh().tell_users
        if tell == "never":
            return None
        state = self.health()
        return state if tell == "always" or state["status"] in ("deteriorating", "poor") else None

    def _due(self) -> datetime | None:
        config = self.file.refresh()
        with self._lock:
            if config.schedule != self._schedule:
                self._since = self._schedule_start()
            last = next(iter(self._live()), None)
            times = [last["started_at"] if last else None, self._history.fact("check_skipped")]
            latest = max((datetime.fromisoformat(when) for when in times if when), default=None)
            return next_due(config, latest, self._since) if config.questions else None

    def _skipped(self) -> str | None:
        """When a check was last left out because nothing had changed, if none was made since."""
        skipped, last = self._history.fact("check_skipped"), next(iter(self._live()), None)
        return skipped if skipped and (last is None or last["started_at"] < skipped) else None

    def state(self) -> dict:
        due = self._due()
        config = self.file.config
        with self._lock:
            return {
                "health": health(config, self._last_finished()),
                "every": config.every,
                "at": config.at,
                "only_after_changes": config.only_after_changes,
                "skipped_at": self._skipped(),
                "healthy": config.healthy,
                "deteriorating": config.deteriorating,
                "tell_users": config.tell_users,
                "keep_runs": config.keep_runs,
                "questions": list(config.questions),
                "skills": self.skills(),
                "origins": _origins(config.questions),
                "file": str(self.file.path),
                "version": self.file.version,
                "error": self.file.error or self._problem,
                "editable": self.editable,
                "requested": self._requested,
                "running": self._current | self._progress if self._current else None,
                "next_run_at": due.astimezone(timezone.utc).isoformat(timespec="seconds") if due else None,
                "runs": self.list_runs(RUNS_SHOWN, trials=False)[0],
                "run_count": len(self._runs),
                "stopping": bool(self._current) and self._cancelled.is_set(),
                "live": {
                    "provider": self._settings.provider, "model": self._settings.model,
                    "instructions": self._settings.instructions,
                },
            }

    def list_runs(self, limit: int, offset: int = 0, trials: bool | None = None) -> tuple[list[dict], int]:
        """Newest first, and how many there are in all. trials: only those, or none of them."""
        config = self.file.config
        with self._lock:
            runs = [r for r in reversed(self._runs.values()) if trials is None or r["trial"] == trials]
        return [
            run | {"score": 100 * run["correct"] // run["total"]}
            | ({} if run["trial"] else {"status": status_of(config, run["correct"], run["total"])})
            if run["outcome"] == "finished" else run
            for run in runs[offset : offset + limit]
        ], len(runs)

    def run_details(self, run_id: str) -> dict | None:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None or run["outcome"] == "running":
                return None
            earlier = [r for r in self._live()
                       if r["outcome"] == "finished" and r["started_at"] < run["started_at"]]
        results = self._history.results(run_id)
        changes = None
        if earlier and run["outcome"] == "finished":
            previous = earlier[0]
            changes = {"previous": previous["id"]} | compare(
                self._history.results(previous["id"]), results,
                self._conditions(previous), self._conditions(run),
            )
        setup = self._history.get_setup(run["setup"]) if run["setup"] else None
        details = run | {"results": results, "changes": changes, "setup_details": setup, "search": search_score.score(results)}
        if run["trial"] and setup:
            details["agent_lines"] = _agent_lines(self._settings, setup["settings"], setup["instructions"])
        return details

    def _conditions(self, run: dict) -> dict:
        setup = self._history.get_setup(run["setup"]) if run["setup"] else None
        return setup["settings"] | setup if setup else {}

    def compare_runs(self, before: str, after: str) -> dict | None:
        """None unless both are finished runs."""
        with self._lock:
            runs = [self._runs.get(run_id) for run_id in (before, after)]
        if any(run is None or run["outcome"] != "finished" for run in runs):
            return None
        old, new = (self._history.get_setup(run["setup"]) for run in runs)
        return side_by_side(*(self._history.results(run["id"]) for run in runs)) | {
            "before": runs[0], "after": runs[1], "setup": _setup_changes(old, new),
        }

    def question_details(self, question_id: str, limit: int, offset: int = 0) -> dict | None:
        """How one test question went in each finished run. None if it was in none."""
        results, total, correct = self._history.question_results(question_id, limit, offset)
        if not total:
            return None
        with self._lock:
            entries = [r | {"run": self._runs[r["run"]]} for r in results if r["run"] in self._runs]
        return {"id": question_id, "results": entries, "total": total, "correct": correct}

    def describe(self, run_id: str, name: str, note: str) -> bool:
        """Name a run. False if there is no such run."""
        name, note = " ".join(name.split()), note.strip()
        if len(name) > MAX_NAME or len(note) > MAX_NOTE:
            raise ValueError(f"A name can have {MAX_NAME} characters, and a note {MAX_NOTE}.")
        with self._lock:
            if run_id not in self._runs:
                return False
            self._history.change_run(run_id, name=name, note=note)
            self._runs[run_id] = self._runs[run_id] | {"name": name, "note": note}
            return True

    # --- running

    def request(self) -> None:
        """Run as soon as possible. Raises CheckConflict if that makes no sense."""
        self._request(None)

    def try_change(self, model: str, instructions: str) -> None:
        """Ask the test questions with another model or prompt. The live agent stays as it is.

        Raises ValueError, or CheckConflict as request does.
        """
        model, instructions = model.strip(), instructions.strip()
        if not MODEL_NAME.fullmatch(model) or ".." in model:
            raise ValueError("Give the name of a model, without spaces.")
        if len(instructions) > MAX_PROMPT:
            raise ValueError(f"The prompt is longer than {MAX_PROMPT} characters.")
        if model == self._settings.model and instructions == self._settings.instructions.strip():
            raise ValueError("Change the model or the prompt first. To check the agent as it is, use Run now.")
        self._request(replace(self._settings, model=model, instructions=instructions))

    @property
    def settings(self) -> Settings:
        """Of the live agent."""
        return self._settings

    def change(self, **values) -> None:
        """What the live agent has from now on."""
        with self._lock:
            self._settings = replace(self._settings, **values)

    def questions(self) -> list[dict]:
        """As they are asked."""
        self.file.refresh()
        return self._questions()

    def approved(self) -> set[str]:
        """The ids of those that a person wrote or approved, which is all but those that the agent added by itself."""
        return {_identity(q["question"]) for q in self.file.refresh().questions if q["origin"] != "agent"}

    def last(self) -> dict | None:
        """The last finished check of the agent as it was then."""
        with self._lock:
            return self._last_finished()

    def overdue(self) -> bool:
        """Whether a check on the schedule is about to begin, or runs."""
        due = self._due()
        return self.busy() or bool(due and due <= datetime.now(timezone.utc))

    def baseline(self) -> dict | None:
        """The last finished check, if it still says how the agent does."""
        with self._lock:
            last = self._last_finished()
        return last if last and not self._changed() else None

    def perform(self, questions: list[dict], halt: Callable[[int], bool], trial: Settings | None = None,
                name: str = "", tell: Callable[[str, dict], None] | None = None) -> dict | None:
        """Ask these in the caller's own thread, for the tuner, and return the run, finished or not.

        Another check goes first. halt is asked before each question, with the tokens spent so far, whether to end.
        None if it said so before the run began. tell is given the run's id and each result.
        """
        while True:
            with self._lock:
                if not self._current and not self._requested:
                    if halt(0) or self._stopping.is_set():
                        return None
                    settings = trial or self._settings
                    run_id = self._begin(questions, settings, trial is not None, halt)
                    break
            if halt(0) or self._stopping.wait(WAIT_SECONDS):
                return None
        if name:
            self.describe(run_id, name, "")
        self._carry_out(run_id, questions, settings, tell)
        self._wake.set()  # a check may have become due meanwhile
        with self._lock:
            return self._runs[run_id]

    def results(self, run_id: str) -> list[dict]:
        return self._history.results(run_id)

    def documents(self, run: dict) -> list[dict]:
        """What the agent had read for this run."""
        return self._history.get_setup(run["setup"])["documents"]

    def stop_trial(self) -> None:
        """After the question being asked, or at once if it has not begun."""
        with self._lock:
            if self._requested and self._trial:
                self._requested, self._trial = False, None
            elif self._current and self._current["trial"]:
                self._cancelled.set()
            else:
                raise CheckConflict("No trial is running.")

    def _request(self, trial: Settings | None) -> None:
        config = self.file.refresh()
        with self._lock:
            if self._current or self._requested:
                raise CheckConflict("A check is already running.")
            if not config.questions:
                raise CheckConflict("There are no test questions yet.")
            self._requested, self._trial = True, trial
        self._wake.set()

    def start(self) -> None:
        threading.Thread(target=self._loop, name="checks", daemon=True).start()

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()
        self._finish("stopped", error=STOPPED)

    def _loop(self) -> None:
        while not self._stopping.is_set():
            self._wake.clear()
            try:
                due = self._due()
                self._forget_old_runs()
                # The tuner asks in its own thread, and a check waits for that.
                due = due and due <= datetime.now(timezone.utc) and not self._current
                if due and not self._requested and self.file.config.only_after_changes:
                    if self._busy():  # files may be being read, which is a change
                        due = False
                    elif not self._changed():
                        # Remembered, so that a change tomorrow morning waits for tomorrow night.
                        self._history.set_fact("check_skipped", datetime.now(timezone.utc).isoformat())
                        self._problem = None
                        continue
                if self._requested or due:
                    self._run()
                    self._problem = None
                    continue
            except Exception as exc:  # the schedule must survive anything
                self._problem = f"The check could not be started or saved: {type(exc).__name__}: {exc}"
                with self._lock:
                    self._requested, self._trial, self._current = False, None, None
            self._wake.wait(POLL_SECONDS)

    def _forget_old_runs(self) -> None:
        keep = self.file.config.keep_for
        if keep is None:
            return
        oldest = datetime.now(timezone.utc) - keep
        with self._lock:
            kept = [run["id"] for run in (self._last_finished(), self._current) if run]
            old = [r["id"] for r in self._runs.values()
                   if r["id"] not in kept and datetime.fromisoformat(r["started_at"]) < oldest]
            if old:
                self._history.delete_runs(old)
                for run_id in old:
                    del self._runs[run_id]

    def _give_way(self) -> None:
        while self._busy() and not self._ended():
            self._progress = self._progress | {"waiting": True}
            self._stopping.wait(WAIT_SECONDS)
        self._progress = self._progress | {"waiting": False}
        if self._ended():
            raise _Interrupted

    def _ended(self) -> bool:
        return self._stopping.is_set() or self._cancelled.is_set() or self._halt(self._spent)

    def _begin(self, questions: list[dict], settings: Settings, trial: bool,
               halt: Callable[[int], bool] = _never) -> str:
        """The id of the new run."""
        started = datetime.now(timezone.utc)
        name = stamp = started.astimezone().strftime("%Y%m%d-%H%M%S")
        with self._lock:
            number = 1
            while name in self._runs:
                number += 1
                name = f"{stamp}-{number}"
            run = {
                "id": name, "name": "", "note": "", "started_at": started.isoformat(),
                "finished_at": None, "outcome": "running", "error": None,
                "provider": settings.provider, "model": settings.model, "setup": None, "trial": trial,
                "correct": None, "total": len(questions), "avg_seconds": None, "avg_tokens": None,
            }
            self._history.add_run(run, questions)
            self._progress = {"position": 0, "waiting": False}
            self._runs[name] = self._current = run
            self._requested, self._trial = False, None
            self._halt, self._spent = halt, 0
            self._cancelled.clear()
        return name

    def _change_current(self, run_id: str, **values) -> None:
        with self._lock:
            if self._current and self._current["id"] == run_id:  # not if stop() was here first
                self._history.change_run(run_id, **values)
                self._runs[run_id] = self._current = self._runs[run_id] | values

    def _finish(self, outcome: str, **values) -> None:
        with self._lock:
            if self._current is None:  # stop() was here first
                return
            run_id = self._current["id"]
            values |= {
                "outcome": outcome,
                "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            } | self._history.averages(run_id)
            self._change_current(run_id, **values)
            self._current = None

    def _changed(self) -> bool:
        """Whether anything that decides the answers differs from the last finished check, or its questions do."""
        last = self._last_finished()
        setup = self._history.get_setup(last["setup"]) if last and last["setup"] else None
        if setup is None:
            return True
        questions = self._questions()
        before = {r["id"]: (r["expected"], r["answerable"]) for r in self._history.results(last["id"])}
        if before != {q["id"]: (q["expected_answer"], q["answerable"]) for q in questions}:
            return True
        conn = store.snapshot(self._settings.index_path)
        try:
            documents = store.list_documents(conn)
        finally:
            conn.close()
        with tempfile.TemporaryDirectory() as folder:
            now = _setup(self._settings, _written(questions, Path(folder)), questions, documents)
        settings, prompt, instructions, listed = json.loads(json.dumps(now))
        return (settings, prompt, instructions, sorted(listed, key=lambda doc: doc["path"])) != (
            setup["settings"], setup["prompt"], setup["instructions"], setup["documents"])

    def _questions(self) -> list[dict]:
        return [
            {
                "id": _identity(q["question"]), "question": q["question"],
                "expected_answer": q["expected"] or "Not found in the documents.",
                "sources": q["sources"], "answerable": not q["not_in_documents"],
            } | ({"skill": q["skill"]} if q.get("skill") else {})
            for q in self.file.config.questions
        ]

    def _run(self) -> None:
        questions = self._questions()
        with self._lock:
            if self._current:  # the tuner was faster
                return
            if not questions:  # they were removed just after the request
                self._requested, self._trial = False, None
                return
            settings = self._trial or self._settings
            run_id = self._begin(questions, settings, self._trial is not None)
        self._carry_out(run_id, questions, settings)

    def _carry_out(self, run_id: str, questions: list[dict], settings: Settings,
                   tell: Callable[[str, dict], None] | None = None) -> None:
        try:
            self._give_way()  # the first files may still be being read
            conn = store.snapshot(self._settings.index_path)
            try:
                correct = self._ask(conn, questions, run_id, settings, tell)
            finally:
                conn.close()
        except _Interrupted:
            return self._finish("stopped", error=CANCELLED if self._cancelled.is_set() else STOPPED)
        except LLMError as exc:
            return self._finish("stopped", error=str(exc))
        except Exception as exc:
            return self._finish("stopped", error=f"{type(exc).__name__}: {exc}")
        self._finish("finished", correct=correct)

    def _ask(self, conn: store.Store, questions: list[dict], run_id: str, settings: Settings,
             tell: Callable[[str, dict], None] | None = None) -> int:
        """How many were answered correctly. Raises LLMError if the model could not be used."""
        documents = store.list_documents(conn)
        if not documents:
            raise LLMError("No documents are indexed yet.")
        # The live model marks every run, so that trials are judged alike. It is used again when
        # only the prompt differs, to share its pace.
        llm = self._llm if settings.model == self._settings.model else build_llm(settings)
        settings = replace(settings, log_path=None)  # kept with the run, not in the log
        paths = {doc["doc_id"]: doc["path"] for doc in documents}
        sources = {q["id"]: q["sources"] for q in questions}
        # A question about a skill that was deleted stays, as any other.
        names = self.skills()
        tested = {q["id"]: names[q["skill"]] for q in questions if q.get("skill") in names}
        used = {skill.name for skill in agent.fitting(settings.skills, settings.num_ctx)}

        def before_each() -> None:
            self._give_way()
            position = min(self._progress["position"] + 1, len(questions))
            self._progress = {"position": position, "waiting": False}

        def record(result: dict, answer: agent.Answer | None) -> None:
            more = {k: result[k] for k in ("flags", "pages_read", "page_found") if k in result}
            if answer:
                more["steps"] = agent.steps(answer.tool_calls, paths, answer.troubles)
                more["sources"] = sources[result["id"]]
            if name := tested.get(result["id"]):  # by its name at the time
                more["skill"] = {"name": name, "used": name in used, "followed": bool(answer) and name in answer.skills}
            self._history.save_result(run_id, result["id"], result, more)
            self._spent += result.get("tokens") or 0
            if tell:
                tell(run_id, result)

        with tempfile.TemporaryDirectory() as folder:
            asked = _written(questions, Path(folder))
            setup = self._history.setup(*_setup(settings, asked, questions, documents))
            self._change_current(run_id, setup=setup)

            def ask() -> list[dict]:
                return evaluate.run(
                    conn, llm, settings, questions, Path(folder), wait=before_each, record=record,
                    marker=self._llm,
                )

            results = ask()
            if any("error" in r for r in results):
                try:
                    results = ask()  # once more, only those that failed
                except LLMError:  # they failed again; what was answered still counts
                    results = evaluate.load_questions(Path(folder) / "results.jsonl")
        errors = [r["error"] for r in results if "error" in r]
        if len(errors) == len(results):
            raise LLMError(errors[-1] if errors else "No question was answered.")
        return sum(r.get("correct") is True for r in results)
