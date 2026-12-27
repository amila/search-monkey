"""Makes a link that signs in one browser, once, as an administrator. ./monkey sign-in runs it.

For a control plane without a sign-in service, and for when that cannot be reached. It works for ten
minutes. Whoever can run this has the whole machine anyway.
"""

import sys

from .auth import LOCAL, Auth
from .db import Database
from .settings import load_settings


def main() -> int:
    settings = load_settings()
    db = Database(settings.db_path)
    print(Auth(settings, db).new_link())
    db.log(LOCAL, "make a sign-in link")
    return 0


if __name__ == "__main__":
    sys.exit(main())
