"""Gives the code a version, for the workflow "Release": writes it in every file that has it, and prints it.

python .github/set_version.py 1.2.3
python .github/set_version.py SIZE < the names of the tags    # counts on from the newest version among them
"""

import re
import sys
from pathlib import Path

SIZES = ("major", "features", "fixes")  # which of the three numbers goes up
# Where the version is, as what stands before it. Each is there once.
FILES = {
    "pyproject.toml": r'^version = "',
    "desktop/Cargo.toml": r'^version = "',
    "desktop/Cargo.lock": r'^name = "search-monkey-window"\nversion = "',
    "desktop/tauri.conf.json": r'^  "version": "',
}


def following(tags: list[str], size: str) -> str:
    versions = [tuple(map(int, found.groups())) for tag in tags if (found := re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", tag))]
    newest, place = max(versions, default=(0, 0, 0)), SIZES.index(size)
    return ".".join(map(str, (*newest[:place], newest[place] + 1, *[0] * (2 - place))))


def write(folder: Path, version: str) -> None:
    for name, before in FILES.items():
        path = folder / name
        text, count = re.subn(rf'({before})\d+\.\d+\.\d+(?=")', rf"\g<1>{version}", path.read_text("utf-8"), flags=re.MULTILINE)
        if count != 1:
            raise SystemExit(f"{name} has the version {count} times, not once")
        path.write_text(text, "utf-8")


if __name__ == "__main__":
    asked = sys.argv[1]
    new = asked if re.fullmatch(r"\d+\.\d+\.\d+", asked) else following(sys.stdin.read().split(), asked)
    write(Path.cwd(), new)
    print(new)
