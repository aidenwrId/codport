"""
Pixels in and out of Black Ops II IWIs, for the few images codport draws or reshapes itself.

`read_iwi_image` decodes a DXT1/3/5 or RGBA IWI's top level into a PIL image (a DDS header is put
in front of its blocks and PIL decodes that). `write_iwi_image` writes an uncompressed RGBA IWI v27
with its whole mip chain -- what a picture drawn much smaller than itself needs, or it aliases into
noise (the lobby globe's signpost, v88: a 2048 x 2048 image with no mips, drawn about 30 px wide).
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

_BLOCKS = {0x0B: (b"DXT1", 8), 0x0C: (b"DXT3", 16), 0x0D: (b"DXT5", 16)}
IWI_RGBA = 0x01


def read_iwi_image(path: Path):
    """The IWI's largest level as an RGBA PIL image, or None when its format is not handled."""
    from PIL import Image

    from codport.formats.iwi import read_iwi_header

    info = read_iwi_header(path)
    if not info.valid:
        return None
    data = Path(path).read_bytes()
    w, h = info.width, info.height
    if info.format_code in _BLOCKS:
        fourcc, block = _BLOCKS[info.format_code]
        size = max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * block
        header = (b"DDS " + struct.pack("<7I", 124, 0x1007, h, w, size, 0, 1) + b"\0" * 44
                  + struct.pack("<2I4s5I", 32, 4, fourcc, 0, 0, 0, 0, 0) + struct.pack("<5I", 0x1000, 0, 0, 0, 0))
        return Image.open(io.BytesIO(header + data[len(data) - size:])).convert("RGBA")
    if info.format_code == IWI_RGBA:
        size = w * h * 4
        raw = data[len(data) - size:]
        # R, G, B, A in memory, as the reflection probes (codport.bo2.reflection_probe) are written.
        return Image.frombytes("RGBA", (w, h), raw)
    return None


def write_iwi_image(image, path: Path, max_size: int | None = None) -> None:
    """`image` as an uncompressed RGBA IWI v27 with every mip level, shrunk to `max_size` first."""
    from PIL import Image

    image = image.convert("RGBA")
    if max_size and max(image.size) > max_size:
        scale = max_size / max(image.size)
        image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                             Image.LANCZOS)
    levels = []
    level = image
    while True:
        # R, G, B, A in memory: written B, G, R, A the game drew the red lighthouse blue (v92).
        levels.append(level.tobytes())
        if level.width == 1 and level.height == 1:
            break
        level = level.resize((max(1, level.width // 2), max(1, level.height // 2)), Image.LANCZOS)
    body, sizes, total = b"", [0] * 8, 64
    for m in reversed(range(len(levels))):
        body += levels[m]
        total += len(levels[m])
        if m < 8:
            sizes[m] = total
    header = (b"IWi" + bytes([27]) + struct.pack("<BBHHHf", IWI_RGBA, 0, image.width, image.height, 1, 0.0)
              + bytes(16) + struct.pack("<8I", *sizes))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(header + body)
