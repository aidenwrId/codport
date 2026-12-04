"""
The announcer speaks the moment it is asked to.

Black Ops' announcer lines (`zmb_vox_ann_*`, the power-up calls) carry a StartDelay of 1000 ms in its alias
table; Black Ops II honours the field, and the line came a second after the power-up was grabbed (v175: "announcer
for powerups is delayed by like a second"). Black Ops II's own announcer (`vox_zmba_*`) uses 0. The announcer's
rows are given Black Ops II's 0; every other alias keeps its delay.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

ANNOUNCER_PREFIX = "zmb_vox_ann_"


def zero_announcer_delay(soundbank: Path) -> int:
    """Rows changed across the bank's alias tables."""
    changed = 0
    for table in sorted(Path(soundbank).glob("*.aliases.csv")):
        text = table.read_text(encoding="latin-1")
        rows = list(csv.reader(io.StringIO(text)))
        if not rows or "StartDelay" not in rows[0]:
            continue
        at = rows[0].index("StartDelay")
        touched = 0
        for row in rows[1:]:
            if len(row) > at and row[0].startswith(ANNOUNCER_PREFIX) and row[at] not in ("", "0"):
                row[at] = "0"
                touched += 1
        if touched:
            out = io.StringIO()
            csv.writer(out, lineterminator="\n").writerows(rows)
            table.write_text(out.getvalue(), encoding="latin-1")
            changed += touched
    return changed
