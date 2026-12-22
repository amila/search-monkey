"""One writer per ingested folder, and one file converter per machine."""

import fcntl
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path


class Busy(RuntimeError):
    pass


@contextmanager
def ingested_folder(folder: Path) -> Iterator[None]:
    """Held while anything writes to the folder; the lock goes when the process does."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Busy(f"Another process is using {folder} (is the agent already running?)") from exc
        yield


def converter(waiting: Callable[[], None]):
    """Wait for this machine's turn to load Docling. Keep the result: closing it lets go."""
    folder = Path.home() / ".search-monkey"
    folder.mkdir(exist_ok=True)
    handle = (folder / "converter.lock").open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        waiting()
        fcntl.flock(handle, fcntl.LOCK_EX)
    return handle
