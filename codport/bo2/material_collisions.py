"""
Source effect materials that would take the place of Black Ops II's own.

A map's zone may hold only one asset of a name, and an asset it ships replaces the game's own of that
name for everything loaded with it. Black Ops and Black Ops II share many effect material names
(`gfx_fxt_gas_flash`, `gfx_fxt_smk_gen`, `gfx_fxt_spark_single` ...: 93 on zombie_coast), and the port's
Black Ops versions -- Black Ops' own textures on its own shaders -- went on drawing Black Ops II's
effects: the Pack-a-Punched Black Ops II guns' muzzle flash as a black square (v153).

So a source effect's material that a runtime zone also holds is given a name of its own, in the source
effects that draw with it; Black Ops II's effects keep theirs. Only effect materials (`gfx_*`) are
renamed: the ported world marks and HUD icons replace Black Ops II's on purpose.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

SUFFIX = "_bo1"
#: Black Ops II's FxElemType for a line (beams); see rename_colliding_effect_materials.
LINE_ELEMENT = 4
PREFIXES = ("gfx_",)


@dataclass
class CollisionResult:
    renamed: dict[str, str] = field(default_factory=dict)
    effects: list[str] = field(default_factory=list)
    kept_stock: set[str] = field(default_factory=set)
    """Names line elements keep, drawing with Black Ops II's own material."""


def _own_effects(zone_raw: Path, source_game: str) -> Iterable[Path]:
    for spec in sorted((Path(zone_raw) / "fxpkg").glob("*/effect.json")):
        try:
            data = json.loads(spec.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if str(data.get("sourceGame", "")).upper() == source_game.upper():
            yield spec


def rename_colliding_effect_materials(zone_raw: Path, stock: Iterable[str], source_game: str = "T5") -> CollisionResult:
    """
    Rename, in `zone_raw`, every source effect material whose name a runtime zone holds (`stock`): the
    material's JSON is written under the new name and the source effects drawing with it point there.
    """
    zone_raw = Path(zone_raw)
    stock = {s.lower() for s in stock}
    result = CollisionResult()
    for spec in _own_effects(zone_raw, source_game):
        data = json.loads(spec.read_text(encoding="utf-8"))
        changed = False
        for element in data.get("elements", []):
            visuals = element.get("visuals") or {}
            if visuals.get("kind") != "material":
                continue
            names = visuals.get("names") or []
            for i, raw in enumerate(names):
                comma = raw.startswith(",")
                name = raw.lstrip(",")
                if not name.lower().startswith(PREFIXES) or name.lower() not in stock:
                    continue
                source = zone_raw / "materials" / f"{name}.json"
                if not source.is_file() and name not in result.renamed:
                    continue
                new = result.renamed.get(name) or name + SUFFIX
                if name not in result.renamed:
                    # Moved, not copied: a Black Ops II effect built from a donor dump that names the
                    # material would otherwise find the project's Black Ops copy first under the old name.
                    target = zone_raw / "materials" / f"{new}.json"
                    source.replace(target)
                    result.renamed[name] = new
                if element.get("elemType") == LINE_ELEMENT:
                    # A line keeps Black Ops II's own material: Black Ops II builds a line's vertices its own way
                    # and its material is tuned to them (falloffParms.xy 0 where Black Ops' fades by distance).
                    # Black Ops' copy, on Black Ops' falloff shader, all but vanished on Black Ops II's lines --
                    # the lighthouse's search beam (2026-10-05 captures: a bright shaft in Black Ops, faint in
                    # the port). Black Ops' copy stays moved off the name.
                    names[i] = name
                    result.kept_stock.add(name)
                    changed = True
                    continue
                names[i] = ("," if comma else "") + new
                changed = True
        if changed:
            spec.write_text(json.dumps(data, indent=2), encoding="utf-8")
            result.effects.append(spec.parent.name)
    return result


def rename_colliding_images(zone_raw: Path, source_images: Iterable[str], stock_images: Iterable[str],
                            source_materials: Iterable[str]) -> dict[str, str]:
    """
    Rename the source's images that share a name with an image Black Ops II's own assets draw with.

    The project's zone_raw is searched before the donor dumps, so a Black Ops image of a stock image's
    name was what a Black Ops II material built from a donor got: the Pack-a-Punch flash's
    `gfx_fxt_gas_flash_blnd` blended Black Ops' `fxt_fire_gas_flash` -- a flash on black, made to be
    added -- and drew a black ring (v155). Only the source's own materials are pointed at the new name.
    """
    zone_raw = Path(zone_raw)
    source = {s.lower() for s in source_images}
    stock = {s.lower() for s in stock_images}
    own = {m.lower() for m in source_materials}
    renamed: dict[str, str] = {}
    for spec in sorted((zone_raw / "materials").rglob("*.json")):
        name = spec.relative_to(zone_raw / "materials").as_posix()[:-5]
        try:
            data = json.loads(spec.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        # The source's materials, the renamed ones, those the port draws from them (thermal copies, window
        # boards: `codport` in the name), and any on the port's own shaders: a Black Ops material standing
        # in under a Black Ops II name (`wc/gfx_impact_concrete03` is Black Ops' concrete02, mp_coast) is
        # Black Ops' all the same. Black Ops II's copied materials keep its images.
        ported = str(data.get("techniqueSet") or "").startswith("codport_")
        if (name.lower() not in own and not name.lower().endswith(SUFFIX) and "codport" not in name.lower()
                and not ported):
            continue
        changed = False
        for texture in data.get("textures") or []:
            image = str(texture.get("image") or "")
            if not image or image.lower() not in source or image.lower() not in stock:
                continue
            new = renamed.get(image)
            if new is None:
                old_file = zone_raw / "images" / f"{image}.iwi"
                if not old_file.is_file():
                    continue
                new = image + SUFFIX
                old_file.replace(zone_raw / "images" / f"{new}.iwi")
                renamed[image] = new
            texture["image"] = new
            changed = True
        if changed:
            spec.write_text(json.dumps(data, indent=2), encoding="utf-8")
    # A source image of a stock name that none of the zone's materials draws is still found first by Black
    # Ops II's materials built from a donor (the Ray Gun's specular map): it is moved off the name as well.
    drawn = set()
    for spec in (zone_raw / "materials").rglob("*.json"):
        try:
            data = json.loads(spec.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        drawn |= {str(t.get("image") or "").lower() for t in data.get("textures") or []}
    for path in sorted((zone_raw / "images").glob("*.iwi")) if (zone_raw / "images").is_dir() else []:
        image = path.stem
        low = image.lower()
        if low in source and low in stock and low not in drawn and image not in renamed:
            new = image + SUFFIX
            path.replace(path.with_name(f"{new}.iwi"))
            renamed[image] = new
    return renamed
