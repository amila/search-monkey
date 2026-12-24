"""One writer per agent workspace."""

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


class Busy(RuntimeError):
    pass


@contextmanager
def workspace(folder: Path) -> Iterator[None]:
    """Held while anything writes to the folder; the lock goes when the process does."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Busy(f"Another process is using {folder} (is the agent already running?)") from exc
        yield
