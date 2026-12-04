"""
The footstep tables a Black Ops II map links: what the engine plays for every walking step.

`CG_ProcessFootstepEvents` plays a player's step from the FootstepTableDef `default_1st_person` (and
`default_3rd_person`, the quiet and loud ones, `default_ai`), looked up by name at map start
(`CScr_GetPlayerFootstepTables`). Every stock zombies map links its own copies (zm_nuked, zm_transit); a
usermap has no other zone to find them in, so on zombie_coast (through v164) walking made no sound on any
surface -- only jumps and landings, which the client script plays (`_footsteps.csc`).

A table is 32 surfaces x 7 movements of sound alias name hashes, so the stock tables name the stock
`fly_step_*` aliases, which the map's bank carries. They are dumped once from a stock zone by codport's
Unlinker (`footsteptable/<name>`, 896 bytes each) and linked into the map.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

DONOR_ZONE = "zm_nuked"
TABLES = ("default_1st_person", "default_1st_person_quiet", "default_3rd_person", "default_3rd_person_quiet",
          "default_3rd_person_loud", "default_ai")
TABLE_BYTES = 32 * 7 * 4
VERSION = 1
MARKER = "codport_footsteps.json"


def ensure_footstep_tables(unlinker: Path | None, runner: Any, game_root: Path | None, cache_root: Path) -> Path | None:
    """The cached folder holding the stock tables (`<name>` files), dumped on first use; None if it cannot be."""
    folder = Path(cache_root) / "donors" / f"{DONOR_ZONE}_footsteps"
    if _complete(folder):
        return folder / "footsteptable"
    if unlinker is None or not Path(unlinker).is_file() or game_root is None:
        return None
    source = Path(game_root) / "zone" / "all" / f"{DONOR_ZONE}.ff"
    if not source.is_file():
        return None
    staging = folder.with_name(folder.name + ".partial")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    runner.run([unlinker, "--include-assets", "footsteptable", "-o", staging, source], timeout=1800,
               label=f"footsteps_{DONOR_ZONE}")
    (staging / MARKER).write_text(json.dumps({"version": VERSION, "zone": DONOR_ZONE}), encoding="utf-8")
    if not _complete(staging):
        return None
    if folder.exists():
        shutil.rmtree(folder)
    staging.rename(folder)
    return folder / "footsteptable"


def _complete(folder: Path) -> bool:
    try:
        ok = json.loads((folder / MARKER).read_text(encoding="utf-8")).get("version") == VERSION
    except (OSError, ValueError):
        return False
    return ok and all((folder / "footsteptable" / t).is_file()
                      and (folder / "footsteptable" / t).stat().st_size == TABLE_BYTES for t in TABLES)


def stage_footstep_tables(tables: Path, zone_raw: Path) -> list[str]:
    """Copy the tables into `zone_raw/footsteptable`; the names staged."""
    out = Path(zone_raw) / "footsteptable"
    out.mkdir(parents=True, exist_ok=True)
    staged = []
    for name in TABLES:
        src = Path(tables) / name
        if src.is_file() and src.stat().st_size == TABLE_BYTES:
            shutil.copyfile(src, out / name)
            staged.append(name)
    return staged
