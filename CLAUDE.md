# Beyond Software — how to work in this repository

The hub that installs, updates and removes Beyond products. The README describes it; `docs/CONTRACT.md` is the agreement
with the products and is identical to `distribution/CONTRACT.md` in beyond-sales (a change is made in both).

## Commands
- `uv sync` — environment (Python 3.13 in `.venv`)
- `scripts/check.sh` — ruff + mypy + tests; run before every commit and show the result
- `.venv/bin/python -m pytest tests/test_x.py -k name` — single tests

## Rules
- This repository is public. Never commit keys, tokens, personal data or paths from someone's computer. The private
  catalog key never appears here; only its public half goes into `catalog.PUBLIC_KEY`.
- Trust comes only from the signed catalog: refuse an unsigned or mismatched catalog, a non-https package, a download
  whose size or SHA-256 differs, an archive path outside its folder and a `product.json` that is not the promised
  product, version and platform. Check all of that before any product code runs.
- Hooks run without a shell, as argument lists; placeholders are replaced as plain text, never with format strings.
- Never delete a product's data folder except through `uninstall(..., delete_data=True)` after the user's separate,
  explicit confirmation.
- Tests never download anything and never run product code: serve packages and catalogs from memory (`tests/helpers.py`)
  and use `FakeHooks`. A real trial with a real package happens in a temporary `BEYOND_SOFTWARE_HOME` with a temporary
  product data folder, `setup --no-service` and `open --no-browser`, so nothing touches the system's start entries.
- Releases: `release/` (not `packaging/`, which would shadow the PyPI package). The launcher must keep `-I -B`; the build must keep precompiling, or running the app breaks its signature (check with `codesign --verify --deep --strict` after running it). `hub/current.txt` is the only link between the launcher, the Windows installer and self-update: change its meaning in all three. Never commit `dist/`.
- Identifiers, comments and messages are in English. Functions ≤ ~40 lines, types on everything (mypy strict on `src`).
- Commits in English, small, one logical change per commit.
