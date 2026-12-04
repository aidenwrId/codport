"""
Validation.

Checks that run after conversion and after each build. Validators never modify
anything -- they only report. Repair is a separate concern, so a user can run
validation on a finished project without it changing underneath them.

The checks that matter most are the ones for failures Black Ops II does not
report. A missing asset produces a linker error you can read; an embedded
shared technique set produces a black screen and an empty log. Those are
treated as errors here precisely because the game will not tell you.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from codport.bo2.schema import INCOMPATIBILITIES, LIMITS
from codport.bo2.zone_writer import ZoneFile, validate_zone_name
from codport.codir.asset import AssetKind
from codport.codir.image import BO2_IWI_FORMATS, PixelFormat
from codport.codir.material import Semantic
from codport.core.errors import Category, Finding, FindingLog, Severity
from codport.core.interfaces import ConversionContext, IValidator


def donor_paths(context: ConversionContext) -> list[Path]:
    """The stock zone dumps the linker searches for this port, weapon donor first."""
    scratch = getattr(context, "scratch", None) or {}
    found = [scratch.get("weapon_donor"), *scratch.get("extra_donors", [])]
    return [Path(p) for p in found if p and Path(p).is_dir()]


class ZoneValidator(IValidator):
    """Checks the zone project before the linker sees it."""

    name = "zone"
    stage = "conversion"

    def validate(self, context: ConversionContext) -> list[Finding]:
        findings = FindingLog()
        workspace = context.workspace
        zone: ZoneFile | None = context.scratch.get("zone_file")

        ok, message = validate_zone_name(
            workspace.config.effective_zone_name(), workspace.config.build.package_as
        )
        if not ok:
            findings.emit(
                "ZONE_NAME_MISMATCH",
                Category.ZONE,
                Severity.ERROR,
                message,
                likely_cause="A fastfile embeds its own zone name.",
                suggested_fix="Set the zone name to 'mod'.",
                auto_repairable=True,
            )

        if zone is None:
            return list(findings)

        # Every listed asset must have a file behind it. The linker would catch
        # this too, but catching it here names the converter that dropped it.
        # A stock zone dump the linker searches (a zombies map's weapon and
        # ZBarrier donors) is somewhere the file can be, too.
        roots = [workspace.zone_raw, *donor_paths(context)]
        for entry in zone.entries:
            if entry.reference:
                continue
            if not any(self._asset_exists(entry.asset_type, entry.name, root) for root in roots):
                findings.emit(
                    "ZONE_ASSET_NOT_WRITTEN",
                    Category.ZONE,
                    Severity.ERROR,
                    f"the zone lists {entry.asset_type} {entry.name!r} but no file "
                    "was written for it",
                    source_asset=entry.name,
                    likely_cause="The converter listed the asset and then failed to "
                                 "produce it.",
                    suggested_fix="Remove it from the zone, or re-run its converter.",
                    auto_repairable=True,
                    detail={"asset_type": str(entry.asset_type)},
                )

        # A technique set embedded because no runtime zone contains it is what stock
        # maps do and overrides nothing; see `codport.bo2.runtime_zones`. Only an
        # embedding the resolver did not justify can shadow the game's own copy.
        resolution = context.scratch.get("techset_resolution")
        justified = set(getattr(resolution, "embedded", None) or ())
        embedded = [
            e for e in zone.entries
            if e.asset_type.value == "techniqueset" and not e.reference and e.name not in justified
        ]
        if embedded:
            incompat = next(
                (i for i in INCOMPATIBILITIES if i.code == "EMBEDDED_SHARED_TECHSET"), None
            )
            findings.emit(
                "ZONE_EMBEDDED_TECHSET",
                Category.ZONE,
                Severity.ERROR,
                f"{len(embedded)} technique sets are listed for embedding rather than "
                "reference",
                likely_cause=incompat.detail if incompat else "",
                suggested_fix=incompat.remedy if incompat else "Use the double-comma form.",
                auto_repairable=True,
                detail={"techsets": [e.name for e in embedded]},
            )

        return list(findings)

    @staticmethod
    def _asset_exists(asset_type, name: str, zone_raw: Path) -> bool:
        candidates = {
            "image": [zone_raw / "images" / f"{name}.iwi"],
            "material": [zone_raw / "materials" / f"{name}.json"],
            "xmodel": [zone_raw / "xmodel" / f"{name}.json"],
            "mapents": [
                zone_raw / "maps" / f"{name}.d3dbsp.ents",
                zone_raw / "maps" / f"{name}.ents",
            ],
            "rawfile": [zone_raw / name],
        }.get(str(asset_type))

        if candidates is None:
            return True  # types we do not write are not our claim to check
        return any(p.is_file() for p in candidates)


class DependencyValidator(IValidator):
    """Checks the dependency graph for broken and circular references."""

    name = "dependency"
    stage = "conversion"

    def validate(self, context: ConversionContext) -> list[Finding]:
        findings = FindingLog()
        graph = context.graph
        if graph is None:
            return []

        # A reference is only a problem if it survives into the output. The
        # graph describes the *source* map, which legitimately references
        # assets that were never extracted; once the converter has dropped the
        # binding, the dangling reference is history, not a defect.
        zone = context.scratch.get("zone_file")
        shipped = {e.name for e in zone.entries} if zone is not None else None

        # Nor is it a problem when Black Ops II supplies the asset itself. The
        # graph describes the *source* map and knows nothing of the target game's
        # contents, so an asset the port deliberately references from a stock
        # fastfile -- `tv_lookup`, one of the two stock images the scrambled
        # minimap layers -- appears here as missing even though the reference
        # resolves at link time. Reporting that as a broken dependency sends
        # someone hunting a defect in the port that is not there.
        supplied = self._supplied_by_game(context)

        # Nor when the port builds it anyway: from a stock zone dump the linker searches (a zombies
        # map's perk icons are the donor's own materials), or into the project itself after the
        # graph was made -- `texture_closure` recovers images the source fastfile never carried
        # from the source game's archives, 145 of them on zombie_coast v37.
        roots = [context.workspace.zone_raw, *donor_paths(context)]
        checkable = {"image", "material", "xmodel", "rawfile", "mapents"}  # `_asset_exists` says yes to the rest
        from_donor = {
            e.name for e in (zone.entries if zone is not None else ())
            if not e.reference and str(e.asset_type) in checkable
            and any(ZoneValidator._asset_exists(e.asset_type, e.name, root) for root in roots)
        }

        by_kind: dict[str, list[str]] = {}
        for node in graph.missing():
            if shipped is not None and node.name not in shipped:
                continue
            if node.name in supplied.get(node.kind, frozenset()) or node.name in from_donor:
                continue
            by_kind.setdefault(node.kind, []).append(node.name)

        for kind, names in by_kind.items():
            findings.emit(
                "DEP_MISSING_REFERENCE",
                Category.DEPENDENCY,
                Severity.WARNING if kind == "techset" else Severity.ERROR,
                f"{len(names)} {kind} references in the output point at assets that "
                "do not exist",
                likely_cause="The asset was not in the source zone, or it failed to "
                             "extract.",
                suggested_fix="Substitute a stock Black Ops II asset, or remove the "
                              "reference.",
                auto_repairable=True,
                detail={"kind": kind, "names": sorted(names)[:50]},
            )

        unreferenced = sum(
            1 for n in graph.missing() if shipped is not None and n.name not in shipped
        )
        if unreferenced:
            findings.emit(
                "DEP_MISSING_NOT_SHIPPED",
                Category.DEPENDENCY,
                Severity.INFO,
                f"{unreferenced} dangling references exist in the source map but none "
                "of them reach the output",
                likely_cause="The converters dropped the bindings that used them.",
            )

        for cycle in graph.cycles():
            findings.emit(
                "DEP_CIRCULAR",
                Category.DEPENDENCY,
                Severity.ERROR,
                "circular dependency: " + " -> ".join(str(n) for n in cycle),
                likely_cause="The linker resolves assets depth-first and will recurse "
                             "until it dies on a genuine cycle.",
                suggested_fix="Break the cycle by removing one of the references.",
                auto_repairable=False,
            )

        return list(findings)

    @staticmethod
    def _supplied_by_game(context: ConversionContext) -> dict[str, frozenset[str]]:
        """
        Assets Black Ops II can resolve a reference to, by graph node kind.

        Read from the learned database rather than a hardcoded list, so it
        reflects the install actually being built against. Only the sets the
        database records as *linkable* are used: an asset that exists in some
        map's own fastfile is real but cannot be referenced, and treating it as
        available would hide a reference the linker genuinely cannot resolve.
        """
        database = getattr(context, "bo2db", None)
        if database is None:
            return {}
        return {
            "image": frozenset(getattr(database, "stock_images", None) or ()),
            "material": frozenset(getattr(database, "linkable_materials", None) or ()),
            "model": frozenset(getattr(database, "linkable_models", None) or ()),
            "fx": frozenset(getattr(database, "stock_fx", None) or ()),
            "sound": frozenset(getattr(database, "stock_sounds", None) or ()),
        }


class LimitsValidator(IValidator):
    """Checks converted assets against Black Ops II's hard engine limits."""

    name = "limits"
    stage = "conversion"

    def validate(self, context: ConversionContext) -> list[Finding]:
        findings = FindingLog()
        if not context.config.validation.check_bo2_limits:
            return []

        package = context.package
        if package is None:
            return []

        vertex_limit = next((l for l in LIMITS if l.name == "max_vertices_per_lod"), None)

        # Only assets that are actually going into the fastfile are held to the
        # engine's limits. A source zone carries plenty the map never uses --
        # viewmodels, characters from other maps -- and reporting those as
        # errors buries the ones that matter under noise the user cannot act on.
        model_converter = context.scratch.get("model_converter")
        image_converter = context.scratch.get("image_converter")

        shipped_models = (
            set(model_converter.converted) if model_converter is not None else set(package.models)
        )
        shipped_images = (
            set(image_converter.converted) if image_converter is not None else set(package.images)
        )

        for name in sorted(shipped_models):
            model = package.models.get(name)
            if model is None:
                continue

            # A model whose LOD was promoted to fit is no longer over the
            # limit: what shipped is the smaller LOD. Reporting the source
            # LOD0's vertex count is an error about a problem already solved.
            converted = (
                model_converter.converted.get(name) if model_converter is not None else None
            )
            promoted = converted is not None and converted.promoted_lod >= 0

            merged = getattr(converted, "merged_surfaces", None) or {}
            for problem in model.problems():
                if promoted and "vertices, limit is" in problem:
                    continue
                # Likewise a LOD whose same-material surfaces were merged under the limit.
                over = re.match(r"LOD(\d+) has \d+ surfaces, limit is (\d+)", problem)
                if over and merged.get(int(over.group(1)), 1 << 30) <= int(over.group(2)):
                    continue
                # A Black Ops II model comes across as Black Ops II drew it: XModelLodInfo counts surfaces in 16
                # bits, and the game's own veh_t6_air_fa38 (la_2) has 35 in LOD0. The 32 guards converted models.
                if over and getattr(context.config, "source_game", "") == "t6":
                    continue
                severity = (
                    Severity.ERROR
                    if "limit is" in problem or "no LODs" in problem
                    else Severity.WARNING
                )
                findings.emit(
                    "LIMIT_MODEL",
                    Category.MODEL,
                    severity,
                    f"{name}: {problem}",
                    source_asset=name,
                    likely_cause=vertex_limit.consequence if vertex_limit else "",
                    suggested_fix=vertex_limit.workaround if vertex_limit else "",
                    auto_repairable=bool(vertex_limit and vertex_limit.can_work_around),
                )

        for name in sorted(shipped_images):
            image = package.images.get(name)
            if image is None:
                continue
            # As with a promoted model LOD, a texture that arrived without a mip
            # chain and got one during conversion is no longer a problem: what
            # ships has the chain, and the source's count says nothing about it.
            converted = (
                image_converter.converted.get(name) if image_converter is not None else None
            )
            gained_mips = converted is not None and converted.mip_levels > 1

            # Likewise the format: conversion re-encodes whatever arrived into
            # something Black Ops II takes, so complaining about the source's
            # format describes a problem that has already been solved.
            reencoded = (
                converted is not None
                and converted.format is not PixelFormat.UNKNOWN
                and converted.format in BO2_IWI_FORMATS
            )

            # A lightmap ships uncompressed and unmipped on purpose, exactly as
            # stock Black Ops II lightmaps do.
            is_lightmap = image.semantic is Semantic.LIGHTMAP

            for problem in image.problems():
                if (gained_mips or is_lightmap) and "no mipmaps" in problem:
                    continue
                if (reencoded or is_lightmap) and "is not a BO2 IWI format" in problem:
                    continue
                findings.emit(
                    "LIMIT_IMAGE",
                    Category.IMAGE,
                    Severity.WARNING,
                    f"{name}: {problem}",
                    source_asset=name,
                    auto_repairable=True,
                )

        skipped = len(package.models) - len(shipped_models)
        if skipped > 0:
            findings.emit(
                "LIMIT_SCOPE",
                Category.VALIDATION,
                Severity.INFO,
                f"{skipped} source models are not in the output and were not checked "
                "against Black Ops II's limits",
                likely_cause="They are not reachable from the map's entity list or "
                             "scripts, or they were dropped earlier.",
            )

        return list(findings)


