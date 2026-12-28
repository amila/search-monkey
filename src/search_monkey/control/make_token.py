"""Makes an API token from the control plane's own container, for the first set-up and for lock-outs.

docker compose exec control python -m search_monkey.control.make_token NAME --role admin
Whoever can run this has the whole machine anyway.
"""

import argparse
import sys

from .auth import Auth, Person
from .db import Database
from .groups import as_typed
from .settings import ROLES, load_settings


def main() -> int:
    parser = argparse.ArgumentParser(prog="token", description=__doc__.partition("\n")[0])
    parser.add_argument("name")
    parser.add_argument("--role", choices=ROLES, default="operator")
    parser.add_argument("--groups", nargs="*", default=[], help="for a viewer: whose agents it may use")
    parser.add_argument("--days", type=int, default=1)
    args = parser.parse_args()
    settings = load_settings()
    db = Database(settings.db_path)
    try:
        owner = Person("local", args.role, frozenset(filter(None, map(as_typed, args.groups))))
        token, _ = Auth(settings, db).new_token(owner, args.name, args.role, None, args.days)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    db.log("local", "create token", detail=f"{args.name}, {args.role}")
    print(token)
    return 0


if __name__ == "__main__":
    sys.exit(main())
