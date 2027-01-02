"""The app on one's own computer gets its newer versions by itself, from the releases of Search Monkey on GitHub.

Only the apps for the Mac and for Windows do, not a copy that is run from the source. A new version is a release with a
version number that has the app's file. It is downloaded over HTTPS, checked against the checksum that GitHub has for it,
and put in place of the old one once the app has closed. Monkeys and documents are in another folder, and are not touched.
"""

import hashlib
import importlib.metadata
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from .windows import NO_WINDOW

LATEST = "https://api.github.com/repos/amila/search-monkey/releases/latest"  # never one that is marked as a pre-release
PAGE = "https://github.com/amila/search-monkey/releases"
FILES = {"darwin": "Search-Monkey.dmg", "win32": "Search-Monkey-Setup.exe"}
EVERY = 6 * 3600  # seconds between looks
BY_HAND = f"Search Monkey cannot replace itself where it is. Download the new version from {PAGE} and install it as before."

# Each waits for the window to end, puts the new version in place, and opens it. A Mac keeps the old one if that fails.
SH = """#!/bin/sh
# $1 the window's process, $2 the disk image, $3 the app
while kill -0 "$1" 2>/dev/null; do sleep 0.5; done
image=$(mktemp -d)
if hdiutil attach "$2" -nobrowse -readonly -mountpoint "$image"; then
  rm -rf "$3.new" "$3.old"
  if cp -R "$image/Search Monkey.app" "$3.new" && mv "$3" "$3.old"; then
    mv "$3.new" "$3" || mv "$3.old" "$3"
  fi
  hdiutil detach "$image"
fi
rm -rf "$3.new" "$3.old" "$2"
open "$3"
"""
PS1 = """param([int]$Window, [string]$Setup, [string]$Folder)
Wait-Process -Id $Window -ErrorAction SilentlyContinue
# Anything of it that is left would keep its files from being replaced.
Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith("$Folder\\", 'OrdinalIgnoreCase') } | Stop-Process -Force
Start-Process -FilePath $Setup -ArgumentList '/S' -Wait
Remove-Item $Setup -ErrorAction SilentlyContinue
Start-Process -FilePath (Join-Path $Folder 'search-monkey.exe')
"""


def current_version() -> str:
    try:
        return importlib.metadata.version("search-monkey")
    except importlib.metadata.PackageNotFoundError:
        return ""


def number(version: str) -> tuple[int, int, int] | None:
    """Of a version such as 1.2.3 or v1.2.3. None for anything else, such as the name mac-latest."""
    found = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version)
    return found and tuple(map(int, found.groups()))


def installed(executable: str, platform: str) -> Path | None:
    """The app that this Python is part of: the .app of a Mac, or the folder of Windows. None when run from the source."""
    python = Path(executable)
    if platform == "darwin":
        app = next((one for one in python.parents if one.suffix == ".app"), None)
        return app if app and python.is_relative_to(app / "Contents" / "Resources" / "python") else None
    if platform == "win32" and python.parent.name == "python" and (python.parent.parent / "search-monkey.exe").is_file():
        return python.parent.parent
    return None


class Updates:
    """quit asks the window to close, which ends this program too."""

    def __init__(self, folder: Path, quit, app: Path | None = None, platform: str = sys.platform,
                 web: httpx.BaseTransport | None = None):
        self._folder, self._quit, self._platform, self._web = folder, quit, platform, web
        self._app = app or installed(sys.executable, platform)
        self._current = current_version()
        self._lock = threading.Lock()
        self._looked = -EVERY
        self._found: dict | None = None  # the newer version, its address and its checksum
        self._thread: threading.Thread | None = None
        self.download = {"state": "idle", "done": 0, "total": 0, "said": ""}

    def _client(self) -> httpx.Client:
        return httpx.Client(follow_redirects=True, timeout=60, transport=self._web)

    def state(self) -> dict | None:
        """What the page shows: nothing unless there is a newer version. It looks in the background, now and then."""
        if not self._app or not number(self._current):
            return None
        with self._lock:
            if time.monotonic() - self._looked >= EVERY:
                self._looked = time.monotonic()
                threading.Thread(target=self.look, name="newer version", daemon=True).start()
        return self._found and {"version": self._found["version"], **self.download}

    def look(self) -> None:
        try:
            with self._client() as web:
                release = web.get(LATEST, headers={"Accept": "application/vnd.github+json"}).raise_for_status().json()
            version = number(release["tag_name"])
            asset = next((one for one in release["assets"] if one["name"] == FILES.get(self._platform)), None)
            digest = str(asset and asset.get("digest") or "")
            if version and version > number(self._current) and digest.startswith("sha256:"):
                self._found = {"version": ".".join(map(str, version)), "url": asset["browser_download_url"],
                               "sha256": digest.removeprefix("sha256:")}
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            print(f"could not look for a newer version: {exc!r}", file=sys.stderr, flush=True)  # it is tried again later

    def install(self) -> None:
        with self._lock:
            if not self._found:
                raise ValueError("There is no newer version.")
            if self._thread and self._thread.is_alive():
                return
            self.download.update(state="getting", done=0, total=0, said="")
            self._thread = threading.Thread(target=self._install, args=(dict(self._found),), name="update", daemon=True)
            self._thread.start()

    def _replaceable(self) -> bool:
        """Not from a disk image, nor from where a Mac runs what it has not yet trusted."""
        return os.access(self._app.parent, os.W_OK) and os.access(self._app, os.W_OK) and "/AppTranslocation/" not in str(self._app)

    def _install(self, found: dict) -> None:
        try:
            if not self._replaceable():
                self.download.update(state="failed", said=BY_HAND)
                return
            self._folder.mkdir(parents=True, exist_ok=True)
            new = self._folder / FILES[self._platform]
            digest = hashlib.sha256()
            with self._client() as web, web.stream("GET", found["url"]) as reply, open(new, "wb") as file:
                reply.raise_for_status()
                self.download["total"] = int(reply.headers.get("content-length", 0))
                for piece in reply.iter_bytes(1 << 20):
                    file.write(piece)
                    digest.update(piece)
                    self.download["done"] += len(piece)
            if digest.hexdigest() != found["sha256"]:
                new.unlink()
                self.download.update(state="failed", said="The download arrived damaged. Try again.")
                return
            self._replace(new)
            self.download.update(state="closing")
            self._quit()
        except (httpx.HTTPError, OSError, ValueError) as exc:
            print(f"the update failed: {exc!r}", file=sys.stderr, flush=True)
            self.download.update(state="failed", said="It could not be downloaded. Check the internet connection and the free "
                                                      "space on the disk, and try again.")

    def _replace(self, new: Path) -> None:
        """Starts the program that replaces the app once the window, which started us, has ended."""
        window = str(os.getppid())
        if self._platform == "win32":
            script = self._folder / "update.ps1"
            script.write_text(PS1, encoding="utf-8-sig")
            command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                       "-Window", window, "-Setup", str(new), "-Folder", str(self._app)]
            options = {"creationflags": NO_WINDOW | 0x00000200}  # CREATE_NEW_PROCESS_GROUP
        else:
            script = self._folder / "update.sh"
            script.write_text(SH, encoding="utf-8")
            command, options = ["/bin/sh", str(script), window, str(new), str(self._app)], {"start_new_session": True}
        subprocess.Popen(command, cwd=self._folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **options)