class MaterialBinaryValidator(IValidator):
    """
    Checks every written material against what the T6 loader will accept.

    This exists because of a specific failure: a material whose stateBitsEntry
    was all zeros crashed Black Ops II with
    `E_INVALIDARG (0x80070057)` the instant the fastfile loaded -- before any
    rendering, with no useful message. The linker builds such a material
    happily; only the game rejects it. So it is checked here.
    """

    name = "material_binary"
    stage = "conversion"

    def validate(self, context: ConversionContext) -> list[Finding]:
        from codport.bo2.schema import T6_STATE_BITS_ENTRY_COUNT

        findings = FindingLog()
        converter = context.scratch.get("material_converter")
        if converter is None:
            return []

        database = context.bo2db

        self._check_draw_families(context, converter, findings)

        for name, converted in converter.converted.items():
            payload = converted.payload
            entry = payload.get("stateBitsEntry") or []
            bits = payload.get("stateBits") or []

            if len(entry) != T6_STATE_BITS_ENTRY_COUNT:
                findings.emit(
                    "MAT_BAD_STATEBITS_LENGTH",
                    Category.MATERIAL,
                    Severity.ERROR,
                    f"{name}: stateBitsEntry has {len(entry)} entries, "
                    f"Black Ops II requires exactly {T6_STATE_BITS_ENTRY_COUNT}",
                    source_asset=name,
                    likely_cause="Black Ops uses 130 entries; Black Ops II uses 36.",
                    suggested_fix="Re-run material conversion.",
                    auto_repairable=False,
                )

            if entry and all(v == 0 for v in entry):
                findings.emit(
                    "MAT_ALL_ZERO_STATEBITS",
                    Category.MATERIAL,
                    Severity.FATAL,
                    f"{name}: every stateBitsEntry is 0, which crashes the game on load",
                    source_asset=name,
                    likely_cause=(
                        "-1 means a technique type does not exist in the shader. All "
                        "zeros claims all 36 exist and share stateBits[0], so the "
                        "engine builds draw calls the shader cannot satisfy and "
                        "Direct3D returns E_INVALIDARG (0x80070057)."
                    ),
                    suggested_fix=(
                        "Use the stateBitsEntry pattern learned from the technique "
                        "set. No stock Black Ops II material is all zeros."
                    ),
                    auto_repairable=False,
                )

            # The technique set decides whether constants are required. Every
            # stock material using a given set either has them or none do, so
            # the database's record for that set is authoritative.
            profile = database.techsets.get(payload.get("techniqueSet", "")) if database else None
            if profile is not None and profile.constants and not payload.get("constants"):
                findings.emit(
                    "MAT_MISSING_CONSTANTS",
                    Category.MATERIAL,
                    Severity.FATAL,
                    f"{name}: technique set {payload.get('techniqueSet')} requires "
                    f"{len(profile.constants)} shader constant(s) and none were written",
                    source_asset=name,
                    likely_cause=(
                        "The engine finds a constant by name hash and searches "
                        "the table in 32-byte strides with no bounds check. An "
                        "absent constant runs the search off the end, which is "
                        "an access violation reading address 0 the first time "
                        "the material is drawn -- after the map has loaded."
                    ),
                    suggested_fix=(
                        "Emit the constants learned for the technique set: "
                        + ", ".join(str(c.get("name")) for c in profile.constants[:4])
                    ),
                    auto_repairable=False,
                    detail={"techset": payload.get("techniqueSet")},
                )

            # The shader binds a fixed set of texture slots and finds each
            # by a hash of its name, scanning 16-byte entries with no bounds
            # check. A slot it expects but the material lacks runs that scan
            # off the end of the table.
            if profile is not None:
                required = {s.lower() for s in profile.required_slots()}
                present = {
                    (tex.get("name") or "").lower()
                    for tex in (payload.get("textures") or [])
                }
                absent = required - present
                if absent:
                    findings.emit(
                        "MAT_MISSING_TEXTURE_SLOT",
                        Category.MATERIAL,
                        Severity.FATAL,
                        f"{name}: technique set {payload.get('techniqueSet')} binds "
                        f"{sorted(absent)} but the material does not provide them",
                        source_asset=name,
                        likely_cause=(
                            "Texture slots are named by the shader, not by the "
                            "source material. The engine searches for the slot "
                            "by name hash with no bounds check, so a missing "
                            "one is an access violation the first time the "
                            "material is drawn."
                        ),
                        suggested_fix=(
                            "Bind an engine built-in to the slot -- Black Ops II "
                            "uses $identitynormalmap and $white for exactly this."
                        ),
                        auto_repairable=False,
                        detail={"missing": sorted(absent)},
                    )

            if not bits:
                findings.emit(
                    "MAT_NO_STATEBITS",
                    Category.MATERIAL,
                    Severity.ERROR,
                    f"{name}: no stateBits, so the index table points at nothing",
                    source_asset=name,
                    auto_repairable=False,
                )
            elif entry and max(entry) >= len(bits):
                findings.emit(
                    "MAT_STATEBITS_OUT_OF_RANGE",
                    Category.MATERIAL,
                    Severity.FATAL,
                    f"{name}: stateBitsEntry indexes {max(entry)} but only "
                    f"{len(bits)} stateBits exist",
                    source_asset=name,
                    likely_cause="An out-of-bounds read in the engine's material loader.",
                    suggested_fix="Emit the technique set's own stateBits array.",
                    auto_repairable=False,
                )

        return list(findings)

    @staticmethod
    def _check_draw_families(
        context: ConversionContext, converter: Any, findings: FindingLog
    ) -> None:
        """
        Every FX material must use the shader family its emitter draws with.

        A material is legal on its own terms and still illegal for the geometry
        pointed at it. The linker cannot see the pairing -- it writes the
        material and the effect as separate assets -- so the mismatch survives
        into the fastfile and aborts the level the first time the effect is
        precached.
        """
        from codport.bo2.techsets import (
            FX_RESERVED_FAMILIES,
            fx_draw_families,
            techset_family,
        )

        for material_name, demanded in fx_draw_families(context).items():
            converted = converter.converted.get(material_name)
            if converted is None:
                continue

            family = techset_family(converted.techset)
            required = sorted(f for f in demanded if f)
            if required:
                if family in required:
                    continue
                wanted = required[0]
            else:
                if family not in FX_RESERVED_FAMILIES:
                    continue
                wanted = ""

            findings.emit(
                "MAT_WRONG_DRAW_FAMILY",
                Category.MATERIAL,
                Severity.FATAL,
                f"{material_name} is drawn by a "
                f"{wanted or 'sprite, tail or line'} emitter but uses the "
                f"{family or '(none)'} technique set {converted.techset}",
                source_asset=material_name,
                dest_asset=converted.techset,
                likely_cause=(
                    "The shader family is fixed by the vertex declaration the "
                    "emitter submits, not by the material. Black Ops II checks "
                    "this when the effect is precached and aborts the level: "
                    "\"Vertex type 17 doesn't have the information used by "
                    "shader ... in material ...\"."
                ),
                suggested_fix=(
                    f"Choose a {wanted}_ technique set for it."
                    if wanted
                    else "Choose a technique set outside the "
                         f"{sorted(FX_RESERVED_FAMILIES)} families."
                ),
                auto_repairable=False,
                detail={
                    "techset": converted.techset,
                    "required_family": wanted,
                    "demanded": sorted(demanded),
                },
            )

        # Off the world: model and effect vertices carry no vertex lighting or lightmap UVs.
        from codport.bo2.techsets import NON_WORLD_FORBIDDEN_FAMILIES

        package = getattr(context, "package", None)
        world = getattr(package, "world", None) if package is not None else None
        world_materials = set(((getattr(world, "extras", None) or {}).get("world_materials")) or ())
        for material_name, converted in converter.converted.items():
            if material_name in world_materials:
                continue
            chosen = getattr(converted, "techset", "") or ""
            family = techset_family(chosen)
            if family not in NON_WORLD_FORBIDDEN_FAMILIES:
                continue
            findings.emit(
                "MAT_WRONG_DRAW_FAMILY",
                Category.MATERIAL,
                Severity.FATAL,
                f"{material_name} is drawn on model or effect geometry but uses the "
                f"{family} technique set {converted.techset}",
                source_asset=material_name,
                dest_asset=converted.techset,
                likely_cause=(
                    "Its shaders read vertex data model and effect vertices do not carry "
                    "(baked vertex lighting or lightmap coordinates). Black Ops II checks "
                    "this when the level loads and aborts: \"Vertex type 1 doesn't have the "
                    "information used by shader ... in material ...\"."
                ),
                suggested_fix="Choose an mc_ technique set for it.",
                auto_repairable=False,
                detail={"techset": converted.techset, "family": family},
            )


