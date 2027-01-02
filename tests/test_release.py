"""The version that the workflow "Release" gives a release."""

import importlib.util
import json
import shutil
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("set_version", ROOT / ".github" / "set_version.py")
set_version = importlib.util.module_from_spec(spec)
spec.loader.exec_module(set_version)


@pytest.mark.parametrize("size, version", [("fixes", "0.10.2"), ("features", "0.11.0"), ("major", "1.0.0")])
def test_counts_on_from_the_newest_version(size, version):
    assert set_version.following(["mac-latest", "v0.9.9", "v0.10.1", "v0.2.0", "windows-latest"], size) == version


def test_the_first_version():
    assert set_version.following(["mac-latest"], "features") == "0.1.0"


def test_every_file_gets_the_version_and_nothing_else_changes(tmp_path):
    for name in set_version.FILES:
        (tmp_path / name).parent.mkdir(exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    set_version.write(tmp_path, "12.34.56")
    for name in set_version.FILES:
        old, new = (ROOT / name).read_text("utf-8").splitlines(), (tmp_path / name).read_text("utf-8").splitlines()
        assert len(old) == len(new) and sum(a != b for a, b in zip(old, new)) == 1, name
    assert tomllib.loads((tmp_path / "pyproject.toml").read_text("utf-8"))["project"]["version"] == "12.34.56"
    assert tomllib.loads((tmp_path / "desktop/Cargo.toml").read_text("utf-8"))["package"]["version"] == "12.34.56"
    assert json.loads((tmp_path / "desktop/tauri.conf.json").read_text("utf-8"))["version"] == "12.34.56"
    lock = tomllib.loads((tmp_path / "desktop/Cargo.lock").read_text("utf-8"))["package"]
    assert [one["version"] for one in lock if one["name"] == "search-monkey-window"] == ["12.34.56"]


def test_a_file_without_the_version_stops_it(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\n")
    with pytest.raises(SystemExit, match="pyproject.toml"):
        set_version.write(tmp_path, "1.0.0")
