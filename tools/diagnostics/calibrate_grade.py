"""
Fit a project's grade calibration from matched screenshots: the port and the original game, taken from
the same places (codport.convert.bo1_grade.GradeCalibration). The next build bakes it into the LUT.

    python tools/diagnostics/calibrate_grade.py <project> port1.png=original1.png [port2.png=original2.png ...]

The HUD edges are left out (top 8%, bottom 20%, 5% each side). Prints each pair before and after.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from codport.convert.bo1_grade import CALIBRATION_FILE, fit_calibration  # noqa: E402


def load(path: str) -> np.ndarray:
    im = np.asarray(Image.open(path).convert("RGB"), dtype=np.float64) / 255.0
    h, w, _ = im.shape
    return im[int(h * 0.08):int(h * 0.8), int(w * 0.05):int(w * 0.95)].reshape(-1, 3)


def stats(pixels: np.ndarray) -> str:
    lum = pixels @ np.array([0.2126, 0.7152, 0.0722])
    hi, lo = pixels.max(1), pixels.min(1)
    sat = ((hi - lo) / np.maximum(hi, 1e-6)).mean()
    return f"rgb {pixels.mean(0).round(3)} luma p5/50/95 {np.percentile(lum, [5, 50, 95]).round(3)} sat {sat:.3f}"


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    project = Path(argv[0])
    pairs = []
    for spec in argv[1:]:
        port, original = spec.split("=", 1)
        pairs.append((port, original, load(port), load(original)))
    calibration = fit_calibration([(p, o) for _, _, p, o in pairs])
    for port, original, p, o in pairs:
        print(Path(port).name, "->", Path(original).name)
        print("   port     ", stats(p))
        print("   corrected", stats(calibration.apply(p)))
        print("   original ", stats(o))
    out = project / "overrides" / CALIBRATION_FILE
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(calibration.to_dict(), indent=2), encoding="utf-8")
    print("wrote", out, calibration.to_dict())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