class ScriptAssetValidator(IValidator):
    """
    Checks scripts are shipped in the form the script engine actually reads.

    This exists because of a specific failure. Black Ops II stores scripts in a
    fastfile as compiled ScriptParseTree bytecode, listed as `script,<path>`;
    `rawfile` carries .vision files and configs and is never consulted by the
    script engine. Listing a `.gsc` as a rawfile links cleanly, ships, and even
    shows up in a dump of the finished fastfile -- and then the map dies at load
    with

        Unresolved external : "main" with 0 parameters
        in "maps/mp/mp_area51_fx.gsc" at line 1

    which reads like a missing function but means a missing *file*. Nothing in
    the build reports it, so it is checked here.
    """

    name = "script_assets"
    stage = "conversion"

    #: Suffixes the engine loads as compiled script assets.
    SCRIPT_SUFFIXES = (".gsc", ".csc")

    def validate(self, context: ConversionContext) -> list[Finding]:
        from codport.bo2.schema import AssetType
        from codport.gsc.compiler import is_compiled_script, read_script_name

        findings = FindingLog()
        zone = context.scratch.get("zone_file")
        if zone is None:
            return []

        for entry in zone.entries:
            lowered = entry.name.lower()
            if not lowered.endswith(self.SCRIPT_SUFFIXES):
                continue

            if entry.asset_type is not AssetType.SCRIPT:
                findings.emit(
                    "SCRIPT_WRONG_ASSET_TYPE",
                    Category.SCRIPT,
                    Severity.FATAL,
                    f"{entry.name}: listed as {entry.asset_type}, but Black Ops II "
                    "only loads scripts listed as 'script'",
                    source_asset=entry.name,
                    likely_cause=(
                        "The script engine never reads the rawfile asset type, so "
                        "the file is effectively absent and every function in it "
                        "reports as an unresolved external at line 1."
                    ),
                    suggested_fix="List it as 'script' and compile it with gsc-tool.",
                    auto_repairable=False,
                )
                continue

            if entry.reference:
                # A double comma resolves against the game's own copy, which is
                # right for stock scripts and impossible for a ported one.
                continue

            path = context.workspace.zone_raw / entry.name
            # A zombies map builds stock scripts from the donor dumps the Linker searches -- its core
            # scripts (`_declare_zombies_defaults`), Origins' PhD perk -- and zombie_coast v30 shipped
            # all three core ones and was still reported FATAL here, because only zone_raw was
            # looked in.
            if not path.is_file():
                path = next((d / entry.name for d in donor_paths(context) if (d / entry.name).is_file()), path)
            if not path.is_file():
                findings.emit(
                    "SCRIPT_FILE_MISSING",
                    Category.SCRIPT,
                    Severity.FATAL,
                    f"{entry.name}: listed in the zone but not present in zone_raw",
                    source_asset=entry.name,
                    suggested_fix="Re-run script conversion.",
                    auto_repairable=False,
                )
                continue

            data = path.read_bytes()
            head = data[:8]
            if is_compiled_script(head):
                # A compiled script states its own asset name, and the game
                # checks it. A mismatch is reported as
                # `has incorrect internal script name '...'` and is followed by
                # an access violation, so it is fatal rather than cosmetic.
                declared = read_script_name(data)
                if declared != entry.name:
                    findings.emit(
                        "SCRIPT_WRONG_INTERNAL_NAME",
                        Category.SCRIPT,
                        Severity.FATAL,
                        f"{entry.name}: declares its name as {declared!r}",
                        source_asset=entry.name,
                        likely_cause=(
                            "gsc-tool leaves the name empty. Black Ops II "
                            "rejects the script and then crashes with an "
                            "access violation."
                        ),
                        suggested_fix=(
                            "codport writes the name after compiling; if this "
                            "fires, that step did not run."
                        ),
                        auto_repairable=False,
                    )
                if len(data) > 0xFFFF:
                    findings.emit(
                        "SCRIPT_TOO_LARGE",
                        Category.SCRIPT,
                        Severity.FATAL,
                        f"{entry.name}: {len(data)} bytes, over the 64 KiB limit",
                        source_asset=entry.name,
                        likely_cause=(
                            "The pointer to a script's own name is 16-bit, so "
                            "the name cannot be addressed past 64 KiB. No "
                            "script Black Ops II ships reaches this."
                        ),
                        suggested_fix="The script needs dividing into parts.",
                        auto_repairable=False,
                    )

            if not is_compiled_script(head):
                findings.emit(
                    "SCRIPT_NOT_COMPILED",
                    Category.SCRIPT,
                    Severity.FATAL,
                    f"{entry.name}: is source text, not compiled Black Ops II bytecode",
                    source_asset=entry.name,
                    likely_cause=(
                        "A compiled T6 script starts with the bytes 80 47 53 43 "
                        "('\\x80GSC'). Source text here means gsc-tool did not run "
                        "or its output was not written back."
                    ),
                    suggested_fix=(
                        "Check that gsc-tool is configured, then re-run conversion."
                    ),
                    auto_repairable=False,
                )

        findings.extend(self._report_unlisted(zone, context))
        return list(findings)

    def _report_unlisted(self, zone, context: ConversionContext) -> FindingLog:
        """
        Scripts sitting in zone_raw that the zone does not carry.

        A script is left out of the zone when it failed to compile, which is
        the right call -- a listed-but-broken script builds a fastfile that
        aborts at load. What is *not* right is that the omission is invisible
        afterwards: the file is on disk, the build reports success, and the
        only symptom is a function that does nothing in-game.

        Three such files were found in a Coast port, all of them source text
        rather than bytecode, and all of them silently absent from a fastfile
        that had otherwise built cleanly.
        """
        from codport.gsc.compiler import is_compiled_script

        findings = FindingLog()
        root = context.workspace.zone_raw
        if not root.is_dir():
            return findings

        listed = {e.name.replace("\\", "/").lower() for e in zone.entries}
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in self.SCRIPT_SUFFIXES:
                continue
            rel = path.relative_to(root).as_posix()
            if rel.lower() in listed:
                continue

            compiled = is_compiled_script(path.read_bytes()[:8])
            findings.emit(
                "SCRIPT_NOT_SHIPPED",
                Category.SCRIPT,
                Severity.WARNING,
                f"{rel}: present in zone_raw but not listed in the zone",
                source_asset=rel,
                likely_cause=(
                    "It compiled, but nothing added it to the zone."
                    if compiled
                    else "It is still source text, so it never compiled and was "
                         "left out rather than shipped broken."
                ),
                suggested_fix=(
                    "Nothing in the map can call it. Either fix it so it "
                    "compiles, or delete it so the omission is not mistaken for "
                    "a working port."
                ),
                detail={"compiled": compiled},
                auto_repairable=False,
            )
        return findings


