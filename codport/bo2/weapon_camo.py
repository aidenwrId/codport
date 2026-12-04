"""
Pack-a-Punch camo for a source game's own weapons in Black Ops II.

Black Ops II draws the Pack-a-Punch look through the weapon's `camo` asset: `_zm_weapons::
get_pack_a_punch_weapon_options()` gives an upgraded weapon camo index 39, and the camo asset maps it
to group 3 of its `camoMaterials`, whose overrides swap the gun's own materials for
`mc/mtl_weapon_camo_zombies` (all 39 camo assets in stock zm_nuked: four groups, the zombies camo in
group 3). A Black Ops weapon carries no camo asset, so Pack-a-Punch changed nothing on it
(zombie_coast v79: "make sure the pack a punch camo works").

So each carried gun gets `camo_codport_<gun>`, modelled on stock `camo_m14` (a gun with only the
zombies camo), overriding the materials named after the gun on its view and world models -- its
body -- and never a lens, sight, reticle or tag.
"""

from __future__ import annotations

import json
import re
import struct
from pathlib import Path
from typing import Iterable

#: The zombies Pack-a-Punch material every stock camo uses.
PAP_CAMO_MATERIAL = "mc/mtl_weapon_camo_zombies"

#: Stock camo_m14's shader constants for the zombies camo (pattern scale, offset, gloss).
PAP_SHADER_CONSTS = [6.119999885559082, 5.920000076293945, 0.0, 0.4000000059604645, 0.0, 0.0, 0.0, 0.0]

#: Material names that are not the gun's body.
_NOT_BODY = re.compile(r"lens|reticle|red_dot|reddot|crosshair|glass|clan_tag|player_icon|_tr$|glow|sight_dot", re.I)

_MODEL = re.compile(r"^t5_weapon_(?P<gun>[a-z0-9]+(?:_[a-z0-9]+)*?)_(?:viewmodel|world|view)(?:_.*)?$", re.I)


#: Black Ops' other view and world model names: `viewmodel_zombie_raygun_up`, `viewmodel_usa_ray_gun`,
#: `weapon_usa_ray_gun`, `viewmodel_mp_mp40`. The Porter's X2 got no camo (v108) as none of them matched.
_OTHER_MODEL = re.compile(
    r"^(?:viewmodel|weapon)_(?:(?:zombie|usa|mp|zm|rus|ger|jap)_)?(?P<gun>[a-z0-9]+(?:_[a-z0-9]+)*?)(?:_up(?:graded)?)?$",
    re.I)
#: `t5_spectre_viewmodel`: t5_ without `weapon_`.
_T5_SHORT = re.compile(r"^t5_(?P<gun>[a-z0-9]+(?:_[a-z0-9]+)*?)_(?:viewmodel|world|view)(?:_.*)?$", re.I)


def gun_token(model: str) -> str | None:
    """`t5_weapon_l96a1_viewmodel` -> `l96a1`; `viewmodel_zombie_raygun_up` -> `raygun`."""
    for pattern in (_MODEL, _T5_SHORT, _OTHER_MODEL):
        m = pattern.match(model or "")
        if m:
            return m.group("gun").lower()
    return None


def glb_materials(path: Path) -> list[str]:
    """The material names in a binary glTF's JSON chunk."""
    try:
        blob = path.read_bytes()
        length = struct.unpack_from("<I", blob, 12)[0]
        doc = json.loads(blob[20:20 + length])
    except (OSError, ValueError, struct.error):
        return []
    return [m.get("name") or "" for m in doc.get("materials", [])]


def model_materials(zone_raw: Path, model: str) -> list[str]:
    """Every material of a converted model's first LOD."""
    try:
        spec = json.loads((zone_raw / "xmodel" / f"{model}.json").read_text(encoding="utf-8"))
        return glb_materials(zone_raw / spec["lods"][0]["file"])
    except (OSError, ValueError, KeyError, IndexError):
        return []


