"""Opt-in Windows sign-in for the current user's BatchDrop desktop."""
from pathlib import Path
import sys

try:
    import winreg
except ImportError:
    winreg = None


RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "BatchDrop"
FLAG = "--start-in-tray"


class StartupError(Exception):
    pass


def command():
    python = Path(sys.executable).with_name("pythonw.exe")
    app = Path(__file__).resolve().with_name("BatchDrop.pyw")
    if not python.is_file() or not app.is_file():
        raise StartupError("Missing BatchDrop launcher or pythonw.exe.")
    value = f'"{python}" "{app}" {FLAG}'
    if len(value) > 260:
        raise StartupError("The folder path is too long for Windows startup.")
    return value


def current(key, expected):
    try:
        value, kind = winreg.QueryValueEx(key, NAME)
    except FileNotFoundError:
        return False
    if kind != winreg.REG_SZ or value != expected:
        raise StartupError("Another BatchDrop startup entry exists. It was left unchanged.")
    return True


def registration(enabled=None):
    """Read by default. Only the explicit Settings action can request a write."""
    if winreg is None:
        raise StartupError("Startup requires Windows.")
    expected = command()
    try:
        if enabled is True:
            key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0,
                                     winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE)
        else:
            access = winreg.KEY_QUERY_VALUE
            if enabled is False:
                access |= winreg.KEY_SET_VALUE
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN, 0, access)
            except FileNotFoundError:
                return False
        with key:
            registered = current(key, expected)
            if enabled is True and not registered:
                winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, expected)
            elif enabled is False and registered:
                winreg.DeleteValue(key, NAME)
            else:
                return registered
            return current(key, expected)
    except OSError:
        raise StartupError("Could not access Windows startup settings.") from None
