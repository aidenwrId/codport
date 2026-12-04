"""
The OpenAssetTools-backed source plugin.

Every engine whose fastfiles a public tool can actually read -- IW3, IW4, IW5,
T5 and T6 -- shares one extractor, because OAT normalises them all into the
same dump layout:

    xmodel/*.json                    xmodel definitions, OAT schema
    model_export/*.glb               meshes, one file per LOD
    materials/**/*.json              materials, OAT schema
    images/*.dds                     textures
    maps/<map>.d3dbsp.ents           the entity list
    maps/**/*.gsc                    scripts, as shipped
    zone_source/<zone>.zone          the original asset list
    sound/                           sound assets where extractable

That shared layout is why this file is engine-agnostic and the per-game modules
are thin. What differs between games is not the container, it is the *meaning*
of the contents -- which builtins exist, which entity classes exist, how
materials are named -- and that lives in the per-game plugins.

Ingestion order matters: materials are read before images, because a texture's
semantic (and therefore its colour space and target format) is only knowable
from the material slot that binds it.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable

from codport.codir.asset import CodirPackage, SourceInfo
from codport.codir.common import Bounds, Vec3
from codport.codir.entity import CodirEntityList, parse_mapents
from codport.codir.image import CodirImage, ColorSpace, PixelFormat
from codport.codir.material import (
    CodirMaterial,
    RenderState,
    Semantic,
    TextureBinding,
    classify_blend,
    classify_surface,
    normalise_semantic,
)
from codport.codir.model import CodirModel, CollisionInfo, Lod, ModelType, SurfaceInfo
from codport.codir.script import CodirScript, ScriptKind, classify_script
from codport.codir.world import (
    CodirWorld,
    SourceWorld,
    WorldSurfaceStats,
    lighting_from_worldspawn,
)
from codport.core.errors import Category, FindingLog, Severity
from codport.core.interfaces import Result
from codport.formats.dds import read_dds_header
from codport.formats.glb import read_glb_stats
from codport.formats.iwi import read_iwi_header
from codport.formats.worldpkg import WorldPackage, WorldPackageError
from codport.gsc.model_refs import model_references
from codport.plugins.base import PluginCapabilities, SourcePlugin

#: Script suffixes worth ingesting as scripts rather than opaque rawfiles.
SCRIPT_SUFFIXES: frozenset[str] = frozenset({".gsc", ".csc", ".gsh", ".atr"})

#: Directories inside a dump that hold scripts.
SCRIPT_DIRS: tuple[str, ...] = (
    "maps", "animscripts", "clientscripts", "character", "aitype",
    "codescripts", "common_scripts", "vehicles", "weapons",
    # Character scripts pick heads and hats from these (`xmodelalias\c_zom_head_alias::main()`).
    # Left out, the lists were never ported and the models they name never converted.
    "xmodelalias",
    # Player character types (`mptype\player_t5_zm_coast::precache()` precaches a map's four
    # characters). Left out, the call was removed as unresolvable and the bodies never precached.
    "mptype",
)


#: Source shaders whose texture slots the dump names only by hash, and what each slot is.
#: Black Ops' `mc_sw4_3d_dual_auto_blend` (zombie_coast: 19 materials -- icebergs, ice rocks,
#: containers, the debris lifeboats) is a two-layer blend: the prop's own colour, normal and
#: specular, and a snow layer blended in by surface direction. Every one of the 19 binds its own
#: `_c` / `_n` / `_s` (or `_q`) at these three hashes, and the snow layer (`snow_cliff_4_*`), gloss
#: maps and a placeholder named `sw4` at the other six. Black Ops II's lit model shaders have one
#: layer, so only the prop's own three bind; left to the dump's semantic byte, the snow layer's alpha
#: map won the colour slot and the lifeboats drew white (v50, 2026-09-25).
SOURCE_SLOT_LAYOUTS: dict[str, dict[int, Semantic]] = {
    "mc_sw4_3d_dual_auto_blend": {
        3226888903: Semantic.COLOR,
        1403580186: Semantic.NORMAL,
        2692073830: Semantic.SPECULAR,
    },
}


@dataclass
class _DumpLayout:
    """Where things are in an OAT dump. Resolved once, tolerantly."""

    root: Path

    @property
    def xmodel(self) -> Path:
        return self.root / "xmodel"

    @property
    def model_export(self) -> Path:
        return self.root / "model_export"

    @property
    def materials(self) -> Path:
        return self.root / "materials"

    @property
    def images(self) -> Path:
        return self.root / "images"

    @property
    def maps(self) -> Path:
        return self.root / "maps"

    @property
    def zone_source(self) -> Path:
        return self.root / "zone_source"

    def ents_files(self) -> list[Path]:
        """
        Find the entity list anywhere under maps/.

        Must be recursive. Zombies maps dump it flat as
        `maps/<name>.d3dbsp.ents`, but multiplayer maps nest it under the game
        mode -- `maps/mp/<name>.d3dbsp.ents`. A non-recursive glob finds the
        first and silently misses the second, which costs the entire gameplay
        layer of every MP port.
        """
        if not self.maps.is_dir():
            return []
        return sorted(set(self.maps.rglob("*.ents")))

    def script_files(self) -> list[Path]:
        out: list[Path] = []
        for sub in SCRIPT_DIRS:
            d = self.root / sub
            if d.is_dir():
                out += [p for p in sorted(d.rglob("*")) if p.suffix.lower() in SCRIPT_SUFFIXES]
        return out


class OatSourcePlugin(SourcePlugin):
    """
    Shared implementation for every engine OpenAssetTools can read.

    Subclasses set `engine`/`label` and supply the game-specific API and entity
    maps. They should not need to override `extract` or `ingest`.
    """

    #: Asset types a map port needs. Kept as documentation rather than as a
    #: filter: extraction deliberately dumps everything, because narrowing it has
    #: cost this project a silently incomplete port more than once -- scripts,
    #: sound banks, techsets and the world assets are all load-bearing, and a type
    #: left out of a list like this does not fail, it just goes missing.
    WORLD_CRITICAL_ASSETS: tuple[str, ...] = (
        "gfxworld", "clipmap", "comworld", "mapents",
        "xmodel", "material", "image", "rawfile", "fx",
    )

    def capabilities(self) -> PluginCapabilities:
        return PluginCapabilities(
            fastfiles="full",
            models="full",
            materials="full",
            images="full",
            entities="full",
            scripts="full",
            world="partial",
            collision="partial",
            lighting="partial",
            fx="metadata",
            sounds="metadata",
            animations="metadata",
            notes=[
                "World geometry IS decoded when the world-capable Unlinker is "
                "present: GfxWorld, clipMap_t and ComWorld are dumped, giving the "
                "map's real surfaces, vertex and index buffers, collision brushes, "
                "light grid, lightmap references and primary lights. Without that "
                "build only the entity list, the worldspawn lighting keys and the "
                "static-model placements are recovered. Either way this is what was "
                "read from the source -- how much of it survives into Black Ops II "
                "is a separate question the conversion report answers.",
                "FX and sound definitions are tracked as dependencies by name. "
                "Their binary payloads are not decoded, so they are reported as "
                "unconverted rather than approximated from nothing.",
            ],
        )

    # ---- extraction ------------------------------------------------------

    def extract(self, source: Path, destination: Path, context: Any) -> Result[Path]:
        findings = FindingLog()
        tc = context.toolchain
        source = Path(source)
        destination = Path(destination)

        if source.is_dir():
            # Already an extracted dump: adopt it in place rather than
            # re-extracting, and never write into the user's folder.
            layout = _DumpLayout(source)
            if layout.xmodel.is_dir() or layout.materials.is_dir():
                findings.emit(
                    "EXTRACT_ADOPTED_DUMP",
                    Category.EXTRACTION,
                    Severity.INFO,
                    f"using the existing asset dump at {source}",
                )
                return Result(value=source, findings=findings)

        if not tc.unlinker.available:
            findings.emit(
                "EXTRACT_NO_UNLINKER",
                Category.TOOLCHAIN,
                Severity.FATAL,
                "OpenAssetTools Unlinker is required to read fastfiles",
                suggested_fix="Set its path in Settings, or point codport at an "
                              "already-extracted asset dump instead.",
            )
            return Result(value=None, findings=findings, confidence=0.0)

        from codport.detect.source_files import source_fastfiles

        fastfiles = [source] if source.is_file() else source_fastfiles(source)
        if not fastfiles:
            findings.emit(
                "EXTRACT_NO_FASTFILES",
                Category.EXTRACTION,
                Severity.FATAL,
                f"no fastfiles found at {source}",
            )
            return Result(value=None, findings=findings, confidence=0.0)

        destination.mkdir(parents=True, exist_ok=True)

        # Search paths let the linker resolve assets that live in sibling zones
        # and in the game's IWD archives. Without them, images in particular
        # come back as headers with no data.
        search_paths = self._search_paths(fastfiles[0], context)

        # Prefer the world-capable build: it is the only Unlinker that dumps the
        # source map's GfxWorld, clipMap_t and ComWorld, and without those a port
        # has no real geometry, collision or baked lighting to carry across. It is
        # a superset, so this costs nothing when it is present and degrades
        # cleanly to the stock build when it is not.
        source_unlinker = self._source_unlinker(tc)
        if source_unlinker is None:
            findings.emit(
                "EXTRACT_NO_UNLINKER",
                Category.TOOLCHAIN,
                Severity.FATAL,
                f"no Unlinker that reads {self.label} fastfiles was found",
                suggested_fix="Use the build vendored in tools/oat-t4 for World at War.",
            )
            return Result(value=None, findings=findings, confidence=0.0)
        if source_unlinker is not tc.t4_unlinker and not tc.world_unlinker.available:
            findings.emit(
                "EXTRACT_NO_WORLD_DUMPER",
                Category.TOOLCHAIN,
                Severity.WARNING,
                "the world-capable Unlinker was not found, so the source map's own "
                "geometry, collision and lighting cannot be extracted",
                likely_cause="No public OpenAssetTools release contains a GfxWorld or "
                             "clipMap_t dumper.",
                suggested_fix="Use the build vendored in tools/oat-world, or set its "
                              "path in Settings.",
            )

        ok_count = 0
        for i, ff in enumerate(fastfiles, 1):
            context.progress.stage("Extract", f"{ff.name} ({i}/{len(fastfiles)})")
            argv: list[Any] = [
                source_unlinker.require(),
                "-o", destination,
                "--model-format", "GLB",
                "--image-format", "DDS",
            ]
            if search_paths:
                argv += ["--search-path", ";".join(str(p) for p in search_paths)]
            argv.append(ff)

            proc = tc.runner.run(argv, timeout=3600, label=f"unlink_{ff.stem}")
            if proc.ok:
                ok_count += 1
            else:
                findings.emit(
                    "EXTRACT_UNLINK_FAILED",
                    Category.EXTRACTION,
                    Severity.ERROR if len(fastfiles) > 1 else Severity.FATAL,
                    f"Unlinker failed on {ff.name}",
                    source_asset=ff.name,
                    likely_cause="The fastfile may be a version OAT does not support, "
                                 "or it may be encrypted or corrupt.",
                    suggested_fix="Check logs/ for the tool output.",
                    detail={"exit_code": proc.returncode, "tail": proc.tail(8)},
                )

        if ok_count == 0:
            return Result(value=None, findings=findings, confidence=0.0)

        # OAT nests output under ?game?/?zone? when the -o path has placeholders;
        # with an explicit path it writes directly, but be tolerant either way.
        actual = self._resolve_dump_root(destination)

        self._harvest_references(actual, context, findings)

        findings.emit(
            "EXTRACT_DONE",
            Category.EXTRACTION,
            Severity.INFO,
            f"extracted {ok_count} of {len(fastfiles)} fastfiles to {actual}",
        )
        return Result(value=actual, findings=findings, confidence=1.0)

    # ---- satellite zones -------------------------------------------------

    def _harvest_references(
        self, dump_root: Path, context: Any, findings: FindingLog
    ) -> None:
        """
        Recover assets the map references but does not contain.

        A map fastfile does not carry every asset it uses. Shared textures,
        materials and models live in the game's `common` zones and appear in
        the map's asset list as *references* -- the dumped `.zone` writes those
        with a double comma:

            image,crossbow_n            contained, already on disk
            image,,char_ger_head1_n     referenced, lives in another fastfile

        Without this step those assets are simply absent, which cascades: the
        material that binds the texture loses the binding, and every model
        using that material is dropped. On Der Riese that was 66 textures and
        it cost most of the map's geometry.

        Loading the sibling zone is not enough -- `--load` resolves references
        for the linker but does not dump them. They have to be extracted from
        the zone that actually contains them.
        """
        wanted = self._referenced_assets(dump_root)
        if not wanted:
            return

        total = sum(len(v) for v in wanted.values())
        zones = self._satellite_zones(context)
        if not zones:
            findings.emit(
                "EXTRACT_NO_SATELLITES",
                Category.EXTRACTION,
                Severity.WARNING,
                f"{total} assets are referenced from other fastfiles but the source "
                "game's install was not found, so they cannot be recovered",
                likely_cause="Shared assets live in the game's common zones.",
                suggested_fix="Set the source game's install path in Settings and "
                              "re-extract.",
            )
            return

        context.progress.stage("Extract", f"recovering {total} referenced assets")
        recovered = 0

        for zone in zones:
            outstanding = {k: v - self._present(dump_root, k) for k, v in wanted.items()}
            outstanding = {k: v for k, v in outstanding.items() if v}
            if not outstanding:
                break

            contained = self._zone_contents(zone, context)
            needed_types = [
                kind for kind, names in outstanding.items() if names & contained
            ]
            if not needed_types:
                continue

            context.progress.progress(recovered, total, f"from {zone.name}")
            proc = context.toolchain.runner.run(
                [
                    self._source_unlinker(context.toolchain).require(),
                    "-o", dump_root,
                    "--model-format", "GLB",
                    "--image-format", "DDS",
                    "--include-assets", ",".join(needed_types),
                    zone,
                ],
                timeout=1800,
                label=f"harvest_{zone.stem}",
            )
            if proc.ok:
                recovered += 1

        still_missing = {
            kind: sorted(names - self._present(dump_root, kind))
            for kind, names in wanted.items()
        }
        outstanding_count = sum(len(v) for v in still_missing.values())

        findings.emit(
            "EXTRACT_HARVESTED",
            Category.EXTRACTION,
            Severity.INFO if outstanding_count == 0 else Severity.NOTE,
            f"recovered referenced assets from {recovered} sibling fastfile(s); "
            f"{total - outstanding_count} of {total} resolved",
            detail={
                "recovered_from_zones": recovered,
                "still_missing": {k: v[:30] for k, v in still_missing.items() if v},
            },
        )

    def _referenced_assets(self, dump_root: Path) -> dict[str, set[str]]:
        """
        Read the dumped zone listing for double-comma (referenced) entries.

        Returns asset type -> names, restricted to the types worth chasing.
        """
        wanted: dict[str, set[str]] = {}
        zone_source = dump_root / "zone_source"
        if not zone_source.is_dir():
            return wanted

        chase = {"image", "material", "xmodel"}

        for zone_file in zone_source.glob("*.zone"):
            for raw in zone_file.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw.strip()
                if ",," not in line or line.startswith("//"):
                    continue
                kind, _, name = line.partition(",,")
                kind = kind.strip()
                name = name.split("//")[0].strip()
                # Engine-generated assets have no file anywhere; skip them.
                if not name or name.startswith("$") or name.startswith("*"):
                    continue
                if kind in chase:
                    wanted.setdefault(kind, set()).add(name)
        return wanted

    def _present(self, dump_root: Path, kind: str) -> set[str]:
        """Names of assets of this type already on disk."""
        layout = _DumpLayout(dump_root)
        if kind == "image":
            folder = layout.images
            return {p.stem for p in folder.iterdir()} if folder.is_dir() else set()
        if kind == "material":
            folder = layout.materials
            if not folder.is_dir():
                return set()
            return {
                p.relative_to(folder).with_suffix("").as_posix()
                for p in folder.rglob("*.json")
            }
        if kind == "xmodel":
            folder = layout.xmodel
            return {p.stem for p in folder.rglob("*.json")} if folder.is_dir() else set()
        return set()

    def _satellite_zones(self, context: Any) -> list[Path]:
        """
        The source game's shared fastfiles, most likely to help first.

        Deliberately a short ordered list rather than every zone: dumping a
        whole game would take far longer than the map itself for almost no
        additional coverage.
        """
        game = context.toolchain.games.get(self.engine)
        if game is None:
            return []

        patterns = ("common*.ff", "patch*.ff", "code_post_gfx*.ff")
        found: list[Path] = []
        for directory in game.zone_dirs:
            for pattern in patterns:
                found.extend(sorted(directory.rglob(pattern)))

        # Prefer the bigger shared zones; they carry the most.
        unique: dict[str, Path] = {}
        for path in found:
            unique.setdefault(path.name, path)
        ordered = sorted(unique.values(), key=lambda p: -p.stat().st_size)
        return ordered[:8]

    def _zone_contents(self, zone: Path, context: Any) -> set[str]:
        """Asset names a fastfile *contains*, cached per run."""
        cache: dict[str, set[str]] = context.scratch.setdefault("zone_contents", {})
        key = str(zone)
        if key in cache:
            return cache[key]

        proc = context.toolchain.runner.run(
            [self._list_unlinker(context.toolchain).require(), "--list", zone],
            timeout=900,
            label=f"list_{zone.stem}",
        )
        names: set[str] = set()
        if proc.ok:
            for raw in proc.lines():
                line = raw.strip()
                if "," not in line:
                    continue
                parts = [p.strip() for p in line.split(",")]
                # Three fields with an empty middle one is a reference, not a
                # containment, and dumping this zone would not produce it.
                if len(parts) >= 3 and not parts[1]:
                    continue
                if len(parts) >= 2 and parts[0].isalpha() and parts[-1]:
                    names.add(parts[-1])
        cache[key] = names
        return names

    def _source_unlinker(self, tc: Any) -> Any:
        """The Unlinker that reads this game's fastfiles (the world-capable build when there is one)."""
        return tc.source_unlinker()

    def _list_unlinker(self, tc: Any) -> Any:
        """The Unlinker that lists a zone's contents (the stock build reads every zone T5 and T6 have)."""
        return tc.unlinker

    def _search_paths(self, fastfile: Path, context: Any) -> list[Path]:
        """Sibling zone folders plus the game's main/ archive folder."""
        paths: list[Path] = []
        game = context.toolchain.games.get(self.engine)
        if game:
            paths += [d for d in game.zone_dirs if d.is_dir()]
            for folder in ("main", "sound", "sounds", "zone/all", "zone/english"):
                candidate = game.root / folder
                if candidate.is_dir() and candidate not in paths:
                    paths.append(candidate)
        parent = fastfile.parent if fastfile.is_file() else fastfile
        if parent.is_dir() and parent not in paths:
            paths.append(parent)
        return paths

    def _resolve_dump_root(self, destination: Path) -> Path:
        """Find the directory that actually holds the dump."""
        layout = _DumpLayout(destination)
        if layout.xmodel.is_dir() or layout.materials.is_dir() or layout.maps.is_dir():
            return destination
        # Look one or two levels down for the real root.
        for candidate in sorted(destination.rglob("*")):
            if not candidate.is_dir():
                continue
            l = _DumpLayout(candidate)
            if l.xmodel.is_dir() or l.materials.is_dir():
                return candidate
        return destination

    # ---- ingestion -------------------------------------------------------

    def ingest(self, extracted: Path, context: Any) -> Result[CodirPackage]:
        findings = FindingLog()
        layout = _DumpLayout(Path(extracted))
        pkg = CodirPackage()

        pkg.source = SourceInfo(
            engine=self.engine,
            game_label=self.label,
            confidence=1.0,
            map_name=context.config.source_map,
            map_type=context.config.source_map_type,
        )

        context.progress.stage("Normalise", "reading the original asset list")
        self._ingest_zone_listing(layout, pkg)

        context.progress.stage("Normalise", "materials")
        # World at War's technique sets in Black Ops' slots, for the shader port (codport.shaders.t4_techsets).
        # A Black Ops dump has no `"game": "t4"` set, so this touches nothing there.
        from codport.shaders.t4_techsets import renumber_folder

        renumber_folder(layout.root / "techniquesets")
        self._synthesize_layer_materials(layout, findings)
        semantic_by_image = self._ingest_materials(layout, pkg, findings, context)

        context.progress.stage("Normalise", "textures")
        self._ingest_images(layout, pkg, semantic_by_image, findings, context)

        context.progress.stage("Normalise", "models")
        self._ingest_models(layout, pkg, findings, context)

        context.progress.stage("Normalise", "entities and lighting")
        self._ingest_entities(layout, pkg, findings, context)

        context.progress.stage("Normalise", "scripts")
        self._ingest_scripts(layout, pkg, findings, context)

        context.progress.stage("Normalise", "effects")
        if str(self.engine).lower() == "t4":
            # World at War's effects come out as w2bfx JSON; packed into the fxpkg form Black Ops' dumper
            # writes (codport.convert.t4_fx) they take the same path. A Black Ops dump never takes this branch.
            from codport.convert.t4_fx import convert_folder

            fx = convert_folder(layout.root)
            if fx.packages:
                findings.emit('FX_T4_PACKAGED', Category.FX, Severity.INFO,
                              f"{len(fx.packages)} World at War effects packaged for Black Ops II"
                              + (f" ({fx.spark_clouds} spark-cloud elements drawn as clouds)" if fx.spark_clouds else ""))
            for name in fx.skipped:
                findings.emit('FX_T4_UNREADABLE', Category.FX, Severity.WARNING, f"World at War effect {name} could not be read")
        self._ingest_fx_packages(layout, pkg, findings, context)

        if str(self.engine).lower() == "t4":
            # World at War has no SndBank: its aliases become the alias table the Black Ops path builds
            # banks from (codport.convert.t4_sound). A Black Ops dump never takes this branch.
            from codport.convert.t4_sound import write_alias_tables

            tables = write_alias_tables(layout.root, f"{context.config.source_map or 'map'}.all")
            from codport.validate.t6_alias_table import check_alias_table

            for table in sorted((layout.root / "soundbank").glob("*.aliases.csv")):
                bad = check_alias_table(table)
                if bad:
                    findings.emit('SND_T4_ALIAS_CELLS_INVALID', Category.SOUND, Severity.ERROR,
                                  f"{len(bad)} cells of {table.name} are outside what Black Ops II's loader reads; "
                                  "the whole bank would fail to load", detail={"cells": bad[:50]})
            if tables.rows:
                findings.emit('SND_T4_ALIASES', Category.SOUND, Severity.INFO,
                              f"{tables.rows} World at War sound aliases written as a Black Ops II alias table "
                              f"({', '.join(f'{k} {v}' for k, v in sorted(tables.storage.items()))})")

        from codport.plugins.audio import ingest_audio
        ingest_audio(layout.root, pkg, findings)

        # Exporter interchange accepted by the native-world backend.
        mesh_path = layout.root / 'world_mesh.json'
        if mesh_path.is_file() and pkg.world is not None:
            from codport.formats.worldmesh import read_world_mesh
            try:
                mesh = read_world_mesh(mesh_path)
                pkg.world.extras['world_mesh'] = mesh
                pkg.world.readable = True
            except (ValueError, OSError) as exc:
                findings.emit('WORLD_MESH_INVALID', Category.WORLD, Severity.ERROR, str(exc))

        self._note_unconverted(pkg, findings)

        counts = pkg.counts()
        findings.emit(
            "INGEST_DONE",
            Category.EXTRACTION,
            Severity.INFO,
            "normalised " + ", ".join(f"{v} {k}" for k, v in counts.items() if v),
            detail=counts,
        )
        return Result(value=pkg, findings=findings, confidence=1.0)

    # ---- individual stages ----------------------------------------------

    def _ingest_fx_packages(
        self, layout: _DumpLayout, pkg: CodirPackage, findings: FindingLog, context: Any
    ) -> None:
        """
        Read the effects the dumper recovered from the source fastfile.

        These are kept on the context rather than folded into CODIR: an effect
        crosses over as a verbatim copy of its element array, so there is
        nothing to normalise and re-describing it in CODIR's lossy emitter
        model would only lose fidelity. The conversion stage matches these
        against the paths the map's scripts actually load.
        """
        from codport.formats.fxpkg import discover

        packages = discover(layout.root)
        context.scratch["fx_packages"] = packages
        if not packages:
            return

        elements = sum(p.elem_count for p in packages.values())
        findings.emit(
            "FX_PACKAGES_READ",
            Category.FX,
            Severity.INFO,
            f"recovered {len(packages)} effects ({elements} emitters) from the source",
            detail={
                "materials": len({m for p in packages.values() for m in p.materials()}),
                "models": len({m for p in packages.values() for m in p.models()}),
                "child_effects": len(
                    {c for p in packages.values() for c in p.child_effects()}
                ),
            },
        )

    def _ingest_zone_listing(self, layout: _DumpLayout, pkg: CodirPackage) -> None:
        """
        Record what the source zone contained.

        This is the denominator for the differential report: comparing what the
        source zone held against what we managed to convert is the only honest
        way to state coverage.
        """
        if not layout.zone_source.is_dir():
            return
        for zone in layout.zone_source.glob("*.zone"):
            for line in zone.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("//") or line.startswith(">"):
                    continue
                kind = line.split(",", 1)[0].strip()
                if kind:
                    pkg.inventory[kind] = pkg.inventory.get(kind, 0) + 1

    def _synthesize_layer_materials(self, layout: _DumpLayout, findings: FindingLog) -> None:
        """
        Standalone materials for the layers of Black Ops' layered world materials that exist only
        inside them (codport.convert.world_layers), so each layer can be drawn on its own.
        """
        if not layout.materials.is_dir():
            return
        from codport.convert.world_layers import synthesize_layer_materials
        from codport.formats.worldpkg import WorldPackage, WorldPackageError

        try:
            packages = WorldPackage.discover(layout.root)
        except WorldPackageError:
            return
        names = [name for p in packages if p.source_game.lower() in ("t4", "t5") for name in p.materials]
        written = synthesize_layer_materials(layout.materials, names) if names else []
        if written:
            findings.emit(
                "MAT_LAYER_SYNTHESIZED", Category.MATERIAL, Severity.INFO,
                f"{len(written)} world blend layers exist only inside Black Ops' layered materials; "
                "each was given a standalone material from its own textures so it can be drawn",
                detail={"materials": written},
            )

    def _ingest_materials(
        self,
        layout: _DumpLayout,
        pkg: CodirPackage,
        findings: FindingLog,
        context: Any,
    ) -> dict[str, Semantic]:
        """Read materials and learn each image's role from the slot binding it."""
        semantic_by_image: dict[str, Semantic] = {}
        if not layout.materials.is_dir():
            return semantic_by_image

        files = sorted(layout.materials.rglob("*.json"))
        for i, path in enumerate(files):
            if i % 200 == 0:
                context.progress.progress(i, len(files), "materials")
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                findings.emit(
                    "MAT_UNREADABLE",
                    Category.MATERIAL,
                    Severity.WARNING,
                    f"could not read material {path.name}",
                    source_asset=path.stem,
                    detail={"error": str(exc)},
                )
                continue

            if data.get("_type") != "material":
                continue

            # A material's asset name includes its folder: the file
            # materials/mc/foo.json is the asset "mc/foo", and that is the name
            # meshes reference. Using the bare stem would break every lookup
            # from a model to its materials.
            asset_name = path.relative_to(layout.materials).with_suffix("").as_posix()

            mat = CodirMaterial(
                name=asset_name,
                source_game=self.engine,
                source_path=str(path),
            )
            mat.source_techset = data.get("techniqueSet", "")
            mat.constants = {
                c.get("name") or c.get("nameFragment", f"c{j}"): c.get("literal", [])
                for j, c in enumerate(data.get("constants") or [])
            }
            mat.game_flags = [str(f) for f in (data.get("gameFlags") or [])]

            atlas = data.get("textureAtlas") or {}
            mat.atlas_rows = int(atlas.get("rows", 1) or 1)
            mat.atlas_columns = int(atlas.get("columns", 1) or 1)

            slot_layout = SOURCE_SLOT_LAYOUTS.get(mat.source_techset.lower())
            for tex in data.get("textures") or []:
                image = tex.get("image", "")
                semantic = normalise_semantic(tex.get("semantic") or tex.get("name"))
                if semantic is Semantic.UNKNOWN and tex.get("name"):
                    # A sampler type that says nothing of the image: Black Ops types every 2D (HUD)
                    # material's texture `2D`. The slot still says what it is (`colorMap`); read as
                    # unknown, the binding was skipped and zombie_coast v71's reticles and HUD icons
                    # drew as white squares on `$white`.
                    semantic = normalise_semantic(tex.get("name"))
                slot_name = tex.get("name", "")
                if slot_layout is not None and tex.get("nameHash") is not None:
                    # A shader whose slots are known only by hash: bind by the slot, not by the
                    # dump's semantic byte (see SOURCE_SLOT_LAYOUTS).
                    semantic = slot_layout.get(int(tex["nameHash"]), Semantic.UNKNOWN)
                    slot_name = slot_name or f"#{int(tex['nameHash'])}"
                sampler = tex.get("samplerState") or {}
                mat.textures.append(
                    TextureBinding(
                        semantic=semantic,
                        image=image,
                        slot_name=slot_name,
                        clamp_u=bool(sampler.get("clampU")),
                        clamp_v=bool(sampler.get("clampV")),
                        filter=sampler.get("filter", "aniso2x"),
                        mip_map=sampler.get("mipMap", "linear"),
                    )
                )
                if image:
                    mat.ref("image", image)
                    # First binding wins: a texture used as both colour and
                    # mask is far more likely to be a colour map.
                    semantic_by_image.setdefault(image, semantic)

            mat.state = self._render_state(data)
            mat.surface_class = classify_surface(mat.name, mat.source_techset, mat.state)
            if mat.source_techset:
                mat.ref("techset", mat.source_techset)

            pkg.materials[mat.name] = mat

        return semantic_by_image

    def _render_state(self, data: dict) -> RenderState:
        """
        Derive render state from the material's stateBits block.

        `stateBits[0]` is the state used by the primary technique. This is real
        render state read off the asset, not an inference from its name, which
        is what makes blend-mode classification trustworthy.
        """
        bits = data.get("stateBits") or []
        first = bits[0] if bits else {}
        return RenderState(
            blend=classify_blend(
                first.get("srcBlendRgb", "one"),
                first.get("dstBlendRgb", "zero"),
                first.get("blendOpRgb", "disabled"),
                first.get("alphaTest", "disabled"),
            ),
            alpha_test=first.get("alphaTest", "disabled"),
            two_sided=first.get("cullFace", "back") == "none",
            depth_write=bool(first.get("depthWrite", True)),
            depth_test=first.get("depthTest", "less_equal"),
            polygon_offset=first.get("polygonOffset", "offset0"),
            sort_key=int(data.get("sortKey", 0) or 0),
            camera_region=data.get("cameraRegion", "lit"),
            blend_src=str(first.get("srcBlendRgb", "") or ""),
            blend_dst=str(first.get("dstBlendRgb", "") or ""),
            blend_op=str(first.get("blendOpRgb", "") or ""),
        )

    def _ingest_images(
        self,
        layout: _DumpLayout,
        pkg: CodirPackage,
        semantic_by_image: dict[str, Semantic],
        findings: FindingLog,
        context: Any,
    ) -> None:
        if not layout.images.is_dir():
            # Images may legitimately be absent: OAT writes image headers from
            # the fastfile and the pixel data often lives in the game's IWDs.
            if semantic_by_image:
                findings.emit(
                    "IMG_NO_PIXEL_DATA",
                    Category.IMAGE,
                    Severity.WARNING,
                    f"{len(semantic_by_image)} textures are referenced but no image "
                    "files were extracted",
                    likely_cause=(
                        "The fastfile holds image headers only; the pixel data lives "
                        "in the game's IWD archives or .ipak files."
                    ),
                    suggested_fix=(
                        "Confirm the game install path is set so Unlinker can search "
                        "main/*.iwd, then re-extract."
                    ),
                )
            return

        files = [p for p in sorted(layout.images.iterdir()) if p.is_file()]
        for i, path in enumerate(files):
            if i % 200 == 0:
                context.progress.progress(i, len(files), "textures")

            suffix = path.suffix.lower()
            name = path.stem
            semantic = semantic_by_image.get(name, Semantic.UNKNOWN)

            img = CodirImage(
                name=name,
                source_game=self.engine,
                source_path=str(path),
                file_path=str(path),
                semantic=semantic,
                byte_size=path.stat().st_size,
            )

            if suffix == ".dds":
                info = read_dds_header(path)
                img.width, img.height = info.width, info.height
                img.mip_levels = info.mip_levels
                img.format = info.format
                img.has_alpha = info.has_alpha
                img.is_cubemap = info.is_cubemap
                if not info.valid:
                    findings.emit(
                        "IMG_BAD_HEADER", Category.IMAGE, Severity.WARNING,
                        f"could not read the header of {path.name}",
                        source_asset=name, detail={"error": info.error},
                    )
            elif suffix == ".iwi":
                info = read_iwi_header(path)
                img.width, img.height = info.width, info.height
                img.mip_levels = info.mip_levels
                img.format = info.format
                img.depth = info.depth
                img.extras["iwi_version"] = info.version
                img.extras["iwi_engine"] = info.engine
            else:
                # PNG/TGA and friends: dimensions come from Pillow, lazily.
                self._pillow_dimensions(img, path)

            # Linear data must not travel as sRGB. Setting this from the
            # semantic is the single most effective guard against a port that
            # looks subtly wrong on every surface.
            img.color_space = (
                ColorSpace.LINEAR if semantic.is_linear else ColorSpace.SRGB
            )
            pkg.images[name] = img

    def _pillow_dimensions(self, img: CodirImage, path: Path) -> None:
        try:
            from PIL import Image

            with Image.open(path) as handle:
                img.width, img.height = handle.size
                img.has_alpha = handle.mode in ("RGBA", "LA", "PA")
            img.format = PixelFormat.RGBA8 if img.has_alpha else PixelFormat.RGB8
        except Exception:
            img.format = PixelFormat.UNKNOWN

    def _ingest_models(
        self,
        layout: _DumpLayout,
        pkg: CodirPackage,
        findings: FindingLog,
        context: Any,
    ) -> None:
        if not layout.xmodel.is_dir():
            return

        files = sorted(layout.xmodel.rglob("*.json"))
        for i, path in enumerate(files):
            if i % 100 == 0:
                context.progress.progress(i, len(files), "models")

            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                findings.emit(
                    "MDL_UNREADABLE", Category.MODEL, Severity.WARNING,
                    f"could not read xmodel {path.name}",
                    source_asset=path.stem, detail={"error": str(exc)},
                )
                continue

            if data.get("_type") != "xmodel":
                continue

            model = CodirModel(
                name=path.stem,
                source_game=self.engine,
                source_path=str(path),
                flags=int(data.get("flags", 0) or 0),
            )
            raw_type = str(data.get("type", "rigid")).lower()
            try:
                model.model_type = ModelType(raw_type)
            except ValueError:
                model.model_type = ModelType.RIGID
                model.notes.append(f"unrecognised model type {raw_type!r}, treated as rigid")

            model.collision = CollisionInfo(
                coll_lod=int(data.get("collLod", -1) if data.get("collLod") is not None else -1),
                physics_preset=data.get("physPreset", "") or "",
            )
            if lo := data.get("lightingOriginOffset"):
                from codport.codir.common import Vec3

                model.lighting_origin_offset = Vec3(
                    float(lo.get("x", 0)), float(lo.get("y", 0)), float(lo.get("z", 0))
                )
            model.lighting_origin_range = float(data.get("lightingOriginRange", 0.0) or 0.0)

            self._ingest_lods(model, data, layout, findings)
            pkg.models[model.name] = model

    def _ingest_lods(
        self, model: CodirModel, data: dict, layout: _DumpLayout, findings: FindingLog
    ) -> None:
        """
        Attach each LOD's mesh and read its geometry statistics.

        Statistics come from the GLB accessor table, so this costs one JSON
        parse per mesh no matter how large the mesh is.
        """
        bounds = Bounds()
        seen = False

        for level, entry in enumerate((data.get("lods") or [])):
            rel = entry.get("file", "")
            mesh_path = (layout.root / rel) if rel else None

            lod = Lod(
                level=level,
                distance=float(entry.get("distance", 0.0) or 0.0),
                mesh_path=str(mesh_path) if mesh_path else "",
            )

            if mesh_path and mesh_path.is_file():
                stats = read_glb_stats(mesh_path)
                if stats.valid:
                    for prim in stats.primitives:
                        lod.surfaces.append(
                            SurfaceInfo(
                                index=prim.index,
                                material=prim.material,
                                vertex_count=prim.vertex_count,
                                vertex_buffer=prim.position_accessor,
                                face_count=prim.face_count,
                                has_normals=prim.has_normals,
                                has_tangents=prim.has_tangents,
                                has_uvs=prim.has_uvs,
                                has_colors=prim.has_colors,
                                has_weights=prim.has_joints,
                            )
                        )
                    lod.bounds = stats.bounds
                    if stats.is_skinned:
                        model.skeleton.bones = []  # bone list is not in the GLB header
                        model.skeleton.root_name = (
                            stats.node_names[0] if stats.node_names else model.name
                        )
                        # The source's own classification wins. A Black Ops "rigid"
                        # model routinely carries tag bones -- tag_origin, wheel tags
                        # -- for attachments without deforming, so the presence of a
                        # skin says nothing about whether it animates. Re-classifying
                        # those as animated made 96% of a map's props the wrong type.
                    if not seen:
                        bounds = Bounds(stats.bounds.mins, stats.bounds.maxs)
                        seen = True
                    else:
                        bounds.expand(stats.bounds.mins)
                        bounds.expand(stats.bounds.maxs)
                else:
                    findings.emit(
                        "MDL_MESH_UNREADABLE", Category.MODEL, Severity.WARNING,
                        f"LOD{level} mesh of {model.name} could not be read",
                        source_asset=model.name, detail={"error": stats.error},
                    )
            elif rel:
                findings.emit(
                    "MDL_MESH_MISSING", Category.MODEL, Severity.WARNING,
                    f"LOD{level} mesh file of {model.name} is missing",
                    source_asset=model.name,
                    likely_cause="Extraction did not write this LOD.",
                    detail={"expected": str(mesh_path)},
                )

            model.lods.append(lod)

        model.bounds = bounds
        for material in model.materials():
            model.ref("material", material)

    def _ingest_entities(
        self,
        layout: _DumpLayout,
        pkg: CodirPackage,
        findings: FindingLog,
        context: Any,
    ) -> None:
        ents_files = layout.ents_files()
        if not ents_files:
            findings.emit(
                "ENT_NO_MAPENTS", Category.ENTITY, Severity.ERROR,
                "no entity list was extracted",
                likely_cause="The zone did not contain a mapents asset, or extraction "
                             "excluded it.",
                suggested_fix="Confirm the source is a map fastfile rather than a "
                              "shared/common one.",
            )
            return

        path = ents_files[0]
        text = path.read_text(encoding="utf-8", errors="replace")
        entities = parse_mapents(text)

        pkg.entities = CodirEntityList(
            name=path.name.removesuffix(".d3dbsp.ents").removesuffix(".ents"),
            source_game=self.engine,
            source_path=str(path),
            entities=entities,
        )

        map_name = pkg.entities.name
        world = CodirWorld(
            name=map_name,
            map_name=map_name,
            source_game=self.engine,
            source_path=str(path),
            readable=False,
        )

        ws = pkg.entities.worldspawn()
        if ws is not None:
            world.lighting = lighting_from_worldspawn(ws.keys)
            world.extras["worldspawn"] = dict(ws.keys)

            # The sky is a model named in a worldspawn key, not referenced the way
            # an entity references one, so nothing else pulls it into the dependency
            # closure. Without it the compiled world points its sky at a model that
            # is not in the zone and the sky renders black.
            skybox = (ws.keys.get("skyboxmodel") or "").strip()
            if skybox:
                world.extras["world_skybox_model"] = skybox
                findings.emit(
                    "WORLD_SKYBOX_MODEL", Category.WORLD, Severity.INFO,
                    f"worldspawn names {skybox!r} as the skybox model",
                )
        else:
            findings.emit(
                "WORLD_NO_WORLDSPAWN", Category.WORLD, Severity.WARNING,
                "the entity list has no worldspawn; sun and ambient lighting are unknown",
            )

        # Placed lights are real, exact data: they are entities, not compiled
        # output, so unlike the rest of the lighting they port precisely.
        from codport.codir.entity import EntityRole

        for ent in pkg.entities.by_role(EntityRole.LIGHT):
            world.lighting.lights.append(self._point_light(ent))

        world.static_models = sorted(pkg.entities.referenced_models())
        world.stats = WorldSurfaceStats(
            static_model_count=len(pkg.entities.by_role(EntityRole.STATIC_MODEL)),
            brush_model_count=len(pkg.entities.by_role(EntityRole.BRUSH_MODEL)),
            material_count=len(pkg.materials),
        )

        self._ingest_world_package(
            world, layout.root, findings, known_materials=set(pkg.materials), package=pkg
        )

        if world.source_world is None:
            world.note_limitation(
                "GfxWorld and ClipMap were not decoded, so the map's own geometry, "
                "collision and baked lighting are unavailable. Visible geometry is "
                "re-expressed as static xmodels and floors are reconstructed from AI "
                "path nodes instead."
            )
            brushes = len(pkg.entities.by_role(EntityRole.BRUSH_MODEL))
            if brushes:
                world.note_limitation(
                    f"{brushes} entities reference brush models (\"model\" \"*N\") that "
                    "live inside the source BSP. Those volumes are emitted into a "
                    ".map for reference but cannot be compiled automatically."
                )

        pkg.world = world

    def _declare_t4_lightmaps(self, world: CodirWorld, lightmaps: list[dict[str, Any]], codir: CodirPackage,
                              target: str, on_disk: Any, findings: FindingLog) -> bool:
        """
        Every World at War lightmap -- a primary/secondary pair each -- as a Black Ops II lightmap
        (codport.convert.lightmap_t4): the first as `lightmap_<map>`, the rest `lightmap_<map>_<n>`, which the
        world linker loads after it. True when at least the first was built.
        """
        from codport.convert.lightmap_t4 import build_t4_lightmap_atlas

        def image_of(entry: dict[str, Any], slot: str) -> Any:
            name = str(entry.get(slot) or "")
            return next((codir.images[c] for c in on_disk(name) if c in codir.images), None) if name else None

        built: list[str] = []
        stats: list[dict[str, Any]] = []
        for index, entry in enumerate(lightmaps):
            secondary, primary = image_of(entry, "secondary"), image_of(entry, "primary")
            if secondary is None or not secondary.file_path:
                if index == 0:
                    return False
                break
            name = target if index == 0 else f"{target}_{index}"
            atlas_path = Path(secondary.file_path).with_name(f"{name}_t6_atlas.dds")
            atlas = build_t4_lightmap_atlas(primary.file_path if primary is not None else None,
                                            secondary.file_path, atlas_path)
            if not atlas.ok:
                findings.emit("WORLD_LIGHTMAP_LAYOUT_UNCONVERTED", Category.LIGHTING, Severity.WARNING,
                              f"World at War lightmap {index} could not be rebuilt for Black Ops II: {atlas.reason}")
                if index == 0:
                    return False
                break
            codir.images[name] = replace(secondary, name=name, file_path=str(atlas_path), source_path=str(atlas_path),
                                         width=atlas.width, height=atlas.height, format=PixelFormat.RGBA8,
                                         semantic=Semantic.LIGHTMAP)
            built.append(name)
            stats.append(atlas.stats)
        world.extras["world_lightmap"] = target
        world.extras["world_lightmap_count"] = len(built)
        world.note_limitation(
            "Baked light is converted exactly for surfaces without a normal map; World at War bends its "
            "directional bake with the normal map, and that term is folded into ambient light instead.")
        findings.emit(
            "WORLD_LIGHTMAP_CONVERTED", Category.LIGHTING, Severity.INFO,
            f"{len(built)} World at War lightmap(s) rebuilt as three-page Black Ops II lightmaps "
            f"({stats[0]['page'][0]}x{3 * stats[0]['page'][1]} each): ambient and directional bake in page 0, "
            "primary-light visibility in page 2",
            detail={"lightmaps": built, "stats": stats[:2]}, confidence=0.85)
        return True

    def _declare_world_lightmap(
        self,
        world: CodirWorld,
        package: Any,
        codir: CodirPackage | None,
        findings: FindingLog,
    ) -> None:
        """
        Register the map's baked lightmap under the name the world backend looks for.

        The source lightmap is a real image in the source zone -- Black Ops names it
        `*lightmap0_primary`, which the extractor writes to disk with the `*`
        sanitised to `_`. Nothing references it, so without this it stays outside
        the dependency closure and is never converted.

        It is registered under `lightmap_<map>` rather than its source name: that is
        a target-side asset this port is creating, the source spelling is an
        OpenAssetTools filename artifact, and the backend finds it by convention.

        **The secondary lightmap is the one to port.** Black Ops bakes three --
        primary, secondary and secondaryB -- and Black Ops II renders the world
        from the *secondary* slot, as every stock T6 map shows. The T5 secondary
        is the direct counterpart: both are uncompressed colour atlases with
        light and shadow in all three channels, while the primary is DXT1 and
        carries something else entirely (decoded as colour it is green-only
        noise, which multiplied into the world renders the map black).

        The primary is still used as a fallback for a source that has no
        secondary, since a questionable bake beats none.
        """
        if codir is None:
            return

        lightmaps = package.lightmaps
        if not lightmaps:
            return

        # Asset names start with `*`; on disk the extractor writes that as `_`.
        def on_disk(name: str) -> list[str]:
            return [name, name.replace("*", "_", 1)]

        image = None
        source_name = ""
        for slot in ("secondary", "primary"):
            candidate_name = str(lightmaps[0].get(slot) or "")
            if not candidate_name:
                continue
            found = next(
                (codir.images[c] for c in on_disk(candidate_name) if c in codir.images),
                None,
            )
            if found is not None:
                image, source_name = found, candidate_name
                break

        if not source_name:
            source_name = str(lightmaps[0].get("primary") or "")
        if not source_name:
            return
        if image is None:
            findings.emit(
                "WORLD_LIGHTMAP_MISSING", Category.WORLD, Severity.WARNING,
                f"the source lightmap {source_name!r} was not extracted, so the map "
                "ships without its light bake",
                likely_cause="The image had no pixel data in the zone and no loose .iwi.",
            )
            return

        target = f"lightmap_{world.map_name}"

        if str(self.engine).lower() == "t4" and self._declare_t4_lightmaps(world, lightmaps, codir, target,
                                                                          on_disk, findings):
            return

        # Black Ops keeps its bake in three images laid out differently from the
        # single three-page image Black Ops II's world shader reads; see
        # codport/convert/lightmap_t5.py for both layouts, read from the shaders.
        # Shipping the secondary page as is gets it sampled as three unrelated
        # bands, so when the whole set is here it is rebuilt instead.
        def slot_image(slot: str) -> Any:
            name = str(lightmaps[0].get(slot) or "")
            return next((codir.images[c] for c in on_disk(name) if c in codir.images), None) if name else None

        primary_image, secondary_image, secondary_b_image = (
            slot_image("primary"), slot_image("secondary"), slot_image("secondaryB")
        )
        if all(i is not None and i.file_path for i in (primary_image, secondary_image, secondary_b_image)):
            from codport.convert.lightmap_t5 import build_t6_lightmap_atlas

            atlas_path = Path(secondary_image.file_path).with_name(f"{target}_t6_atlas.dds")
            atlas = build_t6_lightmap_atlas(
                primary_image.file_path, secondary_image.file_path, secondary_b_image.file_path, atlas_path
            )
            if atlas.ok:
                codir.images[target] = replace(
                    secondary_image,
                    name=target,
                    file_path=str(atlas_path),
                    source_path=str(atlas_path),
                    width=atlas.width,
                    height=atlas.height,
                    format=PixelFormat.RGBA8,
                    semantic=Semantic.LIGHTMAP,
                )
                world.extras["world_lightmap"] = target
                # Black Ops' own set, for the "bo1" layout the ported world shaders read
                # (lightmap_t5.build_bo1_native_atlas), chosen once the materials are ported.
                world.extras["world_lightmap_sources"] = [
                    str(primary_image.file_path), str(secondary_image.file_path), str(secondary_b_image.file_path)]
                world.note_limitation(
                    "Baked light is converted exactly for surfaces without a normal map; "
                    "Black Ops bends its directional bake with the normal map, and that "
                    "term is folded into ambient light instead."
                )
                findings.emit(
                    "WORLD_LIGHTMAP_CONVERTED", Category.LIGHTING, Severity.INFO,
                    f"the map's baked lightmap was rebuilt as a {atlas.width}x{atlas.height} "
                    "three-page Black Ops II lightmap: ambient and directional bake in page 0, "
                    "primary-light visibility in page 2",
                    detail={"stats": atlas.stats, "source": [primary_image.name, secondary_image.name,
                                                             secondary_b_image.name]},
                    confidence=0.85,
                )
                return
            findings.emit(
                "WORLD_LIGHTMAP_LAYOUT_UNCONVERTED", Category.LIGHTING, Severity.WARNING,
                f"the source lightmap set could not be rebuilt for Black Ops II: {atlas.reason}",
                likely_cause="The source lightmaps are not in the Black Ops layout this converter reads.",
                suggested_fix="The secondary page ships as it was; Black Ops II will sample it as "
                              "three unrelated bands, so baked lighting will look wrong.",
            )

        # Imported here rather than at module scope: codport.convert pulls in the
        # pipeline, which imports this package back.
        from codport.convert.lightmap import inspect_lightmap, write_neutral_lightmap

        # A lightmap multiplies every world surface, so an undecodable one does not
        # degrade the map -- it blacks it out. Black Ops stores its lightmaps
        # differently from its ordinary textures and they can come out of extraction
        # as an almost-empty buffer, so what came out is checked before it is used.
        # `file_path` is what the image converter actually reads; `source_path` is
        # only provenance, so both have to point at the replacement.
        check = inspect_lightmap(image.file_path) if image.file_path else None
        if check is not None and not check.usable:
            neutral = Path(image.file_path).with_name(f"{target}_neutral.dds")
            write_neutral_lightmap(neutral)
            codir.images[target] = replace(
                image,
                name=target,
                file_path=str(neutral),
                source_path=str(neutral),
                width=512,
                height=512,
                format=PixelFormat.RGBA8,
                semantic=Semantic.LIGHTMAP,
            )
            world.extras["world_lightmap"] = target
            world.note_limitation(
                "The source lightmap could not be decoded, so the map ships with flat "
                "lighting instead of its baked light and shadow."
            )
            findings.emit(
                "WORLD_LIGHTMAP_UNUSABLE", Category.WORLD, Severity.WARNING,
                f"the source lightmap {source_name!r} {check.reason}; a flat neutral "
                "lightmap is used so the world is lit rather than black",
                likely_cause="Black Ops keeps compiler-generated lightmap pixels "
                             "outside the ordinary image data the extractor reads.",
                suggested_fix="The map will be evenly lit with no baked shadows.",
                detail=check.summary(),
            )
            return

        # Tagged as a lightmap so it ships uncompressed: a light bake is smooth
        # gradients and a block format bands them, which is why stock Black Ops II
        # lightmaps are uncompressed too.
        if target not in codir.images:
            codir.images[target] = replace(
                image, name=target, semantic=Semantic.LIGHTMAP
            )

        world.extras["world_lightmap"] = target
        findings.emit(
            "WORLD_LIGHTMAP_PORTED", Category.WORLD, Severity.INFO,
            f"the map's baked lightmap ({image.width}x{image.height}) will ship as "
            f"{target!r}",
            detail={"source": source_name, "format": str(image.format)},
        )

    def _ingest_world_package(
        self,
        world: CodirWorld,
        dump_root: Path,
        findings: FindingLog,
        known_materials: set[str] | None = None,
        package: CodirPackage | None = None,
    ) -> None:
        """
        Attach the decoded source world, if the dumpers produced one.

        Validation is not optional here. A package whose buffers disagree with its
        manifest describes a world with holes in it, and a port built on that looks
        like a geometry bug rather than an extraction bug -- so a package that fails
        validation is recorded and then refused, leaving `readable` False and the
        fallback strategies in charge.
        """
        try:
            packages = WorldPackage.discover(dump_root)
        except WorldPackageError as exc:
            findings.emit(
                "WORLD_PACKAGE_UNREADABLE", Category.WORLD, Severity.WARNING,
                f"a world package was found but could not be read: {exc}",
            )
            return

        if not packages:
            return

        # A zone holds one map's world. If several turned up, prefer the one whose
        # map name matches the entity list rather than picking arbitrarily.
        chosen = next((p for p in packages if p.map_name == world.map_name), packages[0])
        problems = chosen.validate()
        summary = chosen.summary()

        source = SourceWorld(
            package=str(chosen.directory),
            vertex_count=summary["vertex_count"],
            index_count=summary["index_count"],
            surface_count=summary["surface_count"],
            triangle_count=summary["triangle_count"],
            static_model_count=summary["static_model_count"],
            brush_model_count=summary["brush_model_count"],
            cell_count=summary["cell_count"],
            portal_count=sum(len(c.get("portals") or []) for c in chosen.cells),
            material_count=summary["material_count"],
            model_count=summary["model_count"],
            lightmap_count=summary["lightmap_count"],
            light_grid_entries=int(chosen.light_grid.get("entryCount") or 0),
            primary_light_count=summary["primary_light_count"],
            collision_brush_count=summary["collision"]["brush_count"],
            collision_brush_side_count=summary["collision"]["brush_side_count"],
            collision_plane_count=summary["collision"]["plane_count"],
            collision_triangle_count=summary["collision"]["triangle_count"],
            collision_material_count=summary["collision"]["material_count"],
            problems=problems,
        )

        for lightmap in chosen.lightmaps:
            for slot in ("primaryImage", "secondaryImage", "secondaryBImage"):
                image = lightmap.get(slot)
                if isinstance(image, dict) and image.get("name"):
                    source.lightmap_shapes.append(
                        f"{slot.removesuffix('Image')}={image['width']}x{image['height']}"
                    )

        if problems:
            findings.emit(
                "WORLD_PACKAGE_INCONSISTENT", Category.WORLD, Severity.ERROR,
                f"the extracted world package for {chosen.map_name} failed "
                f"{len(problems)} consistency checks and will not be used",
                likely_cause="The dump was interrupted, or the source fastfile is "
                             "a version whose world layout differs.",
                suggested_fix="Re-extract. If it persists, report the checks below.",
                detail={"problems": problems[:10]},
            )
            world.source_world = source
            return

        world.source_world = source
        world.readable = True

        # The GfxWorld header carries the map's real extent. Entity origins only
        # bound the things placed in a map, not the map, so the decoded bounds win
        # whenever we have them.
        mins, maxs = chosen.bounds
        decoded = Bounds(mins=Vec3(*mins), maxs=Vec3(*maxs))
        if decoded.valid and not decoded.degenerate:
            world.bounds = decoded

        # Declare the world's own materials as dependencies. Without this they are
        # outside the graph's closure, so the pipeline never converts them and the
        # geometry emit later has nothing to reference -- on mp_area51 that is 134
        # materials covering every one of the map's 6,217 surfaces.
        self._declare_world_materials(world, chosen, known_materials or set(), findings)
        # The same applies to the models the world places directly.
        self._declare_world_models(
            world, chosen, set(getattr(package, "models", None) or ()), findings
        )
        self._declare_world_lightmap(world, chosen, package, findings)

        findings.emit(
            "WORLD_PACKAGE_DECODED", Category.WORLD, Severity.INFO,
            f"decoded the source world: {source.surface_count} surfaces / "
            f"{source.triangle_count} triangles, {source.collision_brush_count} "
            f"collision brushes, {source.primary_light_count} primary lights, "
            f"{source.lightmap_count} lightmap(s)",
            detail=source.to_dict(),
        )

    def _declare_world_materials(
        self,
        world: CodirWorld,
        package: Any,
        known_materials: set[str],
        findings: FindingLog,
    ) -> None:
        """
        Record which converted materials the world's surfaces need.

        A source world names engine-generated layered materials
        (`*0n_1(wc/a:wc/b)`); those collapse to a base layer that the ordinary
        material pipeline does convert. Resolving here rather than at emit time is
        what puts them in the dependency graph, which is what gets them converted
        at all.
        """
        from codport.convert.world_geometry import resolve_world_material, world_material_layers

        resolved: set[str] = set()
        unresolved = 0
        for name in package.materials:
            target, _collapsed = resolve_world_material(name, known_materials)
            if target:
                resolved.add(target)
            else:
                unresolved += 1
            # Every layer is drawn on its own (codport.convert.world_layers), so each is needed.
            if package.source_game.lower() in ("t4", "t5"):
                resolved.update(layer for layer in world_material_layers(name) if layer in known_materials)

        world.extras["world_materials"] = sorted(resolved)
        if package.source_game.lower() == "t5":
            # Black Ops' copies of the stock bullet marks: drawn with its own shaders when the world is
            # (codport.bo2.impact_marks), or stock marks read its lightmap as colour.
            from codport.bo2.impact_marks import source_marks

            world.extras["world_marks"] = source_marks(known_materials)

        if unresolved:
            findings.emit(
                "WORLD_MATERIALS_UNRESOLVED", Category.WORLD, Severity.WARNING,
                f"{unresolved} of {len(package.materials)} world materials have no "
                "converted equivalent, so their surfaces cannot be emitted",
                likely_cause="Neither the material nor any layer it names was extracted. "
                             "World materials often live in the game's shared zones.",
            )

    def _declare_world_models(
        self,
        world: CodirWorld,
        package: Any,
        available_models: set[str],
        findings: FindingLog,
    ) -> None:
        """
        Record the models the decoded world places, so they get converted.

        This is the same trap `_declare_world_materials` exists to avoid, one asset
        type over. Every conversion stage is restricted to the dependency graph's
        closure, and nothing else in the graph references a static model: the world
        places them directly rather than through an entity. So without this they stay
        outside the closure and are never converted, and the compiled world ends up
        placing thousands of props whose models are not in the zone -- which reads
        in-game as bare architecture rather than as a missing dependency.

        On mp_area51 that is 6964 placements drawing on 311 models, against the 48
        that arrived here from destructible definitions.
        """
        placed = [name for name in package.models if name]
        # Models the clipmap makes solid but the graphics world never places: the compiler
        # drew them as world surfaces and kept only their collision (mp_nuked's moving
        # truck). They are still real dependencies -- the collision pass places them.
        reader = getattr(package, "read_static_model_collision", None)
        if reader is not None:
            try:
                solid = [str(e.get("name")) for e in reader().values() if e.get("name") and e.get("collSurfs")]
            except WorldPackageError:
                solid = []
            placed = list(dict.fromkeys(placed + solid))
        if not placed:
            return

        missing = sorted(name for name in placed if name not in available_models)
        carried = sorted(name for name in placed if name in available_models)

        # Keep the order stable and do not disturb what is already there: the
        # destructible models recorded earlier are placed by entities, not by the
        # world, and both sets are needed.
        existing = list(world.static_models)
        for name in carried:
            if name not in existing:
                existing.append(name)
        world.static_models = existing

        findings.emit(
            "WORLD_MODELS_DECLARED", Category.WORLD, Severity.INFO,
            f"the world draws on {len(carried)} models that were extracted",
            detail={"placed": len(placed), "carried": len(carried), "missing": len(missing)},
            confidence=1.0,
        )

        if missing:
            findings.emit(
                "WORLD_MODELS_MISSING", Category.WORLD, Severity.WARNING,
                f"{len(missing)} models the world places were not extracted, so those "
                "props cannot be placed",
                likely_cause="The model lives in one of the game's shared zones rather "
                             "than in the map fastfile.",
                detail={"models": missing[:40]},
            )

    def _point_light(self, ent: Any) -> Any:
        """
        Read a `light` entity.

        Key names verified against shipped Treyarch maps:

            def          light_point_* / light_spot_* -- the light's type
            radius       falloff distance in world units
            intensity    brightness multiplier
            _color       colour, 0..1 per channel
            fov_inner    inner cone angle, spot lights
            fov_outer    outer cone angle, spot lights
            exponent     falloff curve exponent

        `target` is NOT a reliable spot-light indicator: every light in a
        typical Treyarch map has one, pointing at a lighting-tool helper
        entity. The `def` key is what actually distinguishes the types.
        """
        from codport.codir.world import LightType, PointLight

        definition = (ent.keys.get("def") or "").lower()
        if "spot" in definition:
            light_type = LightType.SPOT
        elif "sun" in definition or "directional" in definition:
            light_type = LightType.DIRECTIONAL
        else:
            light_type = LightType.OMNI

        return PointLight(
            name=ent.targetname or f"light_{ent.index}",
            type=light_type,
            origin=ent.transform.origin,
            direction=ent.transform.angles,
            color=_colour(ent.keys.get("_color")),
            intensity=ent.get_float("intensity", 1.0),
            radius=ent.get_float("radius", 0.0),
            cone_inner=ent.get_float("fov_inner", 0.0),
            cone_outer=ent.get_float("fov_outer", 0.0),
            casts_shadow=bool(ent.spawnflags & 1),
            exponent=ent.get_float("exponent", 1.0),
        )

    def _ingest_scripts(
        self,
        layout: _DumpLayout,
        pkg: CodirPackage,
        findings: FindingLog,
        context: Any,
    ) -> None:
        files = layout.script_files()
        for i, path in enumerate(files):
            if i % 50 == 0:
                context.progress.progress(i, len(files), "scripts")

            rel = path.relative_to(layout.root).as_posix()
            try:
                source = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                findings.emit(
                    "SCR_UNREADABLE", Category.SCRIPT, Severity.WARNING,
                    f"could not read {rel}", source_asset=rel, detail={"error": str(exc)},
                )
                continue

            suffix = path.suffix.lower().lstrip(".")
            try:
                kind = ScriptKind(suffix)
            except ValueError:
                kind = ScriptKind.RAWFILE

            pkg.scripts[rel] = CodirScript(
                name=rel,
                source_game=self.engine,
                source_path=str(path),
                script_kind=kind,
                domain=classify_script(rel),
                source=source,
                # Read now, not at translation: the graph that decides which models are
                # converted is built before any script is translated. See model_refs.
                precached_models=model_references(rel, source),
            )

    def _note_unconverted(self, pkg: CodirPackage, findings: FindingLog) -> None:
        """
        Record source asset types we know we did not convert.

        Driven off the original zone listing, so the count is the source's own,
        not something derived from what we happened to succeed at.
        """
        recovered = {
            "xmodel": len(pkg.models),
            "material": len(pkg.materials),
            "image": len(pkg.images),
            "rawfile": len(pkg.scripts),
            "mapents": 1 if len(pkg.entities) else 0,
        }
        for kind, listed in pkg.inventory.items():
            got = recovered.get(kind)
            if got is None:
                # An asset type we do not handle at all.
                pkg.note_unconverted(kind, f"{listed} asset(s) present in the source zone")
            elif got < listed:
                findings.emit(
                    "INGEST_PARTIAL",
                    Category.EXTRACTION,
                    Severity.WARNING,
                    f"{kind}: the source zone listed {listed} but {got} were normalised",
                    likely_cause="Some assets failed to extract or to parse.",
                    detail={"listed": listed, "recovered": got},
                )


def _colour(raw: str | None) -> Any:
    from codport.codir.common import Vec3

    return Vec3.parse(raw) if raw else Vec3(1.0, 1.0, 1.0)


def copy_tree_readonly(source: Path, destination: Path) -> None:
    """
    Copy the user's input into the workspace without ever writing to it.

    Used when the source is small enough to snapshot, so a project stays
    reproducible even if the user later moves their game install.
    """
    destination.mkdir(parents=True, exist_ok=True)
    if source.is_file():
        shutil.copy2(source, destination / source.name)
    else:
        for item in source.rglob("*"):
            if item.is_file():
                target = destination / item.relative_to(source)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, target)
