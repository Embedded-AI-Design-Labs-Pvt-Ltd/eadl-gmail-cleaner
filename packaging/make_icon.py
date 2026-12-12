"""Write a simple teal application icon. No third-party image library required."""

from __future__ import annotations

import struct
from pathlib import Path


def write_ico(path: Path, size: int = 32) -> None:
    pixels = bytearray()
    for y in range(size):
        for x in range(size):
            edge = x < 2 or y < 2 or x >= size - 2 or y >= size - 2
            if edge:
                pixels += bytes((51, 31, 11, 255))
            else:
                pixels += bytes((112, 138, 31, 255))
    mask_stride = ((size + 31) // 32) * 4
    mask = bytes(mask_stride * size)
    dib = struct.pack("<IIIHHIIIIII", 40, size, size * 2, 1, 32, 0, len(pixels) + len(mask), 0, 0, 0, 0)
    image = dib + bytes(pixels) + mask
    entry = struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(image), 22)
    blob = struct.pack("<HHH", 0, 1, 1) + entry + image
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    write_ico(root / "assets" / "eadl.ico")
    print(root / "assets" / "eadl.ico")
