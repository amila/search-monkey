"""Hands out the documents of one service while agents read them: lists all, and fetches one at a time.

The control plane leaves what it wants in job/asks, one file for each, and finds the reply in out: N.json, and N or N.list with what is
large. That way this container needs no way to the control plane. It ends by itself when nobody asks any more.

One of these, WEB, has no service: it fetches pages and files of websites that a connector left where they are.
"""

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from .collect import MAX_FILE, MAX_FILES, Refused, becomes, fetch_one, readable, suffix_in, write_json
from .names import folder_part, part
from .services import about
from .texts import MADE

IDLE_SECONDS = 600  # the control plane usually ends it earlier
LOOK_EVERY = 0.1
WEB = "web--pages"  # no connector or service gets such a name from its title


class Hand:
    def __init__(self, root: Path, name: str, open_service, clock=time.monotonic, sleep=time.sleep, fetcher=None):
        self._fetcher = fetcher
        self._job, self._out, self._name, self._open = root / "job", root / "out", name, open_service
        self._clock, self._sleep, self._done = clock, sleep, set()
        self._last = clock()

    def run(self) -> None:
        if self._name == WEB:
            write_json(self._out / "opened.json", {"host_keys": {}})
            return self._serve()
        try:
            self._kind, self._service = self._open(self._name, "", self._out / "room")
        except Refused as exc:
            return write_json(self._out / "result.json", {"problem": str(exc)})
        self._group = about(self._kind)["group"]
        write_json(self._out / "opened.json", {"host_keys": {self._name: self._service.host_key} if self._service.host_key else {}})
        self._serve()

    def _serve(self) -> None:
        while self._clock() - self._last < IDLE_SECONDS:
            for number, ask in self._asked():
                if "url" in ask:
                    self._page(number, ask)
                else:
                    self._list(number) if "list" in ask else self._file(number, ask)
            self._sleep(LOOK_EVERY)

    def _asked(self, files_only: bool = False):
        for path in sorted((self._job / "asks").glob("*.json")):
            if path.stem in self._done:
                continue
            try:
                ask = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):  # it was taken back
                continue
            if files_only and "list" in ask:
                continue
            self._done.add(path.stem)
            self._last = self._clock()
            yield path.stem, ask
            self._last = self._clock()

    def _reply(self, number: str, **said) -> None:
        write_json(self._out / f"{number}.json", said)  # the last thing, so that the rest is there

    # --- one document

    def _page(self, number: str, ask: dict) -> None:
        try:
            self._reply(number, title=fetch_one(self._fetcher, ask["url"], ask["when"], self._out / number))
        except Refused as exc:
            self._reply(number, problem=str(exc))
        except OSError as exc:
            self._reply(number, problem=f"It could not be saved ({type(exc).__name__})")

    def _file(self, number: str, ask: dict) -> None:
        try:
            entry = self._service.again(ask["written"])
            found, file = self._fetch(entry, ask.get("part", 0))
            if found.content is None:
                file.rename(self._out / number)
            else:
                (self._out / number).write_bytes(found.told(entry.url, f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"))
            self._reply(number, title=found.title)
        except Refused as exc:
            self._reply(number, problem=str(exc))
        except OSError as exc:
            self._reply(number, problem=f"It could not be saved ({type(exc).__name__})")
        self._service.clear()

    def _fetch(self, entry, part_of_it: int = 0):
        """part_of_it: which of the files that belong to the entry, such as an attachment of a page."""
        if entry.size > MAX_FILE:
            raise Refused(f"It is larger than {MAX_FILE // 1024**2} MB")
        files = self._service.get(entry)
        if not 0 <= part_of_it < len(files):
            raise Refused("There is no such document", True)
        path, file = files[part_of_it]
        return becomes(file, suffix_in(path) or (".txt" if self._group == "pages" else ""), entry.url), file

    # --- all of them

    def _list(self, number: str) -> None:
        """Files are handed out in between, since a long list can take an hour."""
        try:
            known = json.loads((self._job / "known.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            known = {}
        count, why = 0, ""
        with (self._out / f"{number}.list").open("w", encoding="utf-8") as listed:
            try:
                for entry in self._service.entries():
                    if one := self._line(entry, known.get(entry.id)):
                        count += 1
                        if count > MAX_FILES:
                            raise Refused(f"There are more than {MAX_FILES:,} documents. An administrator can choose a part of it under Document stores")
                        listed.write(json.dumps(one) + "\n")
                    for other, ask in self._asked(files_only=True):
                        self._file(other, ask)
            except Refused as exc:
                why = str(exc)
        self._reply(number, count=count, problem=why)

    def _line(self, entry, known: list | None) -> dict | None:
        """known: its mark, suffix and tag from the last list."""
        *folders, last = entry.path.split("/")
        if any(one.startswith((".", "~$")) for one in (*folders, last)):
            return None
        mark, suffix = entry.mark or entry.modified, suffix_in(entry.path)
        stem, tag = last[:len(last) - len(suffix)], mark
        if suffix and not readable(suffix, self._group):
            tag = tag or "-"  # it is only named
        elif known and mark and known[0] == mark:
            _, suffix, tag = known
        elif not suffix or not mark:
            # What kind it is, or whether it has changed, shows only in the document.
            try:
                found, _ = self._fetch(entry)
                suffix, tag = found.suffix, mark or found.digest
            except Refused as exc:
                if exc.gone:
                    return None
                if known:
                    mark, suffix, tag = known
                tag = tag or "-"
        else:
            suffix = MADE.get(suffix, suffix)
        name = "/".join([*map(folder_part, folders), f"{part(stem) or 'document'}{suffix}"])
        return {"id": entry.id, "name": name, "mark": mark, "suffix": suffix, "tag": tag, "written": self._service.written(entry)}
