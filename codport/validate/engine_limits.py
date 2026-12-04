"""
Black Ops II's hard limits, checked on a built project before it is installed.

Each limit is either read out of the engine (the BO2 decompile) or measured in game and written up with its
failure: the Oreo porting notes (section 9, "Engine limits (measured)") and codport's own crashes. A limit
the engine enforces by refusing to load is blocking; one only measured, or only approached, is a warning.

    image name       52 characters   Image_LoadFromFile: Com_sprintf("images/%s.iwi") into 64 bytes; longer
                                     is "filename too long" and the image never loads (draws black/default)
    model joints     128             DObj parts; the Radz at 130/131 joints crashed on spawn (stock max 122)
    smodel surface   (16,384 verts)  the static-model cache faulted (0x12D9C75E) on ~4,096-vertex Infinite
                                    Warfare props; Black Ops ones of 9,380 draw fine, so this only warns far past
    volumes          ~1,024          info_volume entities: LUI error on load at 1,107 (a map's other
                                     entities are not the limit: zombie_coast loads with 4,014)
    registered fx    451             "G_FindConfigstringIndex: Trying to load too many fxs, max is 451!"
    spawn points     script_int "1"  on initial_spawn_points: side selection drops them all, player at 0,0,0
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from codport.formats.iwi import IMAGE_NAME_LIMIT

MODEL_JOINT_LIMIT = 128
#: The Oreo notes measured a fault at ~4,096 on Infinite Warfare props; zombie_coast places Black Ops props with
#: 9,380-vertex surfaces (p_zom_lighthouse_stairs_mod_b) without harm, so only far past that is flagged.
SMODEL_SURFACE_VERTEX_LIMIT = 16384
MAP_ENTITY_LIMIT = 1024
FX_LIMIT = 451
#: The fx a zombies or multiplayer game already registers before a map's own (measured on stock maps,
#: rounded up): what a map's own loads have to fit beside.
FX_STOCK_ESTIMATE = 160


def _zone_assets(zone_text: str, kind: str) -> list[str]:
    """Names the zone ships of `kind` (references, `kind,,name`, are another zone's and skipped)."""
    names = []
    for line in zone_text.splitlines():
        line = line.split("//", 1)[0].strip()
        if line.startswith(f"{kind},") and not line.startswith(f"{kind},,"):
            names.append(line.split(",", 1)[1].strip())
    return names


def check_image_names(zone_text: str, zone_raw: Path) -> dict[str, Any]:
    """Every image the zone ships, and every image a shipped material binds, short enough to open."""
    long_images = sorted({n for n in _zone_assets(zone_text, "image") if len(n) > IMAGE_NAME_LIMIT})
    bound: set[str] = set()
    materials = Path(zone_raw) / "materials"
    for name in _zone_assets(zone_text, "material"):
        path = materials / f"{name}.json"
        try:
            spec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for texture in spec.get("textures") or []:
            image = str(texture.get("image") or "")
            if len(image) > IMAGE_NAME_LIMIT:
                bound.add(image)
    return {"ok": not long_images and not bound, "limit": IMAGE_NAME_LIMIT,
            "long_images": long_images, "long_bound": sorted(bound)}


def _model_files(zone_text: str, zone_raw: Path) -> dict[str, list[Path]]:
    out: dict[str, list[Path]] = {}
    for name in _zone_assets(zone_text, "xmodel"):
        path = Path(zone_raw) / "xmodel" / f"{name}.json"
        try:
            spec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        files = [Path(zone_raw) / lod["file"] for lod in spec.get("lods") or [] if lod.get("file")]
        out[name] = [f for f in files if f.is_file()]
    return out


def check_model_joints(zone_text: str, zone_raw: Path) -> dict[str, Any]:
    """No shipped model skinned to more joints than a DObj holds."""
    from codport.formats.glb import skin_joint_count

    over: dict[str, int] = {}
    for name, files in _model_files(zone_text, zone_raw).items():
        for f in files[:1]:
            try:
                joints = skin_joint_count(f)
            except (OSError, ValueError, KeyError):
                continue
            if joints > MODEL_JOINT_LIMIT:
                over[name] = joints
    return {"ok": not over, "limit": MODEL_JOINT_LIMIT, "over": over}


def check_static_model_surfaces(zone_text: str, zone_raw: Path, placed: set[str] | None = None) -> dict[str, Any]:
    """
    Surfaces of models the world places as static models over what the static-model cache holds. A warning:
    measured, not read. Only placed models count (`placed`; none known, none checked): characters and guns are
    drawn another way, and zombie_coast carries 62 such models without harm.
    """
    if not placed:
        return {"ok": True, "limit": SMODEL_SURFACE_VERTEX_LIMIT, "over": {}, "over_count": 0, "checked": 0}
    from codport.formats.glb import read_glb_stats

    over: dict[str, int] = {}
    for name, files in _model_files(zone_text, zone_raw).items():
        if placed is not None and name not in placed:
            continue
        for f in files[:1]:
            stats = read_glb_stats(f)
            biggest = max((p.vertex_count for p in stats.primitives), default=0)
            if biggest > SMODEL_SURFACE_VERTEX_LIMIT:
                over[name] = biggest
    return {"ok": not over, "limit": SMODEL_SURFACE_VERTEX_LIMIT, "over": dict(sorted(over.items())[:50]),
            "over_count": len(over)}


def _entity_blocks(text: str) -> list[dict[str, str]]:
    blocks = []
    for body in re.findall(r"\{([^{}]*)\}", text):
        blocks.append(dict(re.findall(r'"([^"]+)"\s+"([^"]*)"', body)))
    return blocks


def check_map_entities(entity_text: str) -> dict[str, Any]:
    """Volume count against the load cap, and the spawn-point trap."""
    blocks = _entity_blocks(entity_text)
    volumes = sum(1 for b in blocks if b.get("classname") == "info_volume")
    trapped = [b.get("origin", "?") for b in blocks
               if b.get("targetname") == "initial_spawn_points" and b.get("script_int") == "1"]
    return {"ok": volumes <= MAP_ENTITY_LIMIT and not trapped, "count": len(blocks), "volumes": volumes,
            "limit": MAP_ENTITY_LIMIT, "trapped_spawns": trapped[:20], "trapped_count": len(trapped)}


LOADFX = re.compile(r"\bloadfx\s*\(\s*\"([^\"]+)\"", re.IGNORECASE)


def check_script_fx(scripts: Path) -> dict[str, Any]:
    """Distinct effects the map's scripts load, against what a game can register beside the stock ones."""
    names: set[str] = set()
    for path in Path(scripts).rglob("*") if Path(scripts).is_dir() else []:
        if path.suffix.lower() in (".gsc", ".csc"):
            try:
                names.update(LOADFX.findall(path.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
    budget = FX_LIMIT - FX_STOCK_ESTIMATE
    return {"ok": len(names) <= budget, "count": len(names), "budget": budget, "limit": FX_LIMIT}


#: Suffixes of images codport derives from a source image, and what each derives from.
DERIVED_SUFFIXES = ("_bo1metal_", "_bo1m_", "_cpgloss", "_bo1src")


#: A visible pixel darker than this (0-255 mean of RGB) draws as black.
BLACK_PIXEL = 12
#: How many more black pixels, in percentage points, a derived map may have than its source.
BLACK_SHARE_MARGIN = 2.0


def _mean_rgb(path: Path) -> tuple[float, float, float] | None:
    """Mean RGB, mean alpha, and the percentage of visible pixels that are black."""
    from codport.formats.iwi_image import read_iwi_image

    try:
        image = read_iwi_image(path)
    except (OSError, ValueError):
        return None
    if image is None:
        return None
    import numpy as np

    small = np.asarray(image.resize((128, 128))).astype(np.float32)
    lum = small[..., :3].mean(-1)
    visible = small[..., 3] > 32
    share = float((lum[visible] < BLACK_PIXEL).mean() * 100) if visible.any() else 0.0
    # Pixels a half-strength bake may take under BLACK_PIXEL: bare metal keeps half its colour (metal_spec.
    # METAL_DIFFUSE), so a dark pixel staying dark is not a black patch.
    dim = float((lum[visible] < BLACK_PIXEL * 2).mean() * 100) if visible.any() else 0.0
    return float(small[..., :3].mean()), float(small[..., 3].mean()), share, dim


def check_black_textures(zone_text: str, zone_raw: Path) -> dict[str, Any]:
    """
    Colour maps that draw black: a derived colour map far darker than the source it came from (the metal
    bake read a greyed copy and turned the MP5K's detail black, v135), and any shipped colour map that is
    essentially black while opaque. Only what materials bind as colour is read.
    """
    images = Path(zone_raw) / "images"
    materials = Path(zone_raw) / "materials"
    colour_maps: set[str] = set()
    for name in _zone_assets(zone_text, "material"):
        try:
            spec = json.loads((materials / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for texture in spec.get("textures") or []:
            slot = str(texture.get("name") or "").lower()
            image = str(texture.get("image") or "")
            if image and not image.startswith("$") and ("color" in slot or "diffuse" in slot):
                colour_maps.add(image)
    darker, black = [], []
    for image in sorted(colour_maps):
        stats = _mean_rgb(images / f"{image}.iwi")
        if stats is None:
            continue
        mean, alpha, share = stats[:3]
        source = next((image.split(s)[0] for s in DERIVED_SUFFIXES if s in image), None)
        if source:
            source_stats = _mean_rgb(images / f"{source}.iwi")
            # Whole map far darker (v135: 5 against 49), or black patches the source does not have (v136: the
            # MP5K's bare metal, 4.1% of it black against its source's 0.2%, the average still fine).
            if source_stats and source_stats[0] > 20 and mean < source_stats[0] * 0.2:
                darker.append(f"{image} ({mean:.0f} against {source}'s {source_stats[0]:.0f})")
            elif source_stats and share > source_stats[3] + BLACK_SHARE_MARGIN:
                darker.append(f"{image} ({share:.1f}% black against {source}'s {source_stats[3]:.1f}% dark)")
        if mean < 3 and alpha > 128:
            black.append(image)
    return {"ok": not darker, "checked": len(colour_maps), "darker_than_source": darker[:30],
            "darker_count": len(darker), "black": black[:30], "black_count": len(black)}


def audit_engine_limits(zone_text: str, zone_raw: Path, entity_text: str = "", scripts: Path | None = None,
                        placed_models: set[str] | None = None) -> dict[str, Any]:
    """All the limit checks, with the blocking and warning lines a report prints."""
    report: dict[str, Any] = {"blocking": [], "warnings": []}
    names = report["image_names"] = check_image_names(zone_text, zone_raw)
    if not names["ok"]:
        long_ones = names["long_images"] + [n for n in names["long_bound"] if n not in names["long_images"]]
        report["blocking"].append(
            f"{len(long_ones)} images have names over {IMAGE_NAME_LIMIT} characters, which Black Ops II cannot open "
            f"(\"images/<name>.iwi\" in 64 bytes); they draw black or default: {', '.join(long_ones[:4])}")
    joints = report["model_joints"] = check_model_joints(zone_text, zone_raw)
    if not joints["ok"]:
        report["blocking"].append(
            f"{len(joints['over'])} models are skinned to more than {MODEL_JOINT_LIMIT} joints and crash when "
            f"spawned: " + ", ".join(f"{k} ({v})" for k, v in list(joints["over"].items())[:4]))
    dark = report["black_textures"] = check_black_textures(zone_text, zone_raw)
    if dark["darker_count"]:
        report["blocking"].append(
            f"{dark['darker_count']} colour maps codport derived are far darker than their source and draw black: "
            + ", ".join(dark["darker_than_source"][:3]))
    if dark["black_count"]:
        report["warnings"].append(
            f"{dark['black_count']} opaque colour maps are essentially black: " + ", ".join(dark["black"][:4]))
    surfaces = report["static_model_surfaces"] = check_static_model_surfaces(zone_text, zone_raw, placed_models)
    if not surfaces["ok"]:
        report["warnings"].append(
            f"{surfaces['over_count']} models have a surface over {SMODEL_SURFACE_VERTEX_LIMIT} vertices; placed as "
            "static models they can fault the static-model cache when they come into view")
    if entity_text:
        entities = report["map_entities"] = check_map_entities(entity_text)
        if entities["volumes"] > MAP_ENTITY_LIMIT:
            report["warnings"].append(f"{entities['volumes']} info_volume entities, past the ~{MAP_ENTITY_LIMIT} that load")
        if entities["trapped_count"]:
            report["warnings"].append(
                f"{entities['trapped_count']} initial_spawn_points carry script_int \"1\": side selection drops "
                "them and players spawn at the world origin")
    if scripts is not None:
        fx = report["script_fx"] = check_script_fx(scripts)
        if not fx["ok"]:
            report["warnings"].append(
                f"the map's scripts load {fx['count']} effects; beside the stock ones a game nears the "
                f"{FX_LIMIT}-effect limit (\"Trying to load too many fxs\")")
    return report