class MapEntsValidator(IValidator):
    """
    Checks the compiled entity list for what Black Ops II requires to exist.

    This runs against the MapEnts the world compiler produced, not the entities
    that went in, because the two are not the same -- the compiler drops and
    synthesises entities, and one it dropped had to be fixed in the compiler
    itself. Checking the input would have reported success.
    """

    name = "mapents"
    stage = "build"

    #: `getentarray("mp_global_intermission", "classname")` is how the game
    #: finds where to put a connecting player before the match starts. When it
    #: comes back empty, `default_onspawnspectator` reads `.origin` off an
    #: undefined value -- reported as `type undefined is not a vector` and
    #: followed by an access violation.
    REQUIRED_CLASSNAMES: tuple[str, ...] = ("worldspawn", "mp_global_intermission")

    def validate(self, context: ConversionContext) -> list[Finding]:
        import re

        findings = FindingLog()
        # Deliberately not gated on `scratch["native_world"]`. That is set by
        # the conversion stage, so gating on it skipped this check entirely on
        # a standalone `codport build` -- the exact run where the world was
        # most likely to be missing. The fastfile is the evidence; read it.
        ents = self._compiled_ents(context)
        if ents is None:
            return []

        present = set(re.findall(r'"classname"\s+"([^"]+)"', ents))
        for classname in self.REQUIRED_CLASSNAMES:
            if classname in present:
                continue
            findings.emit(
                "MAPENTS_MISSING_REQUIRED",
                Category.ENTITY,
                Severity.FATAL,
                f"the compiled map has no {classname!r} entity",
                source_asset=classname,
                likely_cause=(
                    "The world compiler did not emit it. Black Ops II needs "
                    "this entity to place a player who has just connected."
                ),
                suggested_fix=(
                    "Check tools/oat-world -- the stock build of the world "
                    "compiler validates the intermission entity and then "
                    "discards it, which is what the vendored patch fixes."
                ),
                auto_repairable=False,
            )

        spawns = [c for c in present if c.startswith("mp_") and "spawn" in c]
        # Zombies places players on script structs, not spawn classes: `_zm_gametype::onspawnplayer`
        # falls back to getstructarray("initial_spawn_points", "targetname"), and zombie_coast has four.
        if re.search(r'"targetname"\s+"initial_spawn_points"', ents):
            spawns.append("initial_spawn_points")
        if not spawns:
            findings.emit(
                "MAPENTS_NO_SPAWNS",
                Category.ENTITY,
                Severity.ERROR,
                "the compiled map has no gametype spawn points",
                likely_cause="Nothing was emitted that a gametype can spawn on.",
                suggested_fix="The map will load and then have nowhere to put players.",
                auto_repairable=False,
            )

        return list(findings)

    @staticmethod
    def _compiled_ents(context: ConversionContext) -> str | None:
        """Read MapEnts back out of the fastfile that was actually built."""
        import subprocess
        import tempfile

        toolchain = context.toolchain
        link = context.scratch.get("link_result")
        fastfile = getattr(link, "fastfile", None)
        if not fastfile or not Path(fastfile).is_file():
            return None
        if not toolchain.unlinker.available:
            return None

        with tempfile.TemporaryDirectory(prefix="codport_ents_") as tmp:
            subprocess.run(
                [str(toolchain.unlinker.require()), "-o", tmp,
                 "--include-assets", "mapents", str(fastfile)],
                capture_output=True, text=True, timeout=300,
            )
            found = list(Path(tmp).rglob("*.ents"))
            if not found:
                return None
            return found[0].read_text(encoding="utf-8", errors="replace")


