# Beyond product packages: the contract between a product and the Beyond Software hub

This is the agreement between a product repository (here `beyond-sales`) and the hub (`Beyond-Oraganization/Beyond-Software`).
A product builds one package per platform; the hub downloads, checks, unpacks and runs it only through what is written
here. Copy this file into the hub's README when the hub is built; a change here is a change in both repositories.

## Platforms

| Id | System | Archive |
|---|---|---|
| `macos-arm64` | macOS 14 or newer on Apple silicon | `.tar.gz` (keeps executable bits) |
| `windows-x64` | Windows 10 or 11, 64-bit | `.zip` |

There is no Intel Mac platform: Oracle publishes no Intel macOS build of MySQL 8.4 after 8.4.11. A product may still add
`macos-x86_64` later; the hub then simply offers what the catalog lists for its platform.

## The package

File name `<id>-<version>-<platform>.<tar.gz|zip>`, e.g. `beyond-sales-0.1.0-macos-arm64.tar.gz`. It unpacks into one
top folder of the same name without the extension. Inside it:

| Path | What it is |
|---|---|
| `product.json` | the manifest below |
| `python/` | the product's own Python with its libraries (nothing is installed on the system) |
| `app/` | the product's code and read-only resources (for Beyond Sales also `app/runtime/mysql/` and `app/installed.json`) |
| `LICENSE`, `THIRD_PARTY_NOTICES.txt` | the product's licence and the licences of everything it bundles |

The hub never writes inside the package folder after unpacking it; products keep their data in their own data folder.

## `product.json`

```json
{
  "schema": 1,
  "id": "beyond-sales",
  "name": "Beyond Sales",
  "version": "0.1.0",
  "platform": "macos-arm64",
  "min_hub_version": "0.1.0",
  "data_dir_name": "Beyond Sales",
  "python": "python/bin/python3",
  "env": {"PERNO_HOME": "{data_dir}"},
  "hooks": {
    "setup":     ["{python}", "-m", "perno.cli.app", "setup"],
    "open":      ["{python}", "-m", "perno.cli.app", "open"],
    "stop":      ["{python}", "-m", "perno.cli.app", "stop"],
    "backup":    ["{python}", "-m", "perno.cli.app", "backup"],
    "doctor":    ["{python}", "-m", "perno.cli.app", "doctor"],
    "uninstall": ["{python}", "-m", "perno.cli.app", "uninstall"]
  }
}
```

- `id`: lowercase letters, digits and hyphens; the folder name under `products/` in the hub.
- `version`: `MAJOR.MINOR.PATCH`; the hub compares versions numerically.
- `python`: path of the interpreter relative to the package folder (`python/python.exe` on Windows).
- `data_dir_name`: the product's data folder in the system's user-data folder: `~/Library/Application Support/<name>` on
  macOS, `%LOCALAPPDATA%\<name>` on Windows. The product resolves the same folder by itself, so `env` only makes it explicit.
- `env`: variables the hub sets for every hook. Placeholders: `{data_dir}` (the absolute data folder), `{package_dir}`
  (the absolute package folder), `{python}` (the absolute interpreter).
- `hooks`: argument lists, run **without a shell**, with the working directory set to the package folder. Exit code 0 is
  success; anything else is a failure whose last 40 lines of output the hub shows. Each hook may take minutes (first
  setup creates a database); the hub waits up to 15 minutes. Placeholders as in `env`.

| Hook | When the hub runs it | What the product promises |
|---|---|---|
| `setup` | after unpacking a new or updated version | idempotent; prepares data, start entries, migrations that the previous version can still read |
| `open` | the user clicks Open | starts what is needed and shows the product (here: opens the panel in the browser) |
| `stop` | before an update, before uninstalling | stops the product's processes without losing work; start entries stay |
| `backup` | before an update, right after `stop` | a full copy of the product's data inside its data folder, whether the product is running or stopped; prints the path |
| `doctor` | the user asks for diagnostics | prints readable checks, never secrets |
| `uninstall` | the user removes the product | stops it and removes its start entries; **never deletes the data folder** |

Deleting the data folder is the hub's job and happens only after a separate, explicit confirmation by the user.

## Update and rollback (what the hub does)

1. Run `stop` and `backup` with the current version.
2. Unpack the new version next to it (`products/<id>/<version>/`) and point `products/<id>/current` at it (a symlink on
   macOS, a directory junction on Windows).
3. Run `setup` from the new version, then `open`.
4. If `setup` fails: point `current` back, run the old version's `setup` and `open`, and show the backup path.
5. Keep the two newest versions; remove older ones.

## `catalog.json` and its signature

The hub learns about products from `catalog.json`, published as an asset of the release tagged `catalog` in the hub
repository: `https://github.com/Beyond-Oraganization/Beyond-Software/releases/download/catalog/catalog.json`. Product
packages are assets of releases tagged `<id>-v<version>` (e.g. `beyond-sales-v0.1.0`), never marked as the latest
release.

```json
{
  "schema": 1,
  "generated": "2026-11-28T10:00:00Z",
  "products": {
    "beyond-sales": {
      "name": "Beyond Sales",
      "description": "B2B outreach: companies, emails, replies and leads.",
      "releases": [
        {
          "version": "0.1.0",
          "published": "2026-11-28",
          "min_hub_version": "0.1.0",
          "notes_url": "https://github.com/Beyond-Oraganization/Beyond-Software/releases/tag/beyond-sales-v0.1.0",
          "packages": {
            "macos-arm64": {"url": "https://…/beyond-sales-0.1.0-macos-arm64.tar.gz", "sha256": "…", "size": 123456789}
          }
        }
      ]
    }
  }
}
```

- Releases are listed newest first; the hub offers the newest one whose `min_hub_version` it satisfies and which has a
  package for its platform.
- `catalog.json.sig` is the Ed25519 signature of the exact bytes of `catalog.json`, Base64-encoded. The hub has the public
  key built in and refuses a catalog with a missing or wrong signature, and a package whose SHA-256 or size differs from
  the catalog.
- The private key exists only as the `CATALOG_SIGNING_KEY` secret of the repositories whose workflows sign the catalog:
  the hub (it adds an uploaded product release with `release/add_product.py`) and a product that publishes by itself
  (`python -m distribution.publish keygen` makes a pair). A product that only uploads its packages to the release
  `<id>-v<version>` needs no key. Rotating the key means a hub release with the new public key first.
