"""
The conversion pipeline.

    SOURCE COD GAME
      -> FORMAT DETECTION -> EXTRACTION -> ANALYSIS -> DEPENDENCY GRAPH
      -> CODIR
      -> BO2 COMPATIBILITY ANALYSIS -> ASSET TRANSLATION -> BEHAVIOUR TRANSLATION
      -> AUTOMATIC REPAIR -> BO2 ASSET GENERATION -> ZONE/FASTFILE BUILD
      -> AUTOMATED VALIDATION -> ERROR ANALYSIS -> ITERATIVE REPAIR
      -> FINAL BO2 MAP

Each stage is separately runnable so the GUI can show progress, the CLI can
stop after any of them, and a failed run can be resumed without redoing the
expensive extraction.

The iterative loop stops for one of three reasons, and says which: the build is
clean, no unrepaired finding has a rule that can act on it, or the iteration
budget ran out. It never reports success while blocking findings remain.
"""

from __future__ import annotations

import copy
import os

import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codport.bo2 import db as bo2db_module
from codport.bo2.linker import Bo2Linker, LinkResult
from codport.bo2.schema import AssetType
from codport.bo2.techsets import TechsetMatcher
from codport.bo2.zone_writer import ZoneFile, validate_zone_name
from codport.codir.asset import AssetKind, CodirPackage
from codport.convert.entities import EntityConverter, generate_adapter_stub
from codport.convert.images import ImageConverter
from codport.convert.materials import MaterialConverter, write_material
from codport.convert.models import ModelConverter, write_model
from codport.convert.scripts import ScriptConverter
from codport.convert.world import WorldConverter, write_map_source
from codport.core.errors import Category, FindingLog, Severity
from codport.core.interfaces import ConversionContext, NullProgress, Result
from codport.core.toolchain import Toolchain
from codport.core.workspace import Workspace
from codport.detect.detector import DetectionResult, detect
from codport.plugins import plugin_for, support_tier


#: Name fragments marking an image as BSP-compiler output. OpenAssetTools
#: sanitises the leading '*' of these asset names into '_' when writing files,
#: so both spellings have to be recognised.
_BAKED_IMAGE_MARKERS: tuple[str, ...] = (
    "lightmap", "reflection_probe", "lightgrid", "outdoor",
)


def _is_compiler_generated(name: str) -> bool:
    if name.startswith("*"):
        return True
    lowered = name.lstrip("_*").lower()
    return any(lowered.startswith(marker) for marker in _BAKED_IMAGE_MARKERS)


#: Black Ops' frost filter carried with its own shader (codport.shaders.ports); the water script
#: draws this material, and falls back to the baked stages when it is absent.
FROST_SHADER_MATERIAL = "codport_2d_frost"
FROST_SHADER_IMAGE = "codport_frost_ice"
#: The frost as a filter pass, under the name Black Ops' client script maps it by.
FROST_FILTER_MATERIAL = "generic_filter_frost"



def black_ops_lineage(game: Any) -> bool:
    """
    Black Ops or World at War: the same engine generation (T4 and T5 share GfxWorld vertices, the light
    grid and the zombies framework's shape), so the zombies, image and effect steps written for Black Ops
    apply to World at War too. Steps that read Black Ops' own data formats stay on "t5" alone.
    """
    return str(game or "").lower() in ("t4", "t5")


@dataclass
class StageResult:
    name: str
    ok: bool = False
    duration: float = 0.0
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "duration": round(self.duration, 2),
            "detail": self.detail,
        }


#: The weapons a ported zombies map has to be able to resolve.
#:
#: Black Ops' zombie `aitype` scripts precache their loadout by name -- the
#: compiled aitype for Call of the Dead carries `m1911_zm` and
#: `frag_grenade_zm` in its string table -- and Black Ops II answers a weapon it
#: cannot find with `defaultweapon_mp`. If that is missing too the map dies on
#: the fallback, naming the fallback rather than the weapon actually wanted.
#:
#: These are referenced, not built: the assets pull in view models and animation
#: chains a port does not carry, and building one without them fails outright
#: with "Failed to parse weapon". The list is the core set every stock zombies
#: map declares, taken from zm_nuked's own zone.
#:
#: **Referencing them does not work in game.** zombie_coast, 2026-09-15:
#: `COM_ERROR (1) Could not load default asset 'defaultweapon_mp' ... Tried to load
#: asset 'death_self_zm'`. The zone index has all seven only inside stock zombies
#: *map* zones (zm_transit, zm_nuked, zm_buried, zm_highrise, zm_prison, zm_tomb;
#: defaultweapon_mp also in patch_mp) and never in a zone a custom zombies map loads,
#: so they have to be built into the map (docs/SESSION_2026-09-15_NOTES.md §3x-3y).
#: Black Ops II's per-map overlay materials (`Material_LoadPerMap`), by the script builtin that draws
#: each. Only the electrified one has a stock donor copy (zm_transit); the others are reported.
PERMAP_MATERIALS: dict[str, str] = {
    "setelectrified": "zombie_electric_shock_overlay",
}

ZOMBIES_WEAPONS: tuple[str, ...] = (
    "defaultweapon_mp",
    "zombie_fists_zm",
    "death_throe_zm",
    "death_self_zm",
    "m1911_zm",
    "frag_grenade_zm",
    "knife_zm",
)


@dataclass
class PipelineResult:
    workspace: Any = None
    detection: DetectionResult | None = None
    stages: list[StageResult] = field(default_factory=list)
    findings: FindingLog = field(default_factory=FindingLog)
    link: LinkResult | None = None
    iterations: int = 0
    stop_reason: str = ""
    fidelity: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.link and self.link.ok) and not self.findings.blocking()

    def stage(self, name: str) -> StageResult | None:
        for s in self.stages:
            if s.name == name:
                return s
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "iterations": self.iterations,
            "stop_reason": self.stop_reason,
            "detection": self.detection.to_dict() if self.detection else None,
            "stages": [s.to_dict() for s in self.stages],
            "link": self.link.to_dict() if self.link else None,
            "fidelity": self.fidelity,
            "finding_counts": self.findings.counts(),
            "blocking": len(self.findings.blocking()),
        }


