"""
Black Ops' world water on Black Ops II's own copy of the same shader.

Black Ops draws open water with its `cod7water` technique sets (zombie_coast's sea:
`wc/zom_ocean_water_dynamic`, `wc_cod7water_cp_vg_co`, 83 world surfaces). No Black Ops II world
shader has that name, so the behaviour matcher gave the sea a lit model shader with the skybox face
as its colour map, and the sea drew as a flat, lit plane.

Black Ops II kept the shader. Its stock maps carry `wpc_cod7water_<build>` world technique sets
(zm_tomb, mp_castaway, mp_la, mp_mirage, mp_raid, mp_studio, mp_takeoff, mp_hijacked, mp_meltdown,
mp_uplink), and they read their inputs by the same name hashes Black Ops' material stores
(R_HashString, identical in both games):

    27397098  waterHiNormalScroll          2815841958  waterControlVar1
    214290547 waterCustomReflectionProbeScale  2815841959  waterControlVar0
    323802060 waterNormalScrollSpeed       3178532486  waterColorN
    1855396200 waterLoNormalScroll         3178532494  waterColorF
    2251460126 waterNormalScale            3178532507  waterColorS
    3341333671 waterNormalPositionScale
    449481358 normalMap01   449481359 normalMap00   4185072168 customReflectionMap

`wpc_cod7water_5w0zwq7z` (mp_takeoff `wpc/water_pool_takeoff`) reads all of them but waterColorF --
including the custom reflection map, which Coast and takeoff both fill with a skybox face -- and
`wpc_cod7water_we876z2f` (zm_tomb and five others) the same without the reflection map. Only Black
Ops' vertex bob (`waterBobWeave...`) has no reader in any variant. So the source material's own
values and images are carried unchanged, by hash, onto the variant that reads them; the render
state, sort key, surface flags and camera region are stock takeoff's (both variants have the same
techniques). The technique set is embedded from the stock map that has it, like any map-local one.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from codport.bo2.schema import r_hash_string

#: The variant reading a custom reflection map, and the one without.
T6_WATER_REFLECTIVE = "wpc_cod7water_5w0zwq7z"
T6_WATER_PLAIN = "wpc_cod7water_we876z2f"

#: Black Ops II's names for the constants, by the hash both games use.
T6_WATER_CONSTANTS: dict[int, str] = {
    27397098: "waterHiNormalScroll",
    214290547: "waterCustomReflectionProbeScale",
    323802060: "waterNormalScrollSpeed",
    1855396200: "waterLoNormalScroll",
    2251460126: "waterNormalScale",
    2815841958: "waterControlVar1",
    2815841959: "waterControlVar0",
    3178532486: "waterColorN",
    3178532494: "waterColorF",
    3178532507: "waterColorS",
    3341333671: "waterNormalPositionScale",
}

#: Black Ops II's texture slots, by hash: (slot name, semantic).
T6_WATER_TEXTURES: dict[int, tuple[str, str]] = {
    449481358: ("normalMap01", "normalMap"),
    449481359: ("normalMap00", "normalMap"),
    4185072168: ("customReflectionMap", "colorMap"),
}
REFLECTION_MAP = 4185072168
REFLECTION_SCALE = 214290547

#: What each variant samples and reads (its technique set's arguments).
VARIANT_INPUTS: dict[str, frozenset[int]] = {
    T6_WATER_REFLECTIVE: frozenset(set(T6_WATER_CONSTANTS) - {3178532494} | set(T6_WATER_TEXTURES)),
    T6_WATER_PLAIN: frozenset(set(T6_WATER_CONSTANTS) - {3178532494, REFLECTION_SCALE}
                              | {449481358, 449481359}),
}

#: Stock mp_takeoff `wpc/water_pool_takeoff`, the material Black Ops II draws this shader with.
STOCK_STATE: dict[str, Any] = {
    "cameraRegion": "litOpaque",
    "sortKey": 4,
    "stateFlags": 25,
    "contents": 32,
    "surfaceFlags": 21235744,
    "stateBitsEntry": [-1, -1, 0, -1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                       -1, -1, -1, -1, -1, -1, 1, -1, -1, 2],
    "stateBits": [
        {"alphaTest": "disabled", "blendOpAlpha": "disabled", "blendOpRgb": "disabled",
         "colorWriteAlpha": False, "colorWriteRgb": True, "cullFace": "back", "depthTest": "less_equal",
         "depthWrite": True, "dstBlendAlpha": "zero", "dstBlendRgb": "zero", "polygonOffset": "offset0",
         "polymodeLine": False, "srcBlendAlpha": "one", "srcBlendRgb": "one"},
        {"alphaTest": "disabled", "blendOpAlpha": "disabled", "blendOpRgb": "disabled",
         "colorWriteAlpha": False, "colorWriteRgb": True, "cullFace": "back", "depthTest": "less_equal",
         "depthWrite": False, "dstBlendAlpha": "zero", "dstBlendRgb": "zero", "polygonOffset": "offset2",
         "polymodeLine": True, "srcBlendAlpha": "one", "srcBlendRgb": "one"},
        {"alphaTest": "disabled", "blendOpAlpha": "disabled", "blendOpRgb": "add",
         "colorWriteAlpha": True, "colorWriteRgb": True, "cullFace": "back", "depthTest": "less_equal",
         "depthWrite": True, "dstBlendAlpha": "zero", "dstBlendRgb": "one", "polygonOffset": "offset1",
         "polymodeLine": False, "srcBlendAlpha": "one", "srcBlendRgb": "one"},
    ],
}

#: What a slot gets when the source's image cannot be shipped (engine built-ins).
FILLERS = {"normalMap": "$identitynormalmap", "colorMap": "$black"}


def r_hash(name: str, value: int = 0) -> int:
    """R_HashString: the name hash both games key material constants and textures by."""
    return r_hash_string(name, value)


def is_source_water(source_techset: str) -> bool:
    """A Black Ops `cod7water` world technique set (not the shoreline or flow variants)."""
    parts = (source_techset or "").lower().split("_")
    return len(parts) >= 2 and parts[1] == "cod7water"


def _source_inputs(data: dict[str, Any]) -> tuple[dict[int, list[float]], dict[int, dict[str, Any]]]:
    constants: dict[int, list[float]] = {}
    for c in data.get("constants") or []:
        key = c.get("nameHash")
        if key is None and c.get("name"):
            key = r_hash(str(c["name"]))
        if key is not None:
            constants[int(key)] = [float(v) for v in c.get("literal") or []]
    textures: dict[int, dict[str, Any]] = {}
    for t in data.get("textures") or []:
        key = t.get("nameHash")
        if key is None and t.get("name"):
            key = r_hash(str(t["name"]))
        if key is not None:
            textures[int(key)] = t
    return constants, textures


def water_material(source_path: str | Path, game_flags: list[str], resolvable: set[str],
                   atlas: tuple[int, int] = (1, 1)) -> tuple[str, dict[str, Any], list[str], list[str]] | None:
    """
    (technique set, material payload, images, notes) for a Black Ops water material, or None when
    its source cannot be read or it lacks an input every variant needs.
    """
    try:
        data = json.loads(Path(source_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    constants, textures = _source_inputs(data)
    have = set(constants) | set(textures)
    techset = T6_WATER_REFLECTIVE if {REFLECTION_MAP, REFLECTION_SCALE} <= have else T6_WATER_PLAIN
    needed = VARIANT_INPUTS[techset]
    notes: list[str] = []
    missing_constants = sorted(T6_WATER_CONSTANTS[h] for h in needed if h in T6_WATER_CONSTANTS and h not in constants)
    if missing_constants:
        return None

    # Ascending by hash, the order the renderer walks them in (codport.bo2.schema.material_entry_hash).
    payload_constants = [
        {"name": T6_WATER_CONSTANTS[h], "literal": (constants[h] + [0.0, 0.0, 0.0, 0.0])[:4]}
        for h in sorted(T6_WATER_CONSTANTS)
        if h in needed
    ]
    payload_textures: list[dict[str, Any]] = []
    images: list[str] = []
    for h in sorted(needed & set(T6_WATER_TEXTURES)):
        slot, semantic = T6_WATER_TEXTURES[h]
        source = textures.get(h) or {}
        image = str(source.get("image") or "")
        if not image or image not in resolvable:
            notes.append(f"{slot}: {image or 'no source image'} cannot be shipped; {FILLERS[semantic]} bound")
            image = FILLERS[semantic]
        elif image not in images:
            images.append(image)
        sampler = dict(source.get("samplerState") or {})
        payload_textures.append({
            "name": slot,
            "semantic": semantic,
            "image": image,
            "isMatureContent": False,
            "samplerState": {
                "clampU": bool(sampler.get("clampU", False)),
                "clampV": bool(sampler.get("clampV", False)),
                "clampW": bool(sampler.get("clampW", False)),
                "filter": sampler.get("filter") or "aniso2x",
                "mipMap": sampler.get("mipMap") or "linear",
            },
        })
    if 2303793277 in constants:
        notes.append("Black Ops' vertex bob (waterBobWeave) has no reader in Black Ops II's water shaders")

    payload = {
        "techniqueSet": techset,
        "constants": payload_constants,
        "textures": payload_textures,
        "gameFlags": list(game_flags),
        "textureAtlas": {"rows": atlas[0], "columns": atlas[1]},
        **{k: (json.loads(json.dumps(v)) if isinstance(v, (list, dict)) else v) for k, v in STOCK_STATE.items()},
    }
    return techset, payload, images, notes
