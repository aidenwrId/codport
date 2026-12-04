"""
Black Ops' creeping frost screen, as a full-screen overlay Black Ops II can draw.

Call of the Dead freezes a player who stays in the sea: the client script eases a frost filter in
over 30 seconds and back out after leaving (`clientscripts\\_filter` frost: `generic_filter_frost`,
technique `sw4_2d_frost`, image `frost_test`). Black Ops II has no frost filter shader in any
zone (surveyed 2026-09-25: common, code, every zombies map and mp_frostbite) and its `_filter`
has no frost functions, so the port dropped the calls and the effect with them.

The shader itself is small (Black Ops' `pimp_shader_sw4_2d_frost_2474efee`, read with D3DDisassemble):

    m   = saturate(5 * (2 * opacity + A - 1)) ^ 4        A = the frost image's alpha
    out = lerp(scene_warped, frost.rgb, A * m)           the scene is refracted by <= 1.5% of the screen

so the frost grows in from the image's dense edges as `opacity` rises. That coverage is baked from
the map's own image at `STAGES` opacities, each an image and a HUD material, and the water script
shows the stage its opacity has reached on a full-screen hud element (`codport/gsc/map_patches.py`),
with the client script's own timing. What is not reproduced is the refraction.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

#: The source's frost image and the opacities its coverage is baked at. Past 0.6 the coverage is
#: the image's own alpha everywhere (5 * (1.2 + A - 1) >= 1 for any A >= 0), so 0.6 is the last.
FROST_IMAGE = "frost_test"
STAGES: tuple[float, ...] = (0.075, 0.15, 0.225, 0.3, 0.375, 0.45, 0.525, 0.6)
STAGE_STEP = 0.075


def stage_name(index: int) -> str:
    return f"codport_frost_{index + 1:02d}"


def frost_coverage(rgba: np.ndarray, opacity: float) -> np.ndarray:
    """The frost as the shader blends it at `opacity`: its colour, and A * m as alpha."""
    alpha = rgba[..., 3].astype(np.float64) / 255.0
    m = np.clip(5.0 * (2.0 * min(opacity, 1.0) + alpha - 1.0), 0.0, 1.0) ** 4
    out = rgba.copy()
    out[..., 3] = np.clip(np.round(alpha * m * 255.0), 0, 255).astype(np.uint8)
    return out


def hud_material(image: str) -> dict[str, Any]:
    """A full-screen HUD material: alpha-blended, clamped, no mips (the port's own HUD icons' shape)."""
    return {
        "$schema": "http://openassettools.dev/schema/material.v1.json",
        "_game": "t6", "_type": "material", "_version": 1,
        "cameraRegion": "none", "constants": [], "contents": 1, "gameFlags": [],
        "layeredSurfaceTypes": 536870912, "sortKey": 4, "stateFlags": 0, "surfaceFlags": 0,
        "surfaceTypeBits": 0, "textureAtlas": {"columns": 1, "rows": 1},
        "techniqueSet": HUD_TECHSET,
        "stateBits": [{
            "alphaTest": "disabled", "blendOpAlpha": "add", "blendOpRgb": "add", "colorWriteAlpha": True,
            "colorWriteRgb": True, "cullFace": "back", "depthTest": "disabled", "depthWrite": False,
            "dstBlendAlpha": "one", "dstBlendRgb": "invsrcalpha", "polygonOffset": "offset0",
            "polymodeLine": False, "srcBlendAlpha": "invdestalpha", "srcBlendRgb": "srcalpha",
        }],
        "stateBitsEntry": [-1, -1, 0] + [-1] * 33,
        "textures": [{
            "image": image, "isMatureContent": False, "name": "colorMap",
            "samplerState": {"clampU": True, "clampV": True, "clampW": True, "filter": "linear", "mipMap": "disabled"},
            "semantic": "2D",
        }],
    }


#: The stock technique set Black Ops II's own 2D HUD materials use (the port's HUD icons link to it).
HUD_TECHSET = "trivial_9z33feqw"


@dataclass
class FrostPlan:
    source: Path
    stages: list[str]


def plan_frost(extracted: Path) -> FrostPlan | None:
    """The overlay to build, when the source's client scripts ease the frost filter and its image came out."""
    extracted = Path(extracted)
    scripts = list((extracted / "clientscripts").rglob("*.csc")) if (extracted / "clientscripts").is_dir() else []
    uses = any("enable_filter_frost" in p.read_text(encoding="utf-8", errors="replace") for p in scripts
               if not p.name.startswith("_filter"))
    source = next((p for p in (extracted / "images").glob(f"{FROST_IMAGE}.*") if p.suffix.lower() in (".dds", ".png")), None) \
        if (extracted / "images").is_dir() else None
    if not uses or source is None:
        return None
    return FrostPlan(source=source, stages=[stage_name(i) for i in range(len(STAGES))])


def build_frost_overlay(plan: FrostPlan, zone_raw: Path) -> list[str]:
    """Write every stage's image and HUD material into the zone; the material names."""
    from PIL import Image

    from codport.convert.bo1_grade import lut_iwi

    with Image.open(plan.source) as img:
        rgba = np.asarray(img.convert("RGBA")).copy()
    (Path(zone_raw) / "images").mkdir(parents=True, exist_ok=True)
    (Path(zone_raw) / "materials").mkdir(parents=True, exist_ok=True)
    for name, opacity in zip(plan.stages, STAGES):
        (Path(zone_raw) / "images" / f"{name}.iwi").write_bytes(lut_iwi(frost_coverage(rgba, opacity)))
        (Path(zone_raw) / "materials" / f"{name}.json").write_text(json.dumps(hud_material(name), indent=4),
                                                                   encoding="utf-8")
    return list(plan.stages)
