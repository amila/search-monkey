"""Lists and fetches the files of an SFTP server, over one connection.

Paramiko does the talking. The server's own key is noted the first time, and from then on only that server gets the password.
"""

import base64
import hashlib
import io
import socket
import stat
import time
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from .reach import Refused, look_up, near, public

SECONDS, SIGN_IN_SECONDS = 15, 30  # to connect, and to sign in
SILENT_SECONDS = 60  # without a word from the server
DEEPEST, MAX_FOLDERS = 20, 20_000
RSA = ("rsa-sha2-512", "rsa-sha2-256")  # how a key of the kind ssh-rsa signs today


class File(NamedTuple):
    path: str
    size: int
    modified: int  # seconds since 1970


def address_of(server: str) -> tuple[str, int]:
    """host and port of what flow.server() let through."""
    host, colon, port = server.rpartition(":")
    return (host, int(port)) if colon and port.isdigit() else (server, 22)


class Server:
    """Open for as long as it is used with "with". All of it raises Refused, in words for people."""

    def __init__(self, server: str, user: str, secret: str, host_key: str = "", allowed: bool = False,
                 look_up=look_up, connect=socket.create_connection):
        """secret: a password or a private key. host_key: what this server showed before. allowed: it may be in a private network."""
        self._server, self._user, self._secret, self.host_key = server, user, secret, host_key
        self._allowed, self._look_up, self._connect = allowed, look_up, connect
        self.failed: dict[str, str] = {}  # folders that could not be read
        self._transport = self._sftp = None

    def __enter__(self) -> "Server":
        import paramiko

        host, port = address_of(self._server)
        found = self._look_up(host, port)
        if not found or not all(public(ip) or (self._allowed and near(ip)) for ip in found):
            raise Refused(f"{host} is inside a private network. An administrator can allow it on the page Connectors")
        try:
            # To the very address that was checked.
            line = self._connect((next((ip for ip in found if ":" not in ip), found[0]), port), SECONDS)
        except OSError:
            raise Refused(f"{self._server} does not answer") from None
        try:
            self._transport = paramiko.Transport(line)
            self._transport.banner_timeout = self._transport.auth_timeout = SIGN_IN_SECONDS
            self._expect()
            self._transport.start_client(timeout=SIGN_IN_SECONDS)
            self._recognise()
            self._sign_in()
            self._sftp = paramiko.SFTPClient.from_transport(self._transport)
            self._sftp.get_channel().settimeout(SILENT_SECONDS)
        except BaseException as exc:
            self.__exit__()
            line.close()
            if isinstance(exc, paramiko.SSHException | OSError | EOFError):
                raise Refused(f"{self._server} is there, but does not let anyone in over SFTP") from None
            raise
        return self

    def __exit__(self, *_) -> None:
        for one in (self._sftp, self._transport):
            if one is not None:
                one.close()

    def _expect(self) -> None:
        """A server may have keys of several kinds. This asks for the one that is known."""
        if not self.host_key:
            return
        kind = self.host_key.split()[0]
        wanted = RSA if kind == "ssh-rsa" else (kind,)
        options = self._transport.get_security_options()
        options.key_types = [*(one for one in options.key_types if one in wanted), *(one for one in options.key_types if one not in wanted)]

    def _recognise(self) -> None:
        key = self._transport.get_remote_server_key()
        shown = f"{key.get_name()} SHA256:{base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')}"
        if self.host_key and shown != self.host_key:
            raise Refused(f"{self._server} is not the server that it was before, so it did not get the password. If the server was "
                          "replaced, enter the password again")
        self.host_key = shown

    def _sign_in(self) -> None:
        import paramiko

        try:
            if self._secret.startswith("-----BEGIN"):
                self._transport.auth_publickey(self._user, private_key(self._secret))
            else:
                self._transport.auth_password(self._user, self._secret)
        except paramiko.BadAuthenticationType as exc:
            ways = {"publickey": "a key", "password": "a password", "keyboard-interactive": "a code that someone types in"}
            raise Refused(f"{self._server} wants {' or '.join(ways.get(one, one) for one in exc.allowed_types)} to sign in") from None
        except paramiko.AuthenticationException:
            raise Refused(f"{self._server} does not accept this user name and password or key") from None
        if not self._transport.is_authenticated():
            raise Refused(f"{self._server} wants more than a password or key to sign in")

    # --- files

    def files(self, start: str) -> Iterator[File]:
        """All below this folder, by name. Links to folders are not followed, since they can go in a circle."""
        waiting, seen = [(start.rstrip("/") or "/", 0)], 0
        while waiting:
            folder, deep = waiting.pop()
            seen += 1
            try:
                if deep > DEEPEST or seen > MAX_FOLDERS:
                    raise Refused("There are too many folders in it")
                inside = sorted(self._ask(folder, lambda: self._sftp.listdir_attr(folder)), key=lambda one: one.filename)
            except Refused as exc:
                if folder == (start.rstrip("/") or "/") or not self.alive:
                    raise Refused(f"The folder {folder} cannot be read: {exc}") from None
                self.failed[folder] = str(exc)
                continue
            folders = []
            for one in inside:
                path = f"{folder.rstrip('/')}/{one.filename}"
                if one.filename.startswith((".", "~$")) or not one.filename.isprintable():
                    continue
                if stat.S_ISLNK(one.st_mode or 0):
                    try:
                        one = self._ask(path, lambda: self._sftp.stat(path))
                    except Refused:
                        continue  # it leads nowhere
                    if stat.S_ISDIR(one.st_mode or 0):
                        continue
                if stat.S_ISDIR(one.st_mode or 0):
                    folders.append((path, deep + 1))
                elif stat.S_ISREG(one.st_mode or 0):
                    yield File(path, one.st_size or 0, one.st_mtime or 0)
            waiting += reversed(folders)

    @property
    def alive(self) -> bool:
        return self._transport.is_active()

    def fetch(self, file: File, to: Path, most: int, seconds: float) -> tuple[str, int]:
        """Its SHA-256 and size."""
        hashed, got, until = hashlib.sha256(), 0, time.monotonic() + seconds

        def load() -> None:
            nonlocal got
            with self._sftp.open(file.path, "rb") as source, to.open("wb") as target:
                source.prefetch(min(file.size, most), max_concurrent_requests=64)
                while piece := source.read(256 * 1024):
                    got += len(piece)
                    if got > most:
                        raise Refused(f"It is larger than {most // 1024**2} MB")
                    if time.monotonic() > until:
                        raise Refused("The server sends it too slowly")
                    hashed.update(piece)
                    target.write(piece)
            now = self._sftp.stat(file.path)
            if (now.st_size, now.st_mtime) != (got, file.modified):
                raise Refused("Someone was still writing it. The next time takes it")

        self._ask(file.path, load)
        return hashed.hexdigest(), got

    def _ask(self, path: str, what):
        import paramiko

        try:
            return what()
        except FileNotFoundError:
            raise Refused("It is not there", gone=True) from None
        except PermissionError:
            raise Refused("This user may not read it") from None
        except (paramiko.SSHException, OSError, EOFError):  # OSError is also what the server says when something fails there
            raise Refused("The server broke off") from None


def private_key(text: str):
    """Raises Refused."""
    import paramiko

    for kind in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return kind.from_private_key(io.StringIO(text))
        except paramiko.PasswordRequiredException:
            raise Refused("The key is protected with a passphrase. Use one without") from None
        except (paramiko.SSHException, ValueError, IndexError):
            continue
    raise Refused("The key cannot be read. It must be a private key of the kind Ed25519, ECDSA or RSA")
