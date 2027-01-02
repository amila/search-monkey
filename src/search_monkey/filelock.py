"""A lock on an open file, which goes when the process does. On Windows as on Linux and a Mac."""

import sys
from typing import IO

if sys.platform == "win32":
    import msvcrt

    PLACE = 1 << 30  # Windows also keeps others from reading what is locked, so a byte that is never written

    def lock(handle: IO) -> None:
        """Raises OSError if another process, or another handle of this one, has it."""
        handle.seek(PLACE)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
else:
    import fcntl

    def lock(handle: IO) -> None:
        """Raises OSError if another process, or another handle of this one, has it."""
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
