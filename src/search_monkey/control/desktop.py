"""Search Monkey on one's own computer, for one person: search-monkey app. No Docker, accounts or settings.

It is the same control plane as on a server, with simpler parts around it: agents are ordinary programs
(processes.py), opening it signs in, and one key in the computer's own password store protects the saved passwords.
"""

import asyncio
import base64
import os
import socket
import sqlite3
import subprocess
import sys
import uuid
import webbrowser
from pathlib import Path

from cryptography.fernet import Fernet

from ..server.app import PortBusy, open_socket
from ..server.locks import Busy, workspace
from . import windows
from .app import serve
from .auth import Auth
from .db import Database
from .passwords import SealedFile
from .processes import HERE, ProcessDriver, end_with_stdin
from .settings import ControlSettings, SetupError
from .updates import Updates

FIRST_PORT, PORTS = 8430, 50
OLLAMA = f"http://{HERE}:11434"
SERVICE = "Search Monkey"  # as people see it in Keychain Access
# The lines that the window of the app reads; see desktop/src/main.rs.
WINDOW_LINK = "search-monkey-page "  # begins the one with the address of the page
WINDOW_QUIT = "search-monkey-quit"  # asks it to close, for a newer version
NO_KEY = ("Your Mac did not give Search Monkey the key to what it saved. Open the app Keychain Access, unlock the keychain "
          "called login, and try again.")
NOT_THIS_ACCOUNT = ("Windows did not give Search Monkey the key to what it saved. It opens only for the account of Windows that "
                    "saved it, on the same computer.")


def usual_folder() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Search Monkey"
    if sys.platform == "win32":  # not "Search Monkey", which is where the app itself is installed
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "search-monkey"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "search-monkey"


# --- the key


def _write(path: Path, text: str) -> None:
    """Whole or not at all, and only for this person."""
    new = path.with_name(f"{path.name}.new")
    new.unlink(missing_ok=True)
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
        file.write(text)
    new.replace(path)


def _in_keychain(name: str) -> str:
    """The key of this name, or nothing."""
    found = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", SERVICE, "-a", name, "-w"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return found.stdout.strip() if found.returncode == 0 else ""


def _to_keychain(name: str, key: str) -> None:
    # Told by its input, since other people on this computer can see the command itself.
    subprocess.run(["/usr/bin/security", "-i"], capture_output=True, text=True,
                   input=f'add-generic-password -s "{SERVICE}" -a {name} -w {key}\n')


def master_key(folder: Path, keychain: bool | None = None) -> Fernet:
    """Made at the first start. A key that is lost later is never replaced: what it protects would be lost with it.

    A Mac has it in its keychain. Windows seals it, so that only this account can read the file. Linux only limits who may.
    """
    keychain = sys.platform == "darwin" if keychain is None else keychain
    sealed = sys.platform == "win32" and not keychain
    refused = NO_KEY if keychain else NOT_THIS_ACCOUNT if sealed else ""
    place = folder / ("key-name" if keychain else "master_key")  # which key in the keychain, or the key itself
    if place.exists():
        kept = place.read_text(encoding="utf-8").strip()
        if sealed:
            try:
                key = windows.unprotect(base64.b64decode(kept)).decode()
            except (OSError, ValueError):
                raise SetupError(refused) from None
        else:
            key = _in_keychain(kept) if keychain else kept
    elif (folder / "control.db").exists():
        raise SetupError(f"{place} is gone, and without it nothing can read the passwords saved in {folder}. Put it back from a backup")
    else:
        key = Fernet.generate_key().decode()
        kept = base64.b64encode(windows.protect(key.encode())).decode() if sealed else key
        if keychain:
            kept = str(uuid.uuid4())
            _to_keychain(kept, key)
            if _in_keychain(kept) != key:
                raise SetupError(NO_KEY)
        _write(place, kept)
    try:
        return Fernet(key)
    except ValueError:
        raise SetupError(refused or f"{place} is damaged. Put it back from a backup") from None


# --- where the page is


def _page_socket(folder: Path) -> socket.socket:
    """At the same port each time if that is free, since AI tools are told the address."""
    try:
        before = int((folder / "port").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        before = FIRST_PORT
    for port in (before, *range(FIRST_PORT, FIRST_PORT + PORTS)):
        try:
            found = open_socket(HERE, port)
        except PortBusy:
            continue
        _write(folder / "port", str(port))
        return found
    raise SetupError(f"All ports from {FIRST_PORT} to {FIRST_PORT + PORTS - 1} are in use")


def _settings(folder: Path, port: int, quit_window=None) -> ControlSettings:
    box = master_key(folder)
    return ControlSettings(
        public_url=f"http://{HERE}:{port}", data_dir=folder / "data", db_path=folder / "control.db", box=box,
        vault=SealedFile(folder / "passwords.json", box), ollama_url=OLLAMA, desktop=True,
        updates=Updates(folder / "update", quit_window) if quit_window else None,
    )


def _open_page(settings: ControlSettings, show) -> None:
    """In the browser, signed in."""
    db = Database(settings.db_path)
    try:
        link = Auth(settings, db).new_link()
    finally:
        db.close()
    if not show(link):
        print(f"Open this address in your browser: {link}", file=sys.stderr, flush=True)


def run(folder: Path | None = None, show=webbrowser.open, quit_window=None) -> int:
    """Until it is stopped. If it runs already, this only shows its page. show opens an address, and says whether it could.
    quit_window closes the app's window, where there is one; only then does it update itself."""
    folder = (folder or usual_folder()).expanduser().resolve()
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        with workspace(folder):
            _run(folder, show, quit_window)
    except Busy:
        try:
            _open_page(_settings(folder, int((folder / "port").read_text(encoding="utf-8"))), show)
        except (OSError, ValueError, SetupError, sqlite3.Error):
            print("error: Search Monkey is just starting or closing. Try again in a moment", file=sys.stderr)
            return 2
        print("Search Monkey is open already. Its page is shown again.", file=sys.stderr)
    except (SetupError, sqlite3.Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


def in_window(folder: Path | None = None) -> int:
    """For the app, in ../../../desktop: it shows the page in its own window, and closes our input to stop us."""
    end_with_stdin()

    def tell(link: str) -> bool:
        print(f"{WINDOW_LINK}{link}", flush=True)
        return True

    return run(folder, show=tell, quit_window=lambda: print(WINDOW_QUIT, flush=True))


def _run(folder: Path, show, quit_window=None) -> None:
    page = _page_socket(folder)
    inside = open_socket(HERE, None)  # where agents reach us. It may be another one each time
    try:
        settings = _settings(folder, page.getsockname()[1], quit_window)
        settings.data_dir.mkdir(exist_ok=True)
        db = Database(settings.db_path)
        # They ended with us the last time, which is not a crash.
        db.write("UPDATE agents SET ended = launch, failures = 0, next_try = 0, error = '' WHERE wanted = 'running'")
        db.close()
        driver = ProcessDriver(settings.data_dir, inside.getsockname()[1])
        try:
            asyncio.run(serve(settings, driver, driver.address, (page, inside), lambda: _open_page(settings, show)))
        finally:
            driver.close()
    finally:
        page.close()
        inside.close()
