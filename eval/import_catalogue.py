"""Copy titles and summaries made by the first version, up to commit 1313cea, into catalogue.json.

Each one cost a call to the model. Entries already in the catalogue are kept.

    python eval/import_catalogue.py data/markdown data/catalogue.json

For an agent, use markdown/ and catalogue.json in its workspace. Then run ingest, or press
Re-scan on the agent's page.
"""

import json
import sys
from pathlib import Path

from search_monkey.ingest import ENTRY, read_catalogue, write_catalogue


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    source, target = Path(sys.argv[1]), Path(sys.argv[2])
    found = {}
    for path in sorted(source.glob("*/meta.json")):
        meta = json.loads(path.read_text(encoding="utf-8"))
        if meta.get("summary"):
            found[meta["sha256"]] = {name: meta.get(name) for name in ENTRY}
    entries = read_catalogue(target)
    new = found.keys() - entries.keys()
    if new:
        write_catalogue(target, found | entries)
    print(f"{len(found)} summaries found, {len(new)} added to {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
