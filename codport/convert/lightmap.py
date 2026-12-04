"""
Checking and, when necessary, replacing a ported lightmap.

A lightmap multiplies every world surface, so it is the one texture that decides
whether a map is visible at all. Black Ops stores its `*lightmap0_*` images
differently from its ordinary textures, and what comes out of extraction can be
an almost-empty buffer rather than the light bake: on mp_area51, 82.7% of the
payload is zero bytes and **not one** DXT1 colour endpoint has a red or blue bit
set -- the only non-zero endpoint value is 0x07E0, pure green. Decoded, it is
green noise on black, and a world multiplied by it renders black.

Shipping that is worse than shipping nothing, because it looks like a lighting
bug in the renderer rather than a missing input. So a lightmap that fails these
checks is replaced with a flat neutral one: the map loses its baked shadows, but
it is lit, visible and honestly reported as unbaked.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

#: A usable lightmap has all three colour channels doing something. One live
#: channel means the decode failed, not that the map is monochrome.
MIN_LIVE_CHANNELS = 2

#: Mean channel value below this counts as dead.
DEAD_CHANNEL_MEAN = 1.0

#: A lightmap that is almost entirely zero carries no light wherever it is
#: sampled. Real bakes have large dark areas, so this is set well past them.
MAX_ZERO_SHARE = 0.95


@dataclass(slots=True)
class LightmapCheck:
    usable: bool = False
    reason: str = ""
    width: int = 0
    height: int = 0
    channel_means: tuple[float, float, float] = (0.0, 0.0, 0.0)
    live_channels: int = 0
    zero_share: float = 0.0

    def summary(self) -> dict[str, object]:
        return {
            "usable": self.usable,
            "reason": self.reason,
            "size": f"{self.width}x{self.height}",
            "channel_means": [round(v, 2) for v in self.channel_means],
            "live_channels": self.live_channels,
            "zero_share": round(self.zero_share, 4),
        }


def inspect_lightmap(path: str | Path) -> LightmapCheck:
    """Decide whether an extracted lightmap actually carries a light bake."""
    result = LightmapCheck()
    p = Path(path)

    try:
        from PIL import Image

        with Image.open(p) as img:
            rgb = img.convert("RGB")
            result.width, result.height = rgb.size
            # Sampling is enough: a broken decode is broken everywhere, and a
            # 1024x2048 lightmap is eight million pixels to walk.
            small = rgb.resize((128, 128), Image.BOX)
    except Exception as exc:
        result.reason = f"could not be decoded: {type(exc).__name__}: {exc}"
        return result

    pixels = list(small.convert("RGB").tobytes())
    pixels = [tuple(pixels[i:i + 3]) for i in range(0, len(pixels), 3)]
    total = len(pixels)
    means = tuple(sum(px[i] for px in pixels) / total for i in range(3))
    result.channel_means = means  # type: ignore[assignment]
    result.live_channels = sum(1 for m in means if m > DEAD_CHANNEL_MEAN)
    result.zero_share = sum(1 for px in pixels if max(px) == 0) / total

    if result.live_channels < MIN_LIVE_CHANNELS:
        dead = [n for n, m in zip("RGB", means) if m <= DEAD_CHANNEL_MEAN]
        result.reason = (
            f"only {result.live_channels} of 3 colour channels carry data "
            f"({'/'.join(dead)} empty), which is a failed decode rather than a bake"
        )
        return result

    if result.zero_share > MAX_ZERO_SHARE:
        result.reason = f"{100.0 * result.zero_share:.1f}% of the lightmap is pure black"
        return result

    result.usable = True
    return result


def write_neutral_lightmap(
    path: str | Path,
    width: int = 512,
    height: int = 512,
    level: int = 128,
) -> Path:
    """
    Write a flat lightmap that lights the world evenly.

    Uncompressed RGBA8, which is what stock Black Ops II lightmaps are -- they
    are not block compressed, and the alpha channel is part of the format. A
    uniform image needs no resolution, so this is deliberately small.
    """
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    value = max(0, min(255, int(level)))
    # DDS stores 32-bit colour as BGRA.
    texel = bytes((value, value, value, 255))

    header = bytearray(124)
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x8  # caps height width pixelformat pitch
    struct.pack_into("<IIIIIII", header, 0, 124, flags, height, width, width * 4, 1, 1)
    # DDPF_RGB | DDPF_ALPHAPIXELS, 32bpp, BGRA masks.
    struct.pack_into("<IIII", header, 72, 32, 0x40 | 0x1, 0, 32)
    struct.pack_into("<IIII", header, 88, 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    struct.pack_into("<I", header, 104, 0x1000)

    with dst.open("wb") as fh:
        fh.write(b"DDS ")
        fh.write(bytes(header))
        fh.write(texel * (width * height))
    return dst