def _tokens(gun: str) -> list[str]:
    """The gun's own name, then as its materials may spell it: `cz75_dw_rh` -> `cz75`, `mp_crossbow` -> `crossbow`."""
    out = [gun]
    base = re.sub(r"(_dw)?_(rh|lh)$", "", gun)
    if base not in out:
        out.append(base)
    last = base.rsplit("_", 1)[-1]
    if len(last) >= 3 and last not in out:
        out.append(last)
    return out


#: Attachment bodies on a gun's own model -- scopes, sight housings and their mounts -- which the
#: Pack-a-Punch camo covers as well (v108: "make sure pap camo applies to all scopes"). Their glass,
#: reticles and crosshairs stay excluded by `_NOT_BODY`.
_ATTACHMENT_BODY = re.compile(r"scope|reflex|acog|aimpoint|elbit|kobra|cobra|optic|sight|mount|_rail", re.I)


def body_materials(materials: Iterable[str], gun: str) -> list[str]:
    """The materials named after the gun and its scopes' bodies, less lenses, sights and tags."""
    materials = list(materials)
    gun_named = _gun_named(materials, gun)
    if not gun_named:
        return []
    out = list(gun_named)
    for name in materials:
        leaf = name.rsplit("/", 1)[-1].lower()
        if _ATTACHMENT_BODY.search(leaf) and not _NOT_BODY.search(leaf) and "inside" not in leaf and name not in out:
            out.append(name)
    return out


def _gun_named(materials: list[str], gun: str) -> list[str]:
    for token in _tokens(gun):
        out: list[str] = []
        for name in materials:
            leaf = name.rsplit("/", 1)[-1].lower()
            # Spelled with or without underscores: the Ray Gun's model says `raygun`, its materials
            # `mtl_ray_gun`.
            found = token in leaf or token.replace("_", "") in leaf.replace("_", "")
            if found and not _NOT_BODY.search(leaf) and name not in out:
                out.append(name)
        if out:
            return out
    return []


#: The stock camo every generated one copies its shape from (its pattern sets and base images too,
#: so camo index 39 lands on the same group as on a stock gun).
TEMPLATE = "camo_m14"


def camo_asset(materials: list[str], template: dict | None = None) -> dict:
    """Stock camo_m14 with its zombies group overriding these materials."""
    zombies = {"materials": [{
        "materialOverrides": [{"baseMaterial": m, "camoMaterial": PAP_CAMO_MATERIAL} for m in materials],
        "shaderConsts": list(PAP_SHADER_CONSTS),
        "useColorMap": False, "useNormalMap": True, "useSpecularMap": False,
    }]}
    if template:
        out = json.loads(json.dumps(template))
        groups = out.get("camoMaterials") or []
        while len(groups) < 4:
            groups.append({"materials": []})
        groups[3] = zombies
        out["camoMaterials"] = groups
        return out
    empty = {"materials": [{"materialOverrides": [], "shaderConsts": [1.0, 1.0] + [0.0] * 6,
                            "useColorMap": False, "useNormalMap": True, "useSpecularMap": False}]}
    return {"_game": "t6", "_type": "weaponCamo", "_version": 1,
            "camoMaterials": [empty, empty, empty, zombies], "camoSets": []}


def load_template(donor: Path | None) -> dict | None:
    """Stock camo_m14 from the weapon donor's dump."""
    if donor is None:
        return None
    try:
        return json.loads((Path(donor) / "camo" / f"{TEMPLATE}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_camo(zone_raw: Path, gun: str, models: Iterable[str], template: dict | None = None) -> str | None:
    """Write `camo/camo_codport_<gun>.json` for these models; its name, or None if nothing to camo."""
    materials: list[str] = []
    for model in models:
        for name in body_materials(model_materials(zone_raw, model), gun):
            if name not in materials:
                materials.append(name)
    if not materials:
        return None
    name = f"camo_codport_{gun}"
    path = zone_raw / "camo" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(camo_asset(materials, template), indent=2), encoding="utf-8")
    return name
