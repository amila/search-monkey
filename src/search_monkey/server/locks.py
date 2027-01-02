"""One writer per agent workspace."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..filelock import lock


class Busy(RuntimeError):
    pass


@contextmanager
def workspace(folder: Path) -> Iterator[None]:
    """Held while anything writes to the folder; the lock goes when the process does."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "lock").open("a") as handle:
        try:
            lock(handle)
        except OSError as exc:
            raise Busy(f"Another process is using {folder} (is the agent already running?)") from exc
        yield
