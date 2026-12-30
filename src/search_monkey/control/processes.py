"""Runs agents as ordinary programs of this computer, for one person who has no Docker. desktop.py uses it.

An agent is not shut in here: it may do what the person may. It answers only to this computer, gets none of the
settings of this program, and ends when this program ends, also when that is cut short.
"""

import os
import socket
import subprocess
import sys
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from .agents import settle_here
from .launcher import LOG_LINES, STOP_SECONDS, LaunchError, Names, Things

HERE = "127.0.0.1"
IMAGE = "this-program"  # the only version there is, so there is no other to go back to
KEPT = ("PATH", "HOME", "USER", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE")  # of our environment, which may have keys in it
NOT_HERE = "This works only with Search Monkey on a server. Here, monkeys read what you upload, or a folder on this computer"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind((HERE, 0))
        return probe.getsockname()[1]


def pick_folder() -> str:
    """Asks with the Mac's own window. Nothing if it was closed."""
    found = subprocess.run(
        ["/usr/bin/osascript", "-e", "activate", "-e", 'POSIX path of (choose folder with prompt "Which folder should the monkey read?")'],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=600)
    return found.stdout.strip().rstrip("/") if found.returncode == 0 else ""


class _Agent:
    def __init__(self, launch: str, port: int, process: subprocess.Popen):
        self.launch, self.port, self.process = launch, port, process
        self.said: deque[str] = deque(maxlen=LOG_LINES)
        self._reader = threading.Thread(target=self._listen, name="agent output", daemon=True)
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
        self._agents: dict[str, _Agent] = {}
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
        environment = {name: os.environ[name] for name in KEPT if name in os.environ} | {
            "MONKEY_CONTROL_URL": self._control, "MONKEY_STATE_DIR": str(folder / "state"),
            "NO_PROXY": "*", "no_proxy": "*",  # all it talks to is here
            "PYTHONSAFEPATH": "1",  # no code from the folder it starts in
        }
        with self._lock:
            if self._closed:
                raise LaunchError("Search Monkey is closing")
            try:
                process = subprocess.Popen(
                    [sys.executable, "-m", __name__, str(folder / "config")], cwd=folder / "config", env=environment,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                    start_new_session=True,  # so that Ctrl-C comes to us alone, and we stop agents in our own way
                )
            except OSError as exc:
                raise LaunchError(f"It could not be started: {exc.strerror}") from exc
            self._agents[agent_id] = _Agent(launch, port, process)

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
            left = [*self._agents.values()]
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

    def collectors(self) -> Things:
        return []

    def drop_collector(self, name: str) -> None:
        pass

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
            raise LaunchError(f"{path} cannot be read: {exc.strerror}. On a Mac, allow it under System Settings, "
                              "Privacy & Security, Files and Folders") from None

    def try_share(self, share: dict) -> int:
        raise LaunchError(NOT_HERE)

    def collect(self, name: str, run: str, near: bool = False) -> None:
        raise LaunchError(NOT_HERE)

    def convert(self, name: str, run: str) -> None:
        raise LaunchError(NOT_HERE)


def main() -> int:
    """One agent. It ends when whoever started it closes the pipe or is gone."""
    import signal
    import time

    from ..cli import main as command

    def listen() -> None:
        while os.read(0, 1024):
            pass
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(STOP_SECONDS)
        os._exit(1)

    threading.Thread(target=listen, daemon=True).start()
    return command(["serve", sys.argv[1]])


if __name__ == "__main__":
    sys.exit(main())
