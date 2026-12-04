"""Recover an IPAK image's format and size from its own data: try every fit, keep the smoothest."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from xenos import FORMATS, decode, roughness, tiled_size

SIZES = [2 ** k for k in range(2, 13)]


@dataclass
class Guess:
    fmt: str
    width: int
    height: int
    score: float
    image: np.ndarray


def name_formats(name: str) -> list[str]:
    """Formats worth trying, likeliest first, by the image's name."""
    n = name.lower()
    if n.endswith(("_n", "_nml", "_nrm", "_normal")) or "_n_" in n or "nml" in n:
        return ["DXN", "CTX1", "DXT1", "DXT5"]
    return ["DXT1", "DXT5", "DXT3", "A8R8G8B8", "L8", "DXN", "CTX1"]


def candidates(size: int, formats: list[str], whole: bool):
    """Fits for a base level of `size` bytes; `whole`: the chunk is the image's only one (mips packed in)."""
    for fmt in formats:
        for w in SIZES:
            for h in SIZES:
                if max(w, h) / min(w, h) > 8:
                    continue
                t = tiled_size(w, h, fmt)
                # A whole single-chunk image is exported as its full tile: at least 128 pixels a side.
                if t == size or (whole and t <= size and min(w, h) >= 128):
                    yield fmt, w, h


def guess(name: str, base: bytes, whole: bool = False, top: int = 3) -> list[Guess]:
    from xenos import FORMATS as F, seam_ratio

    found = []
    for fmt, w, h in candidates(len(base), name_formats(name), whole):
        img = decode(base, w, h, fmt)
        if img is None:
            continue
        tile = 128 if F[fmt][1] else 32
        score = roughness(img) * seam_ratio(img, tile)
        # A blank decode (all one colour) is no evidence of a fit.
        if img[..., :3].std() < 1.0:
            score += 100.0
        found.append(Guess(fmt, w, h, score, img))
    found.sort(key=lambda g: g.score)
    return found[:top]
