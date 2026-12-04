"""
Thermal looks for the map's characters, for its infrared scopes.

Black Ops draws its IR scope's view with every zombie glowing white over a dark blue world; it has no
weapon flag for it, its IR scopes are the ones whose ADS overlay is a `*_ir` overlay (the upgraded
Scavenger's `scope_overlay_nsp3a_ir`). Black Ops II draws the same view for a weapon with `infrared`
set, and in it a model glows only through its materials' `thermalMaterial`: a material on the stock
thermal set (`mc_sw4_3d_thermal_*`) reading a heat map through a gradient. Stock zombies carry one
(zm_nuked's `mtl_c_zom_zombie1_body01_thrm`); Black Ops' have none, and with the scope blue the zombies
did not glow (zombie_coast v147).

Each character material gets a copy of the stock thermal material with its own colour map as the heat
map -- the shape and the shading of the character, hot where it is light -- and its normal map.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

#: The stock thermal material the copies are made from (zm_nuked's zombie body).
TEMPLATE = "mc/mtl_c_zom_zombie1_body01_thrm"
#: Models that are characters: zombies, the boss, the players' bodies.
CHARACTER_PREFIXES = ("c_",)
SUFFIX = "_codport_thrm"
#: Where a material's heat comes from, best first, and its normal map.
HEAT_SLOTS = ("Heat_Map", "Thermal_Map", "colorMap", "Diffuse_MapSampler", "Diffuse_Map")
NORMAL_SLOTS = ("normalMap", "Normal_Map")


def is_infrared_scope(fields: dict[str, str]) -> bool:
    """A Black Ops IR scope: its ADS overlay is one of the `*_ir` scope overlays."""
    overlay = (fields.get("adsOverlayShader") or "").strip().lower()
    return bool(overlay) and overlay.endswith("_ir")


@dataclass
class ThermalResult:
    written: list[str] = field(default_factory=list)
    linked: list[str] = field(default_factory=list)
    reason: str = ""


def _glb_materials(path: Path) -> list[str]:
    data = path.read_bytes()
    if data[:4] != b"glTF":
        return []
    length = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20:20 + length])
    return [m.get("name", "") for m in doc.get("materials", []) if m.get("name")]


def character_materials(zone_raw: Path, prefixes: Iterable[str] = CHARACTER_PREFIXES) -> list[str]:
    """Every material a character model in the project draws with."""
    zone_raw = Path(zone_raw)
    prefixes = tuple(prefixes)
    names: set[str] = set()
    for spec in sorted((zone_raw / "xmodel").glob("*.json")):
        if not spec.stem.lower().startswith(prefixes):
            continue
        try:
            lods = json.loads(spec.read_text(encoding="utf-8")).get("lods") or []
        except (OSError, ValueError):
            continue
        for lod in lods:
            glb = zone_raw / str(lod.get("file", ""))
            if glb.is_file():
                names.update(_glb_materials(glb))
    return sorted(names)


def thermal_material(template: dict[str, Any], source: dict[str, Any]) -> dict[str, Any] | None:
    """The template with `source`'s colour map as the heat map and its normal map; None without a colour."""
    images = {t.get("name"): t.get("image") for t in source.get("textures", [])}
    # Black Ops' own heat map where the material has one (its Shader Workshop `Heat_Map`), else the colour:
    # character materials name it as their Shader Workshop sets do (`Diffuse_MapSampler`).
    heat = next((images[k] for k in HEAT_SLOTS if images.get(k)), None)
    if not heat:
        return None
    normal = next((images[k] for k in NORMAL_SLOTS if images.get(k)), None)
    out = json.loads(json.dumps(template))
    out.pop("thermalMaterial", None)
    for texture in out.get("textures", []):
        if texture.get("name") == "Thermal_Map":
            texture["image"] = heat
        elif texture.get("name") == "Normal_Map" and normal:
            texture["image"] = normal
    return out


def write_thermal_materials(zone_raw: Path, donors: Iterable[Path]) -> ThermalResult:
    """Give every character material in `zone_raw` a thermal material, from the first donor with the template."""
    zone_raw = Path(zone_raw)
    template = None
    for donor in donors:
        path = Path(donor) / "materials" / f"{TEMPLATE}.json"
        if path.is_file():
            template = json.loads(path.read_text(encoding="utf-8"))
            break
    if template is None:
        return ThermalResult(reason=f"no donor has the stock thermal material {TEMPLATE}")
    result = ThermalResult()
    for name in character_materials(zone_raw):
        path = zone_raw / "materials" / f"{name}.json"
        try:
            source = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if source.get("thermalMaterial"):
            continue
        thermal = thermal_material(template, source)
        if thermal is None:
            continue
        thermal_name = name + SUFFIX
        target = zone_raw / "materials" / f"{thermal_name}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(thermal, indent=2), encoding="utf-8")
        source["thermalMaterial"] = thermal_name
        path.write_text(json.dumps(source, indent=2), encoding="utf-8")
        result.written.append(thermal_name)
        result.linked.append(name)
    return result


#: What Black Ops II's IR view draws with that no zombies zone a map loads carries: the thermal
#: post-process (`bloom_apply_thermal`, code_post_gfx_mp) and the `infrared` vision set (common_mp).
#: Without them the scoped view drew the default material's checkerboard (zombie_coast v151).
THERMAL_POST_MATERIAL = "bloom_apply_thermal"
THERMAL_VISION = "vision/infrared.vision"
THERMAL_DONOR_VERSION = 1
_THERMAL_ZONES = (("code_post_gfx_mp", "material,techniqueset,image"), ("common_mp", "rawfile"))


def ensure_thermal_donor(unlinker: Path | None, runner: Any, game_root: Path | None, cache_root: Path) -> Path | None:
    """A dump of the stock thermal post-process and infrared vision, built once and cached; None if it cannot be."""
    folder = Path(cache_root) / "donors" / "mp_thermal"
    marker = folder / ".codport_donor.json"
    try:
        if json.loads(marker.read_text(encoding="utf-8")).get("version") == THERMAL_DONOR_VERSION:
            return folder
    except (OSError, ValueError):
        pass
    if unlinker is None or not Path(unlinker).is_file() or game_root is None:
        return None
    staging = folder.with_name(folder.name + ".partial")
    if staging.exists():
        import shutil

        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    for zone, types in _THERMAL_ZONES:
        source = Path(game_root) / "zone" / "all" / f"{zone}.ff"
        if not source.is_file():
            return None
        runner.run([unlinker, "--include-assets", types, "--image-format", "IWI", "-o", staging, source],
                   timeout=3600, label=f"thermal_donor_{zone}")
    if not (staging / "materials" / f"{THERMAL_POST_MATERIAL}.json").is_file() or not (staging / THERMAL_VISION).is_file():
        return None
    marker = staging / ".codport_donor.json"
    marker.write_text(json.dumps({"version": THERMAL_DONOR_VERSION}), encoding="utf-8")
    if folder.exists():
        import shutil

        shutil.rmtree(folder)
    staging.rename(folder)
    return folder
