"""Runs agents and connectors as ordinary programs of this computer, for one person who has no Docker. desktop.py uses it.

Neither is shut in here: each may do what the person may. A connector still connects only to the addresses it
may (see reach.py of search_monkey_connectors). Both get none of the settings of this program, and end when this
program ends, also when that is cut short. An agent answers only to this computer.
"""

import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from . import windows
from .agents import settle_here
from .connectors import folder_of
from .launcher import LOG_LINES, STOP_SECONDS, LaunchError, Names, Things

HERE = "127.0.0.1"
IMAGE = "this-program"  # the only version there is, so there is no other to go back to
KEPT = ("PATH", "HOME", "USER", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "PYTHONUTF8", "PYTHONDONTWRITEBYTECODE")  # of our environment, which may have keys in it
if sys.platform == "win32":  # without which Windows programs cannot reach the network or find their folders
    KEPT += ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "COMSPEC", "PATHEXT",
             "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")
NOT_HERE = "This works only with Search Monkey on a server, which can open network shares and convert documents"
NO_SERVICES = "Services such as SharePoint need more to be installed. Run: python -m pip install '.[app]'"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind((HERE, 0))
        return probe.getsockname()[1]


def _environment() -> dict[str, str]:
    """What a program that we start gets of ours, which may have keys in it."""
    return {name: os.environ[name] for name in KEPT if name in os.environ} | {
        "PYTHONSAFEPATH": "1"}  # no code from the folder it starts in