class WorldAssetValidator(IValidator):
    """
    Confirms the built fastfile actually contains a world.

    A zone that declares `>map` is asking for a compiled BSP. Only the
    world-capable Linker build can produce one; the stock release links the
    same zone without complaint and simply leaves the world out. Both runs
    print "Built <name>.ff" and a plausible size.

    Black Ops II then loads the fastfile, finds no clipMap, and stops::

        Could not load col_map_mp "maps/mp/zombie_coast.d3dbsp".
        Couldn't find the bsp for this map.  Please build the fast file
        associated with maps/mp/zombie_coast.d3dbsp and try again.

    Nothing before that moment distinguishes the two builds, which is why this
    reads the fastfile back rather than trusting the build.
    """

    name = "world_assets"
    stage = "build"

    #: What the T6 world compiler emits for one map. `clipmap` is the one the
    #: engine fails on first, but a fastfile missing any of these is not a map.
    REQUIRED_TYPES: tuple[str, ...] = ("clipmap", "gfxworld", "mapents", "comworld")

    def validate(self, context: ConversionContext) -> list[Finding]:
        findings = FindingLog()

        zone = context.scratch.get("zone_file")
        if zone is None or not getattr(zone, "map_type", ""):
            return []

        listed = self._listed_types(context)
        if listed is None:
            return []

        missing = [t for t in self.REQUIRED_TYPES if t not in listed]
        if not missing:
            return []

        findings.emit(
            "BUILD_WORLD_MISSING",
            Category.BUILD,
            Severity.FATAL,
            f"the fastfile declares a map but carries no {', '.join(missing)}",
            likely_cause=(
                "The zone was linked with a Linker that has no BSP creator. It "
                "builds without error and omits the world."
            ),
            suggested_fix=(
                "Link with the world-capable Linker in tools/oat-world. "
                "Without it the map loads to 'Couldn't find the bsp for this map'."
            ),
            auto_repairable=False,
            detail={"missing": missing, "present": sorted(listed)},
        )
        return list(findings)

    @staticmethod
    def _listed_types(context: ConversionContext) -> set[str] | None:
        """Asset types present in the fastfile that was actually built."""
        import subprocess

        toolchain = context.toolchain
        link = context.scratch.get("link_result")
        fastfile = getattr(link, "fastfile", None)
        if not fastfile or not Path(fastfile).is_file():
            return None
        if not toolchain.unlinker.available:
            return None

        proc = subprocess.run(
            [str(toolchain.unlinker.require()), "--list", str(fastfile)],
            capture_output=True, text=True, timeout=600,
        )
        if proc.returncode != 0:
            return None

        types: set[str] = set()
        for line in proc.stdout.splitlines():
            # Strip the terminal colour codes the Unlinker writes.
            clean = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
            if "," in clean:
                types.add(clean.split(",", 1)[0].strip().lower())
        return types


