"""
Material textures the source map's fastfile does not carry, recovered before the first link.

A Black Ops material may bind an image that lives in the game's loose `main/*.iwd` archives rather
than in the map's fastfile. The Linker stops at the first material whose image it cannot find, so
leaving these to the repair loop surfaces one per pass. zombie_coast v26 had 57 of them, every one
present in Black Ops' `iw_01.iwd` / `iw_04.iwd`, against a budget of four passes, and it never built.
They are recovered here in one sweep, before the Linker runs.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from codport.bo2.schema import AssetType
from codport.core.errors import Category, FindingLog, Severity


def missing_material_images(zone: Any, zone_raw: Path, donor_images: Any = frozenset()) -> dict[str, list[str]]:
    """
    Images bound by materials the zone builds, that the zone neither builds nor references.

    Engine images (`$white`) and references (`,name`) resolve from the game and are skipped, as are
    images already converted into `zone_raw/images`. So are images a Black Ops II dump holds
    (`donor_images`): the Linker takes those from the dump, and one recovered from Black Ops under the
    name replaced Black Ops II's own -- an image renamed off a stock name (codport.bo2.material_collisions)
    was brought straight back for Black Ops II's own impact marks, and v157's audit stopped on it.
    Returns image -> the materials binding it.
    """
    donors = {d.lower() for d in donor_images}
    referenced = {e.name for e in zone.entries if e.asset_type is AssetType.IMAGE and e.reference}
    missing: dict[str, list[str]] = {}
    for entry in zone.entries:
        if entry.asset_type is not AssetType.MATERIAL or entry.reference:
            continue
        path = Path(zone_raw) / "materials" / f"{entry.name}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for texture in data.get("textures") or []:
            image = str(texture.get("image") or "")
            if not image or image.startswith(("$", ",")) or image in referenced:
                continue
            if (Path(zone_raw) / "images" / f"{image}.iwi").is_file():
                continue
            if image.lower() in donors:
                continue
            missing.setdefault(image, []).append(entry.name)
    return missing


def recover_missing_material_images(context: Any, zone: Any, findings: FindingLog,
                                    donor_images: Any = frozenset()) -> int:
    """
    Build every missing material image the source game's archives hold. Returns how many.

    What cannot be found is reported and left to the repair rules, which reference a stock image of
    the same name or drop the material.
    """
    from codport.codir.image import CodirImage, Semantic
    from codport.convert import map_shell
    from codport.convert.images import ImageConverter

    workspace = context.workspace
    missing = missing_material_images(zone, workspace.zone_raw, donor_images)
    if not missing:
        return 0

    archives = map_shell.source_archives(context)
    scratch = workspace.path("recovered_images")
    converter = ImageConverter()
    recovered: list[str] = []
    unrecovered: dict[str, list[str]] = {}

    for image, materials in sorted(missing.items()):
        dds = map_shell.recover_source_image(image, archives, scratch, context) if archives else None
        converted = None
        if dds is not None:
            result = converter.convert(
                CodirImage(
                    name=image,
                    source_game=workspace.config.source_game,
                    source_path=str(dds),
                    file_path=str(dds),
                    semantic=Semantic.UNKNOWN,
                    byte_size=dds.stat().st_size,
                ),
                context,
            )
            findings.extend(result.findings)
            converted = result.value
        if converted is None or not getattr(converted, "iwi_path", None):
            unrecovered[image] = materials
            continue

        existing = next((e for e in zone.entries if e.name == image and e.asset_type is AssetType.IMAGE), None)
        if existing is None:
            zone.add(AssetType.IMAGE, image, comment="recovered from the source game's loose archives")
        else:
            existing.reference = False
        recovered.append(image)

    if recovered:
        findings.emit(
            "IMG_RECOVERED_FROM_ARCHIVES",
            Category.MATERIAL,
            Severity.NOTE,
            f"{len(recovered)} material images the map's fastfile does not carry were recovered from "
            "the source game's loose archives before linking",
            detail={"images": recovered[:40], "count": len(recovered)},
        )
    if unrecovered:
        archived = (getattr(context, "scratch", None) or {}).get("archived_image_names") or set()
        blanked = _blank_unrecoverable(workspace.zone_raw, {i: m for i, m in unrecovered.items()
                                                            if i.lower() in archived})
        findings.emit(
            "IMG_NOT_IN_ARCHIVES",
            Category.MATERIAL,
            Severity.WARNING,
            f"{len(unrecovered)} material images are in neither the map's fastfile nor the source "
            "game's loose archives"
            + (f"; {len(blanked)} archive image(s) that would not convert were left blank" if blanked else ""),
            likely_cause="The image is streamed or lives in another fastfile the source game loads.",
            suggested_fix="The repair loop will reference a stock image of the same name or drop the material.",
            detail={"images": dict(list(sorted(unrecovered.items()))[:40]), "count": len(unrecovered),
                    "blanked": blanked[:40]},
        )
    return len(recovered)


def nearest_sibling_image(image: str, built: list[str]) -> str | None:
    """
    An image the zone already builds from the same family as `image`, or None.

    Black Ops stores a few effect images in wavelet formats (IWI 6-10) nothing here decodes;
    Coast's `fxt_light_ray_spread` is one, beside a converted `fxt_light_ray_spread_2`. A family
    member is the same prefix up to the last `_` token, and the closest spelling of those wins.
    """
    import difflib

    stem = image.lower().rsplit("_", 1)[0]
    family = [b for b in built if b.lower() != image.lower() and b.lower().startswith(stem + "_")
              or b.lower().startswith(image.lower() + "_")]
    if not family:
        return None
    score = lambda b: difflib.SequenceMatcher(None, image.lower(), b.lower()).ratio()
    best = max(family, key=score)
    return best if score(best) >= 0.75 else None


def _is_additive(material: dict) -> bool:
    """Whether the material's drawing pass adds its colour onto the scene (dst blend one)."""
    return any(str(s.get("dstBlendRgb")).lower() == "one" and str(s.get("blendOpRgb")).lower() == "add"
               for s in material.get("stateBits") or [])


def _blank_unrecoverable(zone_raw: Path, unrecovered: dict[str, list[str]]) -> list[str]:
    """
    Bind a slot's engine filler where an archive image could not be converted.

    The material converter keeps a binding to an image the source game's archives hold, on
    the promise that it is recovered here. When that fails, the binding gets exactly what the
    converter would have bound without the promise -- the slot's filler -- rather than leaving
    the repair loop to drop the whole material.
    """
    from codport.convert.materials import MaterialConverter

    built = sorted(p.stem for p in (Path(zone_raw) / "images").glob("*.iwi"))
    blanked: list[str] = []
    for image, materials in sorted(unrecovered.items()):
        sibling = nearest_sibling_image(image, built)
        for material in materials:
            path = Path(zone_raw) / "materials" / f"{material}.json"
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            changed = False
            for texture in data.get("textures") or []:
                if texture.get("image") == image:
                    slot = str(texture.get("name") or "")
                    if sibling:
                        texture["image"] = sibling
                    elif slot.lower() == "colormap" and _is_additive(data):
                        # White added over the scene is a solid white wedge (Coast's boat light
                        # rays, v86); black adds nothing, so the card simply is not seen.
                        texture["image"] = "$black"
                    else:
                        texture["image"] = MaterialConverter.SLOT_FILLERS.get(slot.lower(), MaterialConverter.DEFAULT_FILLER)
                    changed = True
            if changed:
                path.write_text(json.dumps(data, indent=2), encoding="utf-8")
                blanked.append(f"{material}:{image}")
    return blanked
