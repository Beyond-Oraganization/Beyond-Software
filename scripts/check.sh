#!/usr/bin/env bash
# Quality gate: lint, types, tests. Run it before every commit:  scripts/check.sh
set -euo pipefail
cd "$(dirname "$0")/.."

# The environment's programs: .venv/bin on macOS and Linux, .venv/Scripts on Windows (Git Bash).
if [ -x .venv/bin/python ]; then
    BIN=.venv/bin
elif [ -x .venv/Scripts/python.exe ]; then
    BIN=.venv/Scripts
else
    echo "No .venv — first run: uv sync" >&2
    exit 1
fi

step() { printf '\n==> %s\n' "$1"; }

step "ruff"
$BIN/ruff check .

step "mypy"
$BIN/mypy

step "tests"
$BIN/python -m pytest

printf '\nOK: all checks passed.\n'
