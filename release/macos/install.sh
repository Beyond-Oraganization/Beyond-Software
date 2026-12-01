#!/bin/sh
# Installs Beyond Software on a Mac with Apple silicon, from the newest hub release on GitHub:
#
#   curl -fsSL https://github.com/Beyond-Oraganization/Beyond-Software/releases/download/catalog/install.sh | sh
#
# The command lives in the fixed `catalog` release (never in "latest", which GitHub caches and which a product release
# could take over). The release workflow writes the hub release it belongs to into HUB_TAG.
#
# A file downloaded with curl is not marked as "downloaded from the internet", so macOS does not stop the app with
# "Apple could not verify…" (the app is not signed with an Apple Developer ID yet). The script checks the disk image
# against the release's SHA256SUMS, copies the app to /Applications (or ~/Applications when that is not writable)
# and opens it. It needs no administrator password and changes nothing else on the Mac.
set -eu

HUB_TAG="hub-v0.1.1"
BASE="https://github.com/Beyond-Oraganization/Beyond-Software/releases/download/$HUB_TAG"
DMG="Beyond.Software.dmg"
APP="Beyond Software.app"

if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
    echo "Beyond Software needs a Mac with Apple silicon (M1 or newer)." >&2
    exit 1
fi

work="$(mktemp -d)"
mounted=""
cleanup() {
    [ -n "$mounted" ] && hdiutil detach -quiet "$mounted" 2>/dev/null || true
    rm -rf "$work"
}
trap cleanup EXIT

echo "Downloading Beyond Software…"
curl -fsSL "$BASE/$DMG" -o "$work/$DMG"
curl -fsSL "$BASE/SHA256SUMS" -o "$work/SHA256SUMS"
expected="$(awk -v name="$DMG" '$2 == name { print $1 }' "$work/SHA256SUMS")"
actual="$(shasum -a 256 "$work/$DMG" | awk '{ print $1 }')"
if [ -z "$expected" ] || [ "$expected" != "$actual" ]; then
    echo "The download does not match the release's checksum; nothing was installed." >&2
    exit 1
fi

mounted="$(hdiutil attach -nobrowse -readonly "$work/$DMG" 2>/dev/null | tail -1 | cut -f3)"
target="${BEYOND_SOFTWARE_TARGET:-/Applications}"  # the variable is for trying the script without touching Applications
if [ ! -w "$target" ]; then
    target="$HOME/Applications"
    mkdir -p "$target"
fi
if [ -d "$target/$APP" ]; then
    echo "Replacing the Beyond Software in $target (its data and the installed products stay)…"
    rm -rf "$target/$APP"
fi
ditto "$mounted/$APP" "$target/$APP"
xattr -dr com.apple.quarantine "$target/$APP" 2>/dev/null || true

echo "Installed in $target."
if [ -z "${BEYOND_SOFTWARE_TARGET:-}" ]; then
    echo "Opening Beyond Software…"
    open "$target/$APP"
fi
