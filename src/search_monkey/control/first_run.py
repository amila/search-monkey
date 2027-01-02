"""The first start of the app on one's own computer: where the AI model runs, and getting it if it runs here.

The model is run by Ollama. One that is there already is used. Otherwise, on a Mac, it is fetched into the app's own folder.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from pathlib import Path

import httpx

from . import windows
from .db import Database
from .settings import ControlSettings

# What the memory of a computer can run, largest first: the memory it takes in GB, the model and its download in GB.
MODELS = ((16, "qwen3.5:9b", 6.6), (8, "qwen3.5:4b", 3.3))
OLLAMA_VERSION = "0.40.26"
OLLAMA_RELEASE = f"https://github.com/ollama/ollama/releases/download/v{OLLAMA_VERSION}"
OLLAMA_FILES = {"darwin": "ollama-darwin.tgz", "win32": "ollama-windows-amd64.zip"}  # others install it themselves
START_WAIT = 60


class Stopped(Exception):
    """Paused, or the app is closing."""


class Failed(Exception):
    """With words for the person."""


def memory_gb() -> int:
    if sys.platform == "win32":
        return round(windows.memory_bytes() / 2**30)
    try:
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30)
    except (ValueError, OSError):
        return 0


def suggested(gigabytes: int) -> tuple[str, float] | None:
    """The model for a computer with this much memory, or none if it has too little for one that answers well."""
    return next(((model, size) for needs, model, size in MODELS if gigabytes >= needs), None)


def installed_program() -> str | None:
    places = ("/Applications/Ollama.app/Contents/Resources/ollama", "/opt/homebrew/bin/ollama", "/usr/local/bin/ollama")
    if sys.platform == "win32" and (local := os.environ.get("LOCALAPPDATA")):
        places = (str(Path(local) / "Programs" / "Ollama" / "ollama.exe"),)
    return shutil.which("ollama") or next((place for place in places if os.access(place, os.X_OK)), None)


class FirstRun:
    def __init__(self, settings: ControlSettings, db: Database):
        self.db = db
        self.url = settings.ollama_url
        self.place = settings.data_dir / "ollama"
        self.memory = memory_gb()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._server = None  # an Ollama that we started
        self.download = {"state": "idle", "done": 0, "total": 0, "said": ""}

    # --- what was chosen

    def _choice(self) -> dict:
        found = self.db.row("SELECT value FROM choices WHERE name = 'first_run'")
        return json.loads(found["value"]) if found else {}

    def _keep(self, **changes) -> None:
        self.db.write("INSERT INTO choices VALUES ('first_run', ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                      json.dumps(self._choice() | changes))

    def state(self) -> dict:
        choice, found = self._choice(), suggested(self.memory)
        return {
            "needed": not choice.get("done") and not self.db.agents(),
            "memory_gb": self.memory, "model": found and found[0], "size_gb": found and found[1],
            "runs": choice.get("where") == "here" or bool(choice.get("runs")), "chosen": choice.get("model"),
            "where": choice.get("where"), "provider": choice.get("provider"), "download": dict(self.download),
        }

    def here(self) -> None:
        """Gets the model, or goes on getting it. The computer must have the memory for one."""
        found = suggested(self.memory)
        if not found:
            raise ValueError(f"This computer has {self.memory} GB of memory, which is too little for a model that answers well. "
                             "Choose an online service.")
        model = self._choice().get("model") or found[0]
        self.db.write("UPDATE providers SET answer_models = ? WHERE name = 'ollama' AND kind = 'ollama'", json.dumps([model]))
        self._keep(where="here", provider="ollama", model=model)
        self._start(model)

    def online(self, provider: str) -> None:
        found = self.db.row("SELECT kind, key FROM providers WHERE name = ?", provider)
        if not found or found["kind"] == "ollama" or not found["key"]:
            raise ValueError("Connect the online service with its key first.")
        self.pause()
        self.download.update(state="idle", said="")
        self._keep(where="online", provider=provider)

    def done(self) -> None:
        self._keep(done=True)

    def fetch(self, model: str) -> None:
        """For someone who adds Ollama later, under Model providers: gets it and the model, and has it run whenever the app does."""
        if self._thread and self._thread.is_alive() and self._choice().get("model") != model:
            self.pause()
        self._keep(runs=True, model=model)
        self._start(model)

    # --- getting the model

    def begin(self) -> None:
        """When the app opens, or someone goes on after a pause: the model runs, and what was not all there is fetched further."""
        choice = self._choice()
        if choice.get("where") == "here" or choice.get("runs"):
            self._start(choice["model"])

    def pause(self) -> None:
        with self._lock:
            thread = self._thread
            self._stop.set()
        if thread:
            thread.join(10)
        if self.download["state"] == "getting":
            self.download.update(state="paused")

    def end(self) -> None:
        self.pause()
        if self._server:
            self._server.terminate()
            try:
                self._server.wait(10)
            except subprocess.TimeoutExpired:
                self._server.kill()
            self._server = None

    def _start(self, model: str) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop = threading.Event()
            self.download.update(state="getting", said="")
            self._thread = threading.Thread(target=self._get, args=(model, self._stop), daemon=True)
            self._thread.start()

    def _get(self, model: str, stop: threading.Event) -> None:
        try:
            with httpx.Client(timeout=httpx.Timeout(30, read=600), trust_env=False) as local:
                self._run_ollama(local, stop)
                if model not in self._there(local):
                    self._pull(local, model, stop)
            self.download.update(state="done", done=self.download["total"], said="")
        except Stopped:
            self.download.update(state="paused")
        except Failed as exc:
            self.download.update(state="failed", said=str(exc))
        except (httpx.HTTPError, OSError, ValueError, tarfile.TarError, zipfile.BadZipFile) as exc:
            print(f"the model could not be fetched: {exc!r}", file=sys.stderr, flush=True)
            self.download.update(state="failed", said="It could not be downloaded. Check the internet connection, and try again.")

    def _answers(self, local: httpx.Client) -> bool:
        try:
            return local.get(f"{self.url}/api/version", timeout=2).status_code == 200
        except httpx.HTTPError:
            return False

    def _there(self, local: httpx.Client) -> set[str]:
        return {one.get("name") for one in local.get(f"{self.url}/api/tags").raise_for_status().json().get("models", [])}

    def _run_ollama(self, local: httpx.Client, stop: threading.Event) -> None:
        if self._answers(local):
            return
        program = installed_program() or self._fetched(stop)
        address = httpx.URL(self.url)
        self._server = subprocess.Popen(
            [program, "serve"], env=os.environ | {"OLLAMA_HOST": f"{address.host}:{address.port}"},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=windows.NO_WINDOW if sys.platform == "win32" else 0)
        until = time.monotonic() + START_WAIT
        while not self._answers(local):
            if stop.wait(0.2):
                raise Stopped
            if self._server.poll() is not None or time.monotonic() > until:
                raise Failed("The program that runs the model did not start. Restart the computer, and try again.")

    def _own_program(self) -> Path:
        return self.place / ("ollama.exe" if sys.platform == "win32" else "ollama")

    def has_program(self) -> bool:
        return bool(installed_program()) or self._own_program().exists()

    def can_install(self) -> bool:
        return self.has_program() or sys.platform in OLLAMA_FILES

    def _fetched(self, stop: threading.Event) -> str:
        """Ollama's own program, fetched once into the app's folder."""
        program = self._own_program()
        if program.exists():
            return str(program)
        name = OLLAMA_FILES.get(sys.platform)
        if not name:
            raise Failed("Install Ollama from ollama.com/download first, then try again.")
        new = self.place.with_name("ollama.new")
        shutil.rmtree(new, ignore_errors=True)
        new.mkdir(parents=True)
        packed = new / name
        with httpx.Client(follow_redirects=True, timeout=60) as web:
            sums = web.get(f"{OLLAMA_RELEASE}/sha256sum.txt").raise_for_status().text
            wanted = next((line.split()[0] for line in sums.splitlines() if line.endswith(name)), None)
            found = hashlib.sha256()
            with web.stream("GET", f"{OLLAMA_RELEASE}/{name}") as reply, open(packed, "wb") as file:
                reply.raise_for_status()
                self.download.update(done=0, total=int(reply.headers.get("content-length", 0)), said="program")
                for piece in reply.iter_bytes(1 << 20):
                    if stop.is_set():
                        raise Stopped
                    file.write(piece)
                    found.update(piece)
                    self.download["done"] += len(piece)
        if found.hexdigest() != wanted:
            raise Failed("The download arrived damaged. Try again.")
        if name.endswith(".zip"):
            with zipfile.ZipFile(packed) as unpacked:
                unpacked.extractall(new)  # which keeps all of it inside the folder
        else:
            with tarfile.open(packed) as tar:
                tar.extractall(new, filter="data")
        packed.unlink()
        shutil.rmtree(self.place, ignore_errors=True)
        new.rename(self.place)
        return str(program)

    def _pull(self, local: httpx.Client, model: str, stop: threading.Event) -> None:
        layers: dict[str, tuple[int, int]] = {}
        self.download.update(done=0, total=0, said="")
        with local.stream("POST", f"{self.url}/api/pull", json={"model": model}) as reply:
            reply.raise_for_status()
            for line in reply.iter_lines():
                if stop.is_set():
                    raise Stopped
                said = json.loads(line or "{}")
                if "error" in said:
                    print(f"Ollama: {said['error']}", file=sys.stderr, flush=True)
                    raise Failed("It could not be downloaded. Check the internet connection and the free space on the disk, "
                                 "and try again.")
                if said.get("total"):
                    layers[said.get("digest", "")] = (said.get("completed", 0), said["total"])
                    done, total = map(sum, zip(*layers.values()))
                    self.download.update(done=done, total=total)
                if said.get("status") == "success":
                    return
        raise Failed("The download broke off. Try again.")
