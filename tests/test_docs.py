"""The docs name everything that people can set, call or run, and their links lead somewhere."""

import re
from pathlib import Path

import pytest
from control_fakes import Plane

ROOT = Path(__file__).parents[1]
DOCS = ROOT / "docs"
PAGES = sorted(DOCS.rglob("*.md"))
LINK = re.compile(r"\]\(([^)\s]+)\)")


def text(page):
    return (DOCS / page).read_text(encoding="utf-8")


def without_code(page):
    return re.sub(r"^ *```.*?^ *```", "", page, flags=re.M | re.S)


def anchors(path):
    found = re.findall(r"^#+ (.+)$", without_code(path.read_text(encoding="utf-8")), re.M)
    return {re.sub(r"[^\w\- ]", "", heading.lower()).strip().replace(" ", "-") for heading in found}


@pytest.mark.parametrize("page", [*PAGES, *(ROOT / name for name in (
    "README.md", "CONTRIBUTING.md", "AGENTS.md", "deploy/README.md", "deploy/kubernetes/README.md"))], ids=lambda p: str(p.relative_to(ROOT)))
def test_links_lead_somewhere(page):
    here = "https://github.com/amila/search-monkey/blob/main/"
    for link in LINK.findall(without_code(page.read_text(encoding="utf-8"))):
        path, _, anchor = link.partition("#")
        if link.startswith(here):
            assert (ROOT / path.removeprefix(here)).exists(), link
        elif "://" not in link:
            target = (page.parent / path).resolve() if path else page
            assert target.exists(), link
            assert not anchor or anchor in anchors(target), link


def test_every_page_is_in_the_menu():
    menu = set(re.findall(r": (\S+\.md)$", (ROOT / "mkdocs.yml").read_text().partition("\nnav:")[2], re.M))
    assert menu == {page.relative_to(DOCS).as_posix() for page in PAGES} - {"AGENTS.md"}


def test_every_module_is_on_the_code_map():
    known = set(re.findall(r"`(?:control/|server/)?(\w+\.py)`", text("contributing/code-map.md")))
    modules = {path.name for path in (ROOT / "src/search_monkey").rglob("*.py")} - {"__init__.py"}
    tests = {path.name for path in (ROOT / "tests").glob("test_*.py")}
    assert modules - known == set()
    assert {name for name in known if name.startswith("test_")} <= tests


def test_every_option_of_the_script_is_explained():
    script = (ROOT / "monkey").read_text()
    options = set(re.findall(r"^    (--[a-z-]+)\)", script, re.M)) | {"--with-ollama", "--no-build", "--yes", "--skip-isolation-check"}
    assert len(options) > 15
    shown = script.partition("<<'END'")[2].partition("\nEND\n")[0]
    for option in options:
        assert f"`{option}" in text("reference/monkey.md"), option
        assert option in shown, option


def test_every_setting_of_the_control_plane_is_explained():
    source = (ROOT / "src/search_monkey/control/settings.py").read_text()
    page = text("reference/environment.md")
    left_out = {"LAUNCHER_SOCKET", "DATA_DIR", "CONTROL_DB"}  # which people never change
    names = set(re.findall(r'"((?:KEYCLOAK|OLLAMA|PUBLIC|DATA|CONTROL|LAUNCHER)_[A-Z_]+)"', source)) - {"KEYCLOAK_CLIENT_SECRET"}
    assert {name for name in names - left_out if f"`{name}`" not in page} == set()


def test_every_route_of_the_control_plane_is_explained(tmp_path):
    page = text("reference/control-api.md")
    # Used by our own page and by search-monkey import.
    left_out = {"/api/me", "/api/first-run", "/api/this-folder", "/api/update", "/api/folders/browse", "/api/agents/{id}/state/{name}"}
    for route in Plane(tmp_path).app.routes:
        if route.path.startswith("/api/") and route.path not in left_out:
            last = route.path.replace(":path", "")
            last = re.sub(r"(/\{\w+\})+$", "", last).rpartition("/")[2]
            assert last in page, route.path


def test_every_setting_of_an_agent_is_explained():
    from search_monkey.server import agent_config

    page = text("agents/settings.md") + text("agents/checks.md")
    names = {name for keys in agent_config.KEYS.values() for name in keys} - {"remote"}  # only the control plane sets it
    assert len(names) > 20
    assert {name for name in names if name not in page} == set()


def test_every_color_is_in_the_design_system():
    css = (ROOT / "src/search_monkey/server/static/style.css").read_text()
    page = text("design-system.md")
    light, _, dark = css[css.index(":root {"):css.index("* { box-sizing")].partition("@media")
    light, dark = (dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", part)) for part in (light, dark))
    assert len(light) > 20
    for name, value in light.items():
        assert f"| `--{name}` | `{value}` | `{dark[name]}` |" in page, name


def test_the_sign_in_pages_have_the_colors_and_fonts_of_the_site():
    static = ROOT / "src/search_monkey/server/static"
    theme = ROOT / "deploy/keycloak/theme/login/resources"
    site, sign_in = ((path / name).read_text() for path, name in ((static, "style.css"), (theme, "css/monkey.css")))

    def colors(css, start):
        return dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", css[start:].partition("\n  }")[0].partition("\n}")[0]))

    for ours, theirs in ((colors(site, site.index(":root {")), colors(sign_in, sign_in.index(":root {"))),
                         (colors(site, site.index("@media")), colors(sign_in, sign_in.index("@media")))):
        assert len(theirs) > 10
        assert theirs == {name: ours[name] for name in theirs}
    for font in ("atkinson.woff2", "bricolage.woff2"):
        assert (theme / "fonts" / font).read_bytes() == (static / font).read_bytes(), font


def test_no_heading_is_smaller_than_the_text_under_it():
    for sheet in ("server/static/style.css", "control/static/control.css"):
        css = (ROOT / "src/search_monkey" / sheet).read_text()
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            size = re.search(r"font-size: ([\d.]+)px", body)
            if size and re.search(r"(\bh[1-4]|-heading)(?![\w-])[^ >]*\s*(,|$)", selector.strip()):
                assert float(size[1]) >= 16, f"{sheet}: {selector.strip()}"
