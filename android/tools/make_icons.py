#!/usr/bin/env python3
"""Draws the launcher icons of SkyVault.

The app has no build tools that can draw, so the icons of the launcher are
drawn here - a cloud on the brand colour - and written as PNG for every
density of Android.

Usage:  python3 android/tools/make_icons.py
"""
from __future__ import annotations

import math
import os
import struct
import zlib

BRAND = (0x4A, 0x50, 0xE2)
WHITE = (0xFF, 0xFF, 0xFF)
DENSITIES = {
    "mdpi": 48,
    "hdpi": 72,
    "xhdpi": 96,
    "xxhdpi": 144,
    "xxxhdpi": 192,
}


def blend(base, over, alpha):
    return tuple(int(base[i] * (1 - alpha) + over[i] * alpha) for i in range(3))


def coverage(x, y, shapes):
    """How much of the pixel (x, y) is covered by the shapes."""
    hits = 0
    for cx, cy, r in shapes:
        if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
            hits += 1
    return min(1.0, hits)


def draw(size: int, round_icon: bool) -> bytes:
    rows = []
    s = size / 48.0
    # the cloud of the logo, in the 48 x 48 grid of the icon
    cloud = [
        (17.0, 22.0, 8.0),
        (25.0, 19.0, 9.0),
        (31.0, 24.0, 7.0),
        (15.0, 29.5, 5.5),
        (34.0, 29.5, 5.5),
    ]
    cloud = [(cx * s, cy * s, r * s) for cx, cy, r in cloud]
    bar_top = 27.0 * s
    bar_bottom = 33.0 * s
    bar_left = 11.0 * s
    bar_right = 37.0 * s
    radius = 10.0 * s
    corner = size / 2.0
    for y in range(size):
        row = bytearray()
        for x in range(size):
            pixel = (0, 0, 0)
            alpha = 0.0
            if round_icon:
                if (x + 0.5 - corner) ** 2 + (y + 0.5 - corner) ** 2 <= corner * corner:
                    pixel, alpha = BRAND, 1.0
            else:
                # a rounded square
                dx = max(radius - (x + 0.5), (x + 0.5) - (size - radius), 0)
                dy = max(radius - (y + 0.5), (y + 0.5) - (size - radius), 0)
                if dx * dx + dy * dy <= radius * radius:
                    pixel, alpha = BRAND, 1.0
            if alpha > 0:
                amount = coverage(x + 0.5, y + 0.5, cloud)
                if bar_top <= y + 0.5 <= bar_bottom and bar_left <= x + 0.5 <= bar_right:
                    amount = 1.0
                if amount > 0:
                    pixel = blend(pixel, WHITE, amount)
            row += bytes((pixel[0], pixel[1], pixel[2], int(alpha * 255)))
        rows.append(bytes(row))
    return b"".join(b"\x00" + row for row in rows)


def png(raw: bytes, size: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main() -> None:
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "src", "main", "res")
    for density, size in DENSITIES.items():
        folder = os.path.join(root, "mipmap-" + density)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "ic_launcher.png"), "wb") as handle:
            handle.write(png(draw(size, False), size))
        with open(os.path.join(folder, "ic_launcher_round.png"), "wb") as handle:
            handle.write(png(draw(size, True), size))
        print("wrote", folder)


if __name__ == "__main__":
    main()