class ScriptLinkValidator(IValidator):
    """
    Links every script a zombies map loads the way Black Ops II will, against the built fastfile.

    The game resolves each include, namespaced call and unqualified call at load and drops the map on
    the first script that fails (`Unresolved external`). zombie_coast v44 built, installed and stopped
    there on `self isspectating()` -- a Black Ops client method that is a client function taking 1 to 2
    arguments in Black Ops II -- and the check that would have caught it ran only from
    tools/diagnostics/audit_build.py. This runs it after every build (codport.validate.script_link,
    with the executable's builtin tables from codport.bo2.exe_builtins).
    """

    name = "script_link"
    stage = "build"

    DESCRIBE = {
        "unqualified": "resolves to no Black Ops II builtin and to no function in scope",
        "include": "includes a script no zone loaded with the map carries",
        "namespace": "calls into a script no zone loaded with the map carries",
        "function": "calls a function its script does not define",
        "disassembly": "could not be read",
    }

    def validate(self, context: ConversionContext) -> list[Finding]:
        findings = FindingLog()
        toolchain = context.toolchain
        if context.config.gamemode() != "zm":
            return []
        link = context.scratch.get("link_result")
        fastfile = getattr(link, "fastfile", None)
        game = (getattr(toolchain, "games", None) or {}).get("t6")
        if not fastfile or not Path(fastfile).is_file() or game is None:
            return []
        if not (toolchain.gsc_tool.available and toolchain.world_unlinker.available):
            return []

        from codport.bo2.db import default_cache_path
        from codport.bo2.exe_builtins import game_executable
        from codport.bo2.runtime_zones import runtime_zone_paths
        from codport.validate.script_link import check_zombies_map

        storage = getattr(toolchain, "plutonium_storage", None)
        result = check_zombies_map(
            Path(fastfile), runtime_zone_paths(game.root, "zm", storage), Path(game.root),
            unlinker=toolchain.world_unlinker.require(), gsc_tool=toolchain.gsc_tool.require(),
            runner=toolchain.runner, cache_dir=default_cache_path().parent / "script_link",
            exe=game_executable(storage, "zm"),
        )
        context.scratch["script_link"] = result

        for script, kind, detail, name in result["problems"]:
            findings.emit(
                "SCRIPT_UNRESOLVED_EXTERNAL",
                Category.SCRIPT,
                Severity.FATAL,
                f"{script.split('|', 1)[-1]}: {self._describe(kind, detail, name)}",
                source_asset=script,
                likely_cause="Black Ops II resolves every script call when the map loads and drops the "
                             "map at the first that fails ('Unresolved external').",
                suggested_fix="Translate the call to Black Ops II's signature (codport.gsc.signatures) "
                              "or carry the script that defines it.",
                auto_repairable=False,
                detail={"kind": kind, "detail": detail, "name": name},
            )
        for script, _kind, detail, name in result.get("warnings", []):
            given, most = detail.split(">")
            findings.emit(
                "SCRIPT_EXTRA_ARGUMENTS",
                Category.SCRIPT,
                Severity.WARNING,
                f"{script.split('|', 1)[-1]}: {name} is called with {given} arguments and Black Ops II "
                f"takes at most {most}; the rest are ignored",
                source_asset=script,
                likely_cause="Black Ops' builtin may have read the extra arguments (a notify, a range).",
                suggested_fix="Check what Black Ops did with them and translate the call.",
                detail={"name": name, "given": given, "max": most},
            )
        if not result.get("exact"):
            findings.emit(
                "SCRIPT_LINK_BY_NAME_ONLY",
                Category.SCRIPT,
                Severity.WARNING,
                "builtin calls were checked by name only: the game executable is not a build codport knows",
                likely_cause="Argument counts and call kinds come from the executable's builtin tables.",
                suggested_fix="Point codport at Plutonium's t6zm.exe (r5346).",
            )
        return list(findings)

    def _describe(self, kind: str, detail: str, name: str) -> str:
        if kind == "call_type":
            other = "function" if detail == "method" else "method"
            return f'"{name}" is called as a {detail}; Black Ops II has it only as a {other}'
        if kind == "too_few":
            given, least = detail.split("<")
            return f'"{name}" is called with {given} arguments; Black Ops II needs at least {least}'
        where = f"{detail}::{name}" if detail else f'"{name}"'
        return f"{where} {self.DESCRIBE.get(kind, kind)}"


