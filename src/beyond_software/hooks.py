"""Running a product's hooks (`setup`, `open`, `stop`, `backup`, `doctor`, `uninstall`) exactly as docs/CONTRACT.md says.

A hook is an argument list from product.json, run without a shell, in the package folder, with the product's `env`
added to the hub's environment. The only placeholders are `{python}`, `{data_dir}` and `{package_dir}`, replaced as
plain text (no format strings), so a manifest cannot reach anything else.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from beyond_software.packages import Manifest

HOOK_TIMEOUT = 15 * 60  # first setup creates a database
OUTPUT_LINES = 40
CREATE_NO_WINDOW = 0x08000000  # Windows: hooks run without a console window


@dataclass(frozen=True)
class HookResult:
    """How a hook ended: exit code and the last lines of its output."""
    hook: str
    code: int
    output: str

    @property
    def ok(self) -> bool:
        return self.code == 0


def placeholders(manifest: Manifest, package_dir: str, data_dir: str) -> dict[str, str]:
    """The three values a hook may use."""
    return {"{python}": os.path.join(package_dir, *manifest.python.split("/")), "{data_dir}": data_dir,
            "{package_dir}": package_dir}


def expand(parts: Sequence[str], values: dict[str, str]) -> list[str]:
    """Replaces the placeholders in each argument (plain text replacement)."""
    result = []
    for part in parts:
        for key, value in values.items():
            part = part.replace(key, value)
        result.append(part)
    return result


def hook_environment(manifest: Manifest, values: dict[str, str], base: dict | None = None) -> dict[str, str]:
    """The hub's environment plus the product's `env`, without Python variables that would redirect its interpreter."""
    env = {key: value for key, value in (os.environ if base is None else base).items()
           if not key.startswith(("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "VIRTUAL_ENV"))}
    env.update({key: expand([value], values)[0] for key, value in manifest.env.items()})
    return env


def run_hook(manifest: Manifest, hook: str, package_dir: str, data_dir: str, *extra: str,
             run: Callable | None = None) -> HookResult:
    """Runs one hook and returns its result; never raises for a failing hook (the caller decides what follows)."""
    values = placeholders(manifest, package_dir, data_dir)
    argv = expand(manifest.hooks[hook], values) + list(extra)
    hidden: dict[str, Any] = {"creationflags": CREATE_NO_WINDOW} if sys.platform == "win32" and run is None else {}
    try:
        done = (run or subprocess.run)(argv, cwd=package_dir, env=hook_environment(manifest, values), capture_output=True,
                                       text=True, timeout=HOOK_TIMEOUT, check=False, **hidden)
    except subprocess.TimeoutExpired:
        return HookResult(hook, -1, f"{hook} did not finish within {HOOK_TIMEOUT // 60} minutes.")
    except OSError as exc:
        return HookResult(hook, -1, f"{hook} could not start: {exc}")
    lines = ((done.stdout or "") + (done.stderr or "")).rstrip().splitlines()
    output = "\n".join(lines[-OUTPUT_LINES:]).strip("\n")  # keep the first line's indentation (aligned columns)
    return HookResult(hook, done.returncode, output)
