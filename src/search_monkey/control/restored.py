"""Makes a database that came out of a backup ready for use. deploy/restore.sh runs it.

Sessions end. API tokens keep working, and so do those that were revoked after the backup was made.
"""

import sys
import time

from .db import Database
from .settings import load_settings


def ready(db: Database) -> dict:
    """What people should know: how many agents and tokens there are now."""
    if (found := db.row("PRAGMA integrity_check")["integrity_check"]) != "ok":
        raise ValueError(f"The database in this backup is damaged: {found}")
    db.write("DELETE FROM sessions")
    db.write("DELETE FROM links")
    # Their containers are not there, or are from a launch that this database does not know. That is no crash.
    db.write("UPDATE agents SET ended = launch, failures = 0, next_try = 0, restart = 0, upgrade = 0")
    db.write("UPDATE connectors SET run = '', next_at = ? WHERE run != ''", time.time())
    db.log("control plane", "restore a backup")
    return {name: db.row(f"SELECT count(*) AS n FROM {name}")["n"] for name in ("agents", "tokens")}


def main() -> int:
    try:
        found = ready(Database(load_settings().db_path))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{found['agents']} agents and {found['tokens']} API tokens are back.")
    if found["tokens"]:
        print("Tokens that were revoked after this backup work again. Look through them under Connect AI tools.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