class Pipeline:
    """Runs a whole conversion."""

    def __init__(
        self,
        workspace: Workspace,
        toolchain: Toolchain | None = None,
        progress: Any = None,
    ) -> None:
        self.workspace = workspace
        self.toolchain = toolchain or Toolchain.discover()
        self.progress = progress or NullProgress()
        self.context = ConversionContext(
            workspace=workspace,
            toolchain=self.toolchain,
            progress=self.progress,
        )
        self.result = PipelineResult(workspace=workspace)
        self.plugin: Any = None
        self.matcher: TechsetMatcher | None = None

    # ---- helpers ---------------------------------------------------------

    def _stage(self, name: str, detail: str = "") -> StageResult:
        self.progress.stage(name, detail)
        record = StageResult(name=name)
        self.result.stages.append(record)
        return record

    def _absorb(self, result: Result[Any]) -> Any:
        self.result.findings.extend(result.findings)
        self.context.findings.extend(result.findings)
        return result.value

    # ---- stages ----------------------------------------------------------

    def analyse(self, source: str | Path) -> PipelineResult:
        """Detection, extraction, normalisation and the dependency graph."""
        record = self._stage("Analyse", str(source))
        started = time.perf_counter()

        detection = detect(source)
        self.result.detection = detection
        cfg = self.workspace.config
        # A source this run cannot read stops here, whatever the project already holds: a project's saved game and
        # map used to stand in for a failed detection, and an unreadable Xbox 360 Mob of the Dead (TAff0100 headers)
        # spent an hour rebuilding the zombie_coast left in the folder it was pointed at.
        if not detection.engine:
            self.result.findings.emit(
                "DETECT_FAILED",
                Category.DETECTION,
                Severity.FATAL,
                f"could not identify a Call of Duty game at {source}: {detection.supported_reason()}",
                detail=detection.to_dict(),
                suggested_fix="Point codport at PC fastfiles (.ff), a zone folder, or an extracted asset dump. "
                              "Console fastfiles are not read yet.",
            )
            record.duration = time.perf_counter() - started
            return self.result
        # A project belongs to one map: converting another into it mixed their files.
        if cfg.source_map and detection.map_name and cfg.source_map.lower() != detection.map_name.lower():
            self.result.findings.emit(
                "PROJECT_OTHER_MAP",
                Category.DETECTION,
                Severity.FATAL,
                f"this project was made for {cfg.source_map}, but {source} holds {detection.map_name}",
                suggested_fix="Use a new, empty project folder for this map.",
            )
            record.duration = time.perf_counter() - started
            return self.result
        cfg.source_path = str(source)
        if not cfg.source_game:
            cfg.source_game = detection.engine
            cfg.source_game_confidence = detection.confidence
        if not cfg.source_map:
            cfg.source_map = detection.map_name
        if not cfg.source_map_type:
            cfg.source_map_type = detection.map_type
        self.workspace.save()

        for warning in detection.warnings:
            self.result.findings.emit(
                "DETECT_WARNING", Category.DETECTION, Severity.WARNING, warning
            )

        if not cfg.source_game:
            self.result.findings.emit(
                "DETECT_FAILED",
                Category.DETECTION,
                Severity.FATAL,
                f"could not identify a Call of Duty game at {source}",
                suggested_fix="Point codport at a .ff fastfile, a zone folder, or an "
                              "extracted asset dump.",
            )
            record.duration = time.perf_counter() - started
            return self.result

        self.plugin = plugin_for(cfg.source_game, detection.input_kind)
        tier = support_tier(cfg.source_game)
        self.result.findings.emit(
            "DETECT_OK",
            Category.DETECTION,
            Severity.INFO,
            f"{detection.label} detected at {detection.confidence * 100:.0f}% "
            f"confidence (support tier: {tier})",
            detail=detection.to_dict(),
            confidence=detection.confidence,
        )

        extracted = self._absorb(
            self.plugin.extract(Path(source), self.workspace.extracted, self.context)
        )
        if extracted is None:
            record.duration = time.perf_counter() - started
            return self.result

        if str(self.workspace.config.source_game or "").lower() == "t4":
            self._merge_t4_iwd_scripts(Path(extracted), source)
        self._merge_t5_weapons(Path(extracted))
        self._merge_shared_effects(Path(extracted))
        package = self._absorb(self.plugin.ingest(Path(extracted), self.context))
        if package is None:
            record.duration = time.perf_counter() - started
            return self.result

        self.context.package = package
        self._add_source_dynents(package, Path(extracted))
        self.context.graph = package.build_graph()
        self._graph_fx_dependencies(package)
        self._graph_perk_machine_models(package)
        self._graph_powerup_models(package, Path(extracted))
        self._graph_t5_weapon_dependencies(package)

        self.progress.stage("Analyse", "writing normalised data")
        package.save(self.workspace.normalized)
        self.workspace.write_report("analysis.json", self._analysis_report(package, detection))

        record.ok = True
        record.duration = time.perf_counter() - started
        record.detail = {
            "counts": package.counts(),
            "graph_nodes": len(self.context.graph),
            "missing_references": len(self.context.graph.missing()),
        }
        return self.result

    def _graph_fx_dependencies(self, package: CodirPackage) -> None:
        """
        Teach the dependency graph what the ported effects need.

        Every stage is restricted to the graph's closure, so a material that
        only an effect uses is not converted unless the graph knows an effect
        wants it -- and a material the zone lists but nobody wrote fails the
        build. Effects were previously only ever substituted, so nothing had
        taught the graph this edge existed.

        Only effects the map actually loads are marked as roots; the source
        fastfile carries plenty it never plays.
        """
        graph = self.context.graph
        packages = self.context.scratch.get("fx_packages") or {}
        if graph is None or not packages:
            return

        from codport.convert.fx import collect_fx_paths

        wanted = collect_fx_paths(package) | self._t5_weapon_effects() | self._dynent_effects() | self._patch_effects()
        for name in sorted(wanted):
            fx_package = packages.get(name)
            if fx_package is None:
                continue
            graph.mark_root(AssetKind.FX, name)
            for material in fx_package.materials():
                graph.link(AssetKind.FX, name, AssetKind.MATERIAL, material)
            for model in fx_package.models():
                graph.link(AssetKind.FX, name, AssetKind.MODEL, model)
            # A runner's child is a real dependency: it is loaded when the
            # parent plays, so it has to ship too.
            for child in fx_package.child_effects():
                if child in packages:
                    graph.link(AssetKind.FX, name, AssetKind.FX, child)
                    graph.mark_root(AssetKind.FX, child)

    def _graph_t5_weapon_dependencies(self, package: CodirPackage) -> None:
        """
        The carried Black Ops weapons' models and materials are roots: nothing in the map reaches a
        view model or a HUD icon, and every stage converts only what the graph reaches.
        """
        graph = self.context.graph
        report = self.context.scratch.get("t5_weapons")
        if graph is None or report is None:
            return
        from codport.convert.t5_weapons import read_weapon_file, weapon_references

        extracted = Path(self.context.scratch.get("t5_weapons_root") or self.workspace.extracted)
        for weapon in report.weapons:
            path = extracted / "weapons" / weapon
            if not path.is_file():
                continue
            refs = weapon_references(read_weapon_file(path))
            graph.mark_root(AssetKind.WEAPON, weapon)
            for model in refs["model"]:
                if model in package.models:
                    graph.link(AssetKind.WEAPON, weapon, AssetKind.MODEL, model)
                    graph.mark_root(AssetKind.MODEL, model)
            for material in refs["material"]:
                if material in package.materials:
                    graph.link(AssetKind.WEAPON, weapon, AssetKind.MATERIAL, material)
                    graph.mark_root(AssetKind.MATERIAL, material)

    def _graph_perk_machine_models(self, package: CodirPackage) -> None:
        """
        Ship each perk machine's lit model with it.

        A Black Ops map's entities name only the unlit machine (`zombie_vending_jugg`); the
        lit one (`zombie_vending_jugg_on`) is what the perk script swaps in at power-on, and
        Black Ops' copy lives in common_zombie, which extraction already recovers. Nothing in
        the map reaches it, so without a root it is never converted and the machine cannot
        light up in its own style (zombie_coast shipped these by hand, 2026-09-18).
        """
        graph = self.context.graph
        if graph is None or self.workspace.config.gamemode() != "zm":
            return
        from codport.bo2.zombies_perks import machines
        from codport.gsc.map_patches import script_spawned_entities

        # Machines the map's script spawns (Coast's Mule Kick) are in no entity the graph reads.
        spawned = script_spawned_entities(self.workspace.config.source_map or "")
        for _, model in machines([*package.entities, *spawned]):
            for name in (model, f"{model}_on"):
                if model and name in package.models:
                    graph.mark_root(AssetKind.MODEL, name)

    def _graph_powerup_models(self, package: CodirPackage, extracted: Path) -> None:
        """
        Ship the model of every powerup the map includes (codport.bo2.zombies_powerups): Black Ops
        II's powerup script precaches them by name and no zone a usermap loads has them.
        """
        graph = self.context.graph
        if graph is None or self.workspace.config.gamemode() != "zm":
            return
        from codport.bo2.zombies_powerups import included_powerups, powerup_hud_materials, powerup_models

        powerups = included_powerups(sorted(Path(extracted).glob("maps/*.gsc")))
        wanted = powerup_models(powerups)
        shipped = [m for m in wanted if m in package.models]
        for model in shipped:
            graph.mark_root(AssetKind.MODEL, model)
        # And the HUD icon each shows while it runs, where the source has one of the same name.
        for material in powerup_hud_materials(powerups):
            if material in package.materials:
                graph.mark_root(AssetKind.MATERIAL, material)
        if powerups:
            self.result.findings.emit(
                "ZM_POWERUP_MODELS", Category.ZONE, Severity.INFO if len(shipped) == len(wanted) else Severity.WARNING,
                f"{len(shipped)} of {len(wanted)} powerup models carried for {len(powerups)} included powerups",
                likely_cause="Black Ops II's _zm_powerups precaches each included powerup's model by name.",
                suggested_fix="A missing one draws as the default model; add it to the source dump.",
                detail={"powerups": powerups, "carried": shipped,
                        "missing": [m for m in wanted if m not in package.models]},
            )

    def load_database(self, force: bool = False) -> None:
        record = self._stage("BO2 database", "learning what Black Ops II expects")
        started = time.perf_counter()

        database = bo2db_module.load_or_build(
            self.toolchain,
            self.workspace.converted / "_dbwork",
            force=force,
            progress=self.progress,
        )
        self.context.bo2db = database
        self.matcher = TechsetMatcher(database)

        if database.degraded:
            self.result.findings.emit(
                "DB_DEGRADED",
                Category.MATERIAL,
                Severity.WARNING,
                "the Black Ops II compatibility database is running on seed data",
                likely_cause="No Black Ops II install was found, so the technique-set "
                             "catalogue could not be learned from the game.",
                suggested_fix="Set the Black Ops II path in Settings and rebuild the "
                              "database. Material matching is much weaker without it.",
                confidence=0.3,
            )

        record.ok = True
        record.duration = time.perf_counter() - started
        record.detail = database.stats()

    def convert(self) -> PipelineResult:
        """Run every enabled converter and lay out the BO2 zone project."""
        if self.context.package is None:
            raise RuntimeError("analyse() must run before convert()")
        if self.matcher is None:
            self.load_database()

        record = self._stage("Convert", self.workspace.config.profile)
        started = time.perf_counter()
        step_seconds = self._time_steps()
        package: CodirPackage = self.context.package
        cfg = self.workspace.config
        self._drop_truncated_images()

        zone = ZoneFile(zone_name=cfg.effective_zone_name())
        ok, message = validate_zone_name(cfg.effective_zone_name(), cfg.build.package_as)
        if not ok:
            self.result.findings.emit(
                "ZONE_NAME",
                Category.ZONE,
                Severity.ERROR,
                message,
                suggested_fix="Set the zone name to 'mod' in project settings.",
                auto_repairable=True,
            )

        scores: dict[str, float] = {}

        if self.context.enabled("images"):
            scores["images"] = self._convert_images(package, zone)
        if self.context.enabled("materials"):
            scores["materials"] = self._convert_materials(package, zone)
        if self.context.enabled("models"):
            scores["models"] = self._convert_models(package, zone)
        if self.context.enabled("entities"):
            scores["entities"] = self._convert_entities(package, zone)
        # The world is compiled before collision: when a real world is built it
        # carries its own clipMap, and the stock-primitive shell is neither
        # needed nor wanted on top of it.
        native = False
        if cfg.build.native_world:
            native = self._compile_native_world(package, zone)
            scores["world"] = 0.75 if native else 0.0

        if self.context.enabled("collision") and not native:
            scores["collision"] = self._convert_collision(package, zone)
        if self.context.enabled("world") and not native:
            scores["world"] = self._convert_world(package, zone)
        elif native:
            # Still run the world converter for its lighting analysis and the
            # Radiant .map, but its score is superseded by the native build.
            self._convert_world(package, zone)
        # FX and sound must resolve before scripts: their substitution maps are
        # what let the translator rewrite loadfx and playSound calls.
        if self.context.enabled("fx"):
            scores["fx"] = self._convert_fx(package, zone)
        self._emit_t5_weapons(zone)
        if self.context.enabled("sounds"):
            scores["sounds"] = self._convert_sound(package, zone)
        # Before scripts: the map script asks for the minimap by name on its
        # first line, so the material has to exist by the time it runs.
        self._build_shell_assets(zone)
        if self.context.enabled("scripts"):
            scores["scripts"] = self._convert_scripts(package, zone)
            self._build_carried_animtrees(zone)
            self._build_zombie_types(zone)
            self._reference_client_animations()
        # Unconditional: the world stage stubs required scripts even when the
        # script converter is switched off, and those stubs still need bytecode.
        compiled_ratio = self._compile_zone_scripts(zone)
        if "scripts" in scores:
            scores["scripts"] *= compiled_ratio
            self._build_strings(package, zone)

        self._report_unconvertible(package)
        self._balance_alt_arsenal()
        self._write_hud_icons(zone)
        self._separate_effect_materials(zone)
        self._fit_image_buffer()

        # Last, over the finished zone: materials, the minimap shell and the world
        # all add technique sets, and every one has to exist when the map runs.
        resolution = self._resolve_runtime_techsets(zone)

        zone_path = zone.write(self.workspace.zone_source)
        self.context.scratch["zone_file"] = zone
        self.context.scratch["stage_scores"] = scores

        record.ok = True
        record.duration = time.perf_counter() - started
        record.detail = {
            "zone_file": str(zone_path),
            "zone_entries": zone.counts(),
            "stage_scores": {k: round(v, 3) for k, v in scores.items()},
            "techsets": resolution.to_dict() if resolution is not None else None,
            # Where the stage's time went, step by step (inclusive: a step's time counts its sub-steps).
            "step_seconds": {k: round(v, 1) for k, v in sorted(step_seconds.items(), key=lambda kv: -kv[1])},
        }
        self._untime_steps()
        return self.result

    def _resolve_runtime_techsets(self, zone: ZoneFile) -> Any:
        """
        Make every technique set the zone lists exist when the map actually runs.

        A reference only works if a zone the game has *loaded* contains the asset.
        World, sky and minimap technique sets exist only inside individual map
        fastfiles, so shipping them as references gave mp_area51 no world at all.
        Those are embedded from a stock donor map, as stock maps do; the rest stay
        references. See `codport.bo2.runtime_zones`.
        """
        from codport.bo2.db import default_cache_path
        from codport.bo2.runtime_zones import (
            TechsetDumper,
            ZoneIndex,
            donor_zone_paths,
            resolve_techsets,
            runtime_zone_paths,
        )

        game = self.toolchain.games.get("t6")
        game_root = game.root if game else None
        gamemode = self.workspace.config.gamemode()
        unlinker = self.toolchain.source_unlinker()
        exe = unlinker.path if unlinker.available else None
        cache = default_cache_path().parent

        runtime = runtime_zone_paths(game_root, gamemode, self.toolchain.plutonium_storage)
        resolution = resolve_techsets(
            zone,
            index=ZoneIndex(exe, self.toolchain.runner, cache / "zone_index_t6.json"),
            runtime_zones=runtime,
            donor_zones=donor_zone_paths(game_root, gamemode, exclude=runtime),
            dumper=TechsetDumper(exe, self.toolchain.runner, cache / "techsets"),
            zone_raw=self.workspace.zone_raw,
            findings=self.result.findings,
        )
        self.context.scratch["techset_resolution"] = resolution
        return resolution

    # ---- individual converters -------------------------------------------

    def _fit_image_buffer(self) -> None:
        """
        Halve any uncompressed image too big for Black Ops II's 16 MB image load buffer ("Needed to allocate at
        least ... MB to load images"), until it fits: in practice a lightmap. A campaign level's is 2048 x 3072
        RGBA (la_2: 25 MB). Coordinates into it are normalised, and halving keeps its three stacked pages
        aligned, so only its resolution changes. Compressed images are left alone (as RGBA they would grow).
        """
        from codport.formats.iwi import IWI_FORMATS, read_iwi_header
        from codport.formats.iwi_image import IWI_RGBA, read_iwi_image, write_iwi_image

        limit = 0x1000000
        folder = self.workspace.zone_raw / "images"
        fitted = []
        for path in sorted(folder.glob("*.iwi")) if folder.is_dir() else []:
            if path.stat().st_size <= limit:
                continue
            info = read_iwi_header(path)
            if info.format_code != IWI_RGBA or info.width < 2 or info.height < 6:
                continue
            image = read_iwi_image(path)
            if image is None:
                continue
            width, height = info.width, info.height
            while width * height * 4 * 4 // 3 > limit - 64 and width > 1 and height > 3:
                width, height = width // 2, height // 2
            from PIL import Image

            write_iwi_image(image.resize((width, height), Image.LANCZOS), path)
            fitted.append(f"{path.stem} {info.width}x{info.height} -> {width}x{height}")
        if fitted:
            self.result.findings.emit(
                "IMAGE_FIT_LOAD_BUFFER", Category.IMAGE, Severity.NOTE,
                "images too big for Black Ops II's 16 MB image load buffer were halved to fit: " + "; ".join(fitted))

    def _drop_truncated_images(self) -> None:
        """
        Remove any IWI in the project cut short by an interrupted build, before anything reuses it. Several
        paths keep an image that already exists (normal maps, spec bakes, ported sources); zombie_coast v135
        failed its link on normal maps a stopped build had half written, one repaired per pass until the
        pass budget ran out.
        """
        from codport.formats.iwi import is_bo2_ready, read_iwi_header

        folder = self.workspace.zone_raw / "images"
        dropped = []
        for path in folder.glob("*.iwi") if folder.is_dir() else []:
            ok, reason = is_bo2_ready(read_iwi_header(path))
            if not ok and reason.startswith("truncated"):
                try:
                    path.unlink()
                    dropped.append(path.stem)
                except OSError:
                    continue
        if dropped:
            self.result.findings.emit(
                "IMAGE_TRUNCATED_DROPPED", Category.IMAGE, Severity.INFO,
                f"{len(dropped)} images cut short by an interrupted build were removed to be made again: "
                + ", ".join(dropped[:8]))

    def _convert_images(self, package: CodirPackage, zone: ZoneFile) -> float:
        converter = ImageConverter()
        self.context.scratch["image_converter"] = converter
        scores: list[float] = []
        referenced = 0
        skipped_baked = 0

        needed = self._needed(AssetKind.IMAGE, set(package.images))
        items = [(n, i) for n, i in package.images.items() if n in needed]
        self.context.scratch["needed_images"] = {n for n, _ in items}

        # The map's own baked lightmap, when the world stage found one.
        world_lightmap = str((package.world.extras or {}).get("world_lightmap") or "")
        # Further lightmaps a source baked into (World at War: `<world_lightmap>_<n>`); none for Black Ops.
        world_lightmaps = {world_lightmap} | {
            f"{world_lightmap}_{n}"
            for n in range(1, int((package.world.extras or {}).get("world_lightmap_count") or 1))}

        # Each image is its own ImageConverter run (a subprocess, ~0.4 s): all of them at once on every core,
        # then taken in the original order below, as one at a time.
        from concurrent.futures import ThreadPoolExecutor

        def wanted(name: str) -> bool:
            return (not self.context.is_ignored(name) and not name.startswith("$")
                    and not (_is_compiler_generated(name) and name not in world_lightmaps))

        jobs = [(name, image) for name, image in items if wanted(name)]
        with ThreadPoolExecutor(max_workers=max(1, os.cpu_count() or 4)) as pool:
            futures = {name: pool.submit(converter.convert, image, self.context) for name, image in jobs}

        for index, (name, image) in enumerate(items):
            self.progress.progress(index, len(items), "textures")
            if self.context.is_ignored(name):
                continue

            # Lightmaps and reflection probes are BSP-compiler output bound only by
            # GfxWorld. Most still have nothing to reference them and cost real time
            # to convert -- 660 textures on a big map -- so they are skipped.
            #
            # The map's own lightmap is the exception, and has to be: the world now
            # samples it directly, so skipping it is the difference between shipping
            # the source's light bake and lighting the map with a flat grey
            # placeholder.
            if _is_compiler_generated(name) and name not in world_lightmaps:
                skipped_baked += 1
                continue

            # Images whose name begins with '$' are generated by the engine
            # itself ($white, $black, $default, $outdoor). Every Call of Duty
            # title has its own, they have no file to convert, and rebuilding
            # one would override the game's copy. They are referenced instead.
            if name.startswith("$"):
                zone.add(
                    AssetType.IMAGE,
                    name,
                    reference=True,
                    comment="engine-generated image; resolved from the game",
                )
                referenced += 1
                continue

            result = futures[name].result()
            self._absorb(result)
            if result.value is not None:
                zone.add(AssetType.IMAGE, name)
                scores.append(result.confidence)

        if referenced:
            self.result.findings.emit(
                "IMG_ENGINE_REFERENCED",
                Category.IMAGE,
                Severity.INFO,
                f"{referenced} engine-generated images referenced from Black Ops II "
                "rather than rebuilt",
                confidence=1.0,
            )

        if skipped_baked:
            self.result.findings.emit(
                "IMG_BAKED_SKIPPED",
                Category.IMAGE,
                Severity.INFO,
                f"{skipped_baked} baked lightmaps and reflection probes skipped",
                likely_cause="They are BSP-compiler output that nothing in the port "
                             "references. The map's own lightmap is converted; these "
                             "are the rest.",
                suggested_fix="Reflection probes are not carried yet, so specular "
                              "reflections fall back to whatever Black Ops II supplies.",
                confidence=1.0,
            )

        # Loose .iwi alongside the fastfile is how working BO2 map mods ship:
        # the fastfile carries image headers and the pixel data lives beside it.
        if self.workspace.config.build.loose_iwi:
            self._copy_loose_iwi()

        return sum(scores) / len(scores) if scores else 0.0

    def _copy_loose_iwi(self) -> None:
        import shutil

        source = self.workspace.zone_raw / "images"
        if not source.is_dir():
            return
        destination = self.workspace.bo2 / "textures"
        destination.mkdir(parents=True, exist_ok=True)
        for iwi in source.glob("*.iwi"):
            shutil.copy2(iwi, destination / iwi.name)

    def _convert_materials(self, package: CodirPackage, zone: ZoneFile) -> float:
        assert self.matcher is not None
        converter = MaterialConverter(self.matcher)
        self.context.scratch["material_converter"] = converter
        scores: list[float] = []

        needed = self._needed(AssetKind.MATERIAL, set(package.materials))
        items = [(n, m) for n, m in package.materials.items() if n in needed]
        self.context.scratch["needed_materials"] = {n for n, _ in items}
        world_extras = getattr(getattr(package, "world", None), "extras", None) or {}
        marks = set(world_extras.get("world_marks") or ()) if self.workspace.config.source_game == "t5" else set()
        marks -= set(world_extras.get("world_materials") or ())     # a mark the world itself draws: the world's
        pending_marks: dict[str, Any] = {}
        referenced = 0
        for index, (name, material) in enumerate(items):
            self.progress.progress(index, len(items), "materials")
            if self.context.is_ignored(name):
                continue

            # Like `$`-prefixed images, a `$`-prefixed material is an engine
            # built-in ($default3d, $raw). Black Ops II has its own, they bind
            # engine-generated images we cannot supply, and rebuilding one would
            # override the game's copy.
            if name.startswith("$"):
                zone.add(
                    AssetType.MATERIAL,
                    name,
                    reference=True,
                    comment="engine built-in material; resolved from the game",
                )
                referenced += 1
                continue

            if name in marks:
                # Only ever Black Ops' own shaders: a mark on a matched stock set is the stock mark again.
                from codport.bo2.impact_marks import WORLD_MARK_TECHSETS

                result = converter.convert(material, self.context)
                self._absorb(result)
                if result.value is not None:
                    # Ported against the stock mark's own world set: the matcher, not seeing a world surface,
                    # gave v138's marks model sets, which the world port refuses ("world technique set mc").
                    result.value.payload["techniqueSet"] = WORLD_MARK_TECHSETS[name]
                    result.value.payload["cameraRegion"] = "litTrans"
                    result.value.techset = WORLD_MARK_TECHSETS[name]
                if result.value is not None and self._port_shaders(name, result.value, zone, optional=True):
                    pending_marks[name] = result.value
                continue

            result = converter.convert(material, self.context)
            self._absorb(result)
            if result.value is None:
                continue
            # Every Black Ops lit material, the hero weapon shaders too. v84-v94 left those out, taking
            # v83's black M1911 for proof their alpha was already gloss; the R4 port inverts them and
            # its M1911 is silver, and v83 was black with the same material as R4's -- the lighting
            # it stood in (Coast's two dark probes), not the gloss, made it black.
            if black_ops_lineage(self.workspace.config.source_game):
                # Black Ops' own shaders first (codport.convert.shader_port): they read Black Ops' own
                # images, so neither the metal bake nor the gloss inversion applies to them.
                before = copy.deepcopy(result.value) if name.startswith("wc/") else None
                if self._port_shaders(name, result.value, zone):
                    if before is not None:
                        # Undone if the world's lightmap cannot follow (_settle_world_shaders).
                        self.context.scratch.setdefault("world_port_undo", {})[name] = (material, before)
                else:
                    self._bake_metal_packing(material, result.value, zone)
                    self._bind_gloss_maps(result.value, zone)
            if black_ops_lineage(self.workspace.config.source_game):
                from codport.convert.materials import carry_surface_type

                carry_surface_type(result.value.payload, self._source_surface_type_bits(name))
            write_material(result.value, self.workspace.zone_raw)
            zone.add(AssetType.MATERIAL, name)
            scores.append(result.confidence)
            package.techsets[material.source_techset or name] = result.value.techset

        porter = self.context.scratch.get("shader_porter")
        if porter is not None and porter.world_ported:
            self.context.scratch["zone_file"] = zone
            self._settle_world_shaders(package, porter)
        if pending_marks:
            self._write_world_marks(pending_marks, porter, zone)
        if porter is not None:
            self.result.findings.emit(
                "SHADERS_PORTED", Category.MATERIAL, Severity.INFO,
                f"{porter.stats['ported']} materials drawn with Black Ops' own shaders "
                f"({len(porter.written)} technique sets); {porter.stats['kept']} kept their matched set",
                confidence=1.0,
                detail={"kept_because": dict(sorted(porter.reasons.items(), key=lambda kv: -kv[1])[:30])},
            )

        if referenced:
            self.result.findings.emit(
                "MAT_ENGINE_REFERENCED",
                Category.MATERIAL,
                Severity.INFO,
                f"{referenced} engine built-in materials referenced from Black Ops II "
                "rather than rebuilt",
                confidence=1.0,
            )

        # Technique sets are ALWAYS references. Embedding a rebuilt copy of a
        # shared techset overrides the game's own and black-screens the menu
        # with nothing logged.
        for techset in sorted(converter.techsets_used):
            zone.add(
                AssetType.TECHNIQUE_SET,
                techset,
                reference=True,
                comment="resolved from the game's own fastfiles",
            )

        return sum(scores) / len(scores) if scores else 0.0

    def _source_surface_type_bits(self, name: str) -> int:
        """The source material's `surfaceTypeBits` from its dump, 0 when unknown."""
        import json as _json

        path = Path(self.workspace.extracted) / "materials" / f"{name}.json"
        try:
            return int(_json.loads(path.read_text(encoding="utf-8")).get("surfaceTypeBits") or 0)
        except (OSError, ValueError):
            return 0

    def _machines_with_own_collision(self) -> list[str]:
        """
        The source's perk machine models that carry their own collision (`codportCollision` in the dump): their
        collision is an invisible copy of the machine, not Black Ops II's machine-sized box, which stood out of
        Black Ops' PHD Flopper above the floor (zombie_coast v175 testers).
        """
        import json as _json

        workspace = getattr(getattr(self, "workspace", None), "extracted", None)
        if workspace is None:
            return []
        folder = Path(workspace) / "xmodel"
        found: list[str] = []
        for path in sorted(folder.glob("zombie_vending*.json")) if folder.is_dir() else []:
            try:
                data = _json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if data.get("codportCollision") and int(data.get("collLod", -1)) >= 0:
                found.append(path.stem)
        return found

    def _settle_world_shaders(self, package: CodirPackage, porter: Any) -> None:
        """
        World surfaces drawn with Black Ops' shaders read the lightmap in Black Ops' own layout, so the
        map's one lightmap is rewritten that way (lightmap_t5 "bo1") -- when every world material that
        reads it was ported. Otherwise the ported ones go back to their matched sets and the lightmap
        stays in Black Ops II's layout.
        """
        import json as _json

        from codport.convert.lightmap_t5 import pack_bo1_lightmaps, read_bo1_lightmaps, rgba8_iwi

        extras = package.world.extras or {}
        target = str(extras.get("world_lightmap") or "")
        sources = extras.get("world_lightmap_sources") or []
        reason = ""
        if porter.lightmap_blockers:
            reason = (f"{len(porter.lightmap_blockers)} world material(s) reading the lightmap could not be "
                      f"carried: {', '.join(porter.lightmap_blockers[:5])}")
        elif not target or len(sources) != 3:
            reason = "the map's lightmap set was not rebuilt from Black Ops' three images"
        else:
            try:
                atlas = pack_bo1_lightmaps(*read_bo1_lightmaps(*sources))
                data = rgba8_iwi(atlas)
                for folder in (self.workspace.zone_raw / "images", self.workspace.bo2 / "textures"):
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / f"{target}.iwi").write_bytes(data)
            except (OSError, ValueError) as exc:
                reason = f"the Black Ops lightmap layout could not be written: {exc}"
            else:
                self.result.findings.emit(
                    "WORLD_SHADERS_PORTED", Category.LIGHTING, Severity.INFO,
                    f"{len(porter.world_ported)} world materials drawn with Black Ops' own shaders; the lightmap "
                    f"{target} carries Black Ops' three images as their own bytes ({atlas.shape[1]}x{atlas.shape[0]} "
                    "RGBA8, filtered by the ported shaders), so baked light follows the normal maps as in Black Ops",
                    confidence=1.0,
                )
                return
        zone = self.context.scratch.get("zone_file")
        undo = self.context.scratch.get("world_port_undo") or {}
        for name, original in porter.world_ported.items():
            material, before = undo.get(name, (None, None))
            if before is not None and zone is not None:
                self._bake_metal_packing(material, before, zone)
                self._bind_gloss_maps(before, zone)
                write_material(before, self.workspace.zone_raw)
            else:
                path = self.workspace.zone_raw / "materials" / f"{name}.json"
                path.write_text(_json.dumps(original, indent=4), encoding="utf-8")
        porter.stats["ported"] -= len(porter.world_ported)
        porter.stats["kept"] += len(porter.world_ported)
        self.result.findings.emit(
            "WORLD_SHADERS_KEPT", Category.LIGHTING, Severity.WARNING,
            f"{len(porter.world_ported)} world materials keep their matched Black Ops II sets: {reason}",
            confidence=1.0,
        )
        porter.world_ported.clear()

    def _write_world_marks(self, pending: dict[str, Any], porter: Any, zone: ZoneFile) -> None:
        """
        Black Ops' bullet marks, in place of the stock ones, when the world reads its lightmap in Black Ops'
        layout (codport.bo2.impact_marks). Otherwise the stock marks read Black Ops II's and stay.
        """
        import copy as _copy

        from codport.bo2.impact_marks import aliases_for

        if porter is None or not porter.world_ported:
            return
        written = {}
        for name, converted in pending.items():
            write_material(converted, self.workspace.zone_raw)
            zone.add(AssetType.MATERIAL, name, comment="Black Ops' mark over the stock one: reads the world's lightmap")
            written[name] = converted
        for alias, sibling in aliases_for(set(written)).items():
            twin = _copy.deepcopy(written[sibling])
            twin.name = alias
            write_material(twin, self.workspace.zone_raw)
            zone.add(AssetType.MATERIAL, alias, comment=f"stands in with Black Ops' {sibling}")
        self.result.findings.emit(
            "WORLD_MARKS_PORTED", Category.LIGHTING, Severity.INFO,
            f"{len(written)} bullet-mark materials drawn with Black Ops' own shaders over the stock ones "
            f"(+{len(aliases_for(set(written)))} stand-ins), so marks read the world's Black Ops lightmap",
            confidence=1.0,
        )

    def _port_shaders(self, name: str, converted: Any, zone: ZoneFile, optional: bool = False) -> bool:
        """Draw the material with Black Ops' own shaders when every pass carries and checks out."""
        if not getattr(self.workspace.config.build, "port_shaders", True) or not self.workspace.extracted:
            return False
        # World at War's world shaders read its own two lightmaps (the secondary split in halves), not the
        # one Black Ops II lightmap the port ships; drawn with them the world blew out white (Nuketown,
        # 2026-10-05). World surfaces keep Black Ops II's world shaders until that layout is carried.
        if str(self.workspace.config.source_game or "").lower() == "t4" and name.startswith("wc/"):
            return False
        porter = self.context.scratch.get("shader_porter")
        if porter is None:
            from codport.bo2.db import stock_techset_roots
            from codport.convert.shader_port import ShaderPorter

            from codport.bo2.db import default_cache_path

            # The source game's own shared zones (World at War's are under t4, codport.convert.t4_shared).
            game = str(self.workspace.config.source_game or "t5").lower()
            shared = sorted((default_cache_path().parent / "source_shared" / game).glob("*"))
            from codport.convert.materials import MaterialConverter as _Materials

            porter = ShaderPorter(self.workspace.extracted, self.workspace.zone_raw, stock_techset_roots(),
                                  source_roots=shared, archived_images=_Materials._archived_images(self.context))
            self.context.scratch["shader_porter"] = porter
        try:
            result = porter.port(name, converted.payload, optional=optional)
        except Exception as exc:  # noqa: BLE001 - a port that fails keeps the matched set
            porter.reasons[f"error: {type(exc).__name__}"] = porter.reasons.get(f"error: {type(exc).__name__}", 0) + 1
            return False
        if result.payload is None:
            return False
        if result.techset not in self.context.scratch.setdefault("ported_techsets", set()):
            self.context.scratch["ported_techsets"].add(result.techset)
            zone.add(AssetType.TECHNIQUE_SET, result.techset,
                     comment=f"Black Ops' {porter.written.get(result.techset, '')}, translated and compiled")
        converted.payload = result.payload
        converted.techset = result.techset
        converted.images = list(result.images)
        from codport.convert.shader_port import BO1_SOURCE_SUFFIX

        for image in result.images:
            if image.endswith(BO1_SOURCE_SUFFIX) and image not in self.context.scratch.setdefault("bo1_source_images", set()):
                self.context.scratch["bo1_source_images"].add(image)
                zone.add(AssetType.IMAGE, image, comment="Black Ops' packed specular map as its own shaders read it")
                loose = self.workspace.bo2 / "textures"
                loose.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.workspace.zone_raw / "images" / f"{image}.iwi", loose / f"{image}.iwi")
        converted.notes.append(f"drawn with Black Ops' own shaders ({result.techset})")
        return True

    def _bake_metal_packing(self, material: Any, converted: Any, zone: ZoneFile) -> None:
        """
        Black Ops' `sc0` lit sets store metalness, occlusion and roughness, not a specular colour
        (codport.convert.metal_spec); their colour and specular maps are baked into what Black Ops
        II reads. The baked specular already holds gloss, so the gloss pass leaves it alone.
        """
        from codport.convert.metal_spec import bake, baked_names, is_metal_packed

        if not is_metal_packed(getattr(material, "source_techset", "") or ""):
            return
        textures = converted.payload.get("textures") or []
        colour = next((t for t in textures if t.get("name") == "colorMap"), None)
        spec = next((t for t in textures if t.get("name") == "specularMap"), None)
        if colour is None or spec is None:
            return
        c_img, s_img = str(colour.get("image") or ""), str(spec.get("image") or "")
        if not c_img or not s_img or c_img.startswith(("$", ",")) or s_img.startswith(("$", ",")):
            return
        images = self.workspace.zone_raw / "images"
        c_name, s_name = baked_names(c_img, s_img)
        done: dict[str, bool] = self.context.scratch.setdefault("metal_packing", {})
        key = f"{c_name}|{s_name}"
        if key not in done:
            # The packed map as Black Ops drew it. The converter greys a packed specular in place for Black Ops
            # II's stock shaders (images.py, `.neutral.dds`), and baked from that grey every metal part came out
            # near black (MP5K detail 5/255, v135: the bakes had never loaded before, their names too long).
            spec_source = images / f"{s_img}.iwi"
            workspace = self.workspace.root
            if (workspace / "converted" / "textures" / f"{s_img}.neutral.dds").is_file():
                for folder in (workspace / "recovered_images", workspace / "extracted" / "images"):
                    if (folder / f"{s_img}.dds").is_file():
                        spec_source = folder / f"{s_img}.dds"
                        break
            try:
                done[key] = bake(images / f"{c_img}.iwi", spec_source, images, c_name, s_name)
            except (OSError, ValueError):
                done[key] = False
            if done[key]:
                zone.add(AssetType.IMAGE, c_name, comment="Black Ops metal-packed colour, metal taken out of the diffuse")
                zone.add(AssetType.IMAGE, s_name, comment="Black Ops metal-packed specular, baked to colour and gloss")
        if not done[key]:
            return
        colour["image"], spec["image"] = c_name, s_name
        for old, new in ((c_img, c_name), (s_img, s_name)):
            if old in converted.images:
                converted.images[converted.images.index(old)] = new
        # Already gloss: the gloss pass must not invert it back.
        self.context.scratch.setdefault("gloss_maps", {})[s_name] = None

    def _bind_gloss_maps(self, converted: Any, zone: ZoneFile) -> None:
        """
        Point a Black Ops material's specularMap at a copy whose alpha is gloss, not roughness.

        Black Ops' specular alpha is roughness and Black Ops II's is gloss (codport.convert.gloss);
        left as it was, every rough surface became a mirror. The copy is made once per image, in
        the compressed blocks, beside the converted original.
        """
        from codport.convert.gloss import gloss_image_name, write_gloss_variant

        images = self.workspace.zone_raw / "images"
        made: dict[str, str | None] = self.context.scratch.setdefault("gloss_maps", {})
        for texture in converted.payload.get("textures") or []:
            if texture.get("name") != "specularMap":
                continue
            image = str(texture.get("image") or "")
            if not image or image.startswith(("$", ",")):
                continue
            if image not in made:
                source = images / f"{image}.iwi"
                made[image] = None
                if source.is_file() and write_gloss_variant(source, images) is not None:
                    made[image] = gloss_image_name(image)
                    zone.add(AssetType.IMAGE, made[image],
                             comment="Black Ops specular map, alpha turned from roughness into gloss")
            if made[image]:
                texture["image"] = made[image]
                if image in converted.images:
                    converted.images[converted.images.index(image)] = made[image]

    def _convert_models(self, package: CodirPackage, zone: ZoneFile) -> float:
        converter = ModelConverter()
        self.context.scratch["model_converter"] = converter
        scores: list[float] = []

        # Only ship what the map needs. The extracted set includes assets that
        # came from shared zones and do not belong in the output.
        needed = self._needed_models(package)

        items = [(n, m) for n, m in package.models.items() if n in needed]
        self.context.scratch["needed_models"] = {n for n, _ in items}
        for index, (name, model) in enumerate(items):
            self.progress.progress(index, len(items), "models")
            if self.context.is_ignored(name):
                continue
            result = converter.convert(model, self.context)
            self._absorb(result)
            if result.value is None:
                continue
            write_model(result.value, self.workspace.zone_raw)
            zone.add(AssetType.XMODEL, name)
            scores.append(result.confidence)

        if scores:
            # Without a partclassification.csv every bone is hitloc "none" and bullets do no damage.
            from codport.bo2.partclass import write_table

            sources = [Path(m.source_path) for n, m in items if m.source_path]
            path, rows, measured = write_table(self.workspace.zone_raw, sources)
            self.context.scratch["partclassification"] = {"rows": rows, "from_source_models": measured}
        return sum(scores) / len(scores) if scores else 0.0

    def _needed(self, kind: str, fallback: set[str]) -> set[str]:
        """
        Assets of `kind` reachable from the map's roots.

        Recovering referenced assets from the source game's sibling fastfiles
        pulls in whole shared zones, so the extracted set is far larger than
        the map needs -- on Der Riese, 2628 textures for a map that uses about
        700. Converting all of them wastes minutes and ships a bloated
        fastfile, so every stage is restricted to the closure.

        Falls back to everything when the graph is unavailable: shipping too
        much is recoverable, shipping too little is not.
        """
        graph = self.context.graph
        if graph is None:
            return fallback
        needed = {node.name for node in graph.closure() if node.kind == kind}
        return needed or fallback

    def _needed_models(self, package: CodirPackage) -> set[str]:
        return self._needed(AssetKind.MODEL, set(package.models))

    def _convert_entities(self, package: CodirPackage, zone: ZoneFile) -> float:
        converter = EntityConverter(self.plugin.entity_classname_map() if self.plugin else {})
        result = converter.convert(package.entities, self.context)
        self._absorb(result)
        if result.value is None:
            return 0.0

        converted = result.value
        self.context.scratch["entities"] = converted

        map_name = self.workspace.config.output_map_name() or "map"
        ents_path = self.workspace.zone_raw / "maps" / f"{map_name}.d3dbsp.ents"
        ents_path.parent.mkdir(parents=True, exist_ok=True)
        ents_path.write_text(converted.render(), encoding="utf-8")

        # In native mode the world compiler BUILDS the mapents asset from the
        # glTF entity nodes and names it maps/mp/<name>.d3dbsp. Listing our own
        # copy as well makes the linker look for a source file that is not
        # there and fail the whole build. The .ents above is still written, as
        # a readable record of what was converted.
        if not self.workspace.config.build.native_world:
            zone.add(AssetType.MAP_ENTS, map_name)

        if converted.adapters:
            stub = generate_adapter_stub(converted.adapters, map_name)
            stub_path = self.workspace.bo2 / "scripts" / f"{map_name}_adapters.gsc"
            stub_path.parent.mkdir(parents=True, exist_ok=True)
            stub_path.write_text(stub, encoding="utf-8")

        return result.confidence

    def _compile_native_world(self, package: CodirPackage, zone: ZoneFile) -> bool:
        """
        Build genuine Black Ops II world assets.

        Emits the glTF the T6 world compiler consumes and marks the zone as a
        map, which is what activates the compiler inside the linker. The world
        assets themselves are produced during the link, not here.

        Never falls back silently: if this cannot run, the reason is reported
        and `build.allow_collision_fallback` decides what happens next.
        """
        from codport.bo2.native_world import build_world_gltf, write_required_scripts

        self.progress.stage("Convert", "native world")
        findings = FindingLog()

        if not self.toolchain.world_linker.available:
            findings.emit(
                "WORLD_NATIVE_NO_COMPILER",
                Category.WORLD,
                Severity.ERROR if not self.workspace.config.build.allow_collision_fallback
                else Severity.WARNING,
                "native world compilation is enabled but no world-capable Linker "
                "was found",
                likely_cause=(
                    "The stock OpenAssetTools release cannot build a GfxWorld. A "
                    "build of pull request #539 is required."
                ),
                suggested_fix=(
                    "Point Settings at a Linker built from "
                    "github.com/LJW-Dev/OpenAssetTools branch bsp-compilation, or "
                    "set build.allow_collision_fallback to use the collision "
                    "primitive approximation instead."
                ),
                auto_repairable=False,
            )
            self.result.findings.extend(findings)
            return False

        config = self.context.config
        if config.gamemode() == "zm" and black_ops_lineage(config.source_game):
            self._prepare_zombies_entities(zone, findings)
            self._prepare_zombie_spawns(findings)
        self._apply_map_entity_patches(findings)
        if config.source_game == "t5":
            # Before the world: its worldspawn names the LUT material this writes.
            self._build_bo1_grade(zone, findings)
        elif config.source_game == "t4":
            self._build_t4_grade(zone, findings)

        result = build_world_gltf(self.context, findings)
        outdoor = self.context.scratch.get("outdoor_image")
        if outdoor:
            zone.add(AssetType.IMAGE, outdoor, comment="the source world's outdoor map (codport.bo2.outdoor)")
        self._skin_window_boards(zone, findings)
        chalk = self.context.scratch.get("wall_chalk_assets") or []
        for image, material in chalk:
            zone.add(AssetType.IMAGE, image, comment="Black Ops II gun's wall chalk, drawn from its model")
            zone.add(AssetType.MATERIAL, material, comment="Black Ops II gun's wall chalk")
        if config.gamemode() == "zm":
            from codport.bo2.zm_globe import SCOREBOARD_ICON, add_scoreboard_icon
            icon = add_scoreboard_icon(self.workspace.root, self.workspace.zone_raw, config.effective_zone_name())
            if icon:
                zone.add(AssetType.IMAGE, SCOREBOARD_ICON, comment="the map's scoreboard icon")
                zone.add(AssetType.MATERIAL, SCOREBOARD_ICON, comment="the map's scoreboard icon")
                findings.emit("ZM_SCOREBOARD_ICON", Category.WORLD, Severity.INFO,
                              f"the scoreboard's map icon ({SCOREBOARD_ICON}) is drawn from globe/{icon}")
        if chalk:
            findings.emit("ZM_WALL_CHALK", Category.WORLD, Severity.INFO,
                          f"{len(chalk)} Black Ops II wall chalk outline(s) drawn from the guns' models: "
                          + ", ".join(m for _, m in chalk))
        self.result.findings.extend(findings)
        self.context.findings.extend(findings)
        self.context.scratch["native_world"] = result

        if not result.ok:
            findings.emit(
                "WORLD_NATIVE_FAILED",
                Category.WORLD,
                Severity.ERROR,
                f"native world compilation could not start (stage: {result.stage})",
                suggested_fix="See the findings above for the specific cause.",
                auto_repairable=False,
            )
            self.result.findings.extend(findings)
            return False

        # The compiler refuses to link without its required script set. These
        # are source text for now; `_compile_zone_scripts` turns them into
        # bytecode and lists them.
        self.context.scratch["required_scripts"] = write_required_scripts(
            self.context, zone, findings
        )
        self.result.findings.extend(findings)

        # `>map,<mode>` is what tells the linker to run the world compiler.
        mode = {"zm": "ZM", "sp": "SP"}.get(self.context.config.gamemode(), "MP")
        zone.header_notes.append(
            "This zone declares a map type, which makes the linker compile real "
            "world assets from BSP/map_gfx.gltf."
        )
        zone.map_type = mode

        if mode == "ZM":
            self._declare_zombies_defaults(zone)
            self._add_celshade_filter(zone)
        return True

    def _add_celshade_filter(self, zone: ZoneFile) -> None:
        """
        The cel shading filter (codport.mods.celshade) every ported zombies map carries, off unless the host
        picks CEL SHADING in the lobby's MAP SETTINGS; the map's scripts turn it on (codport.gsc.zombies_adapter).
        """
        from codport.mods import celshade

        try:
            celshade.write_filter_assets(self.workspace.zone_raw)
        except Exception as exc:  # d3d.ShaderCompileError, OSError: the map still builds without it
            self.result.findings.emit("CELSHADE_FAILED", Category.ZONE, Severity.WARNING,
                                      f"the cel shading filter could not be built: {exc}")
            return
        zone.add(AssetType.TECHNIQUE_SET, celshade.TECHSET, comment="cel shading filter (lobby MAP SETTINGS)")
        zone.add(AssetType.MATERIAL, celshade.MATERIAL, comment="cel shading filter (lobby MAP SETTINGS)")

    def _declare_zombies_defaults(self, zone: ZoneFile) -> None:
        """
        Declare the core weapons every zombies map is expected to carry.

        Black Ops II reaches for `defaultweapon_mp` whenever a weapon asset it
        wants is missing, and a zone that does not carry it dies on the fallback
        rather than on the real cause::

            COM_ERROR (1)
            Could not load default asset 'defaultweapon_mp' for asset type 'weapon'

        Every stock zombies map *builds* the core set (zm_nuked's zone lists 98
        weapons). Referencing them links but does not work in game: none is in
        `common_zm`, `code_post_gfx_zm` or any other zone a custom zombies map loads
        (zone index, 2026-09-15), and zombie_coast died on `death_self_zm` at load.

        So they are built, from a dump of stock zm_nuked used as an extra asset
        search path (`codport/bo2/zombies_weapons.py`): all seven link with every
        model, animation, effect, material and image they pull in. Without a donor
        they stay referenced, and that is reported, because the map will not load.
        """
        donor = self._zombies_weapon_donor()
        wanted = self._zombies_arsenal(donor)
        # Black Ops' own weapons (codport.convert.t5_weapons): their files are written to the
        # project's zone_raw after the effects convert (`_emit_t5_weapons`), and the Linker takes a
        # project's own asset before a donor's of the same name.
        t5 = self.context.scratch.get("t5_weapons") if getattr(self, "context", None) is not None else None
        for weapon in (getattr(t5, "weapons", None) or {}):
            if weapon not in wanted:
                wanted.append(weapon)
        # Black Ops II's own guns beside the map's, picked at the start of a game (codport.bo2.alt_arsenal).
        alt = self._plan_alt_arsenal(donor, wanted, bool(getattr(t5, "weapons", None)))
        if alt is not None:
            for weapon in alt.weapons:
                if weapon not in wanted:
                    wanted.append(weapon)
            if alt.doubletap1_icon:
                zone.add(AssetType.MATERIAL, alt.doubletap1_icon, comment="Black Ops' Double Tap icon, for Double Tap 1.0")
                from codport.bo2.alt_arsenal import DOUBLETAP1_SLOT_MATERIAL
                zone.add(AssetType.MATERIAL, DOUBLETAP1_SLOT_MATERIAL,
                         comment="Black Ops' Double Tap icon in the perk row's Tombstone slot, for Double Tap 1.0")
            for model in alt.doubletap2_machine or ():
                zone.add(AssetType.XMODEL, model, comment="Black Ops II's Double Tap 2.0 machine, for Double Tap 2.0")
            for anim in sorted(alt.anim_renames.values()):
                zone.add(AssetType.XANIM, anim, comment="Black Ops II weapon view animation, renamed beside the map's own")
        for weapon in wanted:
            existing = next(
                (e for e in zone.entries if e.asset_type is AssetType.WEAPON and e.name == weapon),
                None,
            )
            if existing is None:
                zone.add(AssetType.WEAPON, weapon, reference=not donor.ready)
            elif donor.ready:
                existing.reference = False

        context = getattr(self, "context", None)
        result = getattr(self, "result", None)
        if donor.ready:
            from codport.bo2.zombies_weapons import CORE_SCRIPTS

            # The stock scripts every zombies map carries in its own fastfile. patch_zm's
            # `_zm_weapons` and `_zm_powerups` call into them; zombie_coast v29 stopped at load on
            # `give_ballistic_knife` in `_zm_melee_weapon` without them.
            for script in CORE_SCRIPTS:
                zone.add(AssetType.SCRIPT, script, comment="stock zombies script, built from the donor dump")
            # Weapon rumble names are runtime rawfile lookups, not linker
            # dependencies. Carry definitions and their high/low curve files.
            rumble_dir = donor.path / "rumble"
            if rumble_dir.is_dir():
                workspace = getattr(self, "workspace", None)
                zone_raw = getattr(workspace, "zone_raw", None) if workspace else None
                for rumble in sorted(rumble_dir.rglob("*")):
                    if rumble.is_file():
                        rel = rumble.relative_to(donor.path)
                        if zone_raw is not None:
                            dest = zone_raw / rel
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(rumble, dest)
                        zone.add(AssetType.RAWFILE, rel.as_posix(),
                                 comment="stock weapon rumble definition or curve")
            # The player's body and first-person arms. Without view hands the engine never builds
            # the first-person view object, and drawing the held weapon faults (zombie_coast,
            # 0x00577734). Stock zm_nuked's CIA character, until a map's own are ported.
            from codport.bo2.zombies_weapons import STOCK_ZOMBIES_FX
            from codport.gsc.zombies_adapter import DEFAULT_CHARACTER

            for fx in STOCK_ZOMBIES_FX:
                if (donor.path / "fxpkg" / fx.replace("/", "@")).exists():
                    zone.add(AssetType.FX, fx, comment="loaded by Black Ops II's own zombie scripts, from the donor dump")

            character = None
            if all((donor.path / "xmodel" / f"{m}.json").is_file() for m in DEFAULT_CHARACTER):
                character = DEFAULT_CHARACTER
                for model in character:
                    zone.add(AssetType.XMODEL, model, comment="stock zm_nuked player character, from the donor dump")
            perks = self._plan_zombies_perks(zone, wanted, donor.path)
            collision = self._runtime_model("zm_collision_perks1") if perks is not None and perks.enabled else None
            if context is not None:
                context.scratch["weapon_donor"] = str(donor.path)
                # What the zombies script adapter builds its weapon table and hooks from.
                context.scratch["zombies"] = {
                    "weapons": list(wanted), "character": character,
                    "perks": perks, "perk_collision_model": collision,
                    "perk_own_collision": self._machines_with_own_collision(),
                    "alt_arsenal": alt,
                }
            zone.header_notes.append(
                f"Zombies weapons are built from stock {donor.path.name}: no zone a custom "
                "zombies map loads contains them, and Black Ops II dies on the first one it "
                "cannot find."
            )
            return

        zone.header_notes.append(
            f"Zombies weapons are only referenced ({donor.reason}); the map will stop at "
            "load on the first one Black Ops II cannot find."
        )
        if result is not None:
            result.findings.emit(
                "ZM_WEAPONS_NOT_BUILT",
                Category.ZONE,
                Severity.ERROR,
                "the core zombies weapons could not be built into the map; it will stop at load",
                likely_cause=donor.reason,
                suggested_fix="Point codport at the Black Ops II install and codport's own "
                              "OpenAssetTools build, then convert again.",
                detail={"weapons": list(ZOMBIES_WEAPONS)},
            )

    def _separate_effect_materials(self, zone: ZoneFile) -> None:
        """The source effects' materials Black Ops II also has, renamed (codport.bo2.material_collisions)."""
        if not black_ops_lineage(self.workspace.config.source_game):
            return
        try:
            from codport.bo2.runtime_zones import runtime_contained

            stock = runtime_contained(self.toolchain, self.workspace.config.gamemode(), "material")
        except Exception:
            stock = set()
        if not stock:
            return
        from codport.bo2.material_collisions import rename_colliding_effect_materials

        result = rename_colliding_effect_materials(self.workspace.zone_raw, stock)
        lowered = {s.lower() for s in stock}
        for entry in zone.entries:
            if entry.asset_type is AssetType.MATERIAL and not entry.reference and entry.name in result.renamed:
                continue
            if (entry.asset_type is AssetType.MATERIAL and not entry.reference and entry.name.lower().startswith("gfx_")
                    and entry.name.lower() in lowered and entry.name not in result.renamed.values()):
                self.result.findings.emit(
                    "MAT_EFFECT_NAME_COLLISION", Category.MATERIAL, Severity.ERROR,
                    f"{entry.name} ships under the name of Black Ops II's own effect material and replaces it for "
                    "every effect loaded with the map",
                    suggested_fix="rename it where the source draws with it (codport.bo2.material_collisions)",
                )
        for entry in zone.entries:
            if entry.asset_type is AssetType.MATERIAL and not entry.reference and entry.name in result.renamed:
                entry.name = result.renamed[entry.name]
                entry.comment = "Black Ops' own, renamed: Black Ops II has a material of its name"
        if result.renamed:
            self.result.findings.emit(
                "MAT_EFFECT_NAME_SEPARATED", Category.MATERIAL, Severity.INFO,
                f"{len(result.renamed)} source effect materials renamed in {len(result.effects)} effects, so they no "
                "longer replace Black Ops II's own of the same name (whose effects drew them as black squares)",
                detail={"renamed": dict(list(result.renamed.items())[:60])},
            )
        self._separate_images(zone)

    def _separate_images(self, zone: ZoneFile) -> None:
        """The source's images Black Ops II's own assets also name, renamed (codport.bo2.material_collisions)."""
        from codport.bo2.material_collisions import rename_colliding_images
        from codport.bo2.runtime_zones import runtime_contained

        extracted = self.workspace.extracted
        # Black Ops' images: the map's dump, and those recovered from Black Ops' shared zones and archives --
        # the Pack-a-Punch flash's `fxt_fire_gas_flash` came from there, missed the rename and drew the black
        # squares on through v156.
        source_images: set[str] = set()
        for folder in (extracted / "images", self.workspace.path("recovered_images")):
            if folder.is_dir():
                source_images |= {p.stem for p in folder.glob("*")}
        source_materials = {p.relative_to(extracted / "materials").as_posix()[:-5]
                            for p in (extracted / "materials").rglob("*.json")} if (extracted / "materials").is_dir() else set()
        try:
            stock = set(runtime_contained(self.toolchain, self.workspace.config.gamemode(), "image"))
        except Exception:
            stock = set()
        stock |= self._donor_image_names()
        renamed = rename_colliding_images(self.workspace.zone_raw, source_images, stock, source_materials)
        if not renamed:
            return
        for entry in zone.entries:
            if entry.asset_type is AssetType.IMAGE and not entry.reference and entry.name in renamed:
                entry.name = renamed[entry.name]
                entry.comment = "Black Ops' own, renamed: Black Ops II has an image of its name"
        self.result.findings.emit(
            "IMG_NAME_SEPARATED", Category.MATERIAL, Severity.INFO,
            f"{len(renamed)} source images renamed where the source's materials draw them, so Black Ops II's own "
            "materials of the same image names draw their own (the Pack-a-Punch flash's black ring)",
            detail={"renamed": dict(list(renamed.items())[:60])},
        )

    #: Method name prefixes the Convert stage times step by step (_time_steps).
    TIMED_STEP_PREFIXES = ("_convert_", "_compile_", "_build_", "_emit_", "_port_", "_separate_", "_fit_",
                           "_resolve_", "_write_", "_prepare_", "_plan_", "_skin_", "_balance_", "_report_")

    def _time_steps(self) -> dict[str, float]:
        """
        Time every Convert step for this run: each method named like a step (TIMED_STEP_PREFIXES) is
        wrapped on this instance only, its seconds summed by name. Undone by _untime_steps.
        """
        seconds: dict[str, float] = {}
        wrapped: list[str] = []
        for name in dir(type(self)):
            if not name.startswith(self.TIMED_STEP_PREFIXES) or name in self.__dict__:
                continue
            method = getattr(self, name, None)
            if not callable(method):
                continue

            def timed(*args, _method=method, _name=name, **kwargs):
                begun = time.perf_counter()
                try:
                    return _method(*args, **kwargs)
                finally:
                    seconds[_name] = seconds.get(_name, 0.0) + time.perf_counter() - begun

            setattr(self, name, timed)
            wrapped.append(name)
        self._timed_steps = wrapped
        return seconds

    def _untime_steps(self) -> None:
        for name in getattr(self, "_timed_steps", []):
            self.__dict__.pop(name, None)
        self._timed_steps = []

    def _donor_image_names(self, linked_only: bool = False) -> set[str]:
        """
        Every image a Black Ops II dump on disk holds: the donors this zone links, and (unless `linked_only`)
        every other dump in the donor cache -- the same set the output audit checks against
        (check_image_name_collisions). Only the linked donors are where the Linker finds an image: a
        multiplayer build links none of the zombies dumps, and the lightning's images skipped as "a dump
        has them" were then in no search path (mp_coast, 2026-10-02).
        """
        from codport.bo2.db import default_cache_path

        folders = [self.context.scratch.get("weapon_donor_path"), *self.context.scratch.get("extra_donors", [])]
        cache = default_cache_path().parent / "donors"
        if cache.is_dir() and not linked_only:
            folders += sorted(cache.glob("*"))
        names: set[str] = set()
        for folder in folders:
            if folder and (Path(folder) / "images").is_dir():
                names |= {p.stem for p in (Path(folder) / "images").glob("*.iwi")}
        return names

    def _skin_window_boards(self, zone: ZoneFile, findings: FindingLog) -> None:
        """The window ZBarriers' boards drawn with the map's own board texture (codport.bo2.board_skin)."""
        donor = self.context.scratch.get("window_board_donor")
        if not donor:
            return
        from codport.bo2.board_skin import write_board_skin
        from codport.bo2.zombies_entities import BOARD_MODELS

        skin = write_board_skin(self.workspace.zone_raw / "BSP" / "map_gfx.gltf", self.workspace.zone_raw,
                                Path(donor), BOARD_MODELS)
        if skin.material is None:
            findings.emit("ZM_BOARD_SKIN_SKIPPED", Category.MATERIAL, Severity.WARNING,
                          "the window boards keep Black Ops II's plain wood: " + skin.reason)
            return
        zone.add(AssetType.MATERIAL, skin.material, comment="window boards in the map's own board texture")
        findings.emit("ZM_BOARD_SKIN", Category.MATERIAL, Severity.INFO,
                      f"{len(skin.models)} window board models drawn with {skin.source} as {skin.material}")

    def _link_footstep_tables(self, zone: ZoneFile, findings: FindingLog, game: Any, tool: Any) -> None:
        """The stock footstep tables, without which no walking step makes a sound (codport.bo2.footsteps)."""
        from codport.bo2.db import default_cache_path
        from codport.bo2.footsteps import ensure_footstep_tables, stage_footstep_tables

        tables = ensure_footstep_tables(tool.path if tool.available else None, self.toolchain.runner,
                                        game.root if game else None, default_cache_path().parent)
        staged = stage_footstep_tables(tables, self.workspace.zone_raw) if tables is not None else []
        for name in staged:
            zone.add(AssetType.FOOTSTEP_TABLE, name, comment="Black Ops II's walking footstep sounds")
        if staged:
            findings.emit("ZM_FOOTSTEP_TABLES", Category.SOUND, Severity.INFO,
                          f"{len(staged)} footstep tables linked from the stock zone, so walking steps sound")
        else:
            findings.emit("ZM_FOOTSTEP_TABLES_MISSING", Category.SOUND, Severity.ERROR,
                          "no footstep tables could be dumped: walking will make no sound "
                          "(the Unlinker must be codport's build with the footsteptable dumper)")

    def _prepare_zombies_entities(self, zone: ZoneFile, findings: FindingLog) -> None:
        """
        Give a Black Ops zombies map the mystery box and window ZBarriers Black Ops II needs.

        Before the world glTF is written, because that is where entities go. The ZBarriers,
        their board models and animations come from a stock zone dump (`ensure_zbarrier_donor`),
        which is then searched at link time. See `codport.bo2.zombies_entities`.
        """
        from codport.bo2.db import default_cache_path
        from codport.bo2.zombies_entities import (
            BOARD_MODELS, MAGICBOX_ANIMS, MAGICBOX_MODELS, MAGICBOX_ZBARRIER, WINDOW_ZBARRIER,
            add_zombies_entities,
        )
        from codport.bo2.zombies_weapons import ensure_zbarrier_donor

        game = self.toolchain.games.get("t6")
        tool = self.toolchain.source_unlinker()
        donor = ensure_zbarrier_donor(tool.path if tool.available else None, self.toolchain.runner,
                                      game.root if game else None, default_cache_path().parent)
        if not donor.ready or donor.path is None:
            findings.emit(
                "ZM_ZBARRIERS_UNAVAILABLE", Category.ENTITY, Severity.WARNING,
                "no mystery box or window ZBarriers could be built; the box will not exist and "
                "zombies cannot tear through windows",
                likely_cause=donor.reason,
            )
            return

        def has(kind: str, name: str) -> bool:
            path = donor.path / {"zbarrier": "zbarrier", "xmodel": "xmodel", "xanim": "xanim"}[kind]
            return (path / name).is_file() or (path / f"{name}.json").is_file() or (path / f"{name}.cpxa").is_file()

        boxes = has("zbarrier", MAGICBOX_ZBARRIER) and all(has("xmodel", m) for m in MAGICBOX_MODELS) \
            and all(has("xanim", a) for a in MAGICBOX_ANIMS)
        windows = has("zbarrier", WINDOW_ZBARRIER) and all(has("xmodel", m) for m in BOARD_MODELS)

        self._link_footstep_tables(zone, findings, game, tool)

        converted = self.context.scratch.get("entities")
        package = self.context.package
        source = list(converted.entities) if converted is not None else list(package.entities)
        placed = add_zombies_entities(source, boxes=boxes, windows=windows,
                                      brush_bounds=self._source_brush_bounds())
        if converted is not None:
            converted.entities = placed.entities
        else:
            package.entities.entities = placed.entities

        # Doors name their sound by the map's add_sound key; Black Ops II plays it as the alias.
        from codport.bo2.zombies_entities import add_sound_table, resolve_sound_keys

        table = add_sound_table((s.source or "") for s in package.scripts.values())
        rewritten = resolve_sound_keys(placed.entities, table)
        if rewritten:
            findings.emit(
                "ZM_SOUND_KEYS_RESOLVED", Category.ENTITY, Severity.INFO,
                f"{len(rewritten)} entity sound key(s) given the alias Black Ops II plays: "
                + ", ".join(sorted(set(rewritten))[:6]),
            )

        kinds = {"zbarrier": AssetType.ZBARRIER, "xmodel": AssetType.XMODEL, "xanim": AssetType.XANIM}
        for kind, names in placed.zone.items():
            for name in sorted(names):
                zone.add(kinds[kind], name, comment="zombies ZBarrier asset, from the donor dump")
        donors = self.context.scratch.setdefault("extra_donors", [])
        if str(donor.path) not in donors:
            donors.append(str(donor.path))
        if placed.windows:
            self.context.scratch["window_board_donor"] = str(donor.path)

        # Black Ops II draws setelectrified() with a per-map material (Material_LoadPerMap:
        # zombie_electric_shock_overlay), registered with "create a default if missing": a map
        # without it draws the default checkerboard over the whole screen (zombie_coast v78, George's
        # slam). It is carried from the donor's stock copy whenever the map's scripts electrify.
        sources = " ".join((s.source or "") for s in package.scripts.values()).lower()
        for builtin, material in PERMAP_MATERIALS.items():
            if builtin not in sources:
                continue
            if (donor.path / "materials" / f"{material}.json").is_file():
                zone.add(AssetType.MATERIAL, material, comment=f"per-map overlay for {builtin}(), from the donor dump")
            else:
                findings.emit(
                    "ZM_PERMAP_MATERIAL_MISSING", Category.MATERIAL, Severity.WARNING,
                    f"the map calls {builtin}() but the donor has no {material}; Black Ops II will draw "
                    "its default checkerboard over the screen",
                )

        if placed.chests or placed.windows:
            findings.emit(
                "ZM_ZBARRIERS_ADDED", Category.ENTITY, Severity.INFO,
                f"{len(placed.chests)} mystery box chest(s) and {len(placed.windows)} window barrier(s) "
                f"given Black Ops II ZBarriers ({len(placed.aligned)} placed on Black Ops' own planks); "
                f"{placed.removed} Black Ops box model(s) removed; runtime unverified",
            )
        for what, why in sorted(placed.skipped.items()):
            findings.emit("ZM_ZBARRIER_SKIPPED", Category.ENTITY, Severity.WARNING, f"{what}: {why}")
        if not boxes:
            findings.emit("ZM_MAGICBOX_ASSETS_MISSING", Category.ENTITY, Severity.WARNING,
                          f"the ZBarrier donor at {donor.path} lacks the mystery box assets")
        if not windows:
            findings.emit("ZM_WINDOW_ASSETS_MISSING", Category.ENTITY, Severity.WARNING,
                          f"the ZBarrier donor at {donor.path} lacks the window barrier assets")

    def _apply_map_entity_patches(self, findings: FindingLog) -> None:
        """The documented entity fixes for this particular map (`codport.gsc.map_patches`)."""
        from codport.gsc.map_patches import apply_entity_patches

        name = self.context.config.source_map
        # Every map: the generic patches (GENERIC_ENTITY_PATCHES) apply whether or not it has its own.
        converted = self.context.scratch.get("entities")
        package = self.context.package
        entities = list(converted.entities) if converted is not None else list(package.entities)
        entities, notes = apply_entity_patches(name, entities)
        if converted is not None:
            converted.entities = entities
        else:
            package.entities.entities = entities
        for note in notes:
            findings.emit("MAP_PATCH_APPLIED", Category.ENTITY, Severity.INFO, f"{name}: {note}")

    def _prepare_zombie_spawns(self, findings: FindingLog) -> None:
        """
        Plan the map's zombie types and lay out Black Ops II's spawn locations and spawners.

        Only when every zombie type the zones use can be rewritten: a half-converted layout
        would spawn some zombies with a type the zone cannot load. See `codport.bo2.zombies_ai`.
        """
        from codport.bo2.zombies_ai import (
            STOCK_AITYPE, TREE, boss_aitypes, location_aitypes, restructure_spawns, stock_anim_references,
            zombie_types, zone_groups,
        )

        converted = self.context.scratch.get("entities")
        package = self.context.package
        entities = list(converted.entities) if converted is not None else list(package.entities)
        wanted = location_aitypes(entities, zone_groups(entities))
        if not wanted:
            return
        bosses = boss_aitypes(entities)
        types, problems = zombie_types(package, wanted, bosses)
        # A boss that cannot be built is reported and left out; it does not hold up the zombies.
        for boss in sorted(bosses):
            if boss in problems:
                findings.emit("ZM_BOSS_NOT_BUILT", Category.ENTITY, Severity.WARNING,
                              f"boss {boss} was not given a Black Ops II type: {problems.pop(boss)}")
        bosses = {t.aitype for t in types} & bosses
        donor = self._zombies_weapon_donor()
        reason = ""
        if problems:
            reason = "; ".join(f"{k}: {v}" for k, v in sorted(problems.items()))
        elif not donor.ready or donor.path is None:
            reason = donor.reason or "no weapon donor"
        elif not all((donor.path / rel).is_file() for rel in (
                f"animtrees/{TREE}.atr", f"animstatedefs/{TREE}.asd", f"aitype/{STOCK_AITYPE}.gsc")):
            reason = f"the donor lacks stock {TREE}'s animtree, state machine or aitype"
        anim_refs = None
        if not reason:
            anim_refs = stock_anim_references(self.toolchain.gsc_tool.path, self.toolchain.runner, donor.path)
            if anim_refs is None:
                reason = f"stock {STOCK_AITYPE}'s anim references could not be decompiled"
        if reason:
            findings.emit(
                "ZM_ZOMBIE_TYPES_NOT_BUILT", Category.ENTITY, Severity.WARNING,
                "the map's zombies were not given Black Ops II types or spawners, so none may spawn",
                likely_cause=reason,
            )
            return

        placed = restructure_spawns(entities, [t.aitype for t in types if t.aitype not in bosses], bosses)
        self.context.scratch["zombie_bosses"] = sorted(bosses)
        if converted is not None:
            converted.entities = placed.entities
        else:
            package.entities.entities = placed.entities
        self.context.scratch["zombies_spawn_locations"] = True
        self.context.scratch["zombie_types"] = {"types": types, "anim_refs": anim_refs, "donor": str(donor.path)}
        findings.emit(
            "ZM_SPAWNS_ADDED", Category.ENTITY, Severity.INFO,
            f"{placed.spawners} zombie spawner(s) for {', '.join(placed.aitypes)}"
            f"{f', {placed.bosses} boss spawner(s)' if placed.bosses else ''}; locations: "
            f"{placed.risers} rise, {placed.fallers} fall, {placed.in_place} in place "
            f"({placed.removed_copies} spawner-position risers/fallers replaced); runtime unverified",
        )

    def _build_carried_animtrees(self, zone: ZoneFile) -> None:
        """
        The source's own animtrees a translated script declares, and their animations
        (codport.bo2.carried_animtrees): the crane hook and lifeboats, the flinger and zipline rides.
        """
        import shutil as _shutil

        plan = self.context.scratch.get("carried_animtrees") or {}
        summary = self.context.scratch.get("scripts")
        if not plan or summary is None:
            return
        declared = {name.lower() for c in summary.converted.values() if c.translation is not None
                    for name in c.translation.animtrees_carried}
        extracted = Path(self.workspace.extracted)
        raw = self.workspace.zone_raw
        findings = FindingLog()
        shipped: dict[str, list[str]] = {}
        for key, tree in sorted(plan.items()):
            if key not in declared:
                continue
            rel = f"animtrees/{tree.name}.atr"
            (raw / rel).parent.mkdir(parents=True, exist_ok=True)
            (raw / rel).write_text(tree.text, encoding="utf-8")
            zone.add(AssetType.RAWFILE, rel, comment="the source map's own animtree, cut to the animations it carries")
            (raw / "xanim").mkdir(parents=True, exist_ok=True)
            from codport.bo2.carried_animtrees import is_prop_tree, without_delta

            for anim in tree.animations:
                source = extracted / "xanim" / f"{anim}.cpxa"
                if is_prop_tree(tree.name):
                    (raw / "xanim" / f"{anim}.cpxa").write_bytes(without_delta(source.read_bytes()))
                else:
                    _shutil.copyfile(source, raw / "xanim" / f"{anim}.cpxa")
                zone.add(AssetType.XANIM, anim, comment=f"from the source map's {tree.name} animtree")
            shipped[tree.name] = tree.animations
        if shipped:
            findings.emit("SCR_ANIMTREES_CARRIED", Category.SCRIPT, Severity.INFO,
                          f"{len(shipped)} source animtree(s) shipped with the map: "
                          + ", ".join(f"{k} ({len(v)} animations)" for k, v in shipped.items()),
                          detail={"animations": shipped,
                                  "dropped": {plan[k.lower()].name: plan[k.lower()].dropped[:40] for k in shipped}})
        self.result.findings.extend(findings)
        self.context.findings.extend(findings)

    def _reference_client_animations(self) -> None:
        """
        Give the server every animation a client script uses from a tree the port ships.

        The game builds a tree's animations from the `%` references of the scripts using it, and a
        client tree must be a subset of the server's: `Client Script uses anim 'pb_zombie_zipline_loop'
        from tree 'zombie_coast' that doesn't exist on the server` (zombie_coast v58). The zipline's
        client script travelled; its server half was rebuilt without the tree. The missing references
        are appended to the map's main server script under their own `#using_animtree`, which governs
        only the function after it.
        """
        from codport.validate.output_audit import script_animtree_references

        raw = Path(self.workspace.zone_raw)
        shipped = {p.stem.lower(): p.stem for p in (raw / "animtrees").glob("*.atr")}
        if not shipped:
            return
        server = script_animtree_references(raw, (".gsc",))
        client = script_animtree_references(raw, (".csc",))
        missing = {shipped[t]: sorted(names - server.get(t, set())) for t, names in client.items()
                   if t in shipped and names - server.get(t, set())}
        if not missing:
            return
        map_name = self.workspace.config.source_map or ""
        main = raw / "maps" / "mp" / f"{map_name}.gsc"
        findings = FindingLog()
        if not main.is_file():
            findings.emit("SCR_CLIENT_ANIMATIONS_UNREFERENCED", Category.SCRIPT, Severity.WARNING,
                          f"client scripts use animations the server does not reference ({missing}), and the "
                          f"map's main server script {main.name} was not found to add them to")
        else:
            blocks = "".join(
                f'\n#using_animtree( "{tree}" );\n\ncodport_client_animations_{tree.lower()}()\n{{\n'
                + "".join(f"\tdummy_anim_ref = %{a};\n" for a in anims) + "}\n"
                for tree, anims in sorted(missing.items())
            )
            text = main.read_text(encoding="utf-8", errors="replace").rstrip("\n")
            main.write_text(text + "\n\n// codport: animations client scripts use from trees the port ships, "
                                   "referenced on the server too (see pipeline._reference_client_animations).\n"
                            + blocks, encoding="utf-8")
            findings.emit("SCR_CLIENT_ANIMATIONS_REFERENCED", Category.SCRIPT, Severity.INFO,
                          f"{sum(len(v) for v in missing.values())} animations client scripts use are now referenced "
                          f"on the server ({', '.join(missing)})", detail={"animations": missing})
        self.result.findings.extend(findings)
        self.context.findings.extend(findings)

    def _build_zombie_types(self, zone: ZoneFile) -> None:
        """Write the map's zombie types as Black Ops II aitypes; list their tree and animations."""
        plan = self.context.scratch.get("zombie_types")
        if not plan:
            return
        from codport.bo2.runtime_zones import runtime_contained
        from codport.bo2.zombies_ai import (
            TREE, client_aitype, client_character, donor_animations, server_aitype, tree_animations,
            tree_references,
        )

        raw = self.workspace.zone_raw
        generated = self.context.scratch.setdefault("generated_scripts", [])
        bosses = set(self.context.scratch.get("zombie_bosses") or [])
        donor_path = Path(plan["donor"])
        map_tree, asd, atr, boss_traversals = self._build_map_tree(zone, donor_path, generated)
        boss_tree = self._build_boss_tree(zone, donor_path, asd, atr, boss_traversals) if bosses else None

        def references(tree: str) -> str:
            # Every animation of the tree the aitype runs on: the script references are what build
            # Black Ops II's animtree (`tree_references`).
            written = raw / "animtrees" / f"{tree}.atr"
            if tree != TREE and written.is_file():
                return tree_references(written.read_text(encoding="utf-8", errors="replace"))
            return plan["anim_refs"]

        for t in plan["types"]:
            tree = boss_tree if boss_tree and t.aitype in bosses else map_tree
            for rel, text in (
                (f"aitype/{t.aitype}.gsc", server_aitype(t, references(tree), tree)),
                (f"aitype/clientscripts/{t.aitype}.csc", client_aitype(t, tree)),
                (f"character/clientscripts/{t.character}.csc", client_character(t)),
            ):
                path = raw / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                if rel not in generated:
                    generated.append(rel)
        donor = Path(plan["donor"])
        for rel in (f"animtrees/{TREE}.atr", f"animstatedefs/{TREE}.asd"):
            zone.add(AssetType.RAWFILE, rel, comment=f"stock {TREE} animation, from the donor dump")
        try:
            runtime = {a.lower() for a in runtime_contained(self.toolchain, "zm", "xanim")}
        except Exception:
            runtime = set()
        for anim in donor_animations(donor, tree_animations(donor)):
            if anim.lower() not in runtime:
                zone.add(AssetType.XANIM, anim, comment=f"stock {TREE} animation, from the donor dump")

    def _build_map_tree(self, zone: ZoneFile, donor: Path, generated: list[str]) -> tuple[str, str, str, dict[str, str]]:
        """
        The map's zombie tree: stock zm_nuked_basic plus the map's own traversals (codport.bo2.traversals).

        Returns the tree's name, its state machine and animtree texts, and the boss's own traversal
        animations by alias. With no traversal to add, the stock tree is used as it is.
        """
        import shutil as _shutil

        from codport.bo2.ai_states import add_states
        from codport.bo2.db import default_cache_path
        from codport.bo2.traversals import (
            add_aliases, add_to_tree, plan_traversals, read_traversal, traversal_script, traversal_script_path,
        )
        from codport.bo2.zombies_ai import TREE
        from codport.gsc.source_library import library_folder

        asd_path, atr_path = donor / "animstatedefs" / f"{TREE}.asd", donor / "animtrees" / f"{TREE}.atr"
        asd = asd_path.read_text(encoding="utf-8", errors="replace") if asd_path.is_file() else ""
        atr = atr_path.read_text(encoding="utf-8", errors="replace") if atr_path.is_file() else ""
        findings = FindingLog()
        try:
            converted = self.context.scratch.get("entities")
            entities = list(converted.entities) if converted is not None else list(self.context.package.entities)
            names = sorted({str(e.keys.get("animscript") or "") for e in entities
                            if e.classname == "node_negotiation_begin" and e.keys.get("animscript")})
            extracted = Path(self.workspace.extracted) if self.workspace.extracted else None
            if not asd or extracted is None:
                return TREE, asd, atr, {}
            source_anims = {p.stem: p for p in (extracted / "xanim").glob("*.cpxa")}
            donor_anims = {p.stem for p in (donor / "xanim").glob("*.cpxa")}
            by_lower = {a.lower(): a for a in [*donor_anims, *source_anims]}
            # The AI animations the scripts play, as states of their own (codport.bo2.ai_states).
            summary = self.context.scratch.get("scripts")
            played = sorted({by_lower[a.lower()] for c in (summary.converted.values() if summary else ())
                             if c.translation is not None for a in c.translation.ai_states if a.lower() in by_lower})
            library = library_folder(default_cache_path().parent, "t5")
            roots = [extracted] + [library / z for z in ("common_zombie_patch", "common_zombie", "patch", "common")]
            traversals, unread = [], []
            for name in names:
                # World at War's stock `<name>.gsc` hands zombies to `<name>_zombie.gsc`, which is what a
                # custom map carries (Five Nights, 2026-10-04: nine `wall_hop` nodes, wall_hop_zombie.gsc).
                candidates = [f"{name}.gsc", f"{name}_zombie.gsc"]
                source = next((r / "animscripts" / "traverse" / c for c in candidates for r in roots
                               if (r / "animscripts" / "traverse" / c).is_file()), None)
                if source is None:
                    unread.append(name)
                    continue
                traversals.append(read_traversal(name, source.read_text(encoding="utf-8", errors="replace")))
            plan = plan_traversals(traversals, [*source_anims, *donor_anims])
            if names and not plan.traversals:
                findings.emit("ZM_TRAVERSALS_NOT_PORTED", Category.ENTITY, Severity.WARNING,
                              f"none of the map's {len(names)} traversals could be built", detail={
                                  "unread": unread, "missing": plan.missing})
            if not plan.traversals and not played:
                return TREE, asd, atr, {}
            asd = add_aliases(add_aliases(asd, "zm_traverse", plan.zombie), "zm_traverse_crawl", plan.crawl)
            asd = add_states(asd, played)
            atr = add_to_tree(atr, set(plan.zombie.values()) | set(plan.crawl.values()) | set(played))
            map_name = (self.workspace.config.source_map or "map").replace("zombie_", "")
            name = f"zm_{map_name}_basic"
            raw = self.workspace.zone_raw
            for rel, text in ((f"animtrees/{name}.atr", atr), (f"animstatedefs/{name}.asd", asd)):
                path = raw / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                zone.add(AssetType.RAWFILE, rel, comment="the map's zombie tree: stock zm_nuked_basic, its traversals "
                                                         "and its AI animations as states")
            (raw / "xanim").mkdir(parents=True, exist_ok=True)
            for anim in sorted(plan.animations | set(played)):
                if anim in source_anims:
                    _shutil.copyfile(source_anims[anim], raw / "xanim" / f"{anim}.cpxa")
                zone.add(AssetType.XANIM, anim, comment="a traversal animation, or an AI animation played as a state")
            claimed: dict[str, str] = {}
            for t in plan.traversals:
                # Where the game looks, which is not always the name: it truncates the path.
                rel = traversal_script_path(t.name)
                if rel in claimed:
                    findings.emit("ZM_TRAVERSAL_NAME_COLLISION", Category.ENTITY, Severity.WARNING,
                                  f"traversals {claimed[rel]} and {t.name} both load {rel} once the game "
                                  "truncates the path; the second plays the first's animation")
                    continue
                claimed[rel] = t.name
                (raw / rel).parent.mkdir(parents=True, exist_ok=True)
                (raw / rel).write_text(traversal_script(t), encoding="utf-8")
                if rel not in generated:
                    generated.append(rel)
            if plan.traversals:
                findings.emit("ZM_TRAVERSALS_PORTED", Category.ENTITY, Severity.INFO,
                              f"{len(plan.traversals)} of the map's {len(names)} traversals ported ({len(plan.zombie)} "
                              f"aliases on {name}); the boss has his own for {len(plan.boss)}",
                              detail={"unread": unread, "missing": plan.missing, "aliases": plan.zombie})
            if played:
                findings.emit("ZM_AI_STATES_ADDED", Category.ENTITY, Severity.INFO,
                              f"{len(played)} AI animations the map's scripts play added to {name} as states "
                              "(codport_<animation>)", detail={"animations": played})
            return name, asd, atr, plan.boss
        except (OSError, ValueError) as exc:
            findings.emit("ZM_TRAVERSALS_NOT_PORTED", Category.ENTITY, Severity.WARNING,
                          f"the map's traversals were not ported: {exc}")
            return TREE, asd, atr, {}
        finally:
            self.result.findings.extend(findings)
            self.context.findings.extend(findings)

    def _build_boss_tree(self, zone: ZoneFile, donor: Path, base_asd: str = "", base_atr: str = "",
                         traversals: dict[str, str] | None = None) -> str | None:
        """
        The boss's own animtree and state machine, from his source animations (codport.bo2.boss_tree).

        None, and the boss stays on the stock tree, when the source dump carries none of them (an
        Unlinker without codport's T5 XAnimParts dumper) or the donor's tree is missing.
        """
        import shutil as _shutil

        from codport.bo2.boss_tree import build_boss_tree, source_boss_animations
        from codport.bo2.zombies_ai import TREE

        findings = FindingLog()
        try:
            extracted = self.workspace.extracted
            anims = source_boss_animations(Path(extracted) / "xanim") if extracted else []
            if not base_asd or not base_atr:
                asd, atr = donor / "animstatedefs" / f"{TREE}.asd", donor / "animtrees" / f"{TREE}.atr"
                base_asd = asd.read_text(encoding="utf-8", errors="replace") if asd.is_file() else ""
                base_atr = atr.read_text(encoding="utf-8", errors="replace") if atr.is_file() else ""
            if not anims or not base_asd or not base_atr:
                findings.emit("ZM_BOSS_TREE_NOT_BUILT", Category.ENTITY, Severity.WARNING,
                              "the boss keeps the stock zombie animations: "
                              + ("the source dump carries none of his" if not anims else f"the donor lacks {TREE}"),
                              likely_cause="His animations come only from codport's Unlinker fork (XAnimDumperT5).")
                return None
            map_name = (self.workspace.config.source_map or "map").replace("zombie_", "")
            name = f"zm_{map_name}_boss"
            tree = build_boss_tree(base_asd, base_atr, anims, name,
                                   overrides={"zm_traverse": traversals} if traversals else None)
            raw = self.workspace.zone_raw
            for rel, text in ((f"animtrees/{name}.atr", tree.atr), (f"animstatedefs/{name}.asd", tree.asd)):
                path = raw / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                zone.add(AssetType.RAWFILE, rel, comment="the boss's own animtree and state machine")
            (raw / "xanim").mkdir(parents=True, exist_ok=True)
            for anim in tree.animations:
                _shutil.copyfile(Path(extracted) / "xanim" / f"{anim}.cpxa", raw / "xanim" / f"{anim}.cpxa")
                zone.add(AssetType.XANIM, anim, comment="the boss's own animation, from the source map")
            findings.emit("ZM_BOSS_TREE_BUILT", Category.ENTITY, Severity.INFO,
                          f"the boss runs on {name}: {len(tree.animations)} of his {len(anims)} source animations "
                          f"in {len(tree.states)} states", detail={"states": tree.states})
            return name
        except (OSError, ValueError) as exc:
            findings.emit("ZM_BOSS_TREE_NOT_BUILT", Category.ENTITY, Severity.WARNING,
                          f"the boss keeps the stock zombie animations: {exc}")
            return None
        finally:
            self.result.findings.extend(findings)
            self.context.findings.extend(findings)

    def _runtime_model(self, name: str) -> str | None:
        """`name` if a zone Black Ops II loads with every zombies map contains that model."""
        from codport.bo2.runtime_zones import runtime_contained

        toolchain = getattr(self, "toolchain", None)
        if toolchain is None:
            return None
        try:
            return name if name in runtime_contained(toolchain, "zm", "xmodel") else None
        except Exception:
            return None

    def _plan_zombies_perks(self, zone: ZoneFile, weapons: list[str], donor_path: Path) -> Any:
        """
        Which of the map's perk machines can run, and list the donor assets they need.

        See `codport.bo2.zombies_perks`. The machines are the map's own models, as converted;
        bottles are donor weapons already in the arsenal; icons, lights and `_on` models come
        from the donor where it has them.
        """
        from codport.bo2.db import default_cache_path
        from codport.bo2.zombies_perks import PERK_DONOR_ZONE, DonorAssets, needs_perk_donor, plan_perks
        from codport.bo2.zombies_weapons import ensure_weapon_donor

        context = getattr(self, "context", None)
        package = getattr(context, "package", None) if context is not None else None
        entities = list(getattr(package, "entities", None) or [])
        if not entities:
            return None
        from codport.gsc.map_patches import script_spawned_entities
        entities += script_spawned_entities(self.workspace.config.source_map or "")
        map_models = {e.name for e in zone.entries if e.asset_type is AssetType.XMODEL and not e.reference}
        donors = [donor_path]
        # Stamin-Up, Deadshot, Mule Kick and PhD Flopper's bottles and icons are not in
        # zm_nuked; Origins has them all. Dumped once, and only for a map with such a machine.
        toolchain = getattr(self, "toolchain", None)
        if toolchain is not None and needs_perk_donor(entities, weapons):
            game = toolchain.games.get("t6")
            tool = toolchain.source_unlinker()
            second = ensure_weapon_donor(tool.path if tool.available else None, toolchain.runner,
                                         game.root if game else None, default_cache_path().parent,
                                         zone=PERK_DONOR_ZONE)
            if second.ready and second.path is not None:
                donors.append(second.path)
                if context is not None:
                    extra = context.scratch.setdefault("extra_donors", [])
                    if str(second.path) not in extra:
                        extra.append(str(second.path))
            elif getattr(self, "result", None) is not None:
                self.result.findings.emit(
                    "ZM_PERK_DONOR_UNAVAILABLE", Category.SCRIPT, Severity.WARNING,
                    f"the {PERK_DONOR_ZONE} perk donor could not be built, so perks whose bottle only "
                    "it carries stay off", likely_cause=second.reason,
                )
        assets = DonorAssets.from_donors(weapons, map_models, donors)
        map_flags: set[str] = set()
        for script in (getattr(package, "scripts", None) or {}).values():
            map_flags.update(re.findall(r"level\.(zombiemode_using_\w+)\s*=\s*(?:true|1)\s*;", script.source or ""))
        plan = plan_perks(entities, assets, sorted(map_flags))
        comments = {"xmodel": "perk machine, lit", "material": "perk HUD icon", "fx": "perk machine light",
                    "weapon": "perk bottle", "script": "custom perk script", "rawfile": "custom perk vision"}
        kinds = {"xmodel": AssetType.XMODEL, "material": AssetType.MATERIAL, "fx": AssetType.FX,
                 "weapon": AssetType.WEAPON, "script": AssetType.SCRIPT, "rawfile": AssetType.RAWFILE}
        for kind, names in plan.assets.items():
            for name in sorted(names):
                zone.add(kinds[kind], name, comment=f"{comments[kind]}, from the donor dump")
        result = getattr(self, "result", None)
        if result is not None:
            if plan.enabled or plan.custom:
                result.findings.emit(
                    "ZM_PERKS_ENABLED", Category.SCRIPT, Severity.INFO,
                    "perk machines switched on: "
                    + ", ".join([f"{m.spec.key} ({m.off_model}{'' if m.on_model == m.off_model else ' / ' + m.on_model})"
                                 for m in plan.enabled] + [f"{c.flag} (custom perk script)" for c in plan.custom]),
                )
            for flag, why in sorted(plan.disabled.items()):
                result.findings.emit(
                    "ZM_PERK_DISABLED", Category.SCRIPT, Severity.WARNING,
                    f"zombiemode_using_{flag} is switched off: {why}",
                )
        return plan

    def _zombies_arsenal(self, donor: "WeaponDonor") -> list[str]:
        """
        The weapons to build in: the core set, plus the arsenal a stock zombies map carries.

        Seven weapons keep the map from dying at load. They do not give it guns. Measured
        against the zone index on 2026-09-15, the zones a custom zombies map loads contain
        **one** weapon between them, while each stock zombies map's own zone carries 86 to 129
        (zm_nuked 98, zm_transit 107, zm_highrise 108, zm_buried 109, zm_tomb 129, zm_prison
        86). A port that builds seven has no wall buys, no box and no upgrades, and the console
        fills with `Could not load weapon` for the arsenal the shared zombies scripts precache
        -- 135 distinct names on zombie_coast, 134 of which Black Ops II does have somewhere.

        So the donor zone's own weapon list is the arsenal, which is exactly "carry what a
        stock zombies map carries". Reading it costs nothing: the donor dump is already on
        disk, and its `weapons` folder names every weapon in it.

        Weapons the map's scripts want that this donor does not have need a second donor zone
        (`zombies_weapons.ensure_weapon_donors`); that is a dump per zone, so it is not done
        speculatively.
        """
        wanted = list(ZOMBIES_WEAPONS)
        if not donor.ready or donor.path is None:
            return wanted

        folder = donor.path / "weapons"
        if not folder.is_dir():
            return wanted

        # With the source map's own guns carried (codport.convert.t5_weapons), the donor gives only
        # what Black Ops II's scripts need by name, not its box.
        from codport.bo2.zombies_weapons import kept_beside_source_arsenal

        t5 = self.context.scratch.get("t5_weapons") if getattr(self, "context", None) is not None else None
        own_guns = bool(getattr(t5, "weapons", None))
        seen = set(wanted)
        for path in sorted(folder.rglob("*")):
            if not path.is_file() or path.suffix:
                continue
            name = path.name
            if own_guns and not kept_beside_source_arsenal(name):
                continue
            if name not in seen:
                seen.add(name)
                wanted.append(name)
        return wanted

    def _plan_alt_arsenal(self, donor: "WeaponDonor", wanted: list[str], own_guns: bool):
        """
        Black Ops II's arsenal (stock zm_nuked with its patch zone over it, the Ray Gun Mark II among
        them) built in beside a Black Ops map's own guns, for the start-of-game choice. Written into
        zone_raw, renamed where a name clashes; see codport.bo2.alt_arsenal.
        """
        context = getattr(self, "context", None)
        if context is None or not own_guns or not donor.ready or donor.path is None:
            return None
        from codport.bo2.alt_arsenal import WALL_EQUIVALENTS, ensure_patch_donor, plan_alt_arsenal, write_alt_arsenal
        from codport.bo2.db import default_cache_path

        toolchain = getattr(self, "toolchain", None)
        game = toolchain.games.get("t6") if toolchain is not None else None
        tool = toolchain.source_unlinker() if toolchain is not None else None
        patch = ensure_patch_donor(tool.path if tool is not None and tool.available else None,
                                   toolchain.runner if toolchain is not None else None,
                                   game.root if game else None, default_cache_path().parent)
        # The base dump first: Nuketown's patch redefines eleven guns with attachments (au_rpd_acog)
        # whose models its dump lacks (v82 link: rpd, tar21, xm8 failed); it gives only the Mark II.
        donors = [donor.path] + ([patch] if patch is not None else [])
        plan = plan_alt_arsenal(wanted, donors, WALL_EQUIVALENTS.keys())
        if not plan.enabled:
            return None
        # The map's own view animations: a donor gun naming one gets its own copy (alt_arsenal.write_alt_arsenal).
        t5_root = context.scratch.get("t5_weapons_root") or self.workspace.extracted
        map_anims = {p.stem: p for p in (Path(t5_root) / "xanim").glob("*.cpxa")} if t5_root else {}
        write_alt_arsenal(plan, self.workspace.zone_raw, map_anims)
        # Balanced at the end of the build (_balance_alt_arsenal), when the map's own guns are written too.
        self.context.scratch["alt_arsenal_plan"] = plan
        from codport.bo2.alt_arsenal import build_doubletap1_icon

        converter = toolchain.image_converter if toolchain is not None else None
        plan.doubletap1_icon = build_doubletap1_icon(
            converter.path if converter is not None and converter.available else None,
            toolchain.runner if toolchain is not None else None,
            self.workspace.zone_raw, default_cache_path().parent, donor.path)
        from codport.bo2.alt_arsenal import find_doubletap2_machine

        plan.doubletap2_machine = find_doubletap2_machine(donors)
        from codport.bo2.alt_arsenal import wall_shifts

        # The wall table names the zone's weapons; the donor files keep their own names (renames: donor -> zone).
        donor_name = {zone_name: name for name, zone_name in plan.renames.items()}
        plan.wall_shifts = wall_shifts({w: donor_name.get(t, t) for w, t in plan.walls.items()},
                                       [self.workspace.extracted], donors)
        if patch is not None:
            extra = context.scratch.setdefault("extra_donors", [])
            if str(patch) not in extra:
                extra.append(str(patch))
        self.result.findings.emit(
            "ZM_ALT_ARSENAL", Category.ZONE, Severity.INFO,
            "Black Ops II's arsenal built beside the map's for the start-of-game choice: " + "; ".join(plan.notes)
            + ("" if patch is not None else " (Nuketown's patch zone could not be dumped: no Ray Gun Mark II)"),
            detail={"renames": plan.renames, "box": plan.box, "walls": plan.walls},
        )
        return plan

    def _zombies_weapon_donor(self) -> "WeaponDonor":
        """The stock zombies zone dump the core weapons are built from, made once and cached."""
        from codport.bo2.db import default_cache_path
        from codport.bo2.zombies_weapons import WeaponDonor, ensure_weapon_donor

        toolchain = getattr(self, "toolchain", None)
        if toolchain is None:
            return WeaponDonor(reason="no toolchain is configured")
        game = toolchain.games.get("t6")
        tool = toolchain.source_unlinker()
        donor = ensure_weapon_donor(
            tool.path if tool.available else None,
            toolchain.runner,
            game.root if game else None,
            default_cache_path().parent,
        )
        # The string step reads the donor's weapon files for their display names.
        if donor.ready and donor.path is not None and getattr(self, "context", None) is not None:
            self.context.scratch["weapon_donor_path"] = str(donor.path)
        return donor

    def _convert_collision(self, package: CodirPackage, zone: ZoneFile) -> float:
        """
        Build an invisible collision shell from Black Ops II's clip primitives.

        Not a BSP compiler -- see codport/convert/collision.py for why one is
        not possible here. This is what stops a ported map being something you
        fall straight through.
        """
        from codport.convert.collision import generate_collision

        self.progress.stage("Convert", "collision")
        findings = FindingLog()

        summary = generate_collision(self.context, findings)
        self.result.findings.extend(findings)
        self.context.findings.extend(findings)
        self.context.scratch["collision"] = summary

        if not summary.entities:
            return 0.0

        # The primitives are stock Black Ops II models, so they are referenced
        # rather than rebuilt.
        for model in sorted(summary.models_used):
            zone.add(
                AssetType.XMODEL,
                model,
                reference=True,
                comment="stock collision primitive",
            )

        # Append the volumes to the entity list and rewrite it.
        converted = self.context.scratch.get("entities")
        if converted is not None:
            converted.entities.extend(summary.entities)
            map_name = self.workspace.config.output_map_name() or "map"
            ents_path = self.workspace.zone_raw / "maps" / f"{map_name}.d3dbsp.ents"
            ents_path.parent.mkdir(parents=True, exist_ok=True)
            ents_path.write_text(converted.render(), encoding="utf-8")

        # Scored on coverage, capped: reconstructed collision approximates the
        # original, it does not reproduce it.
        return 0.55

    def _convert_world(self, package: CodirPackage, zone: ZoneFile) -> float:
        converter = WorldConverter()
        result = converter.convert(package.world, self.context)
        self._absorb(result)
        if result.value is None:
            return 0.0

        self.context.scratch["world"] = result.value
        write_map_source(result.value, self.workspace)
        return result.confidence

    def _convert_fx(self, package: CodirPackage, zone: ZoneFile) -> float:
        """
        Port the map's effects, substituting only those with no source.

        An effect the extractor recovered a package for is rebuilt as a real
        FxEffectDef and keeps its own path. One that was not in the source
        fastfile falls back to a Black Ops II stand-in, which works because
        effect path conventions survived between generations.
        """
        from codport.convert.fx import collect_fx_paths, convert_effects

        self.progress.stage("Convert", "effects")
        findings = FindingLog()

        wanted = collect_fx_paths(package) | self._t5_weapon_effects() | self._dynent_effects() | self._patch_effects()
        packages = self.context.scratch.get("fx_packages") or {}
        # The perk lights Black Ops' shared perk script loads, from the map's own dump when it carries them
        # (or its shared zones: shared_fx.shared_script_effects): rebuilt and staged into zone_raw here, they
        # are what the linker takes over the perk planner's Black Ops II copies of the same name (v162).
        # Origins' fx_zmb_cola_staminup_on is two omni lights and no glow (v130: "no glow on stamin up").
        from codport.bo2.zombies_perks import PERK_LIGHT_FX

        wanted |= {fx for fx in PERK_LIGHT_FX if fx in packages}
        summary = convert_effects(wanted, self.context, findings, packages,
                                  absent_in_source=self.context.scratch.get("fx_absent_in_source"))
        donor_effects = self._fit_fx_to_zombies_runtime(summary, findings)

        self.result.findings.extend(findings)
        self.context.findings.extend(findings)
        self.context.scratch["fx"] = summary

        # Ported effects are rebuilt into this zone under their own name, so
        # the map's existing loadfx calls keep working untouched.
        staged = self._stage_fx_packages(summary, findings)
        if str(self.workspace.config.source_game or "").lower() == "t4":
            from codport.validate.fx_pointers import check_folder

            unsafe = check_folder(self.workspace.zone_raw)
            if unsafe:
                self.result.findings.emit(
                    "FX_NULL_POINTER", Category.FX, Severity.FATAL,
                    f"{len(unsafe)} effect elements would be drawn through a null pointer and crash the game "
                    "when they play",
                    likely_cause="A source effect carries no data for something Black Ops II reads unchecked.",
                    detail={"elements": unsafe[:100]},
                )
        for name in summary.zone_entries():
            if name not in staged:
                continue
            entry = zone.add(
                AssetType.FX,
                name,
                comment="rebuilt from the source effect",
            )
            # The perk planner listed the perk lights first, from the donor; the linker still takes the staged
            # source package (zone_raw is searched first), so the entry says which one ships.
            if entry is not None and not entry.reference and entry.comment != "rebuilt from the source effect":
                entry.comment = "rebuilt from the source effect (the source game's own over a donor copy)"
            self._declare_fx_dependencies(summary.ported[name], zone)

        # Substituted effects are the game's own, so they are referenced -- except on a zombies map,
        # where a stand-in only the stock zm_nuked dump holds is built from that dump.
        for name in summary.referenced:
            built = name in donor_effects
            zone.add(
                AssetType.FX,
                name,
                reference=not built,
                comment="Black Ops II effect substituted for a source effect"
                + ("; built from the stock zombies dump" if built else ""),
            )

        return summary.confidence()

    def _merge_t5_weapons(self, extracted: Path) -> None:
        """
        Black Ops' own weapons for a Black Ops zombies map (codport.convert.t5_weapons): the ones
        its scripts include, with upgrades, alt and dual-wield weapons and everything they name,
        from the map's own dump and `common_zombie`, copied in before ingest.
        """
        from codport.bo2.db import default_cache_path
        from codport.convert.t5_weapons import (
            COMMON_ZONES, ensure_dump, first_found, included_weapons, merge_weapons, registrations,
            weapons_given_by_map_scripts,
        )

        cfg = self.workspace.config
        game = str(cfg.source_game or "").lower()
        try:
            mode = cfg.gamemode()
        except AttributeError:
            return
        if game == "t4":
            if mode == "zm":
                self._merge_t4_weapons(extracted)
            return
        toolchain = getattr(self, "toolchain", None)
        install = toolchain.games.get(game) if toolchain is not None else None
        tool = toolchain.source_unlinker() if toolchain is not None else None
        if mode != "zm" or game not in COMMON_ZONES or install is None or tool is None or not tool.available:
            return
        wanted = included_weapons(extracted)
        if not wanted:
            return
        root = Path(install.root)
        search = [root / "zone" / "common", root / "zone" / "english", root / "main"]
        dumps = [extracted]
        for zone in COMMON_ZONES[game]:
            dump = ensure_dump(tool.path, toolchain.runner, root / "zone" / "common" / f"{zone}.ff",
                               default_cache_path().parent, game, zone, search)
            if dump is not None:
                dumps.append(dump)
        # The weapon table the game runs: the patch's `_zombiemode_weapons.gsc` replaces the base's.
        table = first_found(dumps[1:], "maps/_zombiemode_weapons.gsc")
        rows = registrations([*([table] if table else []), *sorted(extracted.glob("maps/*.gsc"))])
        from codport.convert.t5_weapons import merge_weapon_scripts, weapons_named_by_weapon_scripts

        # Black Ops II's own core stays: its knife, perk bottles, syrette and monkey drive its own
        # melee, perk and revive scripts (codport.bo2.zombies_weapons.CORE_WEAPONS).
        from codport.bo2.zombies_weapons import CORE_WEAPONS

        def core(name: str) -> bool:
            return (name in CORE_WEAPONS or name.startswith(("zombie_perk_bottle_", "syrette"))
                    or name in ("zombie_cymbal_monkey", "zombie_knuckle_crack"))

        # Weapons the map gives by script and never includes (George's Wunderwaffe and Death
        # Machine powerups), in the first merge so their behaviour scripts come with them.
        wanted += [w for w in weapons_given_by_map_scripts(extracted, dumps) if w not in wanted and not core(w)]
        report = merge_weapons(extracted, wanted, dumps, rows)
        self.context.scratch["t5_weapon_init_scripts"] = merge_weapon_scripts(extracted, report.weapons, dumps[1:])
        # The weapons those scripts give by name (the sickle's knife and flourish), with theirs.

        given = [w for w in weapons_named_by_weapon_scripts(extracted, dumps)
                 if w not in report.weapons and not core(w)]
        if given:
            more = merge_weapons(extracted, given, dumps, rows)
            report.weapons.update(more.weapons)
            report.anims |= more.anims
            report.sounds |= more.sounds
            report.fx |= more.fx
            for kind, count in more.copied.items():
                report.copied[kind] = report.copied.get(kind, 0) + count

        from codport.convert.t5_weapons import STOCK_SCRIPT_EFFECTS

        for weapon, effects in STOCK_SCRIPT_EFFECTS.items():
            if weapon in report.weapons:
                report.fx |= set(effects)

        # Sounds a weapon plays by name: its own fields, and its animations' notetracks (Black Ops
        # plays reload and handling sounds from them). Every printable string of an animation is
        # offered; the sound stage carries only the names its banks define.
        sounds = set(report.sounds)
        for anim in report.anims:
            path = extracted / "xanim" / f"{anim}.cpxa"
            try:
                data = path.read_bytes()
            except OSError:
                continue
            from codport.convert.t5_weapons import animation_strings

            sounds.update(animation_strings(data))
        self.context.scratch["t5_weapons"] = report
        self.context.scratch["t5_weapons_root"] = str(extracted)
        self.context.scratch["t5_weapon_registrations"] = rows
        self.context.scratch["t5_weapon_sounds"] = sounds
        self.result.findings.emit(
            "WPN_T5_MERGED", Category.ZONE, Severity.INFO,
            f"{len(report.weapons)} of Black Ops' own weapons carried ({len(report.missing)} named but in no zone): "
            f"{report.copied.get('model', 0)} model files, {report.copied.get('anim', 0)} animations, "
            f"{report.copied.get('material', 0)} materials, {report.copied.get('image', 0)} images",
            detail=report.to_dict(),
        )

    def _patch_effects(self) -> set[str]:
        """Effects the map's script patches load (codport.gsc.map_patches.patch_effects)."""
        from codport.gsc.map_patches import patch_effects

        return patch_effects(self.workspace.config.source_map or "")

    def _merge_t4_iwd_scripts(self, extracted: Path, source: Any) -> None:
        """A World at War mod's loose scripts (its `.iwd`s) the fastfiles lack (codport.convert.t4_iwd_scripts)."""
        from codport.convert.map_shell import source_iwd_archives
        from codport.convert.t4_iwd_scripts import merge_iwd_scripts

        archives = source_iwd_archives(getattr(self.workspace.config, "source_path", None) or source)
        if not archives:
            return
        report = merge_iwd_scripts(extracted, archives)
        if report.added:
            self.result.findings.emit(
                "SCRIPT_T4_IWD_MERGED", Category.SCRIPT, Severity.INFO,
                f"{len(report.added)} scripts only the mod's .iwd archives have added to the dump "
                f"({len(report.shadowed)} archive copies left to the fastfiles' own)",
                detail={"added": report.added, "shadowed": report.shadowed},
            )

    def _merge_t4_weapons(self, extracted: Path) -> None:
        """
        World at War's own weapons (codport.convert.t4_weapons), carried as `_merge_t5_weapons` carries
        Black Ops': its map zone ships every weapon it uses, so they are normalised for Black Ops II's
        loader in place and then take Black Ops' path (`_emit_t5_weapons`) from here.
        """
        from codport.convert import t4_weapons
        from codport.convert.t5_weapons import included_weapons, merge_weapons, weapons_given_by_map_scripts

        normalised = t4_weapons.normalise_folder(extracted)
        wanted = included_weapons(extracted)
        if not wanted:
            return
        dumps = [extracted]
        rows = t4_weapons.registrations(sorted(extracted.glob("maps/*.gsc")), dumps)
        wanted += [w for w in weapons_given_by_map_scripts(extracted, dumps) if w not in wanted]
        report = merge_weapons(extracted, wanted, dumps, rows)
        if not report.weapons:
            # Nothing the scripts include is in the map's zone (Five Nights: UGX registers its guns from
            # scripts in ugx_mod.iwd, and its include list names stock weapons it never ships). Carrying
            # the rows anyway would leave the box with no weapon at all: the stock table stays.
            self.result.findings.emit(
                "WPN_T4_NOT_CARRIED", Category.ZONE, Severity.WARNING,
                f"none of the {len(wanted)} weapons World at War's scripts include is in the map's zone; "
                "Black Ops II's stock weapon table is kept",
                detail={"missing": report.missing[:50], "normalised": len(normalised.weapons)},
            )
            return
        sounds = set(report.sounds)
        for anim in report.anims:
            try:
                data = (extracted / "xanim" / f"{anim}.cpxa").read_bytes()
            except OSError:
                continue
            from codport.convert.t5_weapons import animation_strings

            sounds.update(animation_strings(data))
        self.context.scratch["t5_weapons"] = report
        self.context.scratch["t5_weapons_root"] = str(extracted)
        self.context.scratch["t5_weapon_registrations"] = rows
        self.context.scratch["t5_weapon_sounds"] = sounds
        self.context.scratch["t5_weapon_init_scripts"] = []
        self.result.findings.emit(
            "WPN_T4_CARRIED", Category.ZONE, Severity.INFO,
            f"{len(report.weapons)} of World at War's own weapons carried ({len(report.missing)} named but not "
            f"in the map's zone), {len(normalised.weapons)} weapon files normalised for Black Ops II",
            detail={**report.to_dict(), "normalised": normalised.weapons},
        )

    def _emit_t5_weapons(self, zone: ZoneFile) -> None:
        """
        Write the carried Black Ops weapons (codport.convert.t5_weapons) into the project's zone_raw,
        with their view animations, once the models, materials and effects they name are converted.

        A reference the port cannot satisfy is blanked rather than left to fail the link: a model or
        material that did not convert, an animation no dump has, an effect neither ported nor
        substituted. The hand model is always blanked -- Black Ops II zombies draws the player's own
        view hands, set by the character script, and Black Ops' `viewhands_usmc` is not carried.
        """
        report = self.context.scratch.get("t5_weapons")
        root = self.context.scratch.get("t5_weapons_root")
        if report is None or not root or not report.weapons:
            return
        from codport.bo2.weapon_fields import ANIM_FIELDS, FX_FIELDS, MATERIAL_FIELDS, MODEL_FIELDS
        from codport.bo2.thermal import is_infrared_scope
        from codport.convert.t5_weapons import one_zoom_fov, read_weapon_file, write_weapon_file

        root = Path(root)
        zone_raw = self.workspace.zone_raw
        fx = self.context.scratch.get("fx")
        ported = set(getattr(fx, "ported", {}) or {})
        rewrites = dict(getattr(fx, "rewrites", {}) or {})
        converted_materials = set(getattr(self.context.scratch.get("material_converter"), "converted", {}) or {})
        blanked: dict[str, list[str]] = {}
        anims = 0
        from codport.bo2.weapon_camo import gun_token, load_template, write_camo

        donor_path = self.context.scratch.get("weapon_donor_path")
        if not donor_path:
            donor = self._zombies_weapon_donor()
            donor_path = str(donor.path) if donor.ready and donor.path is not None else None
        camo_template = load_template(Path(donor_path) if donor_path else None)
        camos: dict[str, str | None] = {}
        infrared: list[str] = []
        # A dual-wield's left hand is its own weapon file, named by the right hand's DualWieldWeapon.
        # Black Ops dumps it as a `primary`; Black Ops II gives a primary its own inventory slot, so
        # Mustang & Sally came with a third, floating gun (v105). Black Ops II's own left hands
        # (m1911lh_t6_upgraded_zm) are `dwlefthand`.
        # Black Ops' pair name each other (m1911lh_upgraded_zm's DualWieldWeapon is m1911_upgraded_zm),
        # so the left hand is the one whose gun model is the left-hand one (`t5_weapon_1911_lh_viewmodel`)
        # -- v108 marked both, and Mustang & Sally left the inventory whole.
        partners: dict[str, str] = {}
        guns: dict[str, str] = {}
        for weapon in report.weapons:
            source = root / "weapons" / weapon
            if source.is_file():
                fields = read_weapon_file(source)
                partners[weapon] = fields.get("DualWieldWeapon", "")
                guns[weapon] = fields.get("gunModel", "").lower()

        def left_handed(name: str) -> bool:
            gun = guns.get(name, "")
            return "_lh" in gun or "lh_" in gun or bool(re.search(r"lh(_upgraded)?_zm$", name))

        left_hands: set[str] = set()
        for weapon, partner in partners.items():
            if not partner or partner == weapon:
                continue
            if partners.get(partner) == weapon:
                # A mutual pair: only its left-hand side.
                left_hands.update(w for w in (weapon, partner) if left_handed(w) and not left_handed(
                    partner if w == weapon else weapon))
            else:
                left_hands.add(partner)
        for weapon in sorted(report.weapons):
            source = root / "weapons" / weapon
            if not source.is_file():
                continue
            fields = read_weapon_file(source)
            if weapon in left_hands:
                fields["inventoryType"] = "dwlefthand"
            one_zoom_fov(fields)
            # Black Ops has no crouched or prone scale on the view kick's return to centre; the dump
            # writes Black Ops II's fields as 0, and at 0 the view never re-centres, so each shot
            # climbed higher while crouched (v117: "when crouching and shooting it aims up really far").
            # Black Ops II's own weapons carry 1, the standing rate.
            for key in ("adsViewKickCenterDuckedScale", "adsViewKickCenterProneScale",
                        "hipViewKickCenterDuckedScale", "hipViewKickCenterProneScale"):
                if key in fields and fields[key] in ("", "0"):
                    fields[key] = "1"

            def blank(key: str, why: str) -> None:
                blanked.setdefault(why, []).append(f"{weapon}.{key}={fields[key]}")
                fields[key] = ""

            for key in MODEL_FIELDS:
                name = fields.get(key, "")
                if key == "handModel" and name:
                    fields[key] = ""
                elif name and not (zone_raw / "xmodel" / f"{name}.json").is_file():
                    blank(key, "model not converted")
            for key in MATERIAL_FIELDS:
                name = fields.get(key, "")
                if name and name not in converted_materials and not (zone_raw / "materials" / f"{name}.json").is_file():
                    blank(key, "material not converted")
            for key in FX_FIELDS:
                name = fields.get(key, "").replace("\\", "/")
                if not name or name in ported:
                    continue
                if rewrites.get(name):
                    fields[key] = rewrites[name]
                else:
                    blank(key, "effect not ported")
            for key in ANIM_FIELDS:
                name = fields.get(key, "")
                if not name:
                    continue
                anim = root / "xanim" / f"{name}.cpxa"
                target = zone_raw / "xanim" / f"{name}.cpxa"
                if not target.is_file():
                    if not anim.is_file():
                        blank(key, "animation not in any dump")
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(anim, target)
                    anims += 1
                if not any(e.asset_type is AssetType.XANIM and e.name == name for e in zone.entries):
                    zone.add(AssetType.XANIM, name, comment="Black Ops weapon view animation")
            # Pack-a-Punch camo (codport.bo2.weapon_camo): a Black Ops gun has no camo asset, and
            # Black Ops II draws the upgrade's look only through one.
            gun = gun_token(fields.get("gunModel", "")) or gun_token(fields.get("worldModel", ""))
            if gun and not fields.get("camo"):
                if gun not in camos:
                    models = [fields.get(k, "") for k in ("gunModel", "worldModel") if fields.get(k)]
                    camos[gun] = write_camo(zone_raw, gun, models, camo_template)
                if camos[gun]:
                    fields["camo"] = camos[gun]
            # A left-hand gun with no empty idle: Black Ops II plays the left hand's own
            # emptyIdleAnimLeft once both clips are dry, and with none the gun is drawn unposed,
            # floating in front of the player (v133: Mustang & Sally at 0 ammo). Black Ops' left
            # hands carry only their loaded idle and reload; the empty ones are those.
            for empty, loaded in (("emptyIdleAnimLeft", "idleAnimLeft"), ("reloadEmptyAnimLeft", "reloadAnimLeft")):
                if fields.get("idleAnimLeft") and not fields.get(empty) and fields.get(loaded):
                    fields[empty] = fields[loaded]
            # An infrared scope (codport.bo2.thermal): Black Ops ties its thermal view to the IR scope
            # and has no flag for it; Black Ops II draws thermal only for a weapon with `infrared` set.
            if is_infrared_scope(fields):
                fields["infrared"] = "1"
                infrared.append(weapon)
            target = zone_raw / "weapons" / weapon
            target.parent.mkdir(parents=True, exist_ok=True)
            write_weapon_file(target, fields)
            existing = next((e for e in zone.entries if e.asset_type is AssetType.WEAPON and e.name == weapon), None)
            if existing is None:
                zone.add(AssetType.WEAPON, weapon, comment="Black Ops' own weapon (codport.convert.t5_weapons)")
            else:
                existing.reference = False
                existing.comment = "Black Ops' own weapon (codport.convert.t5_weapons)"
        if infrared:
            self._write_thermal(zone, infrared)
        made = sorted(c for c in camos.values() if c)
        self.result.findings.emit(
            "WPN_T5_CAMO", Category.ZONE, Severity.INFO,
            f"{len(made)} Pack-a-Punch camo assets made for Black Ops guns"
            + ("" if camo_template else " (no stock camo_m14 template in the donor: pattern sets left empty)"),
            detail={"camos": made},
        )
        self.result.findings.emit(
            "WPN_T5_EMITTED", Category.ZONE, Severity.INFO,
            f"{len(report.weapons)} Black Ops weapons written with {anims} view animations"
            + (f"; {sum(len(v) for v in blanked.values())} references blanked" if blanked else ""),
            detail={k: v[:40] for k, v in blanked.items()},
        )

    def _write_thermal(self, zone: ZoneFile, weapons: list[str]) -> None:
        """Thermal materials for the map's characters, so its IR scopes show them hot (codport.bo2.thermal)."""
        from codport.bo2.thermal import write_thermal_materials

        donors = [Path(p) for p in [self.context.scratch.get("weapon_donor_path"),
                                    *self.context.scratch.get("extra_donors", [])] if p]
        result = write_thermal_materials(self.workspace.zone_raw, donors)
        for name in result.written:
            zone.add(AssetType.MATERIAL, name, comment="a character's thermal look, for the IR scope")
        # The IR view's own post-process and vision set: only the multiplayer zones carry them.
        from codport.bo2.db import default_cache_path
        from codport.bo2.thermal import THERMAL_POST_MATERIAL, THERMAL_VISION, ensure_thermal_donor

        game = self.toolchain.games.get("t6")
        tool = self.toolchain.source_unlinker()
        post = ensure_thermal_donor(tool.path if tool.available else None, self.toolchain.runner,
                                    game.root if game else None, default_cache_path().parent)
        if post is not None:
            extra = self.context.scratch.setdefault("extra_donors", [])
            if str(post) not in extra:
                extra.append(str(post))
            zone.add(AssetType.MATERIAL, THERMAL_POST_MATERIAL, comment="the IR view's thermal post-process")
            zone.add(AssetType.RAWFILE, THERMAL_VISION, comment="the IR view's vision set")
        else:
            self.result.findings.emit(
                "WPN_THERMAL_POST_MISSING", Category.MATERIAL, Severity.WARNING,
                "the thermal post-process and infrared vision could not be dumped from the multiplayer zones; "
                "the IR scope will draw a checkerboard",
            )
        self.result.findings.emit(
            "WPN_THERMAL", Category.MATERIAL, Severity.INFO if result.written else Severity.WARNING,
            f"{', '.join(weapons)}: infrared scope; {len(result.written)} character materials given a thermal look"
            + (f" ({result.reason})" if result.reason else ""),
            detail={"materials": result.linked[:60]},
        )

    def _add_source_dynents(self, package: CodirPackage, extracted: Path) -> None:
        """
        A Black Ops zombies map's breakable props (clipmap dynEnts) as `codport_dynent` script models,
        before the dependency graph is built, so their models, collision and effects travel like any
        placed model's; the zombies adapter's DYNENT_SERVER breaks them (codport.convert.dynents).
        """
        from codport.convert.dynents import dynent_effects, dynent_entities, source_dynents

        cfg = self.workspace.config
        try:
            zombies = black_ops_lineage(cfg.source_game) and cfg.gamemode() == "zm"
        except AttributeError:
            zombies = False
        if not zombies:
            return
        dynents = source_dynents(extracted)
        if not dynents:
            return
        entities = package.entities
        existing = entities.entities if hasattr(entities, "entities") else entities
        added = dynent_entities(dynents, first_index=len(existing))
        existing.extend(added)
        self.context.scratch["dynent_effects"] = dynent_effects(dynents)
        findings = FindingLog()
        findings.emit("ENT_DYNENTS_AS_SCRIPT_MODELS", Category.ENTITY, Severity.INFO,
                      f"{len(added)} breakable props (dynEnts) placed as script models the map's script breaks: "
                      + ", ".join(sorted({d.model for d in dynents})))
        self.result.findings.extend(findings)
        self.context.findings.extend(findings)

    def _dynent_effects(self) -> set[str]:
        return set(self.context.scratch.get("dynent_effects") or ())

    def _t5_weapon_effects(self) -> set[str]:
        """The effects the carried Black Ops weapons name (muzzle flashes, trails, impacts)."""
        report = self.context.scratch.get("t5_weapons")
        return set(getattr(report, "fx", ()) or ())

    def _merge_shared_effects(self, extracted: Path) -> None:
        """
        The shared-zone effects the map's scripts load, copied into its dump before ingest
        (codport.convert.shared_fx); the effects no zone the source loads has are remembered, so
        the effect stage does not substitute a guess for them.
        """
        from codport.bo2.db import default_cache_path
        from codport.bo2.runtime_zones import ZoneIndex
        from codport.convert.shared_fx import (SHARED_ZONES, ensure_shared_dump, merge_shared_effects,
                                              merge_shared_visuals, script_effects, shared_script_effects,
                                              shared_zone_path)
        from codport.formats.fxpkg import discover

        cfg = self.workspace.config
        game = str(cfg.source_game or "").lower()
        try:
            mode = cfg.gamemode()
        except AttributeError:
            return
        zones = SHARED_ZONES.get(game, {}).get(mode, ())
        toolchain = getattr(self, "toolchain", None)
        install = toolchain.games.get(game) if toolchain is not None else None
        tool = toolchain.source_unlinker() if toolchain is not None else None
        if game == "t4" and toolchain is not None:
            tool = getattr(toolchain, "t4_unlinker", None)
        if not zones or install is None or tool is None or not tool.available:
            return
        cache = default_cache_path().parent
        index = ZoneIndex(tool.path, toolchain.runner, cache / f"zone_listing_{game}.json")
        effects: dict[str, set[str]] = {}

        def zone_has_effect(zone: str, effect: str) -> bool:
            if zone not in effects:
                listing = index.listing(shared_zone_path(Path(install.root), game, zone))
                effects[zone] = {n.lower() for n in (listing.contained.get("fx", ()) if listing else ())}
            return effect.lower() in effects[zone]

        findings = FindingLog()
        try:
            from codport.bo2.runtime_zones import runtime_contained

            stock = {e.lower() for e in runtime_contained(toolchain, mode, "fx")}
        except Exception:
            stock = set()
        try:
            from codport.gsc.map_patches import patch_effects

            wanted = (script_effects(extracted) | self._t5_weapon_effects() | shared_script_effects(game, mode)
                      | patch_effects(cfg.source_map or ""))
            for package in discover(extracted).values():
                wanted |= {c.replace("\\", "/") for c in package.child_effects()}
            report = merge_shared_effects(
                extracted, wanted, zones, zone_has_effect,
                lambda zone: ensure_shared_dump(tool.path, toolchain.runner, install.root, cache, game, zone),
                target_loads=lambda effect: effect.lower() in stock,
            )
            try:
                stock_visuals = {e.lower() for e in runtime_contained(toolchain, mode, "material")}
                stock_visuals |= {e.lower() for e in runtime_contained(toolchain, mode, "xmodel")}
            except Exception:
                stock_visuals = set()
            visuals = merge_shared_visuals(
                extracted, zones,
                lambda zone: ensure_shared_dump(tool.path, toolchain.runner, install.root, cache, game, zone),
                target_loads=lambda name: name.lower() in stock_visuals,
            )
            if visuals.materials or visuals.models:
                findings.emit(
                    "FX_SHARED_VISUALS_MERGED", Category.FX, Severity.INFO,
                    f"{len(visuals.materials)} materials and {len(visuals.models)} models the map's effects "
                    "take from the source game's shared zones copied into its dump",
                    detail=visuals.to_dict(),
                )
            index.save()
        except OSError as exc:
            findings.emit("FX_SHARED_NOT_MERGED", Category.FX, Severity.WARNING,
                          f"the source's shared-zone effects were not merged: {exc}")
        else:
            self.context.scratch["fx_absent_in_source"] = set(report.absent)
            if report.merged:
                findings.emit(
                    "FX_SHARED_MERGED", Category.FX, Severity.INFO,
                    f"{len(report.merged)} effects the map loads from the source game's shared zones "
                    f"copied into its dump ({report.materials} materials, {report.models} models)",
                    detail=report.to_dict(),
                )
            if report.absent:
                findings.emit(
                    "FX_ABSENT_IN_SOURCE", Category.FX, Severity.INFO,
                    f"{len(report.absent)} effects the scripts load are in no zone the source map loads; "
                    "they never played in the original and are not given stand-ins",
                    detail={"effects": report.absent[:40]},
                )
        self.result.findings.extend(findings)
        self.context.findings.extend(findings)

    def _fit_fx_to_zombies_runtime(self, summary: Any, findings: FindingLog) -> set[str]:
        """
        Keep every substituted effect reachable when a zombies map runs.

        Stand-ins are chosen from every stock effect, but a zombies map loads no multiplayer
        zone. zombie_coast v27 referenced `misc/fx_equip_light_green`, `misc/fx_equip_light_red`
        and `weapon/muzzleflashes/fx_muz_ar_flash_1p_4_arc_mb`, none in any zone loaded with it.
        A stand-in a runtime zone holds stays a reference, one the stock zm_nuked dump holds is
        built from it, and the rest are matched again against those two (`refit_substitutions`).

        Returns the stand-ins to build from the dump. A multiplayer build is fitted to the multiplayer
        runtime the same way, with nothing built: a zombies map taken to multiplayer (Coast) referenced
        eight zombies-only stand-ins (`misc/fx_zombie_bloodsplat` ...) no multiplayer zone holds. Empty
        when the runtime zones cannot be listed -- the output audit still checks every reference.
        """
        mode = self.workspace.config.gamemode()
        if mode not in ("zm", "mp") or not summary.referenced:
            return set()

        from codport.bo2.db import default_cache_path
        from codport.bo2.runtime_zones import ZoneIndex, runtime_zone_paths
        from codport.convert.fx import refit_substitutions

        toolchain = getattr(self, "toolchain", None)
        if toolchain is None:
            return set()
        game = toolchain.games.get("t6")
        unlinker = toolchain.source_unlinker()
        index = ZoneIndex(
            unlinker.path if unlinker.available else None,
            toolchain.runner,
            default_cache_path().parent / "zone_index_t6.json",
        )
        runtime: set[str] = set()
        listed = 0
        for path in runtime_zone_paths(game.root if game else None, mode, toolchain.plutonium_storage):
            listing = index.listing(path)
            if listing is not None and listing.contained:
                listed += 1
                runtime |= listing.contained.get("fx", set())
        index.save()
        if not listed:
            return set()

        in_donor: set[str] = set()
        donor = self._zombies_weapon_donor() if mode == "zm" else None
        if donor is not None and donor.ready and donor.path is not None:
            fxpkg = Path(donor.path) / "fxpkg"
            if fxpkg.is_dir():
                in_donor = {d.name.replace("@", "/") for d in fxpkg.iterdir() if (d / "effect.json").is_file()}

        changes = refit_substitutions(summary, runtime | in_donor)
        built = {name for name in summary.referenced if name in in_donor and name not in runtime}
        if changes or built:
            findings.emit(
                "FX_FIT_TO_ZOMBIES_RUNTIME",
                Category.FX,
                Severity.NOTE,
                f"{len(changes)} effect stand-ins were matched again and {len(built)} are built from "
                "the stock zombies dump, because a zombies map loads no multiplayer zone",
                detail={"rematched": changes[:40], "built": sorted(built)},
            )
        return built

    def _stage_fx_packages(self, summary: Any, findings: FindingLog) -> set[str]:
        """
        Copy each ported effect's package where the linker will look for it.

        The T6 loader opens `fxpkg/<flattened name>/effect.json` relative to the
        asset search path, and zone_raw is on it. The directory name is the
        dumper's own flattening of the asset name, so the whole directory is
        copied under its existing name rather than one being recomputed here --
        two spellings of the same rule is how they drift apart.

        Returns the effects that are actually on disk, so nothing is declared in
        the zone that the linker would then fail to find.
        """
        import shutil

        staged: set[str] = set()
        if not summary.ported:
            return staged

        destination_root = self.workspace.zone_raw / "fxpkg"
        for name, fx_package in summary.ported.items():
            source = Path(fx_package.directory)
            if not source.is_dir():
                continue
            destination = destination_root / source.name
            try:
                destination.mkdir(parents=True, exist_ok=True)
                for item in fx_package.files():
                    shutil.copy2(item, destination / item.name)
            except OSError as exc:
                findings.emit(
                    "FX_STAGE_FAILED",
                    Category.FX,
                    Severity.ERROR,
                    f"could not stage the package for {name}: {exc}",
                    source_asset=name,
                )
                continue
            staged.add(name)
            from codport.formats.fxpkg import neutralize_distortion_colours

            neutralize_distortion_colours(destination, self.workspace.zone_raw / "materials")
            from codport.formats.fxpkg import clear_cloud_collision

            clear_cloud_collision(destination)
        return staged

    def _t4_available_fx_materials(self, fx_package: Any, materials: list[str]) -> list[str]:
        """
        The effect's materials that will exist at link: written to zone_raw, or Black Ops II's own. A World
        at War effect can name a material no dump on this machine has (Nuketown's tesla effects name Der
        Riese's `gfx_fxt_light_flare2_eyeglow2`): listed anyway, it failed the build (ZONE_ASSET_NOT_WRITTEN).
        Such a name is blanked in the staged package, so its element draws nothing instead.
        """
        stock = self.context.scratch.get("t4_stock_materials")
        if stock is None:
            try:
                from codport.bo2.runtime_zones import runtime_contained

                stock = {m.lower() for m in runtime_contained(self.toolchain, self.workspace.config.gamemode(),
                                                               "material")}
            except Exception:
                stock = set()
            self.context.scratch["t4_stock_materials"] = stock
        raw = self.workspace.zone_raw / "materials"
        missing = [m for m in materials
                   if not (raw / (m.replace("\\", "/") + ".json")).is_file() and m.lower() not in stock]
        if not missing:
            return materials
        # An element left with no material is drawn through a null pointer by Black Ops II, so each missing
        # name becomes the stock effect material sharing the longest prefix with it
        # (gfx_fxt_light_flare2_eyeglow2 -> gfx_fxt_light_flare2_eo2).
        import os

        effect_stock = sorted(m for m in stock if m.startswith("gfx_"))

        def nearest(name: str) -> str | None:
            best, length = None, 0
            for candidate in effect_stock:
                common = len(os.path.commonprefix([name.lower(), candidate]))
                if common > length:
                    best, length = candidate, common
            return best if length >= len("gfx_fxt_") else None

        substitutes = {name: nearest(name) for name in missing}
        manifest = self.workspace.zone_raw / "fxpkg" / fx_package.name.replace("\\", "/").replace("/", "@") / "effect.json"
        try:
            text = manifest.read_text(encoding="utf-8")
            for name, stand_in in substitutes.items():
                text = text.replace(f'"{name}"', f'"{stand_in or ""}"')
            manifest.write_text(text, encoding="utf-8")
        except OSError:
            pass
        self.result.findings.emit(
            "FX_T4_MATERIAL_UNAVAILABLE", Category.FX, Severity.WARNING,
            f"{fx_package.name}: {len(missing)} materials exist in no dump on this machine; drawn with Black Ops "
            f"II's nearest ({', '.join(f'{k} -> {v or 'nothing'}' for k, v in substitutes.items())})",
            source_asset=fx_package.name,
        )
        return [m for m in materials if m not in missing] + sorted({v for v in substitutes.values() if v})

    def _declare_fx_dependencies(self, fx_package: Any, zone: ZoneFile) -> None:
        """
        Declare what a ported effect needs in order to link.

        The linker resolves these by name while building the FxEffectDef. A
        material that is neither built nor referenced stops the link, so an
        effect's materials must be in the zone before the effect is.
        """
        materials = fx_package.materials()
        if str(self.workspace.config.source_game or "").lower() == "t4":
            materials = self._t4_available_fx_materials(fx_package, materials)
        for material in materials:
            zone.add(
                AssetType.MATERIAL,
                material,
                comment="used by a ported effect",
            )
        for model in fx_package.models():
            zone.add(AssetType.XMODEL, model, comment="used by a ported effect")

    def _convert_sound(self, package: CodirPackage, zone: ZoneFile) -> float:
        """
        Build the map's own sound banks, and substitute whatever is left.

        Black Ops' audio is rebuilt from its archives and the frames the
        Unlinker fork carries out of the fastfile (`source_audio`); a Black Ops
        II source's loose audio is carried as is (`audio`). Any alias neither
        could build is pointed at one Black Ops II already defines, because
        scripts trigger audio by alias *name*.
        """
        from codport.convert.sound import collect_sound_aliases, convert_sounds

        self.progress.stage("Convert", "sound aliases")
        findings = FindingLog()

        from codport.convert.audio import build_original_audio
        from codport.convert.source_audio import build_source_audio
        original = build_source_audio(package, self.context, zone, findings, self.progress)
        original |= build_original_audio(package, self.context, zone, findings)
        self._merge_donor_sounds(findings)
        self._merge_character_exerts(findings)
        from codport.convert.announcer_timing import zero_announcer_delay

        zero_announcer_delay(Path(self.context.workspace.zone_raw) / "soundbank")
        wanted = collect_sound_aliases(package) - original
        summary = convert_sounds(wanted, self.context, findings,
                                 source_defined=self.context.scratch.get("source_alias_universe"))

        self.result.findings.extend(findings)
        self.context.findings.extend(findings)
        self.context.scratch["sound"] = summary
        return summary.confidence()

    def _merge_donor_sounds(self, findings: FindingLog) -> None:
        """
        The weapon donor's sound aliases in the port's own bank (`codport.bo2.donor_sounds`).

        The donor's weapons, animations and zombies scripts play them by name; without them the
        guns and the zombies were silent (zombie_coast v50).
        """
        if self.workspace.config.gamemode() != "zm":
            return
        from codport.bo2.db import default_cache_path
        from codport.bo2.donor_sounds import ensure_donor_sound, merge_donor_aliases, stock_loaded_audio
        from codport.bo2.zombies_weapons import DONOR_ZONE

        zone_raw = Path(self.context.workspace.zone_raw)
        tables = sorted((zone_raw / "soundbank").glob("*.all.aliases.csv"))
        toolchain = getattr(self, "toolchain", None)
        game = toolchain.games.get("t6") if toolchain is not None else None
        if not tables or game is None:
            findings.emit("SND_DONOR_NOT_MERGED", Category.SOUND, Severity.WARNING,
                          "the weapon donor's sound aliases were not merged: "
                          + ("the port has no sound bank" if not tables else "no Black Ops II install is configured"),
                          likely_cause="Donor weapons and Black Ops II's zombies scripts play aliases only the donor's bank defines.")
            return
        tool = toolchain.source_unlinker()
        donor = ensure_donor_sound(tool.path if tool.available else None, toolchain.runner, game.root,
                                   default_cache_path().parent, DONOR_ZONE)
        if donor.path is None:
            findings.emit("SND_DONOR_NOT_MERGED", Category.SOUND, Severity.WARNING,
                          f"the weapon donor's sound aliases were not merged: {donor.reason}")
            return
        bank = tables[0].name.split(".", 1)[0]
        report = merge_donor_aliases(donor.path, zone_raw, bank, stock_loaded_audio(Path(game.root) / "sound"),
                                     keep=self._donor_alias_filter(zone_raw))
        findings.emit(
            "SND_DONOR_MERGED", Category.SOUND, Severity.INFO,
            f"{report.added} of the weapon donor's sound aliases added to {bank} ({report.audio_copied} audio files "
            f"copied, {report.stock_copied} stock loaded files written into the bank for {report.stock_rows} rows, "
            f"{report.external} rows played from the stock banks); {report.left_out} rows left out as another map's "
            f"or an unshipped gun's; {len(report.no_audio)} left out without audio",
            detail=report.to_dict(),
        )

    def _merge_character_exerts(self, findings: FindingLog) -> None:
        """The Black Ops II exerts the map's characters borrow (codport.bo2.character_exerts), in its bank."""
        from codport.bo2.character_exerts import alias_filter, donors

        wanted = donors(self.workspace.config.source_map or "")
        if not wanted or self.workspace.config.gamemode() != "zm":
            return
        from codport.bo2.db import default_cache_path
        from codport.bo2.donor_sounds import ensure_donor_sound, merge_donor_aliases

        zone_raw = Path(self.context.workspace.zone_raw)
        tables = sorted((zone_raw / "soundbank").glob("*.all.aliases.csv"))
        toolchain = getattr(self, "toolchain", None)
        game = toolchain.games.get("t6") if toolchain is not None else None
        if not tables or game is None:
            return
        tool = toolchain.source_unlinker()
        bank = tables[0].name.split(".", 1)[0]
        for zone, players in sorted(wanted.items()):
            donor = ensure_donor_sound(tool.path if tool.available else None, toolchain.runner, game.root,
                                       default_cache_path().parent, zone)
            if donor.path is None:
                findings.emit("SND_EXERTS_NOT_MERGED", Category.SOUND, Severity.WARNING,
                              f"the characters' exerts from {zone} were not merged: {donor.reason}")
                continue
            report = merge_donor_aliases(donor.path, zone_raw, bank, set(), keep=alias_filter(players))
            findings.emit("SND_EXERTS_MERGED", Category.SOUND, Severity.INFO,
                          f"{report.added} exert aliases of {zone}'s player(s) {sorted(players)} added to {bank} "
                          f"({report.audio_copied} audio files); {len(report.no_audio)} left out without audio",
                          detail=report.to_dict())

    def _donor_alias_filter(self, zone_raw: Path):
        """
        Which donor aliases the port needs: not another map's own (`*nuked*`), and a gun's (`wpn_*`)
        only if a weapon the port ships names it. With the source map's own guns carried, the donor's
        guns are not built (`_zombies_arsenal`), and their sounds only took space in the bank.
        """
        # Black Ops II's announcer (`vox_zmba_*`, the donor's Richtofen): a Black Ops map speaks with its own
        # (zombies_adapter.BO1_ANNOUNCER), and a line left in the bank was still reached by some path -- the box
        # moved to Richtofen's voice after the power-ups had Black Ops' (zombie_coast v175 testers).
        own_announcer = black_ops_lineage(self.workspace.config.source_game)

        def not_announcer(name: str) -> bool:
            return not (own_announcer and name.startswith("vox_zmba_"))

        t5 = self.context.scratch.get("t5_weapons")
        if not getattr(t5, "weapons", None):
            return lambda name: "nuked" not in name and not_announcer(name)
        import re as _re

        from codport.bo2.zombies_weapons import kept_beside_source_arsenal

        names: set[str] = {s.lower() for s in (self.context.scratch.get("t5_weapon_sounds") or ())}
        folders = [Path(zone_raw) / "weapons"]
        donor = self._zombies_weapon_donor()
        if donor.ready and donor.path is not None:
            folders.append(donor.path / "weapons")
        for folder in folders:
            for path in sorted(folder.iterdir()) if folder.is_dir() else []:
                if path.is_file() and not path.suffix and (folder == folders[0] or kept_beside_source_arsenal(path.name)):
                    text = path.read_text(encoding="utf-8", errors="replace")
                    names.update(t.lower() for t in _re.findall(r"[A-Za-z0-9_]+", text))
        return lambda name: ("nuked" not in name and (not name.startswith("wpn_") or name in names)
                             and not_announcer(name))

    def _build_strings(self, package: CodirPackage, zone: ZoneFile) -> None:
        """
        Carry the source game's text for string keys Black Ops II does not define.

        After the scripts: the keys are read from both the original and the
        translated text. See `codport.convert.strings`.
        """
        from codport.convert.strings import build_strings

        self.progress.stage("Convert", "localized strings")
        findings = FindingLog()
        build_strings(package, self.context, zone, findings)
        self.result.findings.extend(findings)
        self.context.findings.extend(findings)

    def _convert_scripts(self, package: CodirPackage, zone: ZoneFile) -> float:
        """
        Translate the map's scripts, then compile them to bytecode.

        Only scripts that reach bytecode are listed. Black Ops II reads scripts
        out of a fastfile as compiled ScriptParseTree assets, so listing a
        script that failed to compile would ship a map whose `main` cannot be
        resolved -- the load aborts with a script error before the world is
        ever drawn.
        """
        converter = ScriptConverter(self.plugin)
        result = converter.convert_all(self.context)
        self._absorb(result)
        if result.value is None:
            return 0.0

        summary = result.value
        self.context.scratch["scripts"] = summary
        # Listing happens in `_compile_zone_scripts`: a script only earns a zone
        # entry once it has actually reached bytecode.
        return result.confidence

    def _build_shell_assets(self, zone: ZoneFile) -> None:
        """
        Recover the minimap and loading screen the map is named after.

        These are not in the map's fastfile in any game -- they are per-map UI
        assets kept alongside it -- so a port has to go and find them. The
        minimap is not optional: `maps\\mp\\_compass::setupMiniMap` is called
        with its name from the map script's first line.
        """
        from codport.convert.map_shell import build_shell_assets

        self.progress.stage("Convert", "map interface assets")
        findings = FindingLog()
        result = build_shell_assets(self.context, zone, findings)
        self._build_vision(zone, findings)
        self._build_frost_overlay(zone, findings)
        self.result.findings.extend(findings)
        self.context.findings.extend(findings)
        self.context.scratch["shell_assets"] = result

    def _build_frost_overlay(self, zone: ZoneFile, findings: FindingLog) -> None:
        """Black Ops' frost filter as HUD overlay stages (codport.convert.frost_overlay)."""
        from codport.bo2.schema import AssetType
        from codport.convert.frost_overlay import build_frost_overlay, plan_frost

        extracted = self.workspace.extracted
        plan = plan_frost(extracted) if extracted else None
        if plan is None:
            return
        try:
            names = build_frost_overlay(plan, self.workspace.zone_raw)
        except (OSError, ValueError) as exc:
            findings.emit("FROST_OVERLAY_NOT_BUILT", Category.SCRIPT, Severity.WARNING,
                          f"the frost screen could not be rebuilt: {exc}")
            return
        for name in names:
            zone.add(AssetType.IMAGE, name, comment="Black Ops' frost filter coverage, baked")
            zone.add(AssetType.MATERIAL, name, comment="frost overlay stage")
        # The technique set is Black Ops II's own, linked from its common zones like the port's HUD icons.
        self.context.scratch["frost_overlay"] = names
        findings.emit("FROST_OVERLAY_BUILT", Category.SCRIPT, Severity.INFO,
                      f"the frost filter is drawn as {len(names)} baked overlay stages from {plan.source.name}")

        # Black Ops' frost filter itself, its shader translated and compiled (codport.shaders): the frame
        # warped through the frost as Black Ops draws it. The water script prefers it to the stages.
        import numpy as np

        from codport.shaders import d3d
        from codport.shaders.ports import port_2d_material

        if not d3d.available():
            return
        try:
            ported = port_2d_material("generic_filter_frost", extracted, self.workspace.zone_raw,
                                      FROST_SHADER_MATERIAL, {"frost_test": FROST_SHADER_IMAGE})
            from PIL import Image

            from codport.convert.bo1_grade import lut_iwi

            with Image.open(plan.source) as img:
                rgba = np.asarray(img.convert("RGBA")).copy()
            (self.workspace.zone_raw / "images" / f"{FROST_SHADER_IMAGE}.iwi").write_bytes(lut_iwi(rgba))
        except (OSError, ValueError, d3d.ShaderCompileError) as exc:
            findings.emit("SHADER_PORT_FAILED", Category.MATERIAL, Severity.WARNING,
                          f"Black Ops' frost filter shader could not be carried: {exc}",
                          likely_cause="The frost is drawn with the baked overlay stages instead.")
            return
        zone.add(AssetType.IMAGE, FROST_SHADER_IMAGE, comment="Black Ops' frost image, for its own shader")
        zone.add(AssetType.TECHNIQUE_SET, ported.techset, comment="Black Ops' sw4_2d_frost, translated and compiled")
        zone.add(AssetType.MATERIAL, ported.material, comment="Black Ops' frost filter")
        # The same shader as a post-process filter pass under Black Ops' own name, which the map's
        # client script maps and drives as Black Ops did (`init_filter_frost`, carried from Black
        # Ops' _filter.csc): drawn before the HUD, so the crosshair stays over the frost. As a HUD
        # element the frost covered the crosshair in the sea (v105).
        try:
            filtered = port_2d_material("generic_filter_frost", extracted, self.workspace.zone_raw,
                                        FROST_FILTER_MATERIAL, {"frost_test": FROST_SHADER_IMAGE},
                                        filter_pass=True, techset_name="codport_filter_frost")
        except (OSError, ValueError, d3d.ShaderCompileError) as exc:
            findings.emit("SHADER_PORT_FAILED", Category.MATERIAL, Severity.WARNING,
                          f"Black Ops' frost filter pass could not be carried: {exc}",
                          likely_cause="The frost is drawn as a HUD element instead.")
        else:
            zone.add(AssetType.TECHNIQUE_SET, filtered.techset, comment="sw4_2d_frost as a filter pass")
            zone.add(AssetType.MATERIAL, filtered.material, comment="Black Ops' frost filter, as a filter pass")
            self.context.scratch["frost_filter_pass"] = filtered.material
        findings.emit("SHADER_PORTED", Category.MATERIAL, Severity.INFO,
                      f"Black Ops' frost filter shader (sw4_2d_frost) translated to Black Ops II HLSL and "
                      f"compiled as {ported.pixel_shader}; drawn by the material {ported.material}")

    def _build_bo1_grade(self, zone: ZoneFile, findings: FindingLog) -> None:
        """
        Carry a Black Ops map's own colour grading (codport.convert.bo1_grade).

        Writes the world LUT -- Black Ops' tone curve and film for the map's main vision, undoing
        Black Ops II's shoulder -- as an image and the `lutMaterial` the world names. The vision
        files that keep Black Ops II's grade neutral on top are written by `_build_vision`.
        """
        import json as _json

        from codport.bo2.schema import AssetType
        from codport.convert import bo1_grade

        map_name = self.workspace.config.source_map or ""
        extracted = self.workspace.extracted
        if not map_name or not extracted:
            return
        roots = [extracted / "clientscripts" / f"{map_name}.csc", extracted / "clientscripts", extracted / "maps"]
        try:
            plan = bo1_grade.plan_grade(map_name, extracted, roots)
            if plan is None:
                return
            pixels = bo1_grade.base_lut_pixels(plan.base)
            calibration = bo1_grade.load_calibration(self.workspace.root)
            if calibration is not None:
                import numpy as np

                pixels[..., :3] = np.round(calibration.apply(pixels[..., :3] / 255.0) * 255.0).astype(np.uint8)
                findings.emit(
                    "GRADE_CALIBRATED", Category.WORLD, Severity.INFO,
                    f"{map_name}'s grade corrected by {calibration.pairs} matched screenshot pairs against the "
                    f"original (gain {[round(v, 3) for v in calibration.gain]}, gamma "
                    f"{[round(v, 3) for v in calibration.gamma]})",
                )
            # Measured from frame captures of both games (codport.convert.grade_measure,
            # tools/diagnostics/fit_grade_from_captures.py): the port's output curve onto the original's.
            from codport.convert import grade_measure

            measured = grade_measure.load_correction(self.workspace.root)
            if measured is not None:
                import numpy as np

                pixels[..., :3] = np.round(grade_measure.apply_correction(pixels[..., :3] / 255.0, measured) * 255.0
                                           ).astype(np.uint8)
                findings.emit(
                    "GRADE_MEASURED", Category.WORLD, Severity.INFO,
                    f"{map_name}'s grade corrected by the output curve measured from frame captures of both games",
                )
            raw = self.workspace.zone_raw
            (raw / "images").mkdir(parents=True, exist_ok=True)
            (raw / "materials").mkdir(parents=True, exist_ok=True)
            (raw / "images" / f"{plan.image}.iwi").write_bytes(bo1_grade.lut_iwi(pixels))
            (raw / "materials" / f"{plan.material}.json").write_text(
                _json.dumps(bo1_grade.lut_material(plan.image), indent=4), encoding="utf-8")
        except (OSError, ValueError) as exc:
            findings.emit(
                "GRADE_NOT_CARRIED", Category.WORLD, Severity.WARNING,
                f"{map_name}'s own colour grading could not be converted: {exc}",
                likely_cause="The map keeps Black Ops II's substituted grading.",
            )
            return

        zone.add(AssetType.IMAGE, plan.image, comment="the source map's tone curve and film grade, as a LUT")
        zone.add(AssetType.MATERIAL, plan.material, comment="the world's lutMaterial")
        zone.add(AssetType.TECHNIQUE_SET, bo1_grade.LUT_TECHSET)
        self.context.scratch["bo1_grade"] = plan

    def _build_vision(self, zone: ZoneFile, findings: FindingLog) -> None:
        """
        Give the map a Black Ops II grading to apply.

        The map's own `createart` script calls `VisionSetNaked("<map>", 0)`.
        Without `vision/<map>.vision` in the zone that call grades the frame
        with unset constants -- the world goes black and white with crushed
        shadows, while the HUD keeps its colour because it composites after the
        film pass -- and because vision state is global and outlives the map,
        every later map in the same session is graded the same broken way,
        including the game's own.
        """
        from codport.bo2.schema import AssetType
        from codport.convert import vision

        map_name = self.workspace.config.source_map or ""
        if not map_name:
            return

        text, donor = vision.recover(self.context, findings)
        if not text:
            findings.emit(
                "VISION_UNAVAILABLE",
                Category.WORLD,
                Severity.ERROR,
                f"no Black Ops II vision file could be read, so {map_name} ships "
                "without colour grading",
                likely_cause="No Black Ops II installation was available to read "
                             "a stock grading from.",
                suggested_fix=(
                    "Configure a Black Ops II install. Without this the map "
                    "renders black and white and leaves every later map in the "
                    "session graded the same way."
                ),
                auto_repairable=False,
            )
            return

        plan = self.context.scratch.get("bo1_grade")
        if plan is not None and getattr(plan, "engine", "t5") == "t4":
            self._write_t4_visions(plan, text, zone, findings)
            self.context.scratch["vision_donor"] = donor
            return
        if plan is not None:
            self._write_bo1_visions(plan, text, zone, findings)
            self.context.scratch["vision_donor"] = donor
            return

        # Under the name the game loads it by: the map's own in Black Ops II (build.output_map).
        vision_name = self.workspace.config.output_map_name() or map_name
        vision.write(self.workspace.zone_raw, vision_name, text)
        zone.add(AssetType.RAWFILE, vision.asset_name(vision_name))
        self.context.scratch["vision_donor"] = donor
        findings.emit(
            "VISION_SUBSTITUTED",
            Category.WORLD,
            Severity.WARNING,
            f"colour grading for {map_name} is Black Ops II's own, taken from "
            f"{donor}; the source map's grading cannot be translated",
            confidence=0.5,
            likely_cause=(
                "Black Ops grades with r_film*/r_bloom* and Black Ops II with "
                "vc_*; the two key sets do not overlap at all."
            ),
            suggested_fix=(
                "Hand-tune vision/{0}.vision if the mood matters. Shipping none "
                "is not an option: the map's own script applies it by name."
            ).format(map_name),
            auto_repairable=False,
            detail={"donor": donor},
        )

    def _build_t4_grade(self, zone: ZoneFile, findings: FindingLog) -> None:
        """
        Carry a World at War map's film grade (codport.convert.t4_grade) as the world LUT, as
        `_build_bo1_grade` carries Black Ops'. Its main vision is the one its createart script sets.
        """
        import json as _json

        from codport.bo2.schema import AssetType
        from codport.convert import t4_grade
        from codport.convert.t4_sound import mod_tools_raw_roots

        map_name = self.workspace.config.source_map or ""
        extracted = self.workspace.extracted
        if not map_name or not extracted:
            return
        roots = [extracted / "maps" / "createart" / f"{map_name}_art.gsc", extracted / "clientscripts" / f"{map_name}.csc",
                 extracted / "clientscripts", extracted / "maps"]
        try:
            plan = t4_grade.plan_grade(map_name, extracted, roots, mod_tools_raw_roots())
            if plan is None:
                return
            raw = self.workspace.zone_raw
            (raw / "images").mkdir(parents=True, exist_ok=True)
            (raw / "materials").mkdir(parents=True, exist_ok=True)
            (raw / "images" / f"{plan.image}.iwi").write_bytes(t4_grade.lut_iwi(t4_grade.base_lut_pixels(plan.base)))
            (raw / "materials" / f"{plan.material}.json").write_text(
                _json.dumps(t4_grade.lut_material(plan.image), indent=4), encoding="utf-8")
        except (OSError, ValueError) as exc:
            findings.emit(
                "GRADE_NOT_CARRIED", Category.WORLD, Severity.WARNING,
                f"{map_name}'s own colour grading could not be converted: {exc}",
                likely_cause="The map keeps Black Ops II's substituted grading.",
            )
            return

        zone.add(AssetType.IMAGE, plan.image, comment="the source map's film grade, as a LUT")
        zone.add(AssetType.MATERIAL, plan.material, comment="the world's lutMaterial")
        zone.add(AssetType.TECHNIQUE_SET, t4_grade.bo1_grade.LUT_TECHSET)
        self.context.scratch["bo1_grade"] = plan

    def _write_t4_visions(self, plan: Any, template: str, zone: ZoneFile, findings: FindingLog) -> None:
        """`_write_bo1_visions` for a World at War plan: neutral main vision, fitted others."""
        from codport.bo2.schema import AssetType
        from codport.convert import t4_grade, vision

        def text_for(grade: Any) -> str:
            t6 = None if grade == plan.base else t4_grade.fit_grade(plan.base, grade)
            if t6 is not None:
                errors[grade.name] = round(t6.error, 2)
            return t4_grade.t6_vision(template, t6, t4_grade.t6_bloom(grade))

        errors: dict[str, float] = {}
        names = dict(plan.visions)
        output = self.workspace.config.output_map_name()
        if output and plan.map_name in names:
            names.setdefault(output, names[plan.map_name])
        names.setdefault("undefined", plan.base)
        for name, grade in names.items():
            vision.write(self.workspace.zone_raw, name, text_for(grade))
            zone.add(AssetType.RAWFILE, vision.asset_name(name))
        findings.emit(
            "VISION_CARRIED", Category.WORLD, Severity.INFO,
            f"colour grading carried from the source: {plan.base.name}'s film in the world LUT, "
            f"{len(plan.visions)} vision files over it",
            detail={"base": plan.base.name, "visions": sorted(plan.visions), "fit_error_8bit_steps": errors},
        )

    def _write_bo1_visions(self, plan: Any, template: str, zone: ZoneFile, findings: FindingLog) -> None:
        """
        One Black Ops II vision for every vision the map applies, over the grade the LUT carries.

        The main vision is neutral -- the LUT already is Black Ops' look -- and each other one is the
        Black Ops II grade that best takes the main look to its own, reported with its error.
        """
        from codport.bo2.schema import AssetType
        from codport.convert import bo1_grade, vision

        errors: dict[str, float] = {}
        for name, grade in plan.visions.items():
            if grade is plan.base or grade == plan.base:
                t6 = None
            else:
                t6 = bo1_grade.fit_grade(plan.base, grade)
                errors[name] = round(t6.error, 2)
            # Black Ops' own bloom, carried through Black Ops II's bloom keys (bo1_grade.t6_bloom).
            vision.write(self.workspace.zone_raw, name,
                         bo1_grade.t6_vision(template, t6, bo1_grade.t6_bloom(grade)))
            zone.add(AssetType.RAWFILE, vision.asset_name(name))
        # The game loads the map's own vision by the map's name: a port built under another name
        # (build.output_map) carries the source map's vision under that name too.
        source, output = self.workspace.config.source_map or "", self.workspace.config.output_map_name()
        if output and output != source and source in plan.visions:
            grade = plan.visions[source]
            t6 = None if grade is plan.base or grade == plan.base else bo1_grade.fit_grade(plan.base, grade)
            vision.write(self.workspace.zone_raw, output, bo1_grade.t6_vision(template, t6, bo1_grade.t6_bloom(grade)))
            zone.add(AssetType.RAWFILE, vision.asset_name(output))
        # Black Ops II's zombie_vision_set_apply / _remove set the vision "undefined" when a player's
        # list comes up empty (clientscripts _zm; zombie_coast's console: `Could not load rawfile
        # "vision/undefined.vision"`); shipped neutral, that falls back to the carried look.
        vision.write(self.workspace.zone_raw, "undefined",
                     bo1_grade.t6_vision(template, None, bo1_grade.t6_bloom(plan.base)))
        zone.add(AssetType.RAWFILE, vision.asset_name("undefined"))

        findings.emit(
            "VISION_CARRIED",
            Category.WORLD,
            Severity.INFO,
            f"colour grading carried from the source: {plan.base.name}'s tone curve and film in the "
            f"world LUT, {len(plan.visions)} vision files over it",
            detail={"base": plan.base.name, "visions": sorted(plan.visions),
                    "fit_error_8bit_steps": errors},
        )

    def _compile_zone_scripts(self, zone: ZoneFile) -> float:
        """
        Compile every script the zone needs, and list the ones that succeed.

        This runs after both the world stage and the script stage because each
        contributes scripts: the world compiler requires a fixed set of map
        scripts to exist and stubs whatever the source did not provide, while
        the script converter translates the map's own. Both end up in zone_raw
        as source text, and both have to be bytecode before the linker sees
        them.

        Scripts that fail to compile are deliberately left out of the zone. A
        listed-but-broken script is worse than an absent one: the fastfile
        builds, the map ships, and the load aborts on a script error.
        """
        from codport.gsc.compiler import GscCompiler

        names: list[str] = list(self.context.scratch.get("required_scripts") or [])
        summary = self.context.scratch.get("scripts")
        if summary is not None:
            names += [c.output_name for c in summary.converted.values()]
        # Scripts written from scratch rather than translated (a zombies map's aitypes).
        names += list(self.context.scratch.get("generated_scripts") or [])

        # Preserve order, drop duplicates: a required script that was also
        # translated appears in both lists.
        seen: set[str] = set()
        ordered = [n for n in names if not (n in seen or seen.add(n))]
        if not ordered:
            return 1.0

        self.progress.stage("Convert", "compiling scripts")
        findings = FindingLog()
        compiled = GscCompiler(self.context.toolchain).compile_tree(
            self.workspace.zone_raw,
            ordered,
            findings,
            src_mirror=self.workspace.path("scripts_src"),
        )
        self.result.findings.extend(findings)
        self.context.findings.extend(findings)
        self.context.scratch["script_bytecode"] = compiled

        # List what actually compiled rather than what was asked for: a script
        # too large to fit is divided, and its parts are assets in their own
        # right that the zone must carry.
        for name in sorted(compiled.compiled):
            zone.add(AssetType.SCRIPT, name)

        return len(compiled.compiled) / max(len(ordered), len(compiled.compiled))

    def _balance_alt_arsenal(self) -> None:
        """
        The second arsenal's guns against the map's own (codport.bo2.alt_arsenal.balance_alt_arsenal): after
        every weapon file is written, the map's own Black Ops guns too -- run where the second arsenal is
        planned, the map's Ray Gun was not written yet and v133's Mark II kept its 3500 a shot.
        """
        plan = self.context.scratch.get("alt_arsenal_plan")
        if plan is None:
            return
        from codport.bo2.alt_arsenal import BALANCE_REFERENCE, balance_alt_arsenal
        from codport.gsc.arsenal_choice import WONDER_WEAPONS

        weapons_dir = self.workspace.zone_raw / "weapons"
        if not weapons_dir.is_dir():
            return
        # Stock Black Ops II guns the zone carries beside the planned ones (the Mark II) are measured too.
        for name in BALANCE_REFERENCE:
            if (weapons_dir / name).is_file() and name not in plan.weapons:
                plan.weapons[name] = weapons_dir / name
        # The map's wonder weapons, power-up guns and bolts are not the measure of a box or wall gun.
        special = {n for n in (p.name for p in weapons_dir.iterdir())
                   if n.replace("_upgraded", "") in WONDER_WEAPONS
                   or any(k in n for k in ("minigun", "explosive_bolt", "sniper_explosive"))}
        balanced = balance_alt_arsenal(plan, self.workspace.zone_raw, exclude=special)
        if balanced:
            self.result.findings.emit(
                "ZM_ALT_ARSENAL_BALANCED", Category.ZONE, Severity.INFO,
                f"{len(balanced)} Black Ops II guns brought into line with the map's own: "
                + ", ".join(f"{n} x{f:.2f}" for n, f in sorted(balanced.items())),
            )

    def _write_hud_icons(self, zone: ZoneFile) -> None:
        """
        The project's own perk and power-up icon sets, picked in game by the weapons and Double Tap choice
        (codport.bo2.hud_icons): their materials, and the two HUD scripts that choose between them.
        """
        from codport.bo2 import hud_icons

        donors = [Path(p) / "materials" for p in self.context.scratch.get("extra_donors", [])]
        donor = self.context.scratch.get("zombies_donor")
        if donor is not None:
            donors.insert(0, Path(donor) / "materials")
        from codport.bo2.db import default_cache_path

        donors += sorted((default_cache_path().parent / "donors").glob("*/materials"))
        zone_raw = self.workspace.zone_raw
        alt = self.context.scratch.get("alt_arsenal_plan")
        try:
            restored = hud_icons.restore_stock_materials(zone_raw, donors)
            # The sets follow the start-of-game choice, which only a map with the second arsenal has.
            if alt is None or not alt.enabled:
                return
            donor_images = [p.parent / "images" for p in donors if (p.parent / "images").is_dir()]
            plan = hud_icons.plan_icons(self.workspace.root, doubletap1_slot=bool(alt.doubletap1_icon),
                                        donor_images=donor_images)
            written = hud_icons.write_icons(plan, zone_raw, donors + [zone_raw / "materials"])
            scripts = hud_icons.write_scripts(plan, zone_raw) if plan else []
        except (OSError, ValueError) as exc:
            self.result.findings.emit("HUD_ICONS_FAILED", Category.ZONE, Severity.WARNING,
                                      f"the project's HUD icons could not be written: {exc}")
            return
        for material in sorted(written):
            zone.add(AssetType.IMAGE, written[material], comment="HUD icon set, the project's own image")
            zone.add(AssetType.MATERIAL, material, comment="HUD icon set, picked by the weapons and Double Tap choice")
        for script in scripts:
            zone.add(AssetType.RAWFILE, script, comment="Black Ops II's HUD script, drawing the chosen icon set")
        if written or restored:
            sets = ", ".join(f"{name} {len(plan.sets.get(name, {}))}" for name in hud_icons.SETS)
            self.result.findings.emit("HUD_ICONS", Category.ZONE, Severity.INFO,
                                      f"HUD icon sets picked in game ({sets} icons); stock icons restored: "
                                      + (", ".join(restored) or "none"))

    def _report_unconvertible(self, package: CodirPackage) -> None:
        """
        State plainly what did not come across.

        Driven from the source zone's own inventory so the numbers are the
        source's, not ours.
        """
        from codport.bo2.schema import NOT_BUILDABLE

        reasons = {str(k): v for k, v in NOT_BUILDABLE.items()}
        for kind, notes in package.unconverted.items():
            reason = reasons.get(kind, "codport does not convert this asset type.")
            self.result.findings.emit(
                "ASSET_TYPE_UNCONVERTED",
                Category.DEPENDENCY,
                Severity.WARNING,
                f"{kind}: not converted ({'; '.join(notes)})",
                source_asset=kind,
                likely_cause=reason,
                suggested_fix="Substitute stock Black Ops II assets of this type, or "
                              "accept the loss.",
                auto_repairable=False,
            )

    # ---- build and repair ------------------------------------------------

    def _needs_world_linker(self) -> bool:
        """
        Does this zone project have a world that only the patched Linker builds?

        **Decided from the project on disk, not from this run's state.** It used
        to read `scratch["native_world"]`, which is set by the conversion stage
        -- so `codport build <project>` on an already-converted project found
        nothing there and quietly fell back to the stock Linker.

        The stock Linker has no BSP creator. Handed a zone that declares
        `>map` it builds a fastfile, reports no error, and omits the world
        entirely. The map then loads far enough to log

            Could not load col_map_mp "maps/mp/<map>.d3dbsp"
            Couldn't find the bsp for this map.

        which reads like a missing file and is really a silently downgraded
        build. A 2.6 MB fastfile and a 3.0 MB one, same name, same zone, and
        only one of them is a map.
        """
        zone = self.workspace.zone_source / f"{self.workspace.config.effective_zone_name()}.zone"
        if not zone.is_file():
            zone = next(iter(self.workspace.zone_source.glob("*.zone")), None)
        declares_map = bool(
            zone
            and zone.is_file()
            and any(
                line.strip().lower().startswith(">map,")
                for line in zone.read_text(encoding="utf-8", errors="replace").splitlines()
            )
        )
        if not declares_map:
            return False

        if not self.toolchain.world_linker.available:
            self.result.findings.emit(
                "BUILD_NO_WORLD_LINKER",
                Category.BUILD,
                Severity.FATAL,
                "this zone declares a world but the world-capable Linker is not configured",
                likely_cause=(
                    "The stock OpenAssetTools Linker cannot compile a BSP. It "
                    "would build a fastfile with no world in it and report "
                    "success."
                ),
                suggested_fix=(
                    "Point codport at the world-capable Linker build, or turn "
                    "off native_world and accept that the result is not a map."
                ),
                auto_repairable=False,
            )
            return False

        return True

    def _apply_image_overrides(self) -> None:
        """
        The project's own replacements for images the build ships: `<project>/overrides/images/<name>.iwi`
        is copied over the zone's image of the same name before linking (the user's HD perk icons,
        2026-09-28). Only images the build already has are replaced, so nothing new is shipped by
        accident; each one replaced is reported.
        """
        import shutil

        source = self.workspace.root / "overrides" / "images"
        target = self.workspace.zone_raw / "images"
        if not source.is_dir() or not target.is_dir():
            return
        replaced = []
        for path in sorted(source.glob("*.iwi")):
            dest = target / path.name
            if dest.is_file():
                shutil.copy2(path, dest)
                replaced.append(path.stem)
        if replaced:
            self.result.findings.emit(
                "IMG_PROJECT_OVERRIDE", Category.IMAGE, Severity.INFO,
                f"{len(replaced)} image(s) replaced with the project's own (overrides/images): "
                + ", ".join(replaced),
                detail={"images": replaced},
            )

    def build(self) -> LinkResult:
        record = self._stage("Build", "linking the Black Ops II fastfile")
        started = time.perf_counter()
        self._apply_image_overrides()

        linker = Bo2Linker(self.toolchain, native_world=self._needs_world_linker())
        load_zones: list[Path] = []
        if self.workspace.config.build.link_against_common:
            # The zones the game really loads for this mode, so a reference that
            # would dangle when the map runs fails here instead of in the game.
            load_zones = self.toolchain.bo2_load_zones(self.workspace.config.gamemode())
            if not load_zones:
                self.result.findings.emit(
                    "BUILD_NO_COMMON_FF",
                    Category.BUILD,
                    Severity.WARNING,
                    "no Black Ops II common fastfile was found to link against",
                    likely_cause="Referenced technique sets cannot be resolved without it.",
                    suggested_fix="Set the Black Ops II install path in Settings.",
                )

        # A zombies map builds its core weapons from a stock zone dump (see
        # `_declare_zombies_defaults`) and its ZBarriers from another
        # (`_prepare_zombies_entities`); the weapon donor is searched first.
        donor = self.context.scratch.get("weapon_donor")
        donors = [Path(d) for d in [donor, *self.context.scratch.get("extra_donors", [])] if d]
        self._resolve_physpresets(donors)
        link = linker.link(
            self.workspace.bo2,
            self.workspace.config.effective_zone_name(),
            load_zones=load_zones,
            asset_search_paths=donors or None,
        )
        self.result.link = link
        if link.ok and donors:
            self._materialize_linked_images(linker, link, donors)
        # Build-stage validators read the fastfile that was actually produced,
        # which is the only way to check what the world compiler emitted rather
        # than what it was given.
        self.context.scratch["link_result"] = link
        # Findings are NOT merged here. `repair_loop` calls build() once per
        # pass and merges with de-duplication; merging in both places reported
        # every unresolved problem once per iteration.
        record.ok = link.ok
        record.duration = time.perf_counter() - started
        record.detail = link.to_dict()
        return link

    def _source_brush_bounds(self) -> list | None:
        """The source's brush-model bounds, local to their entities' origins, when it has a world."""
        from codport.codir.common import Vec3
        from codport.formats.worldpkg import WorldPackage

        found = sorted((self.workspace.root / "extracted" / "worldpkg").glob("*/gfxworld.json"))
        if not found:
            return None
        try:
            models = WorldPackage.load(found[0].parent).brush_models
        except (OSError, ValueError, KeyError):
            return None
        return [
            (Vec3(*(m.get("bounds", {}).get("mins") or [0.0, 0.0, 0.0])),
             Vec3(*(m.get("bounds", {}).get("maxs") or [0.0, 0.0, 0.0])))
            for m in models
        ]

    def _materialize_linked_images(self, linker: "Bo2Linker", link: LinkResult, search_paths: list[Path]) -> None:
        """
        Copy images the link built out of extra search paths into the project's images folder.

        The fastfile carries only image headers; the installers ship `zone_raw/<zone>/images`, so
        an image linked out of a donor dump had no pixels in game (see `codport.bo2.linked_images`).
        """
        from codport.bo2.linked_images import listed_images, materialize

        unlinker = self.toolchain.unlinker
        if not unlinker.available or link.fastfile is None:
            return
        proc = self.toolchain.runner.run([unlinker.require(), "--list", link.fastfile], timeout=600,
                                         label="list_linked_images")
        report = materialize(listed_images(proc.output), self.workspace.zone_raw / "images", search_paths)
        self.context.scratch["linked_images"] = report.to_dict()
        if report.copied:
            self.result.findings.emit(
                "BUILD_IMAGES_FROM_SEARCH_PATHS", Category.BUILD, Severity.INFO,
                f"{len(report.copied)} image(s) the fastfile names came from extra search paths; "
                "copied into the project so they install with it",
                detail=report.to_dict(),
            )
        if report.missing:
            self.result.findings.emit(
                "BUILD_IMAGE_NO_PIXELS", Category.BUILD, Severity.WARNING,
                f"{len(report.missing)} image(s) the fastfile names have no .iwi anywhere the link searched",
                likely_cause="The fastfile holds only image headers; without a loose .iwi the image "
                             "draws as nothing or black in game.",
                suggested_fix="Provide images/<name>.iwi in zone_raw or a search path.",
                detail={"images": report.missing[:100]},
            )

    def _resolve_physpresets(self, search_paths: list[Path]) -> None:
        """
        Ship every physics preset a converted model names (see `codport.bo2.physpresets`).

        A preset that cannot be found is an ERROR, not a warning: the model it belongs to crashes
        the game the first time the engine launches it as a physics object.
        """
        from codport.bo2.db import default_cache_path
        from codport.bo2.physpresets import resolve_physpresets, stock_preset_fetcher
        from codport.bo2.runtime_zones import runtime_contained

        if self.context.scratch.get("physpresets") is not None:
            return
        toolchain = getattr(self, "toolchain", None)
        gamemode = self.workspace.config.gamemode()
        runtime: set[str] = set()
        fetch = None
        if toolchain is not None:
            try:
                runtime = runtime_contained(toolchain, gamemode, "physpreset")
                fetch = stock_preset_fetcher(toolchain, gamemode, default_cache_path().parent)
            except Exception as exc:  # the index is an aid; a missing preset is still reported
                self.result.findings.emit(
                    "MDL_PHYSPRESET_LOOKUP_FAILED", Category.MODEL, Severity.WARNING,
                    f"stock physics presets could not be looked up: {exc}",
                )
        report = resolve_physpresets(self.workspace.zone_raw, search_paths, runtime, fetch)
        self.context.scratch["physpresets"] = report.to_dict()
        if report.staged:
            self.result.findings.emit(
                "MDL_PHYSPRESET_STAGED", Category.MODEL, Severity.INFO,
                f"{len(report.staged)} physics preset(s) taken from stock Black Ops II zones by name",
                detail={"staged": report.staged},
            )
        for name, models in report.unresolved.items():
            self.result.findings.emit(
                "MDL_PHYSPRESET_UNRESOLVED", Category.MODEL, Severity.ERROR,
                f"physics preset {name!r} is named by {len(models)} model(s) but ships nowhere",
                source_asset=models[0],
                likely_cause=(
                    "No zone the map loads and no stock zone carries a preset of that name. The "
                    "engine reads a model's preset when it launches it as a physics object, and "
                    "faults on a null one (0x008E8CF2)."
                ),
                suggested_fix="Provide physic/<name> in zone_raw, or map the model to a stock preset.",
                auto_repairable=False,
                detail={"models": models[:20]},
            )

    def repair_loop(self) -> PipelineResult:
        """
        CONVERT -> BUILD -> TEST -> COLLECT -> CLASSIFY -> REPAIR -> repeat.

        Stops when the build is clean, when nothing left is repairable, or when
        the iteration budget runs out -- and records which.
        """
        from codport.validate.repair import RepairEngine
        from codport.validate.validators import run_validators

        engine = RepairEngine()
        budget = max(1, self.workspace.config.build.max_repair_iterations)

        # The same validators run after every pass, so an unresolved problem
        # reappears each time. Identity must be its content, not the Finding
        # object -- every Finding gets a unique number, so object equality
        # would let one problem be reported four times over.
        seen: set[tuple[str, str | None, str]] = {
            (f.code, f.source_asset, f.summary) for f in self.result.findings
        }

        # Material images the source fastfile does not carry are recovered in one sweep before the
        # first link. The Linker stops at the first missing one, so the loop alone finds one per
        # pass: zombie_coast had 57 against a budget of four (convert/texture_closure.py).
        zone = self.context.scratch.get("zone_file")
        if zone is not None:
            from codport.convert.texture_closure import recover_missing_material_images

            recovered_findings = FindingLog()
            if recover_missing_material_images(self.context, zone, recovered_findings,
                                               self._donor_image_names(linked_only=True)):
                # Recovered under their own names, some of them Black Ops II's too: moved off those names
                # like the rest (mp_coast's 126 -- recovered here, after the first separation ran).
                if black_ops_lineage(self.workspace.config.source_game):
                    self._separate_images(zone)
                zone.write(self.workspace.zone_source)
            self.result.findings.extend(recovered_findings)

        for iteration in range(1, budget + 1):
            self.context.iteration = iteration
            self.result.iterations = iteration

            link = self.build()
            findings = FindingLog(list(link.findings))
            findings.extend(run_validators(self.context))

            for finding in findings:
                key = (finding.code, finding.source_asset, finding.summary)
                if key not in seen:
                    seen.add(key)
                    self.result.findings.add(finding)

            # Problems raised during conversion -- a script precaching a model
            # that did not survive, for example -- are repairable too, but they
            # were recorded before this loop started. Without including them the
            # repair engine only ever sees build and validation findings, and a
            # fixable conversion problem sits there marked auto-repairable while
            # nothing ever tries to repair it.
            repairable = FindingLog(
                [f for f in findings]
                + [
                    f
                    for f in self.result.findings
                    if f.auto_repairable and not f.repaired and f not in list(findings)
                ]
            )
            findings = repairable

            blocking = findings.blocking()
            if link.ok and not blocking:
                self.result.stop_reason = "build succeeded with no blocking findings"
                return self.result

            repaired = engine.run(findings, self.context)
            if repaired == 0:
                self.result.stop_reason = (
                    f"{len(blocking)} blocking finding(s) remain and no repair rule "
                    "can act on them"
                )
                return self.result

            self.progress.message(
                f"pass {iteration}: repaired {repaired} finding(s), rebuilding", "info"
            )

        self.result.stop_reason = f"iteration budget of {budget} passes exhausted"
        return self.result

    # ---- reporting -------------------------------------------------------

    def _analysis_report(
        self, package: CodirPackage, detection: DetectionResult
    ) -> dict[str, Any]:
        graph = self.context.graph
        return {
            "detection": detection.to_dict(),
            "plugin": self.plugin.describe() if self.plugin else None,
            "counts": package.counts(),
            "source_inventory": package.inventory,
            "unconverted": package.unconverted,
            "entities": {
                "total": len(package.entities),
                "roles": package.entities.role_counts(),
                "classnames": package.entities.classname_counts(),
            },
            "world": package.world.to_dict(),
            "graph": graph.to_dict() if graph else None,
        }

    def finish(self) -> PipelineResult:
        """Write the final reports."""
        from codport.report.diff import build_diff
        from codport.report.fidelity import build_fidelity

        record = self._stage("Report", "writing reports")
        started = time.perf_counter()

        fidelity = build_fidelity(self.context, self.result)
        self.result.fidelity = fidelity
        self.workspace.write_report("fidelity.json", fidelity)
        self.workspace.write_report("diff.json", build_diff(self.context))

        # `pipeline.json` is a snapshot of `self.result`, and this stage is
        # inside it. Marking the stage done after serialising left every report
        # ever written claiming its own last stage had failed -- which reads as
        # a build failure and sends you hunting for one. The cost of marking it
        # first is that the recorded duration excludes writing the file that
        # records it, which is microseconds and cannot mislead anyone.
        record.ok = True
        record.duration = time.perf_counter() - started

        self.workspace.write_report("pipeline.json", self.result.to_dict())
        self.result.findings.write_json(self.workspace.reports / "findings.json")
        return self.result


def run_full(
    source: str | Path,
    workspace: Workspace,
    toolchain: Toolchain | None = None,
    progress: Any = None,
    *,
    build: bool = True,
) -> PipelineResult:
    """Convenience entry point used by the CLI and the GUI."""
    pipeline = Pipeline(workspace, toolchain, progress)
    pipeline.analyse(source)
    if pipeline.result.findings.by_severity(Severity.FATAL):
        return pipeline.finish()

    pipeline.load_database()
    pipeline.convert()

    if build:
        pipeline.repair_loop()
    return pipeline.finish()
