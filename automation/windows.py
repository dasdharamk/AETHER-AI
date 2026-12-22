"""Windows allowlisted process launches, device metrics, and screen capture."""

import ctypes
import os
import shutil
import subprocess
import time
from ctypes import wintypes
from pathlib import Path
from uuid import uuid4

import win32api
import win32con
import win32file
import win32gui
import win32ui

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCREENSHOTS = PROJECT_ROOT / "automation" / "data" / "screenshots"
CAPTURE_LAYERED_WINDOWS = 0x40000000


def executable(app: str) -> Path:
    system = Path(win32api.GetSystemDirectory())
    windows = Path(win32api.GetWindowsDirectory())
    if app in {"calculator", "notepad", "explorer", "project"}:
        candidates = {
            "calculator": system / "calc.exe",
            "notepad": system / "notepad.exe",
            "explorer": windows / "explorer.exe",
            "project": windows / "explorer.exe",
        }
        paths = [candidates[app]]
    elif app in {"chrome", "code"}:
        suffix = (
            Path("Google/Chrome/Application/chrome.exe") if app == "chrome"
            else Path("Microsoft VS Code/Code.exe")
        )
        paths = [
            Path(base) / suffix
            for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")
            if (base := os.environ.get(key))
        ]
        if local := os.environ.get("LOCALAPPDATA"):
            paths.append(Path(local) / ("Programs" if app == "code" else "") / suffix)
    else:
        raise ValueError("Unapproved application.")

    for path in paths:
        if path.is_absolute() and path.is_file():
            return path
    raise FileNotFoundError(f"{app} was not found in the supported Windows install locations.")


def launch(app: str) -> None:
    path = executable(app)
    args = [str(path)]
    if app == "project":
        args.append(str(PROJECT_ROOT))
    subprocess.Popen(args, executable=str(path), shell=False)


def _cpu_times() -> tuple[int, int, int]:
    values = [wintypes.FILETIME() for _ in range(3)]
    if not ctypes.WinDLL("kernel32", use_last_error=True).GetSystemTimes(
        *(ctypes.byref(value) for value in values)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return tuple((value.dwHighDateTime << 32) | value.dwLowDateTime for value in values)


def compute_usage() -> tuple[float, dict]:
    start = _cpu_times()
    time.sleep(0.15)
    idle, kernel, user = (after - before for before, after in zip(start, _cpu_times()))
    total = kernel + user
    cpu = 100 * (total - idle) / total if total > 0 else 0.0
    return cpu, win32api.GlobalMemoryStatusEx()


def system_usage() -> tuple[float, dict, dict, dict]:
    cpu, memory = compute_usage()
    battery = win32api.GetSystemPowerStatus()
    disks = {}
    for drive in win32api.GetLogicalDriveStrings().split("\x00"):
        if drive and win32file.GetDriveType(drive) == win32con.DRIVE_FIXED:
            try:
                disks[drive] = shutil.disk_usage(drive)
            except OSError:
                disks[drive] = None
    return cpu, memory, battery, disks


def capture_primary_screen() -> Path:
    """Save one primary-display BMP. The command dispatcher obtains consent."""
    settings = win32api.EnumDisplaySettings(None, win32con.ENUM_CURRENT_SETTINGS)
    width, height = settings.PelsWidth, settings.PelsHeight
    if width <= 0 or height <= 0:
        raise OSError("The primary display is unavailable.")
    handle = win32gui.GetDC(0)
    try:
        screen = win32ui.CreateDCFromHandle(handle)
        buffer = screen.CreateCompatibleDC()
        try:
            bitmap = win32ui.CreateBitmap()
            bitmap.CreateCompatibleBitmap(screen, width, height)
            buffer.SelectObject(bitmap)
            buffer.BitBlt((0, 0), (width, height), screen, (0, 0), win32con.SRCCOPY | CAPTURE_LAYERED_WINDOWS)
        finally:
            buffer.DeleteDC()
        SCREENSHOTS.mkdir(parents=True, exist_ok=True)
        path = SCREENSHOTS / f"screenshot-{uuid4().hex}.bmp"
        bitmap.SaveBitmapFile(screen, str(path))
        return path
    finally:
        win32gui.ReleaseDC(0, handle)
