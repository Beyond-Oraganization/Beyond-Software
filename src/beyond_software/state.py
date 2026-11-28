"""What the hub has installed (`state.json`), the `current` link of each product, and one operation at a time."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, field


@dataclass
class Installed:
    """One installed product: its current version, the versions on disk and how the last operation ended."""
    version: str
    versions: list[str]
    name: str = ""
    data_dir: str = ""
    last_error: str = ""


@dataclass
class State:
    """Everything in `state.json`."""
    products: dict[str, Installed] = field(default_factory=dict)
    check_updates: bool = True


def load_state(path: str) -> State:
    """The saved state; an empty one when the file is missing or unreadable."""
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
        products = {key: Installed(**value) for key, value in raw.get("products", {}).items()}
        return State(products, bool(raw.get("check_updates", True)))
    except (OSError, ValueError, TypeError, AttributeError):
        return State()


def save_state(path: str, state: State) -> None:
    """Writes `state.json` atomically (a crash never leaves half a file)."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".state-", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"products": {key: asdict(value) for key, value in state.products.items()},
                   "check_updates": state.check_updates}, handle, indent=2)
    os.replace(tmp, path)


def point_current(link: str, target: str, platform: str | None = None) -> None:
    """Points `current` at a version folder: a symlink replaced atomically on macOS, a directory junction on Windows
    (no administrator needed for a junction)."""
    if (platform or sys.platform) == "win32":
        if os.path.lexists(link):
            os.rmdir(link)  # removes the junction itself, never the folder it points to
        import _winapi
        _winapi.CreateJunction(target, link)  # type: ignore[attr-defined,unused-ignore]
        return
    tmp = link + ".new"
    if os.path.lexists(tmp):
        os.unlink(tmp)
    os.symlink(target, tmp)
    os.replace(tmp, link)


def current_target(link: str) -> str | None:
    """The version folder name `current` points at, or None."""
    try:
        return os.path.basename(os.readlink(link).rstrip("\\/"))
    except OSError:
        return None


class OperationLock:
    """One hub operation at a time (two windows clicking Update at once must not unpack over each other)."""

    def __init__(self, path: str, alive: object | None = None):
        self.path = path
        self._alive = alive
        self._held = False

    def __enter__(self) -> OperationLock:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                if self._holder_alive():
                    raise LockedError("Another Beyond Software operation is running; wait for it to finish.") from None
                os.unlink(self.path)  # left behind by a crashed operation
                continue
            with os.fdopen(fd, "w", encoding="ascii") as handle:
                handle.write(str(os.getpid()))
            self._held = True
            return self
        raise LockedError("Could not take the operation lock.")

    def _holder_alive(self) -> bool:
        try:
            with open(self.path, encoding="ascii") as handle:
                pid = int(handle.read().strip() or 0)
        except (OSError, ValueError):
            return False
        check = self._alive if callable(self._alive) else _pid_alive
        return bool(pid) and bool(check(pid))

    def __exit__(self, *exc: object) -> None:
        if self._held:
            os.unlink(self.path)
            self._held = False


class LockedError(Exception):
    """Another operation holds the lock."""


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # type: ignore[attr-defined,unused-ignore]
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)  # type: ignore[attr-defined,unused-ignore]
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