def _start(arguments: list[str], cwd: Path, environment: dict[str, str]) -> subprocess.Popen:
    """One of this module's programs. It ends when we close what it reads; see main."""
    try:
        return subprocess.Popen(
            [sys.executable, "-m", __name__, *arguments], cwd=cwd, env=environment,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
            # So that Ctrl-C comes to us alone, and we stop them in our own way.
            **({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32" else {"start_new_session": True}),
        )
    except OSError as exc:
        raise LaunchError(f"It could not be started: {exc.strerror}") from exc


def end_with_stdin() -> None:
    """Ends this program when whoever started it closes what it reads, or is gone."""
    import signal
    import time

    # Read from a copy. While a thread of Windows waits on the usual input, loading some libraries waits with it.
    pipe, nothing = os.dup(0), os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)

    def listen() -> None:
        while os.read(pipe, 1024):
            pass
        signal.raise_signal(signal.SIGTERM)  # on Windows, os.kill would end us at once
        time.sleep(STOP_SECONDS)
        os._exit(1)

    threading.Thread(target=listen, daemon=True).start()


def pick_folder() -> str:
    """Asks with the computer's own window. Nothing if it was closed."""
    if sys.platform == "win32":
        return windows.pick_folder()
    found = subprocess.run(
        ["/usr/bin/osascript", "-e", "activate", "-e", 'POSIX path of (choose folder with prompt "Which folder should the monkey read?")'],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=600)
    return found.stdout.strip().rstrip("/") if found.returncode == 0 else ""


class _Program:
    """launch: of an agent, which definition it has; of a connector, which run this is."""

    def __init__(self, launch: str, process: subprocess.Popen, port: int = 0):
        self.launch, self.port, self.process = launch, port, process
        self.said: deque[str] = deque(maxlen=LOG_LINES)
        self._reader = threading.Thread(target=self._listen, name="program output", daemon=True)
        self._reader.start()

    def _listen(self) -> None:
        for line in self.process.stdout:
            self.said.append(f"{datetime.now(timezone.utc).isoformat()} {line.rstrip()}")

    @property
    def running(self) -> bool:
        return self.process.poll() is None

    def ask_to_stop(self) -> None:
        """By closing what it reads. The same happens when we are gone."""
        self.process.stdin.close()

    def end(self, seconds: float) -> None:
        try:
            self.process.wait(seconds)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self._reader.join(timeout=2)


class ProcessDriver:
    """See Driver in launcher.py. control_port is where agents reach the control plane."""

    def __init__(self, data_dir: Path, control_port: int):
        self._own = data_dir.resolve().parent  # the folder of this program, which no monkey is pointed at
        self._agents_dir, self._control = data_dir / "agents", f"http://{HERE}:{control_port}"
        self._data_dir = data_dir
        self._agents: dict[str, _Program] = {}
        self._collectors: dict[str, _Program] = {}
        self._lock = threading.Lock()
        self._closed = False

    def address(self, agent_id: str) -> str:
        one = self._agents.get(agent_id)
        return f"http://{HERE}:{one.port if one else 1}"  # nothing answers at 1, which people are told in the usual way

    def list(self) -> Things:
        with self._lock:
            return [{"id": name, "launch": one.launch, "running": one.running, "exit_code": one.process.returncode or 0,
                     "out_of_memory": False, "attached": True} for name, one in self._agents.items()]

    def attach(self) -> None:
        pass

    def start(self, agent_id: str, launch: str, memory_mb: int, cpus: float,
              folders: dict[str, str], image: str, shares: dict[str, dict]) -> None:
        if shares:
            raise LaunchError(NOT_HERE)
        for path in folders.values():
            self.folders(path)
        self.remove(agent_id)
        folder, port = (self._agents_dir / agent_id).resolve(), free_port()
        settle_here(folder, HERE, port, folders)
        environment = _environment() | {
            "MONKEY_CONTROL_URL": self._control, "MONKEY_STATE_DIR": str(folder / "state"),
            "NO_PROXY": "*", "no_proxy": "*",  # all it talks to is here
        }
        with self._lock:
            if self._closed:
                raise LaunchError("Search Monkey is closing")
            self._agents[agent_id] = _Program(launch, _start([str(folder / "config")], folder / "config", environment), port)

    def stop(self, agent_id: str) -> None:
        if one := self._agents.get(agent_id):
            one.ask_to_stop()
            one.end(STOP_SECONDS)

    def kill(self, agent_id: str) -> None:
        if one := self._agents.get(agent_id):
            one.end(0)

    def remove(self, agent_id: str) -> None:
        self.stop(agent_id)
        with self._lock:
            self._agents.pop(agent_id, None)

    def close(self) -> None:
        """Stops them all, at once."""
        with self._lock:
            self._closed = True
            left = [*self._agents.values(), *self._collectors.values()]
        for one in left:
            one.ask_to_stop()
        for one in left:
            one.end(STOP_SECONDS)

    def logs(self, agent_id: str, lines: int) -> str:
        one = self._agents.get(agent_id)
        return "\n".join([*one.said][-lines:]) if one else ""

    def images(self) -> dict:
        return {"current": IMAGE, "built": {IMAGE: ""}}

    def forget_images(self, images: Names) -> None:
        pass

    # --- what needs containers, or a server

    def can_attach(self) -> bool:
        return False

    def can_convert(self) -> bool:
        return False

    def folders(self, path: str) -> Names:
        """The folders in a folder of this computer. Raises LaunchError if monkeys cannot read it."""
        found = Path(path)
        try:
            if not found.is_absolute() or not found.is_dir():
                raise LaunchError(f"There is no folder {path}")
            found = found.resolve()
            if found.is_relative_to(self._own) or self._own.is_relative_to(found):
                raise LaunchError("That folder holds Search Monkey's own files. Choose a folder with only your documents, "
                                  "such as one inside Documents")
            return sorted(one.name for one in found.iterdir() if one.is_dir() and not one.name.startswith("."))
        except OSError as exc:
            allow = (". On a Mac, allow it under System Settings, Privacy & Security, Files and Folders"
                     if sys.platform == "darwin" else "")
            raise LaunchError(f"{path} cannot be read: {exc.strerror}{allow}") from None

    def try_share(self, share: dict) -> int:
        raise LaunchError(NOT_HERE)

    def convert(self, name: str, run: str) -> None:
        raise LaunchError(NOT_HERE)

    # --- connectors

    def collect(self, name: str, run: str, near: bool = False) -> None:
        """near is for the networks of containers. What a connector may connect to, it sees to itself."""
        self.drop_collector(name)
        folder = folder_of(self._data_dir, name).resolve()
        job = json.loads((folder / "job" / "job.json").read_text(encoding="utf-8"))
        if job.get("services") and not importlib.util.find_spec("unstructured_ingest"):
            raise LaunchError(NO_SERVICES)
        with self._lock:
            if self._closed:
                raise LaunchError("Search Monkey is closing")
            process = _start(["--collect", str(folder)], folder, _environment() | {"PYTHONDONTWRITEBYTECODE": "1"})
            self._collectors[name] = _Program(run, process)

    def collectors(self) -> Things:
        with self._lock:
            return [{"id": name, "run": one.launch, "converts": False, "running": one.running, "out_of_memory": False}
                    for name, one in self._collectors.items()]

    def drop_collector(self, name: str) -> None:
        with self._lock:
            one = self._collectors.pop(name, None)
        if one:
            one.end(0)


def main() -> int:
    """One agent, or one run of a connector. It ends when whoever started it closes the pipe or is gone."""
    end_with_stdin()
    if sys.argv[1] == "--collect":
        from search_monkey_connectors.collect import main as collect

        del sys.argv[1]
        collect()
        return 0
    from ..cli import main as command

    return command(["serve", sys.argv[1]])


if __name__ == "__main__":
    sys.exit(main())
