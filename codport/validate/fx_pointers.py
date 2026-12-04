"""
Effect packages checked for what Black Ops II reads through a pointer without testing it: an element that
draws through a pointer the package leaves null crashes the game when the effect plays, not when it loads.

Nuketown (World at War, 2026-10-05) crashed in game at t6zm 0x817042 reading a trail element's FxTrailDef,
which no World at War dump carries.
"""

from __future__ import annotations

import json
from pathlib import Path

#: Black Ops II element types (T6 FxElemType).
TRAIL = 5
MATERIAL_TYPES = frozenset((0, 1, 2, 3, 4, 5, 6))
MODEL = 7
RUNNER = 12
SOUND = 10
DECAL = 11


def check_package(manifest_path: Path) -> list[str]:
    """Each element of one fxpkg `effect.json` the game would read through a null pointer."""
    data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    name = data.get("name") or Path(manifest_path).parent.name
    problems: list[str] = []
    for element in data.get("elements") or []:
        index, kind = element.get("index"), element.get("elemType")
        visuals = element.get("visuals") or {}
        count = int(element.get("visualCount") or 0)
        if kind == TRAIL:
            trail = element.get("trail") or {}
            if not (trail.get("vertCount") and trail.get("indCount")):
                problems.append(f"{name}[{index}]: trail element without a trail")
        if count and kind in MATERIAL_TYPES | {MODEL, RUNNER, SOUND}:
            names = visuals.get("names") or []
            if len(names) < count or not all(names[:count]):
                problems.append(f"{name}[{index}]: {count} visuals but a missing {visuals.get('kind', 'visual')}")
        if count and kind == DECAL:
            marks = visuals.get("marks") or []
            if len(marks) < count or not all(any(pair) for pair in marks[:count]):
                problems.append(f"{name}[{index}]: decal without its materials")
        for key in ("velSamples", "visSamples"):
            section = element.get(key) or {}
            if section.get("count") and "offset" not in section:
                problems.append(f"{name}[{index}]: {key} counted but not stored")
    return problems


def check_folder(root: Path) -> list[str]:
    """Every package under `root/fxpkg`."""
    out: list[str] = []
    for manifest in sorted((Path(root) / "fxpkg").glob("*/effect.json")):
        try:
            out += check_package(manifest)
        except (OSError, ValueError) as exc:
            out.append(f"{manifest.parent.name}: unreadable ({exc})")
    return out
