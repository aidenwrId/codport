"""
World at War technique sets in Black Ops' technique numbering.

The Black Ops shader port (codport.convert.shader_port, codport.shaders.lit) indexes a source technique
set by Black Ops' 130 technique slots. World at War has 59 (read from its MaterialTechniqueType), all but
five named exactly as Black Ops names them, so a World at War set is renumbered by name once at
extraction and the port reads it unchanged. `build float z` is Black Ops' `build floatz`; the wireframe
and shadow-cookie techniques have no Black Ops slot and no port uses them.
"""

from __future__ import annotations

import json
from pathlib import Path

#: World at War's techniques, in order (T4 MaterialTechniqueType).
T4_TECHNIQUES: tuple[str, ...] = (
    "depth prepass",
    "build float z",
    "build shadowmap depth",
    "build shadowmap color",
    "unlit",
    "emissive",
    "emissive shadow",
    "emissive reflected",
    "lit",
    "lit fade",
    "lit sun",
    "lit sun fade",
    "lit sun shadow",
    "lit sun shadow fade",
    "lit spot",
    "lit spot fade",
    "lit spot shadow",
    "lit spot shadow fade",
    "lit omni",
    "lit omni fade",
    "lit omni shadow",
    "lit omni shadow fade",
    "lit charred",
    "lit fade charred",
    "lit sun charred",
    "lit sun fade charred",
    "lit sun shadow charred",
    "lit sun shadow fade charred",
    "lit spot charred",
    "lit spot fade charred",
    "lit spot shadow charred",
    "lit spot shadow fade charred",
    "lit omni charred",
    "lit omni fade charred",
    "lit omni shadow charred",
    "lit omni shadow fade charred",
    "lit instanced",
    "lit instanced sun",
    "lit instanced sun shadow",
    "lit instanced spot",
    "lit instanced spot shadow",
    "lit instanced omni",
    "lit instanced omni shadow",
    "light spot",
    "light omni",
    "light spot shadow",
    "light spot charred",
    "light omni charred",
    "light spot shadow charred",
    "fakelight normal",
    "fakelight view",
    "sunlight preview",
    "case texture",
    "wireframe solid",
    "wireframe shaded",
    "shadowcookie caster",
    "shadowcookie receiver",
    "debug bumpmap",
    "debug bumpmap instanced",
)

_RENAMED = {"build float z": "build floatz"}


def renumber(techset: dict) -> dict:
    """A World at War technique set (`"game": "t4"`) laid out in Black Ops' slots; others unchanged."""
    if techset.get("game") != "t4":
        return techset
    from codport.shaders.lit import t5_techniques

    t5 = t5_techniques()
    out = [dict() for _ in t5]
    for index, technique in enumerate(techset.get("techniques") or []):
        if index >= len(T4_TECHNIQUES) or not technique:
            continue
        name = _RENAMED.get(T4_TECHNIQUES[index], T4_TECHNIQUES[index])
        if name in t5:
            out[t5.index(name)] = technique
    return {**techset, "game": "t4 in t5 slots", "techniques": out}


def renumber_folder(folder: Path) -> int:
    """Renumber every World at War technique set written into `folder`; returns how many."""
    count = 0
    for path in sorted(Path(folder).glob("*.json")) if Path(folder).is_dir() else []:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("game") == "t4":
            path.write_text(json.dumps(renumber(data), indent=2), encoding="utf-8")
            count += 1
    return count