class GameplayValidator(IValidator):
    """
    Checks the map is playable, not merely loadable.

    A map that links cleanly and has no player spawn is a successful build and
    a failed port. These checks are the difference.
    """

    name = "gameplay"
    stage = "conversion"

    def validate(self, context: ConversionContext) -> list[Finding]:
        findings = FindingLog()
        package = context.package
        if package is None:
            return []

        converted = context.scratch.get("entities")
        entities = converted.entities if converted else list(package.entities)

        if not entities:
            findings.emit(
                "PLAY_NO_ENTITIES",
                Category.ENTITY,
                Severity.FATAL,
                "the map has no entities at all",
                auto_repairable=False,
            )
            return list(findings)

        from codport.codir.entity import EntityRole

        roles = {e.role for e in entities}

        if not (roles & {EntityRole.PLAYER_SPAWN, EntityRole.TEAM_SPAWN}):
            findings.emit(
                "PLAY_NO_SPAWN",
                Category.ENTITY,
                Severity.ERROR,
                "no player spawn: players cannot enter this map",
                suggested_fix="Add an info_player_start, or confirm the map's script "
                              "creates spawns at runtime.",
                auto_repairable=True,
            )

        mode = context.config.gamemode()
        if mode == "zm" and EntityRole.ENEMY_SPAWNER not in roles:
            findings.emit(
                "PLAY_NO_ZOMBIE_SPAWNER",
                Category.ENTITY,
                Severity.WARNING,
                "a zombies map with no enemy spawners",
                likely_cause="Black Ops II zombie spawning is script-driven, so the "
                             "source's spawner entities may have no direct equivalent.",
                suggested_fix="Wire spawning up in the generated adapter script.",
                auto_repairable=False,
            )

        scripts = context.scratch.get("scripts")
        if scripts is not None and not scripts.converted:
            findings.emit(
                "PLAY_NO_SCRIPTS",
                Category.SCRIPT,
                Severity.WARNING,
                "no scripts were converted: the map will have no gameplay logic",
                likely_cause="Every source script was a shared library, or script "
                             "conversion is disabled in this profile.",
                auto_repairable=False,
            )

        return list(findings)


