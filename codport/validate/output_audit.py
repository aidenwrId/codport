"""
Audit what was actually shipped.

Every earlier verification in this project read what the pipeline *intended* --
the zone file, the side-cars, the converter's own counts -- and every one of them
passed while the map rendered no world, crashed when walked through, and put every
spawn inside solid collision. A reader and writer that share a mistaken assumption
round-trip perfectly. This module reopens the built fastfile with the world
Unlinker and asks it questions whose answers come from the file:

* **technique sets**: every embedded technique set is in the fastfile, with JSON and
  shader bytecode identical to the stock donor copy it was taken from;
* **references**: every remaining `type,,name` reference is contained in a zone the
  game has loaded when the map runs;
* **light grid**: no entry names a primary light the world does not have;
* **collision**: spawn points, path-node hulls, straight routes and floor heights
  agree with the source map's own clipmap (see `collision_oracle`);
* **provenance**: SHA-256 of the fastfile and of the tools that built it, so an
  installed copy can be matched to this report.

It does not and cannot say the map *plays* correctly: rendering, movement feel,
scripts and effects are judged in the game.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import shutil
import struct
import time
from pathlib import Path
from typing import Any, Callable

from codport.bo2.runtime_zones import ZoneIndex, audit_references, runtime_zone_paths, shader_files_for
from codport.formats.worldpkg import SURFACE, VERTEX, WorldPackage
from codport.validate.collision_oracle import ClipOracle, compare

ENTRY = struct.Struct("<H B B")
NO_PRIMARY_LIGHT = 255


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def embedded_techsets(zone_text: str) -> list[str]:
    names = []
    for raw in zone_text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if line.startswith("techniqueset,") and not line.startswith("techniqueset,,"):
            names.append(line.split(",", 1)[1].strip())
    return names


def check_techsets(
    zone_text: str, zone_raw: Path, dump_root: Path, donor_roots: tuple[Path, ...] | list[Path] = ()
) -> dict[str, Any]:
    names = embedded_techsets(zone_text)
    missing, json_mismatch, shader_problems = [], [], []
    for name in names:
        # Every copy the link could have used: each extra asset search path, then the project's own.
        # zombie_coast holds both for 25 weapon technique sets -- the project copy from a stock
        # multiplayer map, the search-path copy from stock zm_nuked -- and the linker took zm_nuked's.
        # The copy the fastfile matches is the one checked, shaders included; with no match the
        # first candidate is reported against.
        candidates = [
            Path(root) for root in (*donor_roots, zone_raw)
            if (Path(root) / "techniquesets" / f"{name}.json").is_file()
        ]
        shipped = dump_root / "techniquesets" / f"{name}.json"
        origin = candidates[0] if candidates else Path(zone_raw)
        if shipped.is_file() and len(candidates) > 1:
            try:
                got_json = json.loads(shipped.read_text(encoding="utf-8"))
                origin = next(
                    (c for c in candidates
                     if json.loads((c / "techniquesets" / f"{name}.json").read_text(encoding="utf-8")) == got_json),
                    origin,
                )
            except (OSError, ValueError):
                pass
        intended = origin / "techniquesets" / f"{name}.json"
        if not shipped.is_file():
            missing.append(name)
            continue
        try:
            want = json.loads(intended.read_text(encoding="utf-8"))
            got = json.loads(shipped.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            json_mismatch.append(f"{name}: unreadable ({exc})")
            continue
        if want != got:
            json_mismatch.append(name)
        for rel in shader_files_for(want):
            a, b = origin / rel, dump_root / rel
            if not b.is_file():
                shader_problems.append(f"{name}: {rel} not in the fastfile")
            elif not a.is_file() or a.read_bytes() != b.read_bytes():
                shader_problems.append(f"{name}: {rel} differs from the donor copy")
    return {
        "embedded": len(names),
        "missing_from_fastfile": missing,
        "json_differs": json_mismatch,
        "shader_problems": shader_problems[:50],
        "ok": not (missing or json_mismatch or shader_problems),
    }


def check_light_grid(package: WorldPackage) -> dict[str, Any]:
    gfx = package.gfx or {}
    lighting = gfx.get("lighting") or {}
    light_count = int(lighting.get("primaryLightCount") or gfx.get("primaryLightCount") or 0)
    grid = gfx.get("lightGrid") or {}
    entries = grid.get("entries") or {}
    path = package.directory / str(entries.get("file") or "gfx_lightgrid_entries.bin")
    bad, total, hist = 0, 0, {}
    if path.is_file():
        data = path.read_bytes()
        for _colors, light, _vis in ENTRY.iter_unpack(data[: len(data) - len(data) % ENTRY.size]):
            total += 1
            if light != NO_PRIMARY_LIGHT and light >= light_count:
                bad += 1
                hist[light] = hist.get(light, 0) + 1
    return {
        "primary_light_count": light_count,
        "entries": total,
        "entries_naming_missing_lights": bad,
        "missing_light_histogram": dict(sorted(hist.items())),
        "ok": bad == 0 and total > 0,
    }


def _entities(entity_text: str) -> list[dict[str, str]]:
    import re

    return [dict(re.findall(r'"([^"]*)"\s+"([^"]*)"', block.group(1)))
            for block in re.finditer(r"\{([^{}]*)\}", entity_text or "")]


def check_entity_references(entity_text: str, zone_text: str, runtime_contained: dict[str, set[str]]) -> dict[str, Any]:
    """
    Entity keys the engine resolves to an asset pointer and dereferences unchecked.

    Each of these has crashed a port: a `model` nothing provides becomes a null XModel
    the renderer reads `radius` from; a `destructibledef` becomes a null def whose
    `model` is read; a light's `def` becomes a null GfxLightDef; a `script_vehicle`'s
    `vehicletype` falls back to defaultvehicle_mp, whose tags its model lacks, and bone -1
    reaches DObjGetHierarchyBits (zombie_coast v43, r5346, 0x6d64a5). A name is available
    if the fastfile contains it or a zone loaded at runtime does.
    """
    contained: dict[str, set[str]] = {}
    for raw in zone_text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if "," in line and not line.startswith(">") and ",," not in line:
            kind, name = line.split(",", 1)
            contained.setdefault(kind.strip(), set()).add(name.strip())

    def available(kinds: tuple[str, ...], name: str) -> bool:
        return any(name in contained.get(k, ()) or name in runtime_contained.get(k, ()) for k in kinds)

    missing_models: dict[str, int] = {}
    destructibles: dict[str, int] = {}
    lightdefs: dict[str, int] = {}
    vehicles: dict[str, int] = {}
    for keys in _entities(entity_text):
        model = keys.get("model", "").strip()
        if model and not model.startswith("*") and not available(("xmodel",), model):
            missing_models[model] = missing_models.get(model, 0) + 1
        dest = keys.get("destructibledef", "").strip()
        if dest and not available(("destructibledef",), dest):
            destructibles[dest] = destructibles.get(dest, 0) + 1
        if keys.get("classname") == "light":
            definition = keys.get("def", "").strip()
            if definition and not available(("lightdef", "gfxlightdef"), definition):
                lightdefs[definition] = lightdefs.get(definition, 0) + 1
        if keys.get("classname") == "script_vehicle":
            vehicle = keys.get("vehicletype", "").strip()
            if not vehicle or not available(("vehicle",), vehicle):
                vehicles[vehicle] = vehicles.get(vehicle, 0) + 1
    return {
        "models_unavailable": dict(sorted(missing_models.items())),
        "destructibledefs_unavailable": dict(sorted(destructibles.items())),
        "lightdefs_unavailable": dict(sorted(lightdefs.items())),
        "vehicletypes_unavailable": dict(sorted(vehicles.items())),
        "ok": not (missing_models or destructibles or lightdefs or vehicles),
    }


def check_lightmaps(package: WorldPackage) -> dict[str, Any]:
    lighting = (package.gfx or {}).get("lighting") or {}
    rows = []
    for lm in lighting.get("lightmaps") or []:
        image = lm.get("secondaryImage") or {}
        rows.append({
            "secondary": lm.get("secondary"),
            "width": image.get("width"), "height": image.get("height"),
            "category": image.get("category"), "mapType": image.get("mapType"),
            "semantic": image.get("semantic"), "streaming": image.get("streaming"),
            "height_is_three_pages": bool(image.get("height")) and int(image["height"]) % 3 == 0,
        })
    return {"lightmaps": rows}


#: Vertex sources a model's vertices supply: position, colour, texcoord 0, normal, tangent.
#: Measured over 815 cached stock technique sets: all 207 `mc_` sets route only these, while
#: 66 of 74 `mlv_` sets also route source 5 -- vertex lighting, which only stock's vertex-lit
#: static models carry -- and 44 of 75 `wpc_` world sets route it as lightmap UVs.
MODEL_VERTEX_SOURCES = frozenset({0, 1, 2, 3, 4})


def techset_vertex_sources(techset: dict[str, Any]) -> set[int]:
    """Every vertex source any pass of a technique set routes."""
    sources: set[int] = set()
    for technique in techset.get("techniques") or []:
        if not technique:
            continue
        for shader_pass in technique.get("passArray") or []:
            for route in ((shader_pass.get("vertexDecl") or {}).get("routing") or []):
                if route.get("dest") or route.get("source"):
                    sources.add(int(route.get("source", 0)))
    return sources


def check_material_vertex_needs(dump_root: Path, techset_roots: list[Path],
                                world_materials: set[str] | None = None) -> dict[str, Any]:
    """
    Shipped materials whose technique set needs vertex data the geometry drawing them lacks.

    Black Ops II checks the pairing when the level loads and aborts:
    `Vertex type 1 doesn't have the information used by shader pimp_shader_lprobe_55ebacd1.hlsl
    in material mc/mtl_p_us_street_light_bulb_off` (staged mp_nuked, 2026-09-15). Every material
    but a world one (`wc/`) is drawn on model or effect geometry, which carries only
    MODEL_VERTEX_SOURCES. Technique sets are read from the fastfile's own dump first, then from
    the stock dump caches; one found nowhere is counted as unverified, not passed.
    """
    lookup: dict[str, Path] = {}
    for root in [Path(dump_root), *[Path(r) for r in techset_roots if r]]:
        if root.is_dir():
            for candidate in root.rglob("techniquesets/*.json"):
                lookup.setdefault(candidate.stem, candidate)

    materials_dir = Path(dump_root) / "materials"
    sources_by_techset: dict[str, set[int] | None] = {}
    bad: list[dict[str, Any]] = []
    unverified: list[str] = []
    checked = 0
    for material_file in sorted(materials_dir.rglob("*.json")) if materials_dir.is_dir() else []:
        name = material_file.relative_to(materials_dir).with_suffix("").as_posix()
        # World materials are drawn on world geometry, which carries the lightmap coordinates: Black Ops'
        # are "wc/", Black Ops II's "wpc/" -- and exactly those the built world's surfaces name are exempt
        # (la_2's 210 wpc/ materials were all flagged).
        if name.startswith("wc/") or (world_materials is not None and name in world_materials):
            continue
        try:
            techset = str(json.loads(material_file.read_text(encoding="utf-8")).get("techniqueSet") or "")
        except (OSError, ValueError):
            continue
        if not techset:
            continue
        if techset not in sources_by_techset:
            found = lookup.get(techset)
            try:
                sources_by_techset[techset] = (
                    techset_vertex_sources(json.loads(found.read_text(encoding="utf-8"))) if found else None
                )
            except (OSError, ValueError):
                sources_by_techset[techset] = None
        sources = sources_by_techset[techset]
        if sources is None:
            unverified.append(f"{name} ({techset})")
            continue
        checked += 1
        extra = sorted(sources - MODEL_VERTEX_SOURCES)
        if extra:
            bad.append({"material": name, "techset": techset, "vertex_sources_needed": extra})
    return {
        "checked": checked,
        "count": len(bad),
        "needs_missing_vertex_data": bad[:50],
        "unverified": len(unverified),
        "unverified_examples": unverified[:10],
        "ok": not bad,
    }


#: Shader argument types that name a material's own entries (T6 MaterialShaderArgumentType):
#: 0 material vertex constant, 6 material pixel constant -> constants; 2 material sampler -> textures.
MATERIAL_ARGUMENT_TABLES = {0: "constants", 6: "constants", 2: "textures"}


def techset_material_arguments(techset: dict[str, Any]) -> dict[str, set[int]]:
    """Every constant and texture hash any pass of a technique set binds from its material."""
    wanted: dict[str, set[int]] = {"constants": set(), "textures": set()}
    for technique in techset.get("techniques") or []:
        if not technique:
            continue
        for shader_pass in technique.get("passArray") or []:
            for arg in shader_pass.get("args") or []:
                table = MATERIAL_ARGUMENT_TABLES.get(int(arg.get("type", -1)))
                value = (arg.get("u") or {}).get("value")
                if table and isinstance(value, int):
                    wanted[table].add(value)
    return wanted


def check_material_argument_tables(dump_root: Path, techset_roots: list[Path]) -> dict[str, Any]:
    """
    Shipped materials the renderer would walk off the end of.

    To bind a pass, Black Ops II looks each material argument up in the material's constant or
    texture table by hash, walking forward from the previous match with no bound (t6zm.exe r5346:
    constants 0x77c248, textures 0x77c150); the arguments come in ascending hash order. A table out
    of hash order, or one missing a hash its technique set binds, sends the walk into whatever
    memory follows: zombie_coast v46's sea, its constants in name order, faulted at 0x77c253 the
    moment it drew. Technique sets are read from the fastfile's own dump first, then the stock
    caches; a material whose set is found nowhere is checked for order only.
    """
    from codport.bo2.schema import material_entry_hash

    lookup: dict[str, Path] = {}
    for root in [Path(dump_root), *[Path(r) for r in techset_roots if r]]:
        if root.is_dir():
            for candidate in root.rglob("techniquesets/*.json"):
                lookup.setdefault(candidate.stem, candidate)

    materials_dir = Path(dump_root) / "materials"
    wanted_by_techset: dict[str, dict[str, set[int]] | None] = {}
    unordered: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    checked = unverified = 0
    for material_file in sorted(materials_dir.rglob("*.json")) if materials_dir.is_dir() else []:
        name = material_file.relative_to(materials_dir).with_suffix("").as_posix()
        try:
            material = json.loads(material_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        checked += 1
        have: dict[str, set[int]] = {}
        for table in ("constants", "textures"):
            hashes = [material_entry_hash(e) for e in material.get(table) or []]
            have[table] = set(hashes)
            if hashes != sorted(hashes):
                unordered.append({"material": name, "table": table})
        techset = str(material.get("techniqueSet") or "")
        if techset not in wanted_by_techset:
            found = lookup.get(techset)
            try:
                wanted_by_techset[techset] = (
                    techset_material_arguments(json.loads(found.read_text(encoding="utf-8"))) if found else None
                )
            except (OSError, ValueError):
                wanted_by_techset[techset] = None
        wanted = wanted_by_techset[techset]
        if wanted is None:
            unverified += 1
            continue
        for table, hashes in wanted.items():
            absent = sorted(hashes - have[table])
            if absent:
                missing.append({"material": name, "techset": techset, "table": table, "hashes": absent[:8]})
    return {
        "checked": checked,
        "unordered": unordered[:50],
        "unordered_count": len(unordered),
        "missing": missing[:50],
        "missing_count": len(missing),
        "unverified": unverified,
        "ok": not unordered and not missing,
    }


def check_loaded_sound_banks(fastfile: Path) -> dict[str, Any]:
    """
    Loaded banks (`.sabl`) beside the fastfile whose entries are not 16-bit PCM.

    Every stock loaded bank stores format 0, raw PCM (cmn_root, zmb_common, zmb_tomb, mpl_common:
    all of them); FLAC (format 8) belongs to the streamed `.sabs` banks. zombie_coast's 468 loaded
    sounds shipped as FLAC and played as static (2026-09-24).
    """
    bad: dict[str, dict[int, int]] = {}
    checked = 0
    for bank in sorted(Path(fastfile).parent.glob("*.sabl")):
        try:
            with bank.open("rb") as handle:
                header = handle.read(0x38)
                _magic, _version, entry_size, _checksum, _deps, count = struct.unpack_from("<6I", header, 0)
                entry_offset = struct.unpack_from("<q", header, 40)[0]
                handle.seek(entry_offset)
                raw = handle.read(entry_size * count)
        except (OSError, struct.error):
            continue
        checked += 1
        formats: dict[int, int] = {}
        for i in range(count):
            fmt = raw[i * entry_size + 19]
            if fmt != 0:
                formats[fmt] = formats.get(fmt, 0) + 1
        if formats:
            bad[bank.name] = formats
    return {"banks_checked": checked, "non_pcm": bad, "ok": not bad}


#: A bank entry's `frameRateIndex` indexes this table.
BANK_FRAME_RATES = (8000, 12000, 16000, 24000, 32000, 44100, 48000, 96000, 192000)


def check_sound_bank_entries(fastfile: Path) -> dict[str, Any]:
    """
    Every entry of the `.sabl`/`.sabs` banks beside the fastfile, against what the engine reads:

    * format 0 (loaded banks): raw 16-bit signed little-endian PCM, size exactly frames x channels x 2;
    * format 8 (streamed banks): FLAC in fixed 1,024-sample blocks, STREAMINFO rate, channels and
      sample count equal to the entry's. zombie_coast v78 shipped 1,957 streamed sounds in ffmpeg's
      default 4,608-sample blocks and they played as static;
    * the rate index names a rate in BANK_FRAME_RATES.
    """
    from codport.convert.source_audio import FLAC_BLOCK_SIZE, flac_streaminfo

    problems: dict[str, dict[str, int]] = {}
    samples: dict[str, list[str]] = {}
    checked = 0
    for bank in sorted([*Path(fastfile).parent.glob("*.sabl"), *Path(fastfile).parent.glob("*.sabs")]):
        try:
            data = bank.read_bytes()
            _magic, _version, entry_size, _checksum, _deps, count = struct.unpack_from("<6I", data, 0)
            entry_offset = struct.unpack_from("<q", data, 40)[0]
        except (OSError, struct.error):
            continue
        checked += 1
        counts: dict[str, int] = {}
        for i in range(count):
            try:
                sid, size, offset, frames, rate, channels, _loop, fmt = struct.unpack_from(
                    "<IIIIBBBB", data, entry_offset + i * entry_size)
            except struct.error:
                counts["truncated entry table"] = counts.get("truncated entry table", 0) + 1
                break
            issue = None
            if rate >= len(BANK_FRAME_RATES):
                issue = "rate index out of range"
            elif offset + size > len(data):
                issue = "data past end of bank"
            elif fmt == 0:
                if size != frames * channels * 2:
                    issue = "pcm size != frames x channels x 2"
            elif fmt == 8:
                info = flac_streaminfo(data[offset:offset + 64])
                if info is None:
                    issue = "not a FLAC stream"
                elif info[:2] != (FLAC_BLOCK_SIZE, FLAC_BLOCK_SIZE):
                    issue = f"flac blocks {info[0]}-{info[1]}, not {FLAC_BLOCK_SIZE}"
                elif info[2] != BANK_FRAME_RATES[rate]:
                    issue = "flac rate != entry rate index"
                elif info[3] != channels:
                    issue = "flac channels != entry channels"
                elif info[4] != frames:
                    issue = "flac samples != entry frame count"
            else:
                issue = f"format {fmt}"
            if bank.suffix == ".sabl" and fmt != 0:
                issue = issue or f"loaded bank entry in format {fmt}"
            if issue:
                counts[issue] = counts.get(issue, 0) + 1
                samples.setdefault(bank.name, [])
                if len(samples[bank.name]) < 5:
                    samples[bank.name].append(f"{sid:08x}: {issue}")
        if counts:
            problems[bank.name] = counts
    return {"banks_checked": checked, "problems": problems, "samples": samples, "ok": not problems}


#: sizeof(GfxAabbTree) on 32-bit T6; `childrenOffset` is a byte offset relative to the node.
AABB_TREE_NODE_BYTES = 40


def check_cell_aabb_trees(package: WorldPackage) -> dict[str, Any]:
    """
    Can the engine reach every world surface through the cells' culling trees?

    The renderer takes a node's own surface and model lists only when the node is wholly
    in view, and otherwise descends into its children, so every node's lists have to
    cover its whole subtree and every surface has to sit in a leaf. Measured on stock
    mp_nuketown_2020 (539 internal nodes): surfaceCount and smodelIndexCount equal the
    children's sums in every one. mp_area51 v19-v22 kept all 134 surfaces on the root
    alone and no leaf held any; in game the ground and buildings were never drawn.
    """
    gfx = package.gfx or {}
    counts = gfx.get("counts") or {}
    static_surfaces = int(counts.get("staticSurfaceCount") or 0)
    in_leaves: set[int] = set()
    problems: list[str] = []
    nodes_total = 0
    cells = gfx.get("cells") or []
    for cell_index, cell in enumerate(cells):
        trees = cell.get("aabbTrees") or []
        nodes_total += len(trees)
        for index, node in enumerate(trees):
            children = int(node.get("childCount") or 0)
            surface_count = int(node.get("surfaceCount") or 0)
            start = int(node.get("startSurfIndex") or 0)
            if children == 0:
                in_leaves.update(range(start, start + surface_count))
                continue
            first = index + int(node.get("childrenOffset") or 0) // AABB_TREE_NODE_BYTES
            kids = trees[first:first + children]
            if len(kids) != children:
                problems.append(f"cell {cell_index} node {index}: children run past the tree")
                continue
            kid_surfaces = sum(int(k.get("surfaceCount") or 0) for k in kids)
            if kid_surfaces != surface_count:
                problems.append(f"cell {cell_index} node {index}: surfaceCount {surface_count}, children hold {kid_surfaces}")
            kid_models = sum(int(k.get("smodelIndexCount") or 0) for k in kids)
            if kid_models != int(node.get("smodelIndexCount") or 0):
                problems.append(f"cell {cell_index} node {index}: smodelIndexCount "
                                f"{int(node.get('smodelIndexCount') or 0)}, children hold {kid_models}")
    unreachable = sum(1 for s in range(static_surfaces) if s not in in_leaves)
    return {
        "cells": len(cells),
        "nodes": nodes_total,
        "static_surfaces": static_surfaces,
        "surfaces_in_no_leaf": unreachable,
        "problem_count": len(problems),
        "problems": problems[:20],
        "ok": bool(cells) and unreachable == 0 and not problems,
    }


#: The draw range each camera region belongs to. Measured on stock mp_nuketown_2020, all 5,597
#: static surfaces: lit <- litOpaque (5,354), litTrans <- litTrans (158), emissiveOpaque <- none
#: (38 shadow casters), emissiveTrans <- emissiveTrans (47); no exceptions.
RANGE_BY_CAMERA_REGION = {
    "litOpaque": "lit",
    "litTrans": "litTrans",
    "none": "emissiveOpaque",
    "emissiveOpaque": "emissiveOpaque",
    "emissiveTrans": "emissiveTrans",
    "emissiveFx": "emissiveTrans",
}


def check_surface_draw_ranges(package: WorldPackage, dump_root: Path) -> dict[str, Any]:
    """
    Is every world surface in the draw range its material's camera region belongs to?

    The upstream compiler put every surface in the lit opaque range, so decals and blended
    surfaces drew as solid geometry (mp_area51 v23: 14 decals). It also reports sky
    materials drawn as world surfaces: no stock Black Ops II world has one -- the sky is the
    skybox model.

    Inside a range, array order is draw order, and stock mp_nuketown_2020 ascends by material
    sort key in all four ranges (0 descending steps). A port that keeps source order draws
    decals and blend layers over one another in no stock order.
    """
    from codport.formats.worldpkg import SURFACE

    gfx = package.gfx or {}
    counts = gfx.get("counts") or {}
    materials = gfx.get("materials") or []
    material_dir = Path(dump_root) / "materials"
    ranges = (
        ("lit", "litSurfsBegin", "litSurfsEnd"),
        ("litTrans", "litTransSurfsBegin", "litTransSurfsEnd"),
        ("emissiveOpaque", "emissiveOpaqueSurfsBegin", "emissiveOpaqueSurfsEnd"),
        ("emissiveTrans", "emissiveTransSurfsBegin", "emissiveTransSurfsEnd"),
    )
    surfaces = list(package.surfaces.records(SURFACE))
    cache: dict[str, dict[str, Any] | None] = {}
    mismatched: list[dict[str, Any]] = []
    descending: list[dict[str, Any]] = []
    sky: set[str] = set()
    unreadable = checked = 0
    for label, begin_key, end_key in ranges:
        previous: tuple[int, str] | None = None
        for index in range(int(counts.get(begin_key) or 0), min(int(counts.get(end_key) or 0), len(surfaces))):
            material_index = int(surfaces[index][0])
            name = materials[material_index] if 0 <= material_index < len(materials) else ""
            if name not in cache:
                try:
                    cache[name] = json.loads((material_dir / f"{name}.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    cache[name] = None
            material = cache[name]
            if material is None:
                unreadable += 1
                continue
            checked += 1
            if "sky" in str(material.get("techniqueSet") or ""):
                sky.add(name)
            expected = RANGE_BY_CAMERA_REGION.get(str(material.get("cameraRegion")))
            if expected is not None and expected != label:
                mismatched.append({"surface": index, "material": name, "cameraRegion": material.get("cameraRegion"),
                                   "range": label, "expected": expected})
            key = material.get("sortKey")
            if isinstance(key, int):
                if previous is not None and key < previous[0]:
                    descending.append({"surface": index, "range": label, "material": name, "sortKey": key,
                                       "after": previous[1], "afterSortKey": previous[0]})
                previous = (key, name)
    has_skybox = bool((gfx.get("sky") or {}).get("boxModel"))
    return {
        "checked": checked,
        "unreadable_materials": unreadable,
        "mismatched_count": len(mismatched),
        "mismatched": mismatched[:20],
        "sort_descending_steps": len(descending),
        "sort_descending": descending[:20],
        "sky_surface_materials": sorted(sky),
        "has_skybox_model": has_skybox,
        "ok": not mismatched and not descending and not (sky and has_skybox),
    }


def check_surface_flags(source: WorldPackage, port: WorldPackage) -> dict[str, Any]:
    """
    Does the shipped world keep its source surfaces' no-draw and sun-shadow flags?

    Black Ops II draws a static surface unless its flags carry NO_DRAW (0x08), and puts only
    surfaces flagged CASTS_SUN_SHADOW (0x01) in the sun shadow map; Black Ops sets both per
    surface, the same bits (world_geometry.CARRIED_SURFACE_FLAGS). zombie_coast v50 lost them:
    its 49 `wc/shadowcaster` surfaces -- invisible light blockers in window openings and wall
    holes -- drew as flat cyan panes, and not one surface cast a sun shadow.

    Compared by triangles (the port merges surfaces into groups, and renames layered
    materials) and by name for the no-draw materials. Source sky surfaces are left out: the
    port leaves the sky to the skybox model.
    """
    from codport.convert.world_geometry import SURFACE_CASTS_SUN_SHADOW, SURFACE_NO_DRAW
    from codport.convert.world_layers import layered_parts

    # A layered Black Ops surface is drawn as its base plus a copy per layer, each with its flags
    # (codport.convert.world_layers), so the source counts once per copy. Counted once, v64's
    # 37,395 layer triangles moved the sun-shadow share from 0.943 to 0.921 and read as a loss.
    copies = source.source_game.lower() == "t5" and source.vertex_layer_data.present

    def tally(package: WorldPackage, weighted: bool = False) -> dict[str, Any]:
        names = list(package.materials)
        out = {"triangles": 0, "no_draw_triangles": 0, "sun_shadow_triangles": 0,
               "no_draw_materials": set(), "drawn_materials": set()}
        for record in package.surfaces.records(SURFACE):
            flags, triangles = int(record[8]), int(record[3])
            if flags & 0x04:  # sky
                continue
            name = names[int(record[0])] if 0 <= int(record[0]) < len(names) else ""
            parts = layered_parts(name) if weighted else None
            if parts is not None:
                triangles *= len(parts[1])
            out["triangles"] += triangles
            if flags & SURFACE_NO_DRAW:
                out["no_draw_triangles"] += triangles
                out["no_draw_materials"].add(name)
            else:
                out["drawn_materials"].add(name)
            if flags & SURFACE_CASTS_SUN_SHADOW:
                out["sun_shadow_triangles"] += triangles
        return out

    src, dst = tally(source, weighted=copies), tally(port)
    drawn = sorted((src["no_draw_materials"] - src["drawn_materials"]) & dst["drawn_materials"])
    hidden = sorted(dst["no_draw_materials"] - src["no_draw_materials"])

    def share(t: dict[str, Any], key: str) -> float:
        return t[key] / t["triangles"] if t["triangles"] else 0.0

    no_draw_gap = abs(share(src, "no_draw_triangles") - share(dst, "no_draw_triangles"))
    sun_gap = abs(share(src, "sun_shadow_triangles") - share(dst, "sun_shadow_triangles"))
    return {
        "source_triangles": src["triangles"],
        "port_triangles": dst["triangles"],
        "source_no_draw_triangles": src["no_draw_triangles"],
        "port_no_draw_triangles": dst["no_draw_triangles"],
        "source_sun_shadow_share": round(share(src, "sun_shadow_triangles"), 4),
        "port_sun_shadow_share": round(share(dst, "sun_shadow_triangles"), 4),
        "no_draw_materials_drawn": drawn,
        "materials_hidden": hidden,
        "ok": not drawn and not hidden and no_draw_gap <= 0.001 and sun_gap <= 0.01,
    }


def _entity_blocks(text: str) -> list[dict[str, str]]:
    return [dict(re.findall(r'"([^"]+)" "([^"]*)"', block)) for block in re.findall(r"\{([^{}]*)\}", text)]


_FLAG_WAIT = re.compile(r'\bflag_wait(?:open|_any|_all)?\s*\(([^;]*)\)\s*;', re.I)
_LITERAL = re.compile(r'"(\w+)"')
_FLAG_INIT = re.compile(r'\bflag_init\s*\(\s*"(\w+)"', re.I)
#: `_zm_zonemgr::add_adjacent_zone` / `add_zone_flags` flag_init the flag names they are given.
_ZONE_FLAGS = re.compile(r'\b(?:add_adjacent_zone|add_zone_flags)\s*\(([^;]*)\)\s*;', re.I)
_LEVEL_WAITTILL = re.compile(r'\blevel\s+waittill\s*\(\s*"(\w+)"', re.I)


_SERVER_ZM_INIT = re.compile(r"maps[\\/]mp[\\/]zombies[\\/]_zm::init\s*\(", re.I)
_CLIENT_ZM_INIT = re.compile(r"clientscripts[\\/]mp[\\/]zombies[\\/]_zm::init\s*\(", re.I)


def check_client_zombies_loader(scripts: Path) -> dict[str, Any]:
    """
    Does every map that starts zombie mode on the server start it on the client too?

    The server's zombies scripts register about forty client fields; a client that never ran
    the client `_zm::init()` registers none and the join is refused with
    EXE_CLIENT_FIELD_MISMATCH (Five Nights, 2026-10-04: World at War's client starts with `_load`).
    """
    scripts = Path(scripts)
    missing: list[str] = []
    server_dir, client_dir = scripts / "maps" / "mp", scripts / "clientscripts" / "mp"
    for server in sorted(server_dir.glob("*.gsc")) if server_dir.is_dir() else []:
        if not _SERVER_ZM_INIT.search(server.read_text(encoding="utf-8", errors="replace")):
            continue
        client = client_dir / f"{server.stem}.csc"
        text = client.read_text(encoding="utf-8", errors="replace") if client.is_file() else ""
        if not _CLIENT_ZM_INIT.search(text):
            missing.append(server.stem)
    return {"missing": missing, "ok": not missing}


def check_script_flag_waits(scripts: Path, entity_text: str) -> dict[str, Any]:
    """
    Does every flag the port's server scripts wait on get initialised by someone?

    A wait on a flag nothing initialises never returns (codport.bo2.stock_flags). Initialised: Black
    Ops II's own (`STOCK_ZM_FLAGS`), the port's scripts' `flag_init`s, and any value in the map's
    entities (zone and door flags are initialised from them at run time). Black Ops' start-up events
    waited on as level notifies are refused too (codport.gsc.signatures.LIFECYCLE_FLAGS).
    """
    from codport.bo2.stock_flags import STOCK_ZM_FLAGS
    from codport.gsc.signatures import LIFECYCLE_FLAGS

    files = sorted(Path(scripts).rglob("*.gsc")) if Path(scripts).is_dir() else []
    texts = {f: f.read_text(encoding="utf-8", errors="replace") for f in files}
    known = set(STOCK_ZM_FLAGS)
    for text in texts.values():
        known |= {n.lower() for n in _FLAG_INIT.findall(text)}
        known |= {n.lower() for args in _ZONE_FLAGS.findall(text) for n in _LITERAL.findall(args)}
    known |= {v.lower() for block in _entity_blocks(entity_text) for v in block.values()}
    hanging: dict[str, list[str]] = {}
    for path, text in texts.items():
        for args in _FLAG_WAIT.findall(text):
            for name in _LITERAL.findall(args):
                if name.lower() not in known:
                    hanging.setdefault(name, []).append(path.name)
        for name in _LEVEL_WAITTILL.findall(text):
            if name.lower() in LIFECYCLE_FLAGS:
                hanging.setdefault(name, []).append(path.name)
    return {"hanging": {k: sorted(set(v)) for k, v in hanging.items()}, "ok": not hanging}


def check_door_sounds(entity_text: str, scripts: Path, zone_raw: Path | None = None) -> dict[str, Any]:
    """
    Does every door piece's `script_sound` name the alias Black Ops II plays?

    Black Ops II's `_zm_blockers::door_activate` plays each piece a `zombie_door` targets with
    `playsoundatposition( self.script_sound )`: the value is the alias itself. Black Ops looked it up in
    the map's `add_sound( key, alias )` table, so its doors carry keys: zombie_coast through v160 opened
    `ship_door` and `lighthouse_double_door` without a sound (codport.bo2.zombies_entities.resolve_sound_keys).
    Blocking: a value that is still a key for another alias. Reported: values the map's own banks do
    not hold (they may be Black Ops II's own).
    """
    from codport.bo2.zombies_entities import add_sound_table

    files = sorted(Path(scripts).rglob("*.gsc")) if Path(scripts).is_dir() else []
    table = add_sound_table(f.read_text(encoding="utf-8", errors="replace") for f in files)
    aliases: set[str] = set()
    folder = Path(zone_raw) / "soundbank" if zone_raw else None
    if folder and folder.is_dir():
        for path in sorted(folder.glob("*.aliases.csv")):
            for row in csv.DictReader(io.StringIO(path.read_text(encoding="utf-8", errors="replace"))):
                name = (row.get("Name") or "").strip()
                if name and not name.startswith("#"):
                    aliases.add(name.lower())
    blocks = _entity_blocks(entity_text)
    targets = {b.get("target") for b in blocks if b.get("targetname") == "zombie_door" and b.get("target")}
    keys: dict[str, str] = {}
    outside: set[str] = set()
    checked = 0
    for b in blocks:
        sound = b.get("script_sound")
        if not sound or b.get("targetname") not in targets:
            continue
        checked += 1
        alias = table.get(sound)
        if alias and alias != sound:
            keys[f"{b.get('targetname')}: {sound}"] = alias
        elif aliases and sound.lower() not in aliases:
            outside.add(sound)
    return {"checked": checked, "keys": keys, "not_in_map_banks": sorted(outside), "ok": not keys}


def check_spawned_use_triggers(scripts: Path) -> dict[str, Any]:
    """
    Is every use trigger the server scripts spawn usable?

    A `spawn( "trigger_radius_use", ... )` has no team, and Black Ops II's use list skips a trigger
    with no team for every player (uselist_skip_team) unless the script calls `triggerignoreteam()`
    or `setteamfortrigger()` on it: the prompt shows and Use does nothing. Black Ops II's own
    script-spawned triggers all call it; zombie_coast's Mule Kick could not be bought through v160.
    """
    from codport.gsc.map_patches import SPAWNED_USE_TRIGGER

    files = sorted(Path(scripts).rglob("*.gsc")) if Path(scripts).is_dir() else []
    unusable: list[str] = []
    spawned = 0
    for path in files:
        # The scripts may end their lines in "\r\r\n" (read_text would make two lines of each).
        text = path.read_bytes().decode("utf-8", errors="replace").replace("\r", "")
        for match in re.finditer(SPAWNED_USE_TRIGGER, text):
            spawned += 1
            var = re.escape(match.group(2))
            rest = text[match.end():]
            if not re.search(rf"(?i)^[ \t]*{var}[ \t]+(?:triggerignoreteam|setteamfortrigger)[ \t]*\(", rest, re.M):
                line = text.count("\n", 0, match.start()) + 1
                unusable.append(f"{path.name}:{line} {match.group(2)}")
    return {"spawned": spawned, "unusable": unusable, "ok": not unusable}


def check_barrier_ground(entity_text: str, source_entity_text: str) -> dict[str, Any]:
    """
    Does every window ZBarrier stand on the ground its zombies walk?

    Black Ops II plays the zombies' attack and climb animations at the ZBarrier's origin and puts
    their attack spots below it; stock zm_transit stands each 4 above its goal, which is on the
    ground. Measured from the source map's own goal for the same window (its `target`): zombie_coast
    v51-v71 stood them 26-33 above it, in the window, and zombies waited behind barriers for good.
    """
    source_goal = {e.get("target"): e for e in _entity_blocks(source_entity_text)
                   if e.get("targetname") == "exterior_goal" and e.get("target")}
    off: dict[str, float] = {}
    checked = 0
    for e in _entity_blocks(entity_text):
        if not e.get("classname", "").lower().startswith("zbarrier_zmcore_basicwood"):
            continue
        goal = source_goal.get(e.get("targetname"))
        if goal is None or "origin" not in e or "origin" not in goal:
            continue
        checked += 1
        rise = float(e["origin"].split()[2]) - float(goal["origin"].split()[2])
        if not -2.0 <= rise <= 12.0:
            off[e["targetname"]] = round(rise, 1)
    return {"checked": checked, "off_ground": off, "ok": not off}


def check_loaded_sound_budget(zone_raw: Path) -> dict[str, Any]:
    """
    Is every loaded alias's audio in the port's own bank?

    Loading a bank copies each loaded asset its aliases name -- wherever that asset lives -- into
    the bank's own buffer, which is only as big as the fastfile's `loadedAssets.dataSize` (t6zm.exe
    0x4c3a38: an asset past it is refused, and Plutonium prints "Too many sound entries, reduce
    them!"). The Linker counts only the audio it writes, so a loaded row still naming a stock bank's
    asset (`raw\\sound\\...pc.snd`) is uncounted. zombie_coast v71 had 8,825 such rows (1,124
    assets, 120 MB) and lost 2,504 of its sounds, every gun among them.
    """
    external: dict[str, int] = {}
    for table in sorted((Path(zone_raw) / "soundbank").glob("*.aliases.csv")):
        try:
            rows = list(csv.DictReader(io.StringIO(table.read_text(encoding="utf-8", errors="replace"))))
        except OSError:
            continue
        count = sum(1 for r in rows if (r.get("Storage") or "").lower() != "streamed"
                    and (r.get("FileSource") or "").lower().endswith(".snd"))
        if count:
            external[table.name] = count
    return {"external_loaded_rows": external, "ok": not external}


def check_powerup_models(zone_text: str, scripts: Path, loaded: Callable[[str], bool] = lambda _: False) -> dict[str, Any]:
    """
    Does every powerup the port includes have its model? Black Ops II's `_zm_powerups` precaches
    each by name (codport.bo2.zombies_powerups), and no zone a usermap loads has them: zombie_coast
    v68 included nine and shipped none, so every drop drew as the default model. `scripts` is the
    translated server scripts; `loaded` answers whether a zone the game loads with the map has one.
    """
    from codport.bo2.zombies_powerups import included_powerups, powerup_hud_materials, powerup_models

    powerups = included_powerups(sorted(Path(scripts).rglob("*.gsc"))) if Path(scripts).is_dir() else []

    def shipped(kind: str) -> set[str]:
        return {line.split(",", 1)[1].split("//")[0].strip().lower()
                for line in zone_text.splitlines() if line.lower().startswith(kind + ",")}

    models, materials = shipped("xmodel"), shipped("material")
    missing = [m for m in powerup_models(powerups) if m.lower() not in models and not loaded(m)]
    # A HUD icon the runtime zones hold as a material may lack its image there (double points), so
    # only the port's own copy counts for these.
    icons = [m for m in powerup_hud_materials(powerups) if m.lower() not in materials]
    return {"powerups": powerups, "missing": missing + icons, "missing_icons": icons,
            "ok": not missing and not icons}


def _listed(listing: str) -> dict[str, set[str]]:
    """`type,name` lines of a zone listing, by type."""
    out: dict[str, set[str]] = {}
    for line in listing.splitlines():
        if "," in line and not line.startswith((">", "/", "#")):
            kind, _, name = line.partition(",")
            out.setdefault(kind.strip().lower(), set()).add(name.split("//")[0].strip().lstrip(","))
    return out


def check_weapon_files(zone_raw: Path, shipped: dict[str, set[str]] | None = None,
                       runtime: dict[str, set[str]] | None = None) -> dict[str, Any]:
    """
    Does every weapon the project ships (`weapons/<name>`, codport.convert.t5_weapons) draw, and is
    everything it names built with it?

    zombie_coast v66: 19 Black Ops view models were refused over a vertex count read 28 times too
    high, their weapons' `gunModel` was blanked, and 40 guns would have been invisible in hand --
    in a build that otherwise succeeded. A primary or pistol weapon with no view model blocks, as
    does a model or view animation it names that the project does not ship -- or another weapon it
    names (its left hand, alternate mode, spawned grenade): v73's akimbo guns shipped without their
    left-hand weapons and drew one gun on two-handed arms.
    """
    from codport.bo2.weapon_fields import ANIM_FIELDS, MODEL_FIELDS
    from codport.convert.t5_weapons import WEAPON_FIELDS, read_weapon_file

    root = Path(zone_raw)
    invisible: list[str] = []
    missing: list[str] = []
    checked = 0
    # A weapon's model or animation may also come from a donor dump the Linker built into the
    # fastfile (Black Ops II's own guns, v83), or from a zone every map of the mode loads (the Ray Gun
    # Mark II's view model and animations are in patch_zm).
    shipped = shipped or {}
    runtime = runtime or {}

    def elsewhere(kind: str, name: str) -> bool:
        return name in shipped.get(kind, ()) or name in runtime.get(kind, ())

    for path in sorted((root / "weapons").glob("*")) if (root / "weapons").is_dir() else []:
        if not path.is_file():
            continue
        checked += 1
        fields = read_weapon_file(path)
        if fields.get("inventoryType", "primary") == "primary" and fields.get("weaponType") == "bullet" \
                and not fields.get("gunModel", "").strip():
            invisible.append(path.name)
        for key in MODEL_FIELDS:
            name = fields.get(key, "").strip()
            if name and key != "handModel" and not (root / "xmodel" / f"{name}.json").is_file() \
                    and not elsewhere("xmodel", name):
                missing.append(f"{path.name}.{key}={name}")
        for key in ANIM_FIELDS:
            name = fields.get(key, "").strip()
            if name and not (root / "xanim" / f"{name}.cpxa").is_file() and not elsewhere("xanim", name):
                missing.append(f"{path.name}.{key}={name}")
        for key in WEAPON_FIELDS:
            name = fields.get(key, "").strip()
            if name and not (root / "weapons" / name).is_file() and not elsewhere("weapon", name):
                missing.append(f"{path.name}.{key}={name}")
    return {"checked": checked, "invisible": invisible, "missing": missing[:60],
            "missing_count": len(missing), "ok": not invisible and not missing}


def _stock_materials() -> dict[str, str]:
    """Black Ops II's own materials and their technique sets, from the learned database."""
    from codport.bo2.db import default_cache_path

    try:
        data = json.loads(default_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dict(data.get("stock_materials") or {})


def check_material_behaviour(
    zone_raw: Path, source_materials: Path, stock: dict[str, str] | None = None
) -> dict[str, Any]:
    """
    Does every shipped material keep its source shader's behaviour?

    A one-purpose Black Ops II set (projected decal, flag, tree canopy, objective, a Shader
    Workshop effect) or the other lighting (lit for unlit, unlit for lit) renders something else
    entirely: zombie_coast v64's ice-cliff and snow-grime cards, lit blends in Black Ops, drew solid
    black on `mc_projecteddecal`. The rule is `techsets.behaviour_compatible`, the one the matcher
    applies; this checks what shipped.

    `stock` is Black Ops II's own materials (name -> technique set). A material Black Ops II ships
    under the same name is answered by Treyarch: v68's `mc/mtl_fx_shell_alpha`, a lit blend in Black
    Ops, is `mc_sw4_3d_viewmodel_transparent` in Black Ops II too (the ejected casing is drawn with
    the view model), and the rule alone blocked it.
    """
    from codport.bo2.techsets import behaviour_compatible

    stock = stock or {}

    wrong: list[dict[str, str]] = []
    checked = 0
    root = Path(zone_raw) / "materials"
    for path in sorted(root.rglob("*.json")) if root.is_dir() else []:
        name = path.relative_to(root).with_suffix("").as_posix()
        source_path = Path(source_materials) / f"{name}.json"
        try:
            port = json.loads(path.read_text(encoding="utf-8"))
            source = json.loads(source_path.read_text(encoding="utf-8")) if source_path.is_file() else None
        except (OSError, ValueError):
            continue
        if source is None:
            continue
        checked += 1
        have, chose = str(source.get("techniqueSet", "")), str(port.get("techniqueSet", ""))
        if not (have and chose):
            continue
        # A distortion and any other shader are not the same thing whoever answered: Black Ops II's own
        # `gfx_fxt_fx_distortion_water` is a tinted sprite, and Black Ops' distortion on it drew its
        # colour, (0, 0, 255), as a blue cloud before the V-R11 (v173).
        kind_differs = ("distortion" in have.lower()) != ("distortion" in chose.lower())
        # A scope lens on Black Ops II's lens set is chosen on purpose (codport.convert.materials.scope_lens_techset).
        from codport.convert.materials import SCOPE_LENS_TECHSET_PREFIX, scope_lens_techset
        from types import SimpleNamespace

        if chose.startswith(SCOPE_LENS_TECHSET_PREFIX) and scope_lens_techset(
                SimpleNamespace(name=name, source_techset=have), SimpleNamespace(techsets={chose: 1})) == chose:
            continue
        if kind_differs or (stock.get(name) != chose and not behaviour_compatible(have, chose)):
            wrong.append({"material": name, "source": have, "port": chose})
    return {"checked": checked, "wrong": wrong, "ok": not wrong}


def check_world_layers(source: WorldPackage, port: WorldPackage) -> dict[str, Any]:
    """
    Are Black Ops' layered world surfaces drawn with their layers, and does the world keep its
    vertex colour?

    zombie_coast v62 drew 326 layered materials (15% of its world) as their base layer only, so
    the snow, ice and dirt blended over its rock and floors never appeared; and every world vertex
    was opaque white (OpenAssetTools' glTF attributes did not list COLOR_0). A layered surface is
    now its base plus one copy per layer (codport.convert.world_layers), so the port's triangles on
    each layer material exceed that material's own surfaces by the layer copies.

    Only meaningful for a Black Ops source with its layer data dumped; otherwise not applicable.
    """
    from codport.convert.world_layers import layered_parts

    applicable = source.source_game.lower() == "t5" and source.vertex_layer_data.present

    def surfaces(package: WorldPackage):
        names = list(package.materials)
        for record in package.surfaces.records(SURFACE):
            flags = int(record[8])
            if flags & 0x04 or flags & 0x08:  # sky, no-draw
                continue
            index = int(record[0])
            yield (names[index] if 0 <= index < len(names) else ""), int(record[3]), record

    own: dict[str, int] = {}
    expected_layers: dict[str, int] = {}
    source_tinted = source_vertices = 0
    vertex_data = source.vertices.path.read_bytes() if source.vertices.present else b""
    for name, triangles, record in surfaces(source):
        parts = layered_parts(name)
        if parts is None:
            own[name] = own.get(name, 0) + triangles
            first, count = int(record[1]), int(record[2])
            for v in range(first, first + count):
                colour = vertex_data[v * VERTEX.size + 40: v * VERTEX.size + 44]
                source_vertices += 1
                source_tinted += colour != b"\xff\xff\xff\xff"
        else:
            for layer in parts[1][1:]:
                expected_layers[layer] = expected_layers.get(layer, 0) + triangles

    port_by_material: dict[str, int] = {}
    for name, triangles, _ in surfaces(port):
        port_by_material[name] = port_by_material.get(name, 0) + triangles
    drawn_layers = sum(max(0, port_by_material.get(m, 0) - own.get(m, 0)) for m in expected_layers)
    expected = sum(expected_layers.values())

    port_colours = port.vertices.path.read_bytes() if port.vertices.present else b""
    port_tinted = sum(
        1 for offset in range(40, len(port_colours), VERTEX.size)
        if port_colours[offset: offset + 4] != b"\xff\xff\xff\xff"
    )
    source_share = source_tinted / source_vertices if source_vertices else 0.0
    colours_ok = source_share < 0.001 or port_tinted > 0
    layers_ok = expected == 0 or drawn_layers >= 0.9 * expected
    return {
        "applicable": applicable,
        "source_layer_triangles": expected,
        "port_layer_triangles": drawn_layers,
        "source_tinted_vertex_share": round(source_share, 4),
        "port_tinted_vertices": port_tinted,
        "ok": not applicable or (layers_ok and colours_ok),
    }


_USING_ANIMTREE = re.compile(r'#using_animtree\s*\(\s*"(\w+)"\s*\)\s*;', re.I)
#: `%anim`, not the modulo operator (`a % b`, `x%2`).
_ANIM_REFERENCE = re.compile(r"(?<![\w)\]])%([A-Za-z_]\w*)")
_ASD_STATE = re.compile(r"^(\w+)\s*:[^\n]*\n\{(.*?)\n\}", re.S | re.M)


def script_animtree_references(sources: Path, suffixes: tuple[str, ...] = (".gsc", ".csc"),
                               shipped: set[str] | None = None) -> dict[str, set[str]]:
    """
    Animtree (lower case) -> the animations scripts (`suffixes`) reference under its declaration. With
    `shipped` (the zone's script entries, lower case), only those scripts: a previous build's leftovers in
    the mirror are not in the map (a multiplayer zombie_coast's zipline client script, v1 of that build).
    """
    refs: dict[str, set[str]] = {}
    for path in sorted(p for suffix in suffixes for p in Path(sources).rglob(f"*{suffix}")):
        if shipped is not None and path.relative_to(sources).as_posix().lower() not in shipped:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        text = re.sub(r"//[^\n]*", "", text)
        declarations = list(_USING_ANIMTREE.finditer(text))
        for i, declaration in enumerate(declarations):
            end = declarations[i + 1].start() if i + 1 < len(declarations) else len(text)
            code = re.sub(r'"(?:[^"\\]|\\.)*"', '""', text[declaration.end():end])
            names = set(_ANIM_REFERENCE.findall(code))
            refs.setdefault(declaration.group(1).lower(), set()).update(n.lower() for n in names)
    return refs


def animstatedef_animations(asd: str) -> dict[str, list[str]]:
    """State -> the animation of each of its entries (an aliased entry's is its last word)."""
    states: dict[str, list[str]] = {}
    for match in _ASD_STATE.finditer(asd.replace("\r\n", "\n")):
        entries = [line.split()[-1] for line in match.group(2).split("\n")
                   if line.strip() and not line.strip().startswith("//")]
        states[match.group(1)] = entries
    return states


def check_animstatedefs(zone_raw: Path, sources: Path, shipped_scripts: set[str] | None = None) -> dict[str, Any]:
    """
    Does every animation a shipped state machine names exist in its animtree at runtime?

    Black Ops II builds a script animtree from the animations the compiled scripts reference with
    `%` under `#using_animtree`, not from the `.atr`, and parses a state machine against that tree.
    zombie_coast v54's boss aitype referenced only stock zm_nuked's 272 animations, and the map
    failed to load: `BG_AnimStateDef_Parse: state 'zm_idle' has subState with anim
    'ai_zombie_boss_idle_a_coast' that was not found in its animtree`. Only state machines a
    shipped script's tree declares are parsed by the game; a reference outside the tree's `.atr`
    (when the port ships it) fails the script link.
    """
    from codport.bo2.carried_animtrees import tree_leaves

    refs = script_animtree_references(sources, shipped=shipped_scripts)
    unreferenced: dict[str, list[str]] = {}
    outside_tree: dict[str, list[str]] = {}
    checked: list[str] = []
    for asd_path in sorted((Path(zone_raw) / "animstatedefs").glob("*.asd")):
        tree = asd_path.stem.lower()
        if tree not in refs:
            continue
        checked.append(asd_path.stem)
        states = animstatedef_animations(asd_path.read_text(encoding="utf-8", errors="replace"))
        missing = sorted({f"{state}: {anim}" for state, anims in states.items() for anim in anims
                          if anim.lower() not in refs[tree]})
        if missing:
            unreferenced[asd_path.stem] = missing
    for tree, names in sorted(refs.items()):
        atr = Path(zone_raw) / "animtrees" / f"{tree}.atr"
        if not atr.is_file():
            continue
        leaves = {n.lower() for _, n in tree_leaves(atr.read_text(encoding="utf-8", errors="replace"))}
        outside = sorted(n for n in names if n not in leaves)
        if outside:
            outside_tree[tree] = outside
    # An animation a shipped tree lists twice fails the script link: `Server script compile error:
    # duplicate animation 'ai_zombie_boss_emerge_from_water'` (zombie_coast v57).
    duplicates: dict[str, list[str]] = {}
    for atr in sorted((Path(zone_raw) / "animtrees").glob("*.atr")):
        seen: dict[str, int] = {}
        for _, name in tree_leaves(atr.read_text(encoding="utf-8", errors="replace")):
            seen[name.lower()] = seen.get(name.lower(), 0) + 1
        twice = sorted(n for n, count in seen.items() if count > 1)
        if twice:
            duplicates[atr.stem] = twice
    shipped = {p.stem.lower() for p in (Path(zone_raw) / "animtrees").glob("*.atr")}
    client_only = client_animations_missing_on_server(sources, shipped, shipped_scripts)
    return {
        "state_machines": checked,
        "unreferenced": {k: v[:40] for k, v in unreferenced.items()},
        "unreferenced_count": sum(len(v) for v in unreferenced.values()),
        "references_outside_tree": {k: v[:40] for k, v in outside_tree.items()},
        "duplicate_animations": {k: v[:40] for k, v in duplicates.items()},
        "client_missing_on_server": {k: v[:40] for k, v in client_only.items()},
        "ok": not unreferenced and not outside_tree and not duplicates and not client_only,
    }


def client_animations_missing_on_server(sources: Path, shipped_trees: set[str],
                                        shipped_scripts: set[str] | None = None) -> dict[str, list[str]]:
    """
    Tree -> animations client scripts reference that no server script does (lower case).

    The client's tree must be a subset of the server's: `Client Script uses anim
    'pb_zombie_zipline_loop' from tree 'zombie_coast' that doesn't exist on the server` (zombie_coast
    v58 -- the zipline's client script travelled, its server half was rebuilt without the tree).
    Only trees the port ships are checked; a stock tree's server references are the game's own.
    """
    server = script_animtree_references(sources, (".gsc",), shipped_scripts)
    client = script_animtree_references(sources, (".csc",), shipped_scripts)
    missing: dict[str, list[str]] = {}
    for tree, names in sorted(client.items()):
        if tree not in shipped_trees:
            continue
        absent = sorted(names - server.get(tree, set()))
        if absent:
            missing[tree] = absent
    return missing


def check_traversal_scripts(zone_raw: Path, zone_text: str, runtime_contained: dict[str, set[str]]) -> dict[str, Any]:
    """
    Does every traversal a path node names load a script?

    A negotiation node names its animscript; the game loads `maps/mp/animscripts/traverse/<name>`,
    truncating the path to 63 characters first, and links a stub when nothing is there -- zombies
    then never take that jump (zombie_coast v57: `zombie_jump_up_to_climb_reverse_coast` was looked
    for as `..._reverse_co`).
    """
    from codport.bo2.pathdata import read_path_data
    from codport.bo2.traversals import traversal_script_path

    blob = Path(zone_raw) / "BSP" / "map_pathdata.bin"
    if not blob.is_file():
        return {"checked": 0, "missing": {}, "ok": True}
    data = read_path_data(blob)
    names = sorted({data.strings[n.names[4]] for n in data.nodes
                    if 0 <= n.names[4] < len(data.strings) and data.strings[n.names[4]]})
    shipped = {line.split(",", 1)[1].split("//", 1)[0].strip().lower()
               for line in zone_text.splitlines() if line.strip().lower().startswith("script,")}
    stock = {s.lower() for kind in ("script", "scriptparsetree") for s in runtime_contained.get(kind, ())}
    missing = {name: traversal_script_path(name) for name in names
               if traversal_script_path(name).lower() not in shipped | stock}
    return {"checked": len(names), "missing": missing, "ok": not missing}


def check_brush_corners(package: WorldPackage) -> dict[str, Any]:
    """
    Does every collision brush carry its corners?

    Black Ops II collides physics bodies with brushes by GJK through the brush's corners, and its
    support function (`gjk_brush_t`, t6zm.exe 0x6b8350) reads the first corner before checking the
    count: zombie_coast v59 crashed there (0xC0000005 at 0x6b836b, count 0, corners null) on one of
    the 110 brushes Black Ops stored no corners for.
    """
    from codport.formats.worldpkg import BRUSH

    brushes = package.clip_brushes
    if not brushes.present:
        return {"brushes": 0, "without_corners": 0, "solid_without_corners": 0, "ok": True}
    records = list(brushes.records(BRUSH))
    bare = [r for r in records if r[21] == 0]
    return {
        "brushes": len(records),
        "without_corners": len(bare),
        "solid_without_corners": sum(1 for r in bare if r[3] & 1),
        "ok": not bare,
    }


def check_model_bone_boxes(port_models: Path, source_models: Path) -> dict[str, Any]:
    """
    Does every linked model carry its source's per-bone hit boxes?

    Bullets hit a model's bone boxes and the hit location comes from the bone. The linker's own
    boxes were model-space and always held the origin, so they reached the feet: zombie_coast
    (2026-10-03) had oversized hitboxes and head kills scoring 60 instead of 100.
    """
    missing: list[str] = []
    compared = 0
    for path in sorted(Path(port_models).glob("*.json")):
        source = Path(source_models) / path.name
        if not source.is_file():
            continue
        try:
            wanted = json.loads(source.read_text(encoding="utf-8")).get("boneInfo") or {}
            have = json.loads(path.read_text(encoding="utf-8")).get("boneInfo") or {}
        except (OSError, ValueError):
            continue
        if not wanted:
            continue
        compared += 1
        if set(wanted) - set(have):
            missing.append(path.stem)
    return {"compared": compared, "missing_count": len(missing), "missing": missing[:20], "ok": not missing}


def check_model_draw_distance(port_models: Path, source_models: Path) -> dict[str, Any]:
    """
    Does every linked model draw as far out as its source?

    Both games cull a model beyond its last LOD's distance. zombie_coast v50 dropped LODs from
    160 models without stretching the one left, so zombies vanished at 300 units and the ship's
    windows at 500 (models.extend_lod_ranges).
    """
    def last_distance(path: Path) -> float | None:
        try:
            lods = json.loads(path.read_text(encoding="utf-8")).get("lods") or []
        except (OSError, ValueError):
            return None
        values = [float(l.get("distance") or 0.0) for l in lods]
        return max(values) if values else None

    from codport.bo2.native_world import FOV_LOD_COMPENSATION

    shorter: list[dict[str, Any]] = []
    compared = 0
    for path in sorted(Path(port_models).glob("*.json")):
        source = Path(source_models) / path.name
        if not source.is_file():
            continue
        port, original = last_distance(path), last_distance(source)
        if port is None or original is None:
            continue
        compared += 1
        # Black Ops II culls at distance * 2.1186 * tanHalfFovY, so the last LOD carries the wide-view
        # margin (native_world.FOV_LOD_COMPENSATION; v129 at 120 degrees: levers, boat and rocks vanished).
        if port + 1.0 < original * FOV_LOD_COMPENSATION:
            shorter.append({"model": path.stem, "port": port, "source": original})
    return {"compared": compared, "culled_early_count": len(shorter), "culled_early": shorter[:20],
            "ok": not shorter}


def check_ported_materials(zone_raw: Path) -> dict[str, Any]:
    """
    Does every material drawn with Black Ops' own shaders read what those shaders expect?

    * No Black Ops II stock depth prepass in a ported set: Black Ops draws none for such a set, and a
      surface its own shader moves fails the depth test against the frozen stock copy and shows black
      (v129's swinging tarps).
    * No image the converter rewrote for Black Ops II's stock shaders (a packed specular map greyed in
      place, images._neutral_packed_specular): a ported shader reads it by channel and goes near black
      (v129's power-ups, M1911, ice and grates).
    * A material reading the frame copy asks Black Ops II to make it (gameFlags 0x400 or 0x800,
      R_SetupNeedResolve); without, it reads a stale copy (v129's glowing shallows).
    """
    zone_raw = Path(zone_raw)
    # zone_raw is <workspace>/bo2/zone_raw/<map>.
    neutral_dir = zone_raw.parents[2] / "converted" / "textures" if len(zone_raw.parents) > 2 else None
    neutral = ({p.name[: -len(".neutral.dds")] for p in neutral_dir.glob("*.neutral.dds")}
               if neutral_dir is not None and neutral_dir.is_dir() else set())
    stock_prepass: dict[str, bool] = {}
    reads_frame: dict[str, bool] = {}
    frozen, rewritten, stale = [], [], []
    for path in sorted((zone_raw / "materials").rglob("*.json")):
        try:
            material = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        techset = str(material.get("techniqueSet") or "")
        if not techset.startswith("codport_"):
            continue
        if techset not in stock_prepass:
            try:
                techniques = json.loads((zone_raw / "techniquesets" / f"{techset}.json").read_text(
                    encoding="utf-8")).get("techniques") or []
            except (OSError, ValueError):
                techniques = []
            first = techniques[0] if techniques else None
            ported = any(str((t or {}).get("name") or "").startswith("codport_technique_") for t in techniques)
            # Any prepass at all: one whose coverage differs from the lit pass leaves black pixels (v130 grates).
            stock_prepass[techset] = bool(ported and first)
            # Only a 3D material's frame read needs gameFlags 0x400/0x800 (R_SetupNeedResolve walks the scene's
            # draw lists). A 2D one -- a filter or HUD pass, its one technique in the 2D slot -- asks through its
            # technique flags alone: Black Ops II's own digital_noise_filter_qrdrone (technique flags 0x41) and
            # generic_filter_scope carry no gameFlags. Held to the 3D rule, the cel shading filter blocked v135.
            only_2d = [i for i, t in enumerate(techniques) if t] == [2]
            reads_frame[techset] = not only_2d and any(int((t or {}).get("flags") or 0) & 0x3 for t in techniques)
        name = str(path.relative_to(zone_raw / "materials").with_suffix("")).replace("\\", "/")
        if stock_prepass[techset]:
            frozen.append(name)
        flags = {str(f) for f in material.get("gameFlags") or []}
        if reads_frame[techset] and not flags & {"400", "800"}:
            stale.append(name)
        for texture in material.get("textures") or []:
            image = str(texture.get("image") or "")
            # A red-and-blue-black pack read as an rgb colour keeps the neutral grey on purpose
            # (shader_port.PACKED_COLOUR_PREFIX; read as it is, it is pure green).
            if image in neutral and not image.startswith("~$black-r&"):
                rewritten.append(f"{name}: {texture.get('image')}")
    return {"stock_prepass_count": len(frozen), "stock_prepass": frozen[:20],
            "rewritten_image_count": len(rewritten), "rewritten_images": rewritten[:20],
            "stale_frame_count": len(stale), "stale_frame": stale[:20],
            "ok": not (frozen or rewritten or stale)}


def check_static_model_collision(package: WorldPackage) -> dict[str, Any]:
    """
    Whether the shipped clipmap's static models are shaped like a stock map's.

    Measured on stock mp_nuketown_2020: every clipmap static model's contents equal its
    model's contents (1,712 of 1,712) and every listed model has collision surfaces.
    A port that lists placements whose models have no surfaces, or contents of 1 over a
    model with 0, has props that draw but do not collide. Read from the fastfile's own
    dump, so it reports what shipped rather than what the converter meant.
    """
    clip = package.clip or {}
    rows = clip.get("staticModelContents") or []
    placements = sum(int(r.get("count", 0)) for r in rows)
    differ = sum(int(r.get("count", 0)) for r in rows if r.get("placementContents") != r.get("modelContents"))
    zero_model = sum(int(r.get("count", 0)) for r in rows if not r.get("modelContents"))
    try:
        collision = package.read_static_model_collision()
        error = ""
    except Exception as exc:  # a corrupt side-car is reported, not raised
        collision, error = {}, str(exc)
    without = sorted(str(e.get("name")) for e in collision.values() if not e.get("collSurfs"))
    triangles = sum(len(s.get("tris") or []) for e in collision.values() for s in e.get("collSurfs") or [])
    recorded = bool(rows)
    return {
        "recorded": recorded,
        "placements": placements,
        "contents_differ_from_model": differ,
        "placements_over_models_with_zero_contents": zero_model,
        "listed_models": len(collision),
        "listed_models_without_surfaces": len(without),
        "examples_without_surfaces": without[:10],
        "model_collision_triangles": triangles,
        "error": error,
        "ok": recorded and not error and differ == 0 and not without and placements > 0,
    }


def _call_arguments(text: str, name: str) -> list[tuple[int, int]]:
    """(line, argument count) of every call to `name` in GSC text, counting top-level commas."""
    found: list[tuple[int, int]] = []
    for m in re.finditer(rf"\b{re.escape(name)}\s*\(", text, re.I):
        depth, count, at, empty = 1, 1, m.end(), True
        in_string = False
        while at < len(text) and depth:
            ch = text[at]
            if in_string:
                if ch == "\\":
                    at += 1
                elif ch == '"':
                    in_string = False
            elif ch == '"':
                in_string, empty = True, False
            elif ch in "([{":
                depth, empty = depth + 1, False
            elif ch in ")]}":
                depth -= 1
            elif ch == "," and depth == 1:
                count += 1
            elif not ch.isspace():
                empty = False
            at += 1
        found.append((text.count("\n", 0, m.start()) + 1, 0 if empty else count))
    return found


#: Effects whose colours are warm by nature, to read the shipped colour byte order from.
WARM_EFFECT_WORDS = ("fire", "flame", "exp", "ember", "spark")


def check_fx_colour_order(dump_root: Path) -> dict[str, Any]:
    """
    Whether the shipped effects' colours are in Black Ops II's order, red first.

    Black Ops keeps effect colours blue first (D3DCOLOR). Over the fire, explosion and spark effects
    of both games Black Ops' samples run blue-first 972 to 139 and Black Ops II's red-first 2,681 to
    175; zombie_coast v73 copied Black Ops' bytes verbatim and its explosions burned blue. Read from
    the built fastfile's own effect dump (`fxpkg/*/vis_samples.bin`, 48-byte samples, base and
    amplitude colour at 0 and 24).
    """
    red = blue = effects = 0
    for path in sorted(Path(dump_root).glob("fxpkg/*/vis_samples.bin")):
        if not any(word in path.parent.name.lower() for word in WARM_EFFECT_WORDS):
            continue
        data = path.read_bytes()
        effects += 1
        for offset in range(0, len(data) - 47, 48):
            r, _, b = data[offset], data[offset + 1], data[offset + 2]
            if r > b + 20:
                red += 1
            elif b > r + 20:
                blue += 1
    judged = effects > 0 and red + blue >= 50
    return {"warm_effects": effects, "red_first_samples": red, "blue_first_samples": blue,
            "judged": judged, "ok": not judged or red > blue}


#: Black Ops II's FX_ELEM_USE_ITEM_CLIP (the decomp's FxElemDefFlags). Stock zm_nuked, zm_tomb and
#: the other shipped effects set it on 6 of 3,941 elements; Black Ops keeps a flag of its own there on
#: about a quarter of its elements (1,336 of 5,082), so an effect copied with its flags unmoved shows it.
FX_ELEM_USE_ITEM_CLIP = 0x4000
FX_ITEM_CLIP_MAX_SHARE = 0.02


def check_fx_flag_layout(dump_root: Path) -> dict[str, Any]:
    """
    Whether the shipped effects' element flags are in Black Ops II's layout.

    Black Ops II moved its FxElemDef flags (collision, die-on-touch, draw-past-fog and
    draw-with-viewmodel one bit up, thermal two) and has no counterpart for some of Black Ops' bits;
    FxLoaderT6 moves a T5 package's flags (T5_ELEM_FLAG_BITS). zombie_coast v74 shipped them
    verbatim and the egg's sky beam (fx_zmb_coast_beam_vert_shaft) never showed. Read from the built
    fastfile's own effect dump: the share of elements with FX_ELEM_USE_ITEM_CLIP set.
    """
    elements = item_clip = 0
    examples: list[str] = []
    for path in sorted(Path(dump_root).glob("fxpkg/*/effect.json")):
        try:
            effect = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for element in effect.get("elements") or []:
            elements += 1
            if int(element.get("flags", 0)) & FX_ELEM_USE_ITEM_CLIP:
                item_clip += 1
                if len(examples) < 10 and effect.get("name") not in examples:
                    examples.append(effect.get("name"))
    judged = elements >= 200
    share = item_clip / elements if elements else 0.0
    return {"elements": elements, "item_clip_elements": item_clip, "share": round(share, 4), "examples": examples,
            "judged": judged, "ok": not judged or share <= FX_ITEM_CLIP_MAX_SHARE}


def check_duck_references(zone_raw: Path) -> dict[str, Any]:
    """
    Every alias `Duck` names a duck some bank of the zone lists, and every listed duck has its `.duk`.
    Black Ops II fails the whole bank over a listed duck without a file; an alias naming no loaded duck
    ducks nothing. zombie_coast v74 shipped no ducks at all (the fork's dumper did not write Black
    Ops' snapshots); v76 carries them (codport.convert.source_audio.carry_ducks).
    """
    folder = Path(zone_raw) / "soundbank"
    listed: set[str] = set()
    missing_files: list[str] = []
    for path in sorted(folder.glob("*.ducklist.csv")):
        for name in path.read_text(encoding="utf-8", errors="replace").splitlines()[1:]:
            name = name.strip().strip('"')
            if not name:
                continue
            listed.add(name.lower())
            if not (folder / "ducks" / f"{name}.duk").is_file():
                missing_files.append(name)
    named: dict[str, int] = {}
    for path in sorted(folder.glob("*.aliases.csv")):
        for row in csv.DictReader(io.StringIO(path.read_text(encoding="utf-8", errors="replace"))):
            duck = (row.get("Duck") or "").strip()
            if duck:
                named[duck.lower()] = named.get(duck.lower(), 0) + 1
    unlisted = sorted(d for d in named if d not in listed)
    return {"ducks_listed": len(listed), "aliases_with_duck": sum(named.values()), "unlisted": unlisted[:20],
            "unlisted_count": len(unlisted), "missing_files": missing_files, "ok": not unlisted and not missing_files}


def check_inaudible_aliases(zone_raw: Path) -> dict[str, Any]:
    """
    Sound aliases the engine can never be heard playing: 3d with a maximum distance of 0.

    Stock zm_nuked has none of its 10,550. zombie_coast v73 had 1,164 -- every Black Ops 2d sound
    (the player's own shots and reloads, the blizzard, power-on, music stings), because the Black Ops
    dumper wrote every alias 3d while 2d sounds carry no distance.
    """
    silent: list[str] = []
    rows = 0
    for path in sorted((Path(zone_raw) / "soundbank").glob("*.aliases.csv")):
        reader = csv.reader(io.StringIO(path.read_text(encoding="utf-8", errors="replace")))
        header = next(reader, [])
        try:
            name, pan, dist = header.index("Name"), header.index("PanType"), header.index("DistMaxDry")
        except ValueError:
            continue
        for row in reader:
            if len(row) <= max(name, pan, dist) or not row[name] or row[name].startswith("#"):
                continue
            rows += 1
            if row[pan].strip() == "3d" and row[dist].strip() in ("", "0", "0.0"):
                silent.append(row[name])
    names = sorted(set(silent))
    return {"rows": rows, "inaudible_rows": len(silent), "inaudible_aliases": len(names), "examples": names[:20],
            "ok": not silent}


def check_alias_storage(zone_raw: Path) -> dict[str, Any]:
    """
    Sound aliases looked up in a bank their audio is not in. Black Ops II finds a streamed or primed
    alias among the `.sabs` entries (FLAC) and a loaded one among the `.sabl` entries (WAV): zombie_coast
    v145's three primed aliases had WAV audio, so "Unable to find sound bank entry for streamed sound"
    and George's beam and water exits were silent.
    """
    wrong: list[str] = []
    rows = 0
    for path in sorted((Path(zone_raw) / "soundbank").glob("*.aliases.csv")):
        for row in csv.DictReader(io.StringIO(path.read_text(encoding="utf-8", errors="replace"))):
            name = (row.get("Name") or "").strip()
            source = (row.get("FileSource") or "").strip().lower()
            storage = (row.get("Storage") or "").strip().lower()
            if not name or name.startswith("#") or not source:
                continue
            rows += 1
            if storage in ("streamed", "primed") and not source.endswith(".flac"):
                wrong.append(f"{name} ({storage}, {source.rsplit('.', 1)[-1]})")
            elif storage == "loaded" and source.endswith(".flac"):
                wrong.append(f"{name} (loaded, flac)")
    return {"rows": rows, "mismatched": len(wrong), "examples": wrong[:20], "ok": not wrong}


def check_image_name_collisions(zone_raw: Path, donor_roots: list[Path], source_roots: list[Path]) -> dict[str, Any]:
    """
    Images shipped under the name of a Black Ops II image with other contents. A map's image replaces the
    game's own of its name for everything loaded with it: Black Ops' `fxt_fire_gas_flash` (recovered from
    its shared zones) drew the Pack-a-Punched Black Ops II guns' flash as black squares through v156.
    Only the source's images (`source_roots`: the map's dump and the recovered images) are checked; the
    port's own HUD icons replace Black Ops II's on purpose.
    """
    import hashlib

    def digest(path: Path) -> str:
        return hashlib.sha1(path.read_bytes()).hexdigest()

    donors: dict[str, list[Path]] = {}
    for root in donor_roots:
        folder = Path(root) / "images"
        if folder.is_dir():
            for path in folder.glob("*.iwi"):
                donors.setdefault(path.stem.lower(), []).append(path)
    source = {p.stem.lower() for root in source_roots if Path(root).is_dir() for p in Path(root).glob("*")}
    clashes: list[str] = []
    checked = 0
    for path in sorted((Path(zone_raw) / "images").glob("*.iwi")):
        copies = donors.get(path.stem.lower())
        if not copies or path.stem.lower() not in source:
            continue
        checked += 1
        own = digest(path)
        if all(digest(c) != own for c in copies):
            clashes.append(path.stem)
    return {"checked": checked, "clashing": len(clashes), "examples": clashes[:30], "ok": not clashes}


def check_zombies_class_options(scripts: Path) -> dict[str, Any]:
    """
    Server calls to `calcweaponoptions` with exactly two arguments. Black Ops II reads those as a
    multiplayer class and slot and looks the camo up in `customClass` stats (t6zm.exe 0x820a90 ->
    0x794780), which a zombies game does not have: zombie_coast v73 crashed giving the nesting dolls.
    """
    hits: list[str] = []
    for path in sorted(Path(scripts).rglob("*.gsc")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group().count("\n"), text, flags=re.S)
        text = re.sub(r"//[^\n]*", "", text)
        for line, count in _call_arguments(text, "calcweaponoptions"):
            if count == 2:
                hits.append(f"{path.relative_to(scripts).as_posix()}:{line}")
    return {"two_argument_calls": hits, "ok": not hits}


def _call_argument_texts(text: str, name: str) -> list[tuple[int, int, list[str]]]:
    """(line, offset, top-level argument texts) of every call to `name` in GSC text."""
    found: list[tuple[int, int, list[str]]] = []
    for m in re.finditer(rf"(?<![\w\\:]){re.escape(name)}\s*\(", text, re.I):
        depth, at, start, args = 1, m.end(), m.end(), []
        in_string = False
        while at < len(text) and depth:
            ch = text[at]
            if in_string:
                if ch == "\\":
                    at += 1
                elif ch == '"':
                    in_string = False
            elif ch == '"':
                in_string = True
            elif ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
                if not depth:
                    args.append(text[start:at].strip())
            elif ch == "," and depth == 1:
                args.append(text[start:at].strip())
                start = at + 1
            at += 1
        found.append((text.count("\n", 0, m.start()) + 1, m.start(), [a for a in args if a] if args != [""] else []))
    return found


def _function_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) offsets of each top-level `{ ... }` body in GSC text."""
    spans: list[tuple[int, int]] = []
    depth, at, begin, in_string = 0, 0, 0, False
    while at < len(text):
        ch = text[at]
        if in_string:
            if ch == "\\":
                at += 1
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch == "{":
            if not depth:
                begin = at
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if not depth:
                spans.append((begin, at))
        at += 1
    return spans


def check_animation_call_shapes(scripts: Path) -> dict[str, Any]:
    """
    Animation calls left in Black Ops' shape, which Black Ops II runs to a script error that ends the
    thread (codport.bo2.ai_states):

    * a server `animscripted` in Black Ops' actor shape: more than 5 arguments, or 5 with a string (the
      notify) first -- Black Ops II's actor form is `( origin, angles, state [, substate] )`;
    * `getanimlength` of a string -- a state name, directly or through a variable the same function
      set to one: it takes an xanim only.

    zombie_coast v74: the V-R11's `animscripted( "zombie_react", ... )` ended its thread before the
    human ran for the lighthouse (the egg's last step), and George's surfacing read
    `getAnimLength( emerge_anim )` of a state.
    """
    animscripted: list[str] = []
    lengths: list[str] = []
    for path in sorted(Path(scripts).rglob("*.gsc")) + sorted(Path(scripts).rglob("*.csc")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group()), text, flags=re.S)
        text = re.sub(r"//[^\n]*", lambda m: " " * len(m.group()), text)
        where = path.relative_to(scripts).as_posix()
        if path.suffix == ".gsc":
            for line, _, args in _call_argument_texts(text, "animscripted"):
                # A string first with four arguments can be a script model's ( notify, origin,
                # angles, anim ); with five or more it is only ever Black Ops' actor form.
                if len(args) > 5 or (len(args) == 5 and args[0].startswith('"')):
                    animscripted.append(f"{where}:{line}")
        spans = _function_spans(text)
        for line, offset, args in _call_argument_texts(text, "getanimlength"):
            if len(args) != 1:
                continue
            arg = args[0]
            if arg.startswith('"'):
                lengths.append(f"{where}:{line}")
                continue
            if not re.fullmatch(r"\w+", arg):
                continue
            body = next((text[a:b] for a, b in spans if a <= offset <= b), "")
            if re.search(rf"(?<![\w.]){re.escape(arg)}\s*=\s*\"", body):
                lengths.append(f"{where}:{line}")
    return {"animscripted": animscripted, "getanimlength": lengths, "ok": not animscripted and not lengths}


#: codport helpers that play or measure an animation and return at once (codport.bo2.ai_states).
_NON_WAITING_HELPERS = frozenset({"codport_animscripted", "codport_animflagged", "codport_anim_length"})
_YIELD = re.compile(r"\b(wait|waittill\w*|waittillframeend|wait_network_frame|flag_wait\w*|trigger_wait|"
                    r"codport_wait_anim_length)\b", re.I)


def check_connect_callbacks(scripts: Path) -> dict[str, Any]:
    """
    Do client scripts register Black Ops connect callbacks through the adapter (codport.gsc.client_connect)?

    Black Ops II's on_player_connect callback passes no local client number; a Black Ops function registered
    straight to it died at once (zombie_coast v164: the flares, power-on burst and Deadshot's client half).
    """
    from codport.gsc.client_connect import CALL

    raw = []
    for path in sorted(Path(scripts).rglob("*.csc")):
        text = path.read_bytes().decode("utf-8", "replace")
        if CALL.search(text):
            raw.append(path.name)
    return {"raw_registrations": raw, "ok": not raw}


def check_client_flags(scripts: Path) -> dict[str, Any]:
    """
    Client-flag registrations and player flag numbers against how Black Ops II delivers them
    (`codport.gsc.clientflag_guard`): every registration in a client script goes through a change-only
    wrapper, and no player flag sits on a bit the engine writes itself.
    """
    from codport.gsc.clientflag_guard import ENGINE_PLAYER_FLAG_BITS, PREFIX, _LEVEL_INT, _PLAYER_REGISTER

    unguarded: list[str] = []
    texts: list[str] = []
    for path in sorted(Path(scripts).rglob("*")):
        if path.suffix.lower() not in (".gsc", ".csc"):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        texts.append(text)
        if path.suffix.lower() == ".csc":
            for match in re.finditer(r"register_clientflag_callback\([^;]*?,\s*([\w\\]*::\s*\w+)\s*\)", text):
                if PREFIX not in match.group(1):
                    unguarded.append(f"{path.name}: {match.group(1)}")
    names = {n for t in texts for n in _PLAYER_REGISTER.findall(t)}
    values = {n: int(v) for t in texts for n, v in _LEVEL_INT.findall(t) if n in names}
    engine_bits = [f"{n} = {v}" for n, v in sorted(values.items()) if v in ENGINE_PLAYER_FLAG_BITS]
    return {"unguarded": unguarded, "engine_bits": engine_bits, "ok": not unguarded and not engine_bits}


def check_loops_yield(scripts: Path) -> dict[str, Any]:
    """
    Loops left with nothing that waits after a call in them was removed as unresolvable.

    Black Ops II ends such a thread as an infinite loop, or the server hangs first: zombie_coast
    v77's egg dancer (`beat_break`) had lost `zombie_shared::wait_anim_length`, its only wait. A loop
    body with a removal comment, no wait, and no call into a script function (which could wait) is
    flagged. The translator adds `wait 0.05;` to such loops (`_keep_loops_yielding`).
    """
    hits: list[str] = []
    header = re.compile(r"\b(while|for)\s*\(")
    for path in sorted(Path(scripts).rglob("*.gsc")) + sorted(Path(scripts).rglob("*.csc")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        defined = {m.group(1).lower() for m in re.finditer(r"^(\w+)\s*\([^)\n]*\)\s*$", text, re.M)}
        for m in header.finditer(text):
            depth, at = 1, m.end()
            while at < len(text) and depth:
                depth += {"(": 1, ")": -1}.get(text[at], 0)
                at += 1
            if m.group(1) == "for":
                parts = text[m.end():at - 1].split(";")
                if len(parts) == 3 and parts[1].strip():
                    continue  # a counted loop ends on its own
            brace = text.find("{", at)
            if brace < 0 or text[at:brace].strip():
                continue
            depth, end = 1, brace + 1
            while end < len(text) and depth:
                depth += {"{": 1, "}": -1}.get(text[end], 0)
                end += 1
            body = text[brace:end]
            if "// codport: removed" not in body or _YIELD.search(body):
                continue
            code = re.sub(r"//[^\n]*", "", body)
            calls = {c.lower() for c in re.findall(r"\b(\w+)\s*\(", code)}
            if "::" in code or "[[" in code or any(c in defined and c not in _NON_WAITING_HELPERS for c in calls):
                continue
            hits.append(f"{path.relative_to(scripts).as_posix()}:{text.count(chr(10), 0, m.start()) + 1}")
    return {"loops": hits, "ok": not hits}


#: Vertices of skinned static-model surfaces, summed over placements, a map may ship. Black Ops II
#: copies every drawn deformed surface into one fixed per-frame cache of 655,360 vertices (t6zm
#: 0x74b480: 0x1400000 bytes of 32-byte vertices) shared with zombies, players and the view model,
#: and only warns (a no-op in the shipped executable) when it is full before writing past it. v72
#: linked every Call of the Dead prop deformed and crashed in that copy right after spawning.
STATIC_SKINNED_VERTEX_BUDGET = 65_536


def check_static_models_rigid(package: WorldPackage, zone_raw: Path, shipped: Path | None = None) -> dict[str, Any]:
    """
    Whether the props the world places link rigid, as a stock map's do. Each placement's model is
    judged by the linker's own rule (`glb.rigid_and_skinned_vertices`); a model the port does not
    ship is the game's own and left alone. With `shipped` (the built fastfile's xmodel dump), a
    one-bone prop must also come back without a skin -- which is what shows the linker that built
    it applies the rule (v72's did not: every prop dumped with one).
    """
    from codport.formats.glb import rigid_and_skinned_vertices, skin_joint_count

    names = package.model_names()
    placements: dict[str, int] = {}
    for placement in package.read_static_models():
        name = names[placement.model_index] if 0 <= placement.model_index < len(names) else ""
        if name:
            placements[name] = placements.get(name, 0) + 1

    zone_raw = Path(zone_raw)
    skinned_models: list[tuple[str, int, int]] = []
    judged = unreadable = shipped_checked = shipped_skinned = 0
    for name, count in sorted(placements.items()):
        model = zone_raw / "xmodel" / f"{name}.json"
        if not model.is_file():
            continue
        try:
            lods = json.loads(model.read_text(encoding="utf-8")).get("lods") or []
            source = zone_raw / lods[0]["file"]
            rigid, skinned = rigid_and_skinned_vertices(source)
            if shipped is not None and not skinned and skin_joint_count(source) <= 1:
                dumped = Path(shipped) / "model_export" / Path(lods[0]["file"]).name
                if dumped.is_file():
                    shipped_checked += 1
                    if skin_joint_count(dumped):
                        shipped_skinned += 1
                        skinned = rigid
        except Exception:
            unreadable += 1
            continue
        judged += 1
        if skinned:
            skinned_models.append((name, count, skinned))
    total = sum(count * skinned for _, count, skinned in skinned_models)
    skinned_models.sort(key=lambda row: -row[1] * row[2])
    return {
        "placements": sum(placements.values()),
        "models_judged": judged,
        "models_unreadable": unreadable,
        "one_bone_models_checked_as_shipped": shipped_checked,
        "one_bone_models_shipped_skinned": shipped_skinned,
        "skinned_models": len(skinned_models),
        "skinned_placement_vertices": total,
        "budget": STATIC_SKINNED_VERTEX_BUDGET,
        "examples": [{"model": n, "placements": c, "skinned_vertices": s} for n, c, s in skinned_models[:10]],
        "ok": placements != {} and unreadable == 0 and total <= STATIC_SKINNED_VERTEX_BUDGET
        and (shipped is None or shipped_checked > 0),
    }


#: Black Ops II culls back faces. Share of decoded world-surface area whose index order turns
#: counter-clockwise about its own vertex normals: 0.0000 on every stock world surveyed (6 Black
#: Ops, 9 Black Ops II), 1.0000 on the v24 ports whose ground and outer walls did not draw.
WORLD_WINDING_LIMIT = 0.5

#: Share of floor-like collision area (|normal z| > 0.7) facing +z in index order: 0.0001-0.057 on
#: stock Black Ops II, at most 0.25 on Black Ops zombie maps, 0.9997-1.0 on the v24 ports.
COLLISION_FLOOR_LIMIT = 0.5


def check_world_winding(package: WorldPackage) -> dict[str, Any]:
    """
    Whether the shipped world's triangles face the way stock ones do.

    A world wound the other way shows only back faces, which the engine culls: from above the
    ground is gone and from outside so are the walls -- what mp_area51 and mp_nuked v23 looked
    like. Surfaces are decoded through `firstVertex` and counted only when their vertices fall
    inside their own bounds, so a misread buffer comes back unverified rather than trusted.
    """
    import numpy as np

    graphics: dict[str, Any] = {"surfaces": 0, "decoded": 0, "counter_clockwise_share": None,
                                "verified": False, "ok": True}
    collision: dict[str, Any] = {"triangles": 0, "floor_triangles": 0, "floor_up_share": None,
                                 "verified": False, "ok": True}

    try:
        stride = VERTEX.size
        vertex = np.dtype([("p", "<f4", 3), ("n", "<f4", 3), ("rest", f"V{stride - 24}")])
        raw = package.vertices.path.read_bytes()
        vertices = np.frombuffer(raw[: (len(raw) // stride) * stride], dtype=vertex)
        indices = np.frombuffer(package.indices.path.read_bytes(), dtype="<u2")
        agree = disagree = 0.0
        for record in package.surfaces.records(SURFACE):
            first_vertex, tri_count, base_index = int(record[1]), int(record[3]), int(record[4])
            if tri_count < 1:
                continue
            graphics["surfaces"] += 1
            end = base_index + tri_count * 3
            if base_index < 0 or first_vertex < 0 or end > len(indices):
                continue
            tris = indices[base_index:end].astype(np.int64).reshape(-1, 3) + first_vertex
            if tris.max() >= len(vertices):
                continue
            points = vertices["p"][tris]
            if (points < np.array(record[12:15]) - 2).any() or (points > np.array(record[15:18]) + 2).any():
                continue
            graphics["decoded"] += 1
            cross = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
            facing = np.einsum("ij,ij->i", cross, vertices["n"][tris].sum(axis=1))
            area = np.linalg.norm(cross, axis=1)
            agree += float(area[facing > 0].sum())
            disagree += float(area[facing < 0].sum())
        if agree + disagree > 0 and graphics["decoded"] * 2 >= graphics["surfaces"]:
            share = agree / (agree + disagree)
            graphics.update(counter_clockwise_share=round(share, 4), verified=True, ok=share <= WORLD_WINDING_LIMIT)
    except (AttributeError, OSError, ValueError) as exc:
        graphics["error"] = str(exc)

    try:
        soup = (package.clip or {}).get("triSoup") or {}
        verts, tri_indices = soup.get("verts") or {}, soup.get("triIndices") or {}
        if verts.get("count") and tri_indices.get("count"):
            directory = Path(package.directory)
            positions = np.frombuffer((directory / str(verts.get("file") or "clip_verts.bin")).read_bytes(), dtype="<f4")
            positions = positions[: (len(positions) // 3) * 3].reshape(-1, 3)[: int(verts["count"])]
            tris = np.frombuffer((directory / str(tri_indices.get("file") or "clip_triindices.bin")).read_bytes(), dtype="<u2")
            tris = tris[: (min(len(tris), int(tri_indices["count"])) // 3) * 3].astype(np.int64).reshape(-1, 3)
            tris = tris[tris.max(axis=1) < len(positions)] if len(tris) else tris
            collision["triangles"] = int(len(tris))
            if len(tris):
                points = positions[tris]
                cross = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
                area = np.linalg.norm(cross, axis=1)
                nz = np.divide(cross[:, 2], area, out=np.zeros_like(area), where=area > 0)
                up, down = float(area[nz > 0.7].sum()), float(area[nz < -0.7].sum())
                collision["floor_triangles"] = int(((nz > 0.7) | (nz < -0.7)).sum())
                if up + down > 0:
                    share = up / (up + down)
                    collision.update(floor_up_share=round(share, 4), verified=True, ok=share <= COLLISION_FLOOR_LIMIT)
    except (AttributeError, OSError, ValueError) as exc:
        collision["error"] = str(exc)

    return {"graphics": graphics, "collision": collision, "ok": graphics["ok"] and collision["ok"]}


def audit_output(
    fastfile: Path,
    *,
    zone_file: Path,
    zone_raw: Path,
    unlinker: Path,
    runner: Any,
    game_root: Path | None,
    gamemode: str,
    plutonium_storage: Path | None,
    source_package_dir: Path | None,
    work_root: Path,
    index_cache: Path,
    tools: dict[str, Path | None] | None = None,
    max_pairs: int = 1500,
    donor_roots: list[Path] | None = None,
    gsc_tool: Path | None = None,
    image_donor_roots: list[Path] | None = None,
    source_image_roots: list[Path] | None = None,
) -> dict[str, Any]:
    fastfile = Path(fastfile)
    started = time.time()
    digest = sha256(fastfile)
    report: dict[str, Any] = {
        "fastfile": str(fastfile),
        "sha256": digest,
        "bytes": fastfile.stat().st_size,
        "audited_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "tools": {k: {"path": str(v), "sha256": sha256(v)} for k, v in (tools or {}).items() if v and Path(v).is_file()},
        "blocking": [],
        "checks": {},
    }

    # A short path: OpenAssetTools' Unlinker aborts (0xC0000409) when -o is deep.
    out = Path(work_root) / f"{fastfile.stem}_{digest[:12]}"
    if out.exists():
        shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    proc = runner.run(
        [unlinker, "--include-assets", "gfxworld,clipmap,comworld,mapents,techniqueset,material,xmodel,fx", "-o", out, fastfile],
        timeout=1800, label="audit_unlink",
    )
    report["unlink_exit"] = proc.returncode
    packages = WorldPackage.discover(out)
    port = packages[0] if packages else None
    if port is None:
        report["blocking"].append("the built fastfile's world could not be reopened")

    zone_text = Path(zone_file).read_text(encoding="utf-8", errors="replace")

    techsets = check_techsets(zone_text, Path(zone_raw), out, [Path(p) for p in donor_roots or []])
    techsets["donor_roots"] = [str(p) for p in donor_roots or []]
    report["checks"]["techsets"] = techsets
    if not techsets["ok"]:
        report["blocking"].append("embedded technique sets are missing or differ from their donors")

    index = ZoneIndex(unlinker, runner, index_cache)
    runtime = runtime_zone_paths(game_root, gamemode, plutonium_storage)
    unresolved = audit_references(zone_text, index, runtime)
    index.save()
    report["checks"]["references"] = {
        "runtime_zones": [p.stem for p in runtime],
        "unresolved": [f"{k},,{n}" for k, n in unresolved],
        "ok": not unresolved and bool(runtime),
    }
    if unresolved:
        report["blocking"].append(f"{len(unresolved)} references resolve in no zone loaded at runtime")

    # Entity keys the engine dereferences unchecked, read from the SHIPPED map entities.
    runtime_contained: dict[str, set[str]] = {}
    for path in runtime:
        listing = index.listing(path)
        if listing is not None:
            for kind, names in listing.contained.items():
                runtime_contained.setdefault(kind, set()).update(names)
    ents_files = sorted(out.rglob("*.ents"))
    entity_text = ents_files[0].read_text(encoding="utf-8", errors="replace") if ents_files else ""
    # What the fastfile contains is its own dump's zone listing, not only the zone file the link
    # read: the world linker adds assets of its own there (ComWorldLinker's gfxlightdefs --
    # zombie_coast v77's white_light, which 14 light entities name, was in the fastfile and not in
    # the zone file).
    shipped_listing = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                                for p in sorted(out.glob("zone_source/*.zone")))
    entities = check_entity_references(entity_text, zone_text + "\n" + shipped_listing, runtime_contained)
    entities["entity_file"] = str(ents_files[0]) if ents_files else None
    report["checks"]["entity_references"] = entities
    if not ents_files:
        report["blocking"].append("the built fastfile's map entities could not be reopened")
    elif not entities["ok"]:
        report["blocking"].append("map entities name assets nothing provides at runtime")
    loops = check_loops_yield(Path(zone_raw).parents[2] / "scripts_src")
    report["checks"]["loops_yield"] = loops
    if not loops["ok"]:
        report["blocking"].append(
            "loops left with nothing that waits after a removed call, which Black Ops II ends as an "
            "infinite loop (or hangs on): " + ", ".join(loops["loops"][:8])
        )
    client_flags = check_client_flags(Path(zone_raw).parents[2] / "scripts_src")
    report["checks"]["client_flags"] = client_flags
    if not client_flags["ok"]:
        report["blocking"].append(
            "client flags Black Ops II would misdeliver: "
            + "; ".join(client_flags["unguarded"][:6] + client_flags["engine_bits"][:6])
        )
    connects = check_connect_callbacks(Path(zone_raw).parents[2] / "scripts_src")
    report["checks"]["connect_callbacks"] = connects
    if not connects["ok"]:
        report["blocking"].append("client scripts register Black Ops connect callbacks without their client "
                                  "number: " + ", ".join(connects["raw_registrations"][:6]))
    shapes = check_animation_call_shapes(Path(zone_raw).parents[2] / "scripts_src" / "maps")
    report["checks"]["animation_call_shapes"] = shapes
    if not shapes["ok"]:
        report["blocking"].append(
            "animation calls in Black Ops' shape, which end their thread in Black Ops II: "
            + ", ".join((shapes["animscripted"] + shapes["getanimlength"])[:8])
        )
    if gamemode == "zm":
        loaders = check_client_zombies_loader(Path(zone_raw).parents[2] / "scripts_src")
        report["checks"]["client_zombies_loader"] = loaders
        if not loaders["ok"]:
            report["blocking"].append(
                "maps start zombie mode on the server but not on the client, so every join ends in "
                "EXE_CLIENT_FIELD_MISMATCH: " + ", ".join(loaders["missing"][:6])
            )
        waits = check_script_flag_waits(Path(zone_raw).parents[2] / "scripts_src" / "maps", entity_text)
        report["checks"]["script_flag_waits"] = waits
        if not waits["ok"]:
            report["blocking"].append(
                "scripts wait on flags or events nothing sets, and never continue: "
                + ", ".join(f"{k} ({', '.join(v[:3])})" for k, v in list(waits["hanging"].items())[:8])
            )
        options = check_zombies_class_options(Path(zone_raw).parents[2] / "scripts_src" / "maps")
        report["checks"]["zombies_class_options"] = options
        if not options["ok"]:
            report["blocking"].append(
                "calcweaponoptions is called with two arguments, which Black Ops II reads as a multiplayer class "
                "and crashes on in zombies: " + ", ".join(options["two_argument_calls"][:8])
            )
        from codport.convert.map_shell import ENGINE_HUD_MATERIALS

        missing_hud = [m for m in ENGINE_HUD_MATERIALS.get("zm", ())
                       if not (Path(zone_raw) / "materials" / f"{m}.json").is_file()]
        report["checks"]["engine_hud_materials"] = {"missing": missing_hud, "ok": not missing_hud}
        if missing_hud:
            report["blocking"].append(
                "HUD materials Black Ops II's engine draws in zombies and no zombies zone carries are not shipped "
                "(the downed player's icon is missing): " + ", ".join(missing_hud)
            )
        from codport.bo2.footsteps import TABLES

        linked = {line.split(",", 1)[1].split("//")[0].strip() for line in zone_text.splitlines()
                  if line.lower().startswith("footsteptable,")}
        missing_steps = [t for t in TABLES if t not in linked]
        report["checks"]["footstep_tables"] = {"missing": missing_steps, "ok": not missing_steps}
        if missing_steps:
            report["blocking"].append("footstep tables not linked; walking makes no sound (codport.bo2.footsteps): "
                                      + ", ".join(missing_steps))
        triggers = check_spawned_use_triggers(Path(zone_raw).parents[2] / "scripts_src" / "maps")
        report["checks"]["spawned_use_triggers"] = triggers
        if not triggers["ok"]:
            report["blocking"].append(
                "use triggers spawned by script without triggerignoreteam, which Black Ops II's use list skips "
                "for every player (the prompt shows, Use does nothing): " + ", ".join(triggers["unusable"][:8])
            )
        doors = check_door_sounds(entity_text, Path(zone_raw).parents[2] / "scripts_src" / "maps", Path(zone_raw))
        report["checks"]["door_sounds"] = doors
        if not doors["ok"]:
            report["blocking"].append(
                "doors carry Black Ops' add_sound keys, which Black Ops II plays as aliases and so opens them "
                "silently: " + ", ".join(f"{k} (alias {v})" for k, v in list(doors["keys"].items())[:8])
            )
        source_ents = sorted((Path(zone_raw).parents[2] / "extracted" / "maps").glob("*.ents"))
        if ents_files and source_ents:
            ground = check_barrier_ground(entity_text, source_ents[0].read_text(encoding="utf-8", errors="replace"))
            report["checks"]["barrier_ground"] = ground
            if not ground["ok"]:
                report["blocking"].append(
                    f"{len(ground['off_ground'])} window ZBarriers are not on the ground their zombies walk "
                    f"(rise above the source goal: {dict(list(ground['off_ground'].items())[:6])}); "
                    "attack spots and climb animations start there"
                )
        runtime_models = {n.lower() for n in runtime_contained.get("xmodel", ())}
        powerups = check_powerup_models(zone_text, Path(zone_raw).parents[2] / "scripts_src",
                                        lambda name: name.lower() in runtime_models)
        report["checks"]["powerup_models"] = powerups
        if not powerups["ok"]:
            report["blocking"].append(
                f"included powerups have no model in the zone or any zone loaded with it: {', '.join(powerups['missing'])}"
            )
    traversals = check_traversal_scripts(Path(zone_raw), zone_text, runtime_contained)
    report["checks"]["traversal_scripts"] = traversals
    # The game links a stub for a missing traversal script; what is lost is the AI taking that jump. That
    # stops a zombies map's zombies at it, and nothing in a multiplayer game (a zombies map taken to
    # multiplayer keeps its zombie traversal nodes, and no zombie walks them).
    traversals["blocking"] = gamemode == "zm"
    if not traversals["ok"] and gamemode == "zm":
        report["blocking"].append(
            f"{len(traversals['missing'])} traversal(s) path nodes name load no script once the game truncates "
            "the path: " + ", ".join(f"{k} -> {v}" for k, v in traversals["missing"].items())
        )

    if port is not None:
        grid = check_light_grid(port)
        report["checks"]["light_grid"] = grid
        if grid["entries_naming_missing_lights"]:
            report["blocking"].append("light grid entries name primary lights the world does not have")
        report["checks"]["lightmaps"] = check_lightmaps(port)
        ranges = check_surface_draw_ranges(port, out)
        report["checks"]["surface_draw_ranges"] = ranges
        if ranges["mismatched_count"]:
            report["blocking"].append(
                f"{ranges['mismatched_count']} world surfaces sit in a draw range their material's camera region does "
                "not belong to (decals and blends drawn as solid geometry)"
            )
        if ranges["sky_surface_materials"] and ranges["has_skybox_model"]:
            report["blocking"].append(
                f"sky materials {ranges['sky_surface_materials']} are drawn as world surfaces although the map has a "
                "skybox model; no stock Black Ops II world does this"
            )
        if ranges["sort_descending_steps"]:
            report["blocking"].append(
                f"{ranges['sort_descending_steps']} world surfaces draw after a surface with a higher material sort key "
                "inside their draw range; stock worlds ascend (0 such steps), so decals and blend layers draw out of order"
            )
        trees = check_cell_aabb_trees(port)
        report["checks"]["cell_aabb_trees"] = trees
        if not trees["ok"]:
            report["blocking"].append(
                f"world surfaces are not reachable through the cell culling trees ({trees['surfaces_in_no_leaf']} of "
                f"{trees['static_surfaces']} surfaces in no leaf, {trees['problem_count']} nodes whose lists do not "
                "cover their children); the engine never submits them"
            )
        corners = check_brush_corners(port)
        report["checks"]["brush_corners"] = corners
        if not corners["ok"]:
            report["blocking"].append(
                f"{corners['without_corners']} collision brushes ({corners['solid_without_corners']} solid) have no "
                "corners; Black Ops II's physics reads the first one unchecked (gjk_brush_t) and crashes when a "
                "ragdoll or a gib touches the brush"
            )
        props = check_static_model_collision(port)
        report["checks"]["static_model_collision"] = props
        rigid = check_static_models_rigid(port, Path(zone_raw), shipped=out)
        report["checks"]["static_models_rigid"] = rigid
        if not rigid["ok"]:
            report["blocking"].append(
                f"{rigid['skinned_models']} placed prop models link skinned ({rigid['skinned_placement_vertices']:,} "
                f"vertices over their placements, budget {rigid['budget']:,}; {rigid['models_unreadable']} unreadable): "
                "Black Ops II copies every drawn skinned prop into a fixed per-frame cache it does not bound, and "
                "writes past it"
            )
        winding = check_world_winding(port)
        report["checks"]["world_winding"] = winding
        drawn, solid = winding["graphics"], winding["collision"]
        if not drawn["ok"]:
            report["blocking"].append(
                f"world triangles are wound inside out ({drawn['counter_clockwise_share']:.2f} of surface area turns "
                "counter-clockwise about its normals; every stock world 0.00): the engine culls them as back faces, "
                "so the ground and outer walls do not draw"
            )
        elif not drawn["verified"]:
            report.setdefault("warnings", []).append("world triangle winding could not be verified from the dump")
        if not solid["ok"]:
            report["blocking"].append(
                f"collision triangles are wound upside down ({solid['floor_up_share']:.2f} of floor area faces up in "
                "index order; stock 0.00-0.06)"
            )

    codport_root = Path(index_cache).parent
    try:
        world_materials = set(port.materials) if port is not None else None
    except Exception:  # an unreadable package was reported above
        world_materials = None
    vertex_needs = check_material_vertex_needs(out, [codport_root / "techsets", codport_root / "reference" / "t6"],
                                               world_materials)
    report["checks"]["material_vertex_needs"] = vertex_needs
    sounds = check_loaded_sound_banks(fastfile)
    report["checks"]["loaded_sound_banks"] = sounds
    entries = check_sound_bank_entries(fastfile)
    report["checks"]["sound_bank_entries"] = entries
    if not entries["ok"]:
        report["blocking"].append(
            "sound bank entries the engine would decode wrongly (static): "
            + "; ".join(f"{bank}: " + ", ".join(f"{issue} x{n}" for issue, n in counts.items())
                        for bank, counts in entries["problems"].items())
        )
    budget =check_loaded_sound_budget(Path(zone_raw))
    report["checks"]["loaded_sound_budget"] = budget
    if not budget["ok"]:
        report["blocking"].append(
            "loaded aliases name audio outside the port's bank, which the engine copies into a buffer the "
            "fastfile did not size for it: " + ", ".join(f"{t}: {n}" for t, n in budget["external_loaded_rows"].items())
        )
    colours = check_fx_colour_order(out)
    report["checks"]["fx_colour_order"] = colours
    if not colours["ok"]:
        report["blocking"].append(
            f"the shipped effects' colours run blue first ({colours['blue_first_samples']} warm samples blue-first, "
            f"{colours['red_first_samples']} red-first): Black Ops' byte order, so fire and explosions draw blue"
        )
    fx_flags = check_fx_flag_layout(out)
    report["checks"]["fx_flag_layout"] = fx_flags
    if not fx_flags["ok"]:
        report["blocking"].append(
            f"{fx_flags['item_clip_elements']} of {fx_flags['elements']} shipped effect elements carry Black Ops' "
            f"element flags unmoved (item clip set on {fx_flags['share']:.0%}; Black Ops II's own: 0.2%): "
            + ", ".join(str(n) for n in fx_flags["examples"][:5])
        )
    ducks = check_duck_references(Path(zone_raw))
    report["checks"]["duck_references"] = ducks
    if not ducks["ok"]:
        report["blocking"].append(
            f"sound ducks do not line up: {ducks['unlisted_count']} alias ducks no bank lists "
            f"({', '.join(ducks['unlisted'][:5])}), {len(ducks['missing_files'])} listed ducks without a .duk "
            "(Black Ops II fails that bank)"
        )
    inaudible = check_inaudible_aliases(Path(zone_raw))
    report["checks"]["inaudible_aliases"] = inaudible
    if not inaudible["ok"]:
        report["blocking"].append(
            f"{inaudible['inaudible_aliases']} sound aliases ({inaudible['inaudible_rows']} rows) are 3d with a range of "
            "0 and can never be heard: " + ", ".join(inaudible["examples"][:8])
        )
    images = check_image_name_collisions(Path(zone_raw), [Path(p) for p in image_donor_roots or []],
                                         [Path(p) for p in source_image_roots or []])
    report["checks"]["image_name_collisions"] = images
    if not images["ok"]:
        report["blocking"].append(
            f"{images['clashing']} source images ship under the name of a Black Ops II image with other contents "
            "and replace it for everything loaded with the map: " + ", ".join(images["examples"][:8])
        )
    storage = check_alias_storage(Path(zone_raw))
    report["checks"]["alias_storage"] = storage
    if not storage["ok"]:
        report["blocking"].append(
            f"{storage['mismatched']} sound aliases are looked up in a bank their audio is not in (silent in "
            "game): " + ", ".join(storage["examples"][:8])
        )
    if not sounds["ok"]:
        report["blocking"].append(
            "loaded sound banks hold non-PCM entries "
            + ", ".join(f"{b}: {sum(f.values())}" for b, f in sounds["non_pcm"].items())
            + "; Black Ops II plays them as static"
        )
    weapons = check_weapon_files(Path(zone_raw), _listed(shipped_listing), runtime_contained)
    report["checks"]["weapon_files"] = weapons
    if not weapons["ok"]:
        report["blocking"].append(
            f"shipped weapons do not draw or name what is not built: {len(weapons['invisible'])} with no view "
            f"model ({', '.join(weapons['invisible'][:6])}); {weapons['missing_count']} missing references "
            f"({', '.join(weapons['missing'][:4])})"
        )
    extracted_materials = Path(zone_raw).parents[2] / "extracted" / "materials"
    if extracted_materials.is_dir():
        behaviour = check_material_behaviour(Path(zone_raw), extracted_materials, _stock_materials())
        report["checks"]["material_behaviour"] = behaviour
        if not behaviour["ok"]:
            report["blocking"].append(
                f"{len(behaviour['wrong'])} materials were given a shader that does something else "
                "(a one-purpose set or the other lighting): "
                + ", ".join(f"{w['material']} ({w['source']} -> {w['port']})" for w in behaviour["wrong"][:6])
            )
    # The compile inputs (`scripts_src`, mirrored by the compiler) are what the scripts reference.
    sources = Path(zone_raw).parents[2] / "scripts_src"
    if sources.is_dir():
        shipped_scripts = {line.split(",", 1)[1].split("//")[0].strip().lower()
                           for line in zone_text.splitlines() if line.startswith("script,")}
        states = check_animstatedefs(Path(zone_raw), sources, shipped_scripts or None)
        report["checks"]["animstatedefs"] = states
        if states["unreferenced"]:
            report["blocking"].append(
                f"{states['unreferenced_count']} animations named by state machines "
                f"({', '.join(states['unreferenced'])}) are referenced by no script using their animtree; "
                "the map fails to load with BG_AnimStateDef_Parse"
            )
        if states["references_outside_tree"]:
            report["blocking"].append(
                "scripts reference animations their shipped animtree does not list: "
                + ", ".join(f"{k}: {len(v)}" for k, v in states["references_outside_tree"].items())
            )
        if states["duplicate_animations"]:
            report["blocking"].append(
                "animtrees list an animation twice (the script link fails with 'duplicate animation'): "
                + ", ".join(f"{k}: {', '.join(v[:4])}" for k, v in states["duplicate_animations"].items())
            )
        if states["client_missing_on_server"]:
            report["blocking"].append(
                "client scripts use animations no server script references in the same tree (the map fails "
                "with 'Client Script uses anim ... that doesn't exist on the server'): "
                + ", ".join(f"{k}: {', '.join(v[:4])}" for k, v in states["client_missing_on_server"].items())
            )
    ported = check_ported_materials(Path(zone_raw))
    report["checks"]["ported_materials"] = ported
    if not ported["ok"]:
        report["blocking"].append(
            f"{ported['stock_prepass_count']} ported materials keep a depth prepass "
            f"({', '.join(ported['stock_prepass'][:4])}) and {ported['rewritten_image_count']} bind an image "
            f"rewritten for Black Ops II's shaders ({', '.join(ported['rewritten_images'][:4])}): they draw black; "
            f"{ported['stale_frame_count']} read a frame copy they never ask for ({', '.join(ported['stale_frame'][:4])})"
        )
    tables = check_material_argument_tables(out, [codport_root / "techsets", codport_root / "reference" / "t6"])
    report["checks"]["material_argument_tables"] = tables
    if tables["unordered_count"] or tables["missing_count"]:
        report["blocking"].append(
            f"{tables['unordered_count']} material tables out of hash order and {tables['missing_count']} missing "
            "entries their technique set binds; the renderer walks off the table and faults when they draw"
        )
    if vertex_needs["count"]:
        report["blocking"].append(
            f"{vertex_needs['count']} materials use technique sets needing vertex data their geometry "
            "does not carry; Black Ops II aborts the level at load (\"Vertex type 1 doesn't have the information...\")"
        )
    if vertex_needs["unverified"]:
        report.setdefault("warnings", []).append(
            f"{vertex_needs['unverified']} materials use technique sets whose vertex declarations could not be read"
        )
        if props["recorded"] and not props["ok"]:
            report.setdefault("warnings", []).append(
                f"props are not shaped like stock static-model collision: {props['contents_differ_from_model']} "
                f"placements with contents unlike their model, {props['listed_models_without_surfaces']} listed "
                "models without collision surfaces"
            )

    if port is not None and source_package_dir is not None and Path(source_package_dir).is_dir():
        source = WorldPackage.load(Path(source_package_dir))
        # Props collide too: each side's placed collision surfaces join its triangles, the
        # port's read back from the shipped fastfile rather than from the converter.
        source_oracle = ClipOracle.from_package(source, "source", static_models=True)
        port_oracle = ClipOracle.from_package(port, "port", static_models=True)
        collision = compare(source_oracle, port_oracle, source.entity_string or "", max_pairs=max_pairs)
        collision["static_models"] = {
            "source_placements": source_oracle.static_placements,
            "source_triangles": source_oracle.static_triangles,
            "port_placements": port_oracle.static_placements,
            "port_triangles": port_oracle.static_triangles,
            "note": "placed prop collision surfaces; used by the route and floor checks, "
                    "not by the point-in-solid spawn and hull checks (triangles have no volume)",
        }
        report["checks"]["collision"] = collision
        # A zombies port from Black Ops makes its props bullet-only on purpose (ModelConverter.
        # _bullet_only: Black Ops never moved players against static models), so what is compared
        # is props with collision of any kind, not player-solid ones.
        from codport.validate.collision_oracle import static_model_triangles

        port_any = static_model_triangles(port, mask=0xFFFFFFFF)[1]
        collision["static_models"]["port_placements_any_contents"] = port_any
        # Props are walled for AI by brushes (codport/convert/prop_ai_clip.py), never across a source zombie route.
        import numpy as np

        from codport.convert.prop_ai_clip import AI_CLIP_BRUSH, boxes_crossed, lifted_segments, route_links
        from codport.formats.worldpkg import BRUSH

        links = route_links(port) or route_links(source)
        source_boxes = {tuple(round(v, 1) for v in r[0:3] + r[4:7]) for r in source.clip_brushes.records(BRUSH)
                        if int(r[3]) == AI_CLIP_BRUSH}
        added = [r for r in port.clip_brushes.records(BRUSH)
                 if int(r[3]) == AI_CLIP_BRUSH and tuple(round(v, 1) for v in r[0:3] + r[4:7]) not in source_boxes]
        starts, ends = lifted_segments(links)
        crossing = sum(boxes_crossed(np.array(r[0:3], dtype="f8"), np.array(r[4:7], dtype="f8"), starts, ends)
                       for r in added)
        collision["static_models"]["ai_clip_brushes"] = {"added": len(added), "on_routes": crossing,
                                                         "links_checked": len(links)}
        if crossing:
            report["blocking"].append(f"{crossing} AI-only prop brushes lie across zombie routes; zombies would stop there")
        if source_oracle.static_placements and port_any < 0.9 * source_oracle.static_placements:
            report.setdefault("warnings", []).append(
                f"only {port_any} of the source's {source_oracle.static_placements} props have collision in the port"
            )
        spawns = collision["spawns"]
        if spawns["port_body_in_solid"] > spawns["source_body_in_solid"]:
            report["blocking"].append(
                f"{spawns['port_body_in_solid']} spawn points are inside player-solid collision "
                f"(source: {spawns['source_body_in_solid']})"
            )
        if port_oracle.mode != "collision-tree":
            report["blocking"].append("the port's leaf brush lists could not be read; collision audit is by overlap only")

        draw = check_model_draw_distance(Path(zone_raw) / "xmodel", Path(source_package_dir).parent.parent / "xmodel")
        report["checks"]["model_draw_distance"] = draw
        if not draw["ok"]:
            names = ", ".join(f"{d['model']} ({d['port']:.0f} < {d['source']:.0f})" for d in draw["culled_early"][:5])
            report["blocking"].append(
                f"{draw['culled_early_count']} models are culled closer than their source draws them: {names}"
            )

        boxes = check_model_bone_boxes(Path(zone_raw) / "xmodel", Path(source_package_dir).parent.parent / "xmodel")
        report["checks"]["model_bone_boxes"] = boxes
        if not boxes["ok"]:
            report["blocking"].append(
                f"{boxes['missing_count']} models lost their source hit boxes: {', '.join(boxes['missing'][:5])}"
            )

        flags = check_surface_flags(source, port)
        report["checks"]["surface_flags"] = flags
        if not flags["ok"]:
            report["blocking"].append(
                f"world surfaces lost their source draw flags: {len(flags['no_draw_materials_drawn'])} no-draw "
                f"materials drawn ({', '.join(flags['no_draw_materials_drawn'][:5])}), "
                f"{len(flags['materials_hidden'])} hidden; sun-shadow share {flags['port_sun_shadow_share']} "
                f"against the source's {flags['source_sun_shadow_share']}"
            )

        layers = check_world_layers(source, port)
        report["checks"]["world_layers"] = layers
        if not layers["ok"]:
            report["blocking"].append(
                f"layered world surfaces lost their layers or colour: {layers['port_layer_triangles']} layer "
                f"triangles drawn of the source's {layers['source_layer_triangles']}; "
                f"{layers['port_tinted_vertices']} coloured world vertices where the source's share is "
                f"{layers['source_tinted_vertex_share']}"
            )

    # A material drawn in a region its technique set cannot draw kills the renderer the moment the world
    # draws -- mp_area51 v26, mp_nuked v27 and mp_kowloon v2 all did. See material_regions.py.
    from codport.validate.material_regions import check_material_regions

    regions = check_material_regions(out)
    report["checks"]["material_regions"] = regions
    if regions["problems"]:
        names = ", ".join(p["material"] for p in regions["problems"][:5])
        report["blocking"].append(
            f"{len(regions['problems'])} materials sit in a draw region whose technique their set lacks "
            f"({names}); the game quits the moment the world draws"
        )

    # Every script a zombies map loads has to link, or Black Ops II stops at load with
    # "Unresolved external" -- zombie_coast v29 did, on a stock patch_zm script. See script_link.py.
    if gamemode == "zm" and gsc_tool and game_root and Path(gsc_tool).is_file():
        from codport.validate.script_link import check_zombies_map

        from codport.bo2.exe_builtins import game_executable

        exe = game_executable(plutonium_storage, gamemode)
        scripts = check_zombies_map(
            fastfile, runtime, Path(game_root), unlinker=unlinker, gsc_tool=Path(gsc_tool), runner=runner,
            cache_dir=Path(index_cache).parent / "script_link", exe=exe,
        )
        report["checks"]["script_link"] = scripts
        if not scripts["map_scripts"]:
            report["blocking"].append("the built fastfile's scripts could not be read for the link check")
        elif scripts["problems"]:
            report["blocking"].append(
                f"{len(scripts['problems'])} script includes, calls or function references resolve nowhere, "
                "or call a builtin with too few arguments or as the wrong kind, when the map loads "
                "(Black Ops II stops with 'Unresolved external')"
            )
        if not scripts.get("exact"):
            report.setdefault("warnings", []).append(
                "builtin calls were checked by name only: the game executable is not a build codport knows"
            )
        for key, _kind, detail, name in scripts.get("warnings", []):
            given, most = detail.split(">")
            report.setdefault("warnings", []).append(
                f"{key}: {name} called with {given} arguments, the game takes at most {most}; the rest are ignored"
            )
    elif gamemode == "zm":
        report.setdefault("warnings", []).append("scripts were not link-checked: gsc-tool is not available")

    # Black Ops II's hard limits (codport.validate.engine_limits): names it cannot open, skeletons it cannot
    # hold, and the measured caps a map can run into.
    from codport.validate.engine_limits import audit_engine_limits

    scripts_src = Path(zone_raw).parents[2] / "scripts_src" if len(Path(zone_raw).parents) > 2 else None
    try:
        placed = set(port.model_names()) if port is not None else set()
    except Exception:  # an unreadable package was reported above
        placed = set()
    limits = audit_engine_limits(zone_text, Path(zone_raw), entity_text,
                                 scripts_src if scripts_src is not None and scripts_src.is_dir() else None,
                                 placed_models=placed)
    report["checks"]["engine_limits"] = {k: v for k, v in limits.items() if k not in ("blocking", "warnings")}
    report["blocking"] += limits["blocking"]
    report.setdefault("warnings", []).extend(limits["warnings"])

    report["duration_s"] = round(time.time() - started, 1)
    report["ok"] = not report["blocking"]
    return report


def verify_installed(report: dict[str, Any], installed: Path) -> dict[str, Any]:
    """Does the installed fastfile match the one this report audited?"""
    installed = Path(installed)
    if not installed.is_file():
        return {"installed": str(installed), "present": False, "matches": False}
    digest = sha256(installed)
    return {"installed": str(installed), "present": True, "sha256": digest, "matches": digest == report.get("sha256")}
