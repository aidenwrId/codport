"""
Measure the port's final grade against the original's from frame captures, and write the correction the next
build bakes into the LUT (codport.convert.grade_measure).

    python tools/diagnostics/fit_grade_from_captures.py <project> <t5 captures> <t6 captures>

Capture specs as gfxcap_compare.py takes them ("since:<YYYYMMDD-HHMMSS>", "latest", or comma-separated
folders). The t6 captures must be of the port as currently built: the correction is measured against its LUT.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import numpy as np  # noqa: E402

from codport.bo2.exposure import POST_OFFSET_STOPS  # noqa: E402
from codport.convert import grade_measure as gm  # noqa: E402

_spec = importlib.util.spec_from_file_location("gfxcap_compare", Path(__file__).with_name("gfxcap_compare.py"))
gc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gc)


#: How much of a new measurement's correction a composed table takes.
DAMPING = 0.5


def read_image(path: Path):
    decoded = gc.read_dds(path) if path.is_file() else None
    return decoded[0] if decoded else None


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    project = Path(argv[0])
    samples = {"t5": gm.TransferSamples(), "t6": gm.TransferSamples()}
    used = {"t5": [], "t6": []}
    for game, spec in (("t5", argv[1]), ("t6", argv[2])):
        for folder in gc.find_captures(spec, game):
            cap = gc.Capture(folder)
            if gm.add_capture(samples[game], folder, cap.passes, game, read_image, POST_OFFSET_STOPS):
                used[game].append(folder.name)
        print(f"{game}: {len(used[game])} capture(s) with a lit and a final pass")
    if not used["t5"] or not used["t6"]:
        print("need captures of both games with passes")
        return 1
    bo1, port = samples["t5"].curve(), samples["t6"].curve()
    step = gm.fit_correction(bo1, port)      # what the captured build still needs, on its own output
    table = step
    # The t6 captures show the port as built, its LUT already corrected by the saved table: the new
    # correction goes on top of that one (h_new o h_saved), never in its place -- and only half of it: the
    # brightest bins hold few pixels and depend on the views, and a full step overshot (v140 -> v141).
    previous = gm.load_correction(project)
    if previous is not None:
        table = previous + DAMPING * (gm.compose_corrections(previous, step) - previous)
        print(f"composed with the correction the captured build already carried (step damped to {DAMPING})")
    mid = np.sqrt(gm.U_EDGES[:-1] * gm.U_EDGES[1:])
    print("      u    Black Ops (r g b)          port (r g b)             port corrected")
    for i, u in enumerate(mid):
        if np.isnan(bo1[:, i]).all() and np.isnan(port[:, i]).all():
            continue
        fixed = [np.interp(port[c, i], np.linspace(0, 1, step.shape[1]), step[c]) if not np.isnan(port[c, i]) else np.nan
                 for c in range(3)]
        print(f"{u:8.4f}  {np.round(bo1[:, i], 3)}  {np.round(port[:, i], 3)}  {np.round(fixed, 3)}")
    path = gm.save_correction(project, table, {"t5_captures": used["t5"], "t6_captures": used["t6"],
                                               "post_offset_stops": POST_OFFSET_STOPS})
    print("wrote", path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
