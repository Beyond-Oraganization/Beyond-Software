"""Renders the hub's icon from `beyond-software.svg` into the files the builds use (run on a Mac after changing it):

    python3 -m release.icon.make_icons

- `BeyondSoftware.icns`: the Mac app icon (build.make_app copies it into Contents/Resources);
- `beyond-software.ico`: the Windows launcher, Setup.exe and the uninstall entry (PNG images inside, 16-256 px);
- `src/beyond_software/web/assets/icon.svg`: the window's favicon (a copy of the SVG).

The outputs are committed, so the release builds need none of the macOS tools used here (qlmanage, sips, iconutil).
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SVG = os.path.join(HERE, "beyond-software.svg")
ICNS = os.path.join(HERE, "BeyondSoftware.icns")
ICO = os.path.join(HERE, "beyond-software.ico")
FAVICON = os.path.join(REPO, "src", "beyond_software", "web", "assets", "icon.svg")
ICONSET = {f"icon_{size}x{size}{suffix}.png": size * scale
           for size in (16, 32, 128, 256, 512) for suffix, scale in (("", 1), ("@2x", 2))}
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
TILE = (100.0, 924.0, 186.0)  # the rounded square in the SVG: from, to, corner radius (1024 px canvas)


def read_png(path: str) -> tuple[int, int, bytearray]:
    """Width, height and RGBA bytes of an 8-bit RGBA PNG (what QuickLook writes)."""
    with open(path, "rb") as handle:
        data = handle.read()
    pos, chunks, width, height = 8, b"", 0, 0
    while pos < len(data):
        (length,), kind = struct.unpack(">I", data[pos:pos + 4]), data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            width, height, depth, colour = struct.unpack(">IIBB", body[:10])
            if (depth, colour) != (8, 6):
                raise SystemExit("Expected an 8-bit RGBA PNG from QuickLook.")
        elif kind == b"IDAT":
            chunks += body
        pos += 12 + length
    return width, height, unfilter(zlib.decompress(chunks), width * 4, height)


def unfilter(raw: bytes, stride: int, height: int) -> bytearray:
    out, previous = bytearray(), bytearray(stride)
    for row in range(height):
        kind, line = raw[row * (stride + 1)], bytearray(raw[row * (stride + 1) + 1:(row + 1) * (stride + 1)])
        for i in range(stride):
            left = line[i - 4] if i >= 4 else 0
            up, corner = previous[i], previous[i - 4] if i >= 4 else 0
            if kind == 1:
                line[i] = (line[i] + left) & 255
            elif kind == 2:
                line[i] = (line[i] + up) & 255
            elif kind == 3:
                line[i] = (line[i] + (left + up) // 2) & 255
            elif kind == 4:
                guess = left + up - corner
                near = min((abs(guess - left), 0), (abs(guess - up), 1), (abs(guess - corner), 2))[1]
                line[i] = (line[i] + (left, up, corner)[near]) & 255
        out += line
        previous = line
    return out


def write_png(path: str, width: int, height: int, pixels: bytearray) -> None:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    rows = b"".join(b"\0" + bytes(pixels[y * width * 4:(y + 1) * width * 4]) for y in range(height))
    with open(path, "wb") as handle:
        handle.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def coverage(x: float, y: float, scale: float) -> float:
    """How much of the pixel centred at (x, y) lies inside the tile (0-1), from its signed distance to the edge."""
    low, high, radius = (value * scale for value in TILE)
    dx = max(low + radius - x, x - (high - radius), 0.0)
    dy = max(low + radius - y, y - (high - radius), 0.0)
    corner = dx > 0 and dy > 0
    distance = (dx * dx + dy * dy) ** 0.5 - radius if corner else max(low - x, x - high, low - y, y - high)
    # a full pixel of fade ending half a pixel inside the edge, so no white from the render shows at the rim
    return min(1.0, max(0.0, -distance))


def cut_tile(path: str) -> None:
    """QuickLook paints the background white: everything outside the rounded square becomes transparent."""
    width, height, pixels = read_png(path)
    scale = width / 1024
    for y in range(height):
        for x in range(width):
            alpha = coverage(x + 0.5, y + 0.5, scale)
            if alpha < 1.0:
                pixels[(y * width + x) * 4 + 3] = int(pixels[(y * width + x) * 4 + 3] * alpha)
    write_png(path, width, height, pixels)


def ico_bytes(images: dict[int, bytes]) -> bytes:
    """An .ico holding PNG images by size (Windows Vista and newer read PNG entries)."""
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, data = b"", b""
    for size, png in sorted(images.items()):
        side = 0 if size >= 256 else size  # 0 means 256 in an .ico entry
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    return header + entries + data


def render(tmp: str) -> str:
    """The SVG as a 1024 px PNG (QuickLook draws SVG with WebKit)."""
    subprocess.run(["qlmanage", "-t", "-s", "1024", "-o", tmp, SVG], check=True, capture_output=True)
    master = os.path.join(tmp, os.path.basename(SVG) + ".png")
    cut_tile(master)
    return master


def resized(master: str, size: int, target: str) -> str:
    subprocess.run(["sips", "-z", str(size), str(size), master, "--out", target], check=True, capture_output=True)
    return target


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        master = render(tmp)
        iconset = os.path.join(tmp, "BeyondSoftware.iconset")
        os.mkdir(iconset)
        for name, pixels in ICONSET.items():
            resized(master, pixels, os.path.join(iconset, name))
        subprocess.run(["iconutil", "-c", "icns", iconset, "-o", ICNS], check=True)
        images = {}
        for size in ICO_SIZES:
            with open(resized(master, size, os.path.join(tmp, f"ico_{size}.png")), "rb") as handle:
                images[size] = handle.read()
        with open(ICO, "wb") as handle:
            handle.write(ico_bytes(images))
    shutil.copyfile(SVG, FAVICON)
    for path in (ICNS, ICO, FAVICON):
        print(f"Made: {os.path.relpath(path, REPO)}")


if __name__ == "__main__":
    main()
