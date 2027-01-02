"""What the app on one's own computer needs of Windows. Only desktop.py and first_run.py use it."""

import ctypes
import subprocess

NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: a program that we start shows no black window


class _Bytes(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_char))]


def _sealed(data: bytes, call: str) -> bytes:
    """Through Windows' data protection, whose key belongs to the account of this person. OSError if it cannot."""
    crypt, kernel = ctypes.WinDLL("crypt32", use_last_error=True), ctypes.WinDLL("kernel32")
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    held = ctypes.create_string_buffer(data, len(data))
    given, made = _Bytes(len(data), ctypes.cast(held, ctypes.POINTER(ctypes.c_char))), _Bytes()
    if not getattr(crypt, call)(ctypes.byref(given), None, None, None, None, 1, ctypes.byref(made)):  # 1: ask nothing
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(made.data, made.size)
    finally:
        kernel.LocalFree(made.data)


def protect(data: bytes) -> bytes:
    return _sealed(data, "CryptProtectData")


def unprotect(data: bytes) -> bytes:
    return _sealed(data, "CryptUnprotectData")


class _Memory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32), ("total", ctypes.c_uint64),
                *((name, ctypes.c_uint64) for name in ("free", "page", "free_page", "virtual", "free_virtual", "extended"))]


def memory_bytes() -> int:
    status = _Memory(length=ctypes.sizeof(_Memory))
    return status.total if ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status)) else 0


# The window that Windows has for choosing a folder, in front of the others.
PICK = """
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
$front = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true }
$pick = New-Object System.Windows.Forms.FolderBrowserDialog
$pick.Description = 'Which folder should the monkey read?'
$pick.ShowNewFolderButton = $false
if ($pick.ShowDialog($front) -eq 'OK') { $pick.SelectedPath }
"""


def pick_folder() -> str:
    """Nothing if the window was closed."""
    found = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", PICK], capture_output=True, encoding="utf-8",
                           errors="replace", stdin=subprocess.DEVNULL, timeout=600, creationflags=NO_WINDOW)
    return found.stdout.strip() if found.returncode == 0 else ""
