"""Versions `MAJOR.MINOR.PATCH`, compared as numbers (1.10.0 is newer than 1.9.0)."""

from __future__ import annotations

import re

Version = tuple[int, int, int]
_VERSION_RE = re.compile(r"(\d{1,6})\.(\d{1,6})\.(\d{1,6})")


def parse_version(text: str) -> Version:
    """`"1.2.3"` → `(1, 2, 3)`; `ValueError` for anything else."""
    match = _VERSION_RE.fullmatch(text.strip())
    if not match:
        raise ValueError(f"not a MAJOR.MINOR.PATCH version: {text[:40]!r}")
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def format_version(version: Version) -> str:
    """`(1, 2, 3)` → `"1.2.3"`."""
    return ".".join(str(part) for part in version)
