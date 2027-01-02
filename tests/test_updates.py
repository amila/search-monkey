"""The app gets its newer versions from the releases on GitHub."""

import hashlib
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import httpx
import pytest
from control_fakes import Plane

from search_monkey.control import updates

NEW = b"the new version"


def releases(tag="v9.0.0", name="Search-Monkey.dmg", content=NEW, digest=None):
    def answer(request):
        if str(request.url) == updates.LATEST:
            return httpx.Response(200, json={"tag_name": tag, "assets": [{
                "name": name, "browser_download_url": "https://example.test/new",
                "digest": digest or f"sha256:{hashlib.sha256(NEW).hexdigest()}"}]})
        return httpx.Response(200, content=content)

    return httpx.MockTransport(answer)


def made(tmp_path, monkeypatch, web, platform="darwin"):
    monkeypatch.setattr(updates, "current_version", lambda: "0.2.1")
    ran, quit = [], []
    monkeypatch.setattr(subprocess, "Popen", lambda command, **options: ran.append(command))
    app = tmp_path / "Search Monkey.app"
    app.mkdir()
    one = updates.Updates(tmp_path / "update", lambda: quit.append(True), app=app, platform=platform, web=web)
    return one, ran, quit


def finished(one):
    one.look()
    one.install()
    one._thread.join(10)


@pytest.mark.parametrize("platform,file", updates.FILES.items())
def test_a_newer_version_is_fetched_and_put_in_place(tmp_path, monkeypatch, platform, file):
    one, ran, quit = made(tmp_path, monkeypatch, releases(name=file), platform)
    finished(one)
    assert one.state()["version"] == "9.0.0" and one.state()["state"] == "closing"
    assert (tmp_path / "update" / file).read_bytes() == NEW and quit == [True]
    assert str(tmp_path / "update" / file) in ran[0]


def test_one_that_arrives_damaged_is_not_run(tmp_path, monkeypatch):
    one, ran, quit = made(tmp_path, monkeypatch, releases(content=b"something else"))
    finished(one)
    assert "damaged" in one.state()["said"] and not ran and not quit
    assert not (tmp_path / "update" / "Search-Monkey.dmg").exists()


@pytest.mark.parametrize("web", [
    releases(tag="v0.2.1"), releases(tag="v0.1.9"), releases(tag="mac-latest"), releases(name="Search-Monkey-Setup.exe"),
    releases(digest="md5:x"), httpx.MockTransport(lambda request: httpx.Response(500)),
    httpx.MockTransport(lambda request: httpx.Response(200, content=json.dumps([]))),
])
def test_nothing_is_offered_without_a_newer_version_for_this_computer(tmp_path, monkeypatch, web):
    one, ran, _ = made(tmp_path, monkeypatch, web)
    one.look()
    assert one._found is None
    with pytest.raises(ValueError):
        one.install()
    assert not ran


def test_only_an_app_updates_itself(tmp_path):
    inside = tmp_path / "Search Monkey.app" / "Contents" / "Resources" / "python" / "bin" / "python3"
    assert updates.installed(str(inside), "darwin") == tmp_path / "Search Monkey.app"
    assert updates.installed("/opt/homebrew/bin/python3", "darwin") is None
    assert updates.installed(str(inside), "linux") is None
    (tmp_path / "search-monkey.exe").touch()
    assert updates.installed(str(tmp_path / "python" / "python.exe"), "win32") == tmp_path
    assert updates.installed(str(tmp_path / "other" / "python.exe"), "win32") is None


@pytest.mark.skipif(sys.platform == "win32", reason="the script of a Mac")
@pytest.mark.parametrize("opens", [True, False])
def test_the_script_of_a_mac_puts_it_in_place_or_keeps_the_old(tmp_path, opens):
    """hdiutil and open are made up: the image "attaches" by writing the app into the folder it is given."""
    bin = tmp_path / "bin"
    bin.mkdir()
    fill = 'mkdir "$6/Search Monkey.app" && echo new > "$6/Search Monkey.app/which"' if opens else "exit 1"
    (bin / "hdiutil").write_text(f'#!/bin/sh\n[ "$1" = attach ] || exit 0\n{fill}\n')
    (bin / "open").write_text('#!/bin/sh\necho "$1" > "$0.said"\n')
    for one in bin.iterdir():
        one.chmod(0o755)
    app, image, script = tmp_path / "My Apps" / "Search Monkey.app", tmp_path / "new.dmg", tmp_path / "update.sh"
    app.mkdir(parents=True)
    (app / "which").write_text("old\n")
    image.touch()
    script.write_text(updates.SH)
    ended = subprocess.Popen(["true"])
    ended.wait()
    subprocess.run(["/bin/sh", script, str(ended.pid), image, app], check=True, timeout=30,
                   env=os.environ | {"PATH": f"{bin}{os.pathsep}{os.environ['PATH']}"})
    assert (app / "which").read_text() == ("new\n" if opens else "old\n")
    assert (bin / "open.said").read_text().strip() == str(app)
    assert list(app.parent.iterdir()) == [app] and not image.exists()


def test_the_page_can_ask_for_it(tmp_path, monkeypatch):
    one, ran, _ = made(tmp_path, monkeypatch, releases())
    plane = Plane(tmp_path / "plane", desktop=True, updates=one)
    client = plane.client()
    client.get(plane.auth.new_link())
    one.look()
    assert client.get("/api/me").json()["update"]["version"] == "9.0.0"
    assert client.post("/api/update", json={}, headers={"Origin": plane.settings.public_url}).status_code == 202
    one._thread.join(10)
    assert ran


def test_every_part_has_the_same_version():
    root = Path(__file__).parent.parent
    version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    assert json.loads((root / "desktop" / "tauri.conf.json").read_text())["version"] == version
    assert tomllib.loads((root / "desktop" / "Cargo.toml").read_text())["package"]["version"] == version
