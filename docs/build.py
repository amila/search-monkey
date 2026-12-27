"""Builds the documentation site into site/, and gives AI tools the same as Markdown: a .md beside
each page, and llms.txt, which lists them. docs/contributing/docs.md says how to run it."""

import re
import shutil
import subprocess
import sys
from pathlib import Path

DOCS = Path(__file__).parent
CONFIG = DOCS.parent / "mkdocs.yml"
SITE = DOCS.parent / "site"


def pages(config: str) -> list[tuple[str, str | None]]:
    """The menu in order: a section with None, or a page's title and path."""
    menu = config.partition("\nnav:\n")[2]
    return [(title, path or None) for title, path in re.findall(r"^ +- ([^:\n]+):(?: (\S+\.md))?$", menu, re.M)]


def main() -> int:
    if subprocess.run([sys.executable, "-m", "zensical", "build", "--clean", "--strict", "-f", str(CONFIG)]).returncode:
        return 1
    config = CONFIG.read_text(encoding="utf-8")
    name, about, url = (re.search(rf"^{key}: (.+)$", config, re.M)[1]
                        for key in ("site_name", "site_description", "site_url"))
    lines = [f"# {name}", "", f"> {about}"]
    for title, path in pages(config):
        if path is None:
            lines += ["", f"## {title}", ""]
            continue
        lines.append(f"- [{title}]({url}{path})")
        (SITE / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(DOCS / path, SITE / path)
    (SITE / "llms.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
