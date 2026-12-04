"""
The port's final grade measured against the original's, from frame captures (tools/gfxcap).

Both games write their lit scene as t = sqrt(saturate(light * hdrControl0.x)) and finish the frame from it
(bloom, tone curve, LUT). The port's exposure is Black Ops' shifted by exactly POST_OFFSET_STOPS
(codport.bo2.exposure; captured on zombie_coast: 0.05625 -> 0.0166659), so the input to either game's post is
the same quantity

    Black Ops      u = t^2
    Black Ops II   u = t^2 * 2^POST_OFFSET_STOPS

and, within one capture, the lit pass and the final frame are the same pixels. Each game's transfer u -> final
pixel is therefore measured exactly, pooled over every capture of that game (no matched views needed), and the
correction the port's LUT needs is h = F_bo1 o F_port^-1 on its output, per channel. The stair room of
zombie_coast (v138): the port's shadows sat +0.04 above Black Ops' (0.09 against 0.04 at light 0.14), its
brights matched to 0.01 -- the "hazy, flat" frame.

Bloom is spatial, so a curve on the output folds its average in; pooling over many views averages it.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np

CURVE_FILE = "grade_curve.json"
TABLE_SIZE = 256
#: Bins of u (log spaced) and the least pixels a bin needs to count.
U_EDGES = np.geomspace(1e-4, 4.0, 49)
MIN_PIXELS = 400


@dataclass
class TransferSamples:
    """Pixels of one game: u -> final, per channel, binned."""

    sums: np.ndarray = field(default_factory=lambda: np.zeros((3, len(U_EDGES) - 1)))
    counts: np.ndarray = field(default_factory=lambda: np.zeros((3, len(U_EDGES) - 1)))
    values: list[list[list[float]]] = field(default_factory=lambda: [[[] for _ in range(len(U_EDGES) - 1)] for _ in range(3)])

    def add(self, u: np.ndarray, final: np.ndarray) -> None:
        for c in range(3):
            idx = np.digitize(u[:, c], U_EDGES) - 1
            ok = (idx >= 0) & (idx < len(U_EDGES) - 1)
            for b in np.unique(idx[ok]):
                sel = final[ok][idx[ok] == b, c]
                # a bounded sample per bin keeps the median honest without holding every pixel
                self.values[c][b].extend(sel[:: max(1, len(sel) // 4000)].tolist())
                self.counts[c, b] += len(sel)

    def curve(self) -> np.ndarray:
        """(3, bins) median final per u bin, NaN where too few pixels."""
        out = np.full((3, len(U_EDGES) - 1), np.nan)
        for c in range(3):
            for b in range(len(U_EDGES) - 1):
                if self.counts[c, b] >= MIN_PIXELS and self.values[c][b]:
                    out[c, b] = float(np.median(self.values[c][b]))
        return out


def frame_region(shape: tuple[int, ...]) -> tuple[slice, slice]:
    """The part of the frame that is world: away from the view model's arms and the HUD."""
    h, w = shape[:2]
    return slice(int(h * 0.05), int(h * 0.6)), slice(int(w * 0.08), int(w * 0.92))


def lit_and_final(passes: list[dict[str, Any]]) -> tuple[dict, dict] | None:
    """The last full-size pass before the first smaller one (bloom), and the frame's last pass."""
    if not passes:
        return None
    final = passes[-1]
    size = (final.get("w"), final.get("h"))
    lit = None
    for p in passes[:-1]:
        if (p.get("w"), p.get("h")) == size:
            lit = p
        elif lit is not None:
            break
    return (lit, final) if lit is not None else None


def add_capture(samples: TransferSamples, folder: Path, passes: list[dict[str, Any]], game: str,
                read_image, post_offset_stops: float) -> bool:
    pair = lit_and_final(passes)
    if pair is None or (pair[1].get("w") or 0) < 640 or pair[1].get("why") != "present":
        return False   # not a whole game frame (the offline self-test's, a capture cut short)
    lit_img = read_image(folder / pair[0]["file"])
    final_img = read_image(folder / pair[1]["file"])
    if lit_img is None or final_img is None or lit_img.shape != final_img.shape:
        return False
    rows, cols = frame_region(lit_img.shape)
    t = lit_img[rows, cols].reshape(-1, 3).astype(np.float64)
    f = final_img[rows, cols].reshape(-1, 3).astype(np.float64)
    keep = (t < 0.999).all(axis=1)            # a clipped lit pixel says nothing about its light
    u = t[keep] ** 2 * (2.0 ** post_offset_stops if game == "t6" else 1.0)
    samples.add(u, f[keep])
    return True


def fit_correction(bo1: np.ndarray, port: np.ndarray) -> np.ndarray:
    """
    (3, TABLE_SIZE) h per channel on the port's output in [0, 1]: h(F_port(u)) = F_bo1(u). Below the measured
    range h scales toward 0; above it, it runs straight to (1, 1).
    """
    grid = np.linspace(0.0, 1.0, TABLE_SIZE)
    table = np.tile(grid, (3, 1))
    for c in range(3):
        ok = ~np.isnan(bo1[c]) & ~np.isnan(port[c])
        if ok.sum() < 3:
            continue
        x = port[c][ok]
        y = bo1[c][ok]
        order = np.argsort(x)
        x, y = x[order], np.maximum.accumulate(y[order])   # monotone: a brighter port pixel is never darker
        x, keep = np.unique(x, return_index=True)
        y = y[keep]
        h = np.interp(grid, x, y)
        low = grid < x[0]
        h[low] = grid[low] * (y[0] / x[0] if x[0] > 0 else 1.0)
        high = grid > x[-1]
        if x[-1] < 1.0:
            h[high] = y[-1] + (grid[high] - x[-1]) * (1.0 - y[-1]) / (1.0 - x[-1])
        table[c] = np.clip(h, 0.0, 1.0)
    return table


def apply_correction(pixels_unit: np.ndarray, table: np.ndarray) -> np.ndarray:
    """Values in [0, 1], [..., 3], through the per-channel table."""
    grid = np.linspace(0.0, 1.0, table.shape[1])
    out = np.empty_like(pixels_unit, dtype=np.float64)
    for c in range(3):
        out[..., c] = np.interp(pixels_unit[..., c], grid, table[c])
    return out


def compose_corrections(first: np.ndarray, then: np.ndarray) -> np.ndarray:
    """then(first(v)) per channel: a correction measured on a build that already carried `first`."""
    grid = np.linspace(0.0, 1.0, first.shape[1])
    return np.stack([np.interp(first[c], grid, then[c]) for c in range(3)])


def save_correction(project: Path, table: np.ndarray, detail: dict[str, Any]) -> Path:
    path = Path(project) / "overrides" / CURVE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(detail, table=np.round(table, 6).tolist()), indent=1), encoding="utf-8")
    return path


def load_correction(project: Path) -> np.ndarray | None:
    path = Path(project) / "overrides" / CURVE_FILE
    try:
        return np.asarray(json.loads(path.read_text(encoding="utf-8"))["table"], dtype=np.float64)
    except (OSError, ValueError, KeyError):
        return None
