"""
Every material's draw region has to have the technique Black Ops II draws that region with.

The world renders each camera region with one technique type: the lit regions with `lit` (slot 4),
the emissive regions with `emissive` (slot 3). A material whose `stateBitsEntry` marks that slot -1
claims its technique set has no such technique, and the renderer has nothing to draw it with.

mp_area51 v26, mp_nuked v27 and mp_kowloon v2 each had exactly one: an additive decal on
`wpc_unlitdecalblend_add_j26wq580` (broken glass, a truck decal, graffiti), placed in emissiveTrans
with only the unlit slot marked present. All three quit in game with no error the moment the world
drew. In v25 the same decals sat in litOpaque, equally without their slot, and the map loaded -- the
emissive range is what the engine does not survive. Stock unlit decal sets mark slots 2 and 3.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

#: Camera region -> the technique slot the world draws it with.
REQUIRED_TECHNIQUE: dict[str, int] = {
    "litOpaque": 4,
    "litTrans": 4,
    "litDecal": 4,
    "emissiveOpaque": 3,
    "emissiveTrans": 3,
}

TECHNIQUE_NAMES = {3: "emissive", 4: "lit"}


def check_material_regions(dump_root: Path) -> dict[str, Any]:
    """Materials in the dump whose camera region needs a technique their stateBitsEntry marks absent."""
    found: list[dict[str, Any]] = []
    materials = Path(dump_root) / "materials"
    checked = 0
    for path in sorted(materials.rglob("*.json")) if materials.is_dir() else []:
        try:
            material = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        region = material.get("cameraRegion")
        slot = REQUIRED_TECHNIQUE.get(region)
        if slot is None:
            continue
        checked += 1
        entry = material.get("stateBitsEntry") or []
        if len(entry) <= slot or entry[slot] == -1:
            found.append({
                "material": path.relative_to(materials).with_suffix("").as_posix(),
                "region": region,
                "missing": TECHNIQUE_NAMES.get(slot, str(slot)),
                "techniqueSet": material.get("techniqueSet"),
            })
    return {"checked": checked, "problems": found, "ok": not found}