class ToolchainValidator(IValidator):
    """Confirms the tools needed for the enabled stages are actually present."""

    name = "toolchain"
    stage = "analysis"

    def validate(self, context: ConversionContext) -> list[Finding]:
        findings = FindingLog()
        capabilities = context.toolchain.capabilities()

        required = {
            "build_bo2_fastfile": ("BUILD", "the fastfile cannot be built"),
            "convert_textures": ("IMAGE", "textures cannot be converted to IWI"),
        }
        for capability, (tag, consequence) in required.items():
            if not capabilities.get(capability):
                findings.emit(
                    f"TOOL_MISSING_{tag}",
                    Category.TOOLCHAIN,
                    Severity.ERROR,
                    f"a required tool is missing: {consequence}",
                    suggested_fix="Install OpenAssetTools and set its path in Settings.",
                    auto_repairable=False,
                )

        if not capabilities.get("resolve_bo2_techsets"):
            findings.emit(
                "TOOL_NO_BO2_INSTALL",
                Category.TOOLCHAIN,
                Severity.WARNING,
                "no Black Ops II installation is configured",
                likely_cause="Technique sets are resolved from the game's own "
                             "fastfiles at link time.",
                suggested_fix="Set the Black Ops II path in Settings, or every "
                              "material will fail to resolve its shader.",
                auto_repairable=False,
            )

        return list(findings)


#: Every validator, in the order they run.
VALIDATORS: tuple[IValidator, ...] = (
    ToolchainValidator(),
    ZoneValidator(),
    DependencyValidator(),
    LimitsValidator(),
    MaterialBinaryValidator(),
    ScriptAssetValidator(),
    MapEntsValidator(),
    WorldAssetValidator(),
    ScriptLinkValidator(),
    GameplayValidator(),
)


def run_validators(
    context: ConversionContext, stage: str | None = None
) -> list[Finding]:
    """Run every validator (optionally only those for one stage)."""
    findings: list[Finding] = []
    for validator in VALIDATORS:
        if stage is not None and validator.stage != stage:
            continue
        try:
            findings.extend(validator.validate(context))
        except Exception as exc:
            findings.append(
                Finding(
                    code="VALIDATOR_CRASHED",
                    category=Category.VALIDATION,
                    severity=Severity.WARNING,
                    summary=f"the {validator.name} validator raised {type(exc).__name__}",
                    likely_cause=str(exc),
                    suggested_fix="This is a codport bug; the rest of validation "
                                  "still ran.",
                )
            )
    return findings
