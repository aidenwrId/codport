"""
Model conversion.

A BO2 xmodel is a small JSON definition plus one mesh file per level of detail.
OpenAssetTools reads GLB natively, and it is also what the extractor writes, so
in the common case the mesh travels across untouched and this module's real job
is the two hard engine limits:

    65535 vertices per LOD
    65535 faces per surface

The vertex limit binds first in practice. UV seams and split normals duplicate
vertices, so a mesh exported at roughly one vertex per triangle only fits about
55,000 triangles in a single model.

When LOD0 does not fit, the automatic repair is to **promote a lower LOD that
does**. That is a real fix rather than a workaround: the source already
authored those LODs, the geometry is correct, and the only cost is detail --
which is reported, scored and visible in the fidelity report. Splitting a mesh
into several xmodels preserves full detail and is the better answer for hero
geometry, but it needs mesh surgery, so it is described rather than performed
silently.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codport.bo2.schema import SCHEMAS, AssetType
import struct

from codport.codir.model import (
    MAX_FACES_PER_SURFACE,
    MAX_LODS,
    MAX_SURFACES_PER_LOD,
    MAX_VERTS_PER_LOD,
    CodirModel,
    Lod,
)
from codport.core.errors import Category, FindingLog, Severity
from codport.core.interfaces import ConversionContext, IModelConverter, Result
from codport.formats.glb import (
    glb_skeleton_signature,
    read_glb_json,
    rewrite_glb_material,
    write_glb,
)

#: The source LOD level a staged LOD entry came from; used by `extend_lod_ranges`, never written.
LEVEL_KEY = "_source_level"


def extend_lod_ranges(entries: list[dict[str, Any]], source_lods: list[Lod]) -> list[dict[str, Any]]:
    """
    Make the LODs that survive cover the distances the dropped ones did.

    A model is drawn out to its last LOD's distance and culled beyond it, in both games. When a
    LOD is left out -- over the vertex limit, unstageable, or a skeleton that disagrees with
    LOD 0 -- the one before it has to stretch over its range, or the model vanishes where that
    LOD used to take over. zombie_coast v50 kept only LOD 0 of 160 models: zombies disappeared
    at 300 units (source 6,000-10,000), George at 600 and the ship's windows at 500 (source 4,000)
    -- "stuff when you're too far doesn't render".
    """
    distances = sorted((lod.level, float(lod.distance)) for lod in source_lods if lod.distance)
    out: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        level = entry.get(LEVEL_KEY)
        following = entries[index + 1].get(LEVEL_KEY) if index + 1 < len(entries) else None
        clean = {k: v for k, v in entry.items() if k != LEVEL_KEY}
        if level is not None:
            covered = [d for lv, d in distances if lv >= level and (following is None or lv < following)]
            if covered:
                clean["distance"] = max(float(clean.get("distance") or 0.0), max(covered))
        out.append(clean)
    return out


@dataclass
class ConvertedModel:
    name: str
    payload: dict[str, Any] = field(default_factory=dict)
    mesh_files: list[Path] = field(default_factory=list)
    materials: list[str] = field(default_factory=list)
    lods_written: int = 0
    lods_dropped: int = 0
    lods_renamed: int = 0
    """LODs kept by naming their skeleton as LOD 0's."""
    promoted_lod: int = -1
    """LOD level used as LOD0 because the original did not fit. -1 if none."""
    merged_surfaces: dict[int, int] = field(default_factory=dict)
    """LOD index -> surfaces after merging same-material ones, for a LOD the source split over the limit."""
    confidence: float = 0.0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "mesh_files": [str(p) for p in self.mesh_files],
            "materials": self.materials,
            "lods_written": self.lods_written,
            "lods_dropped": self.lods_dropped,
            "promoted_lod": self.promoted_lod,
            "confidence": round(self.confidence, 4),
            "notes": self.notes,
        }


class ModelConverter(IModelConverter):
    """Converts CODIR models into BO2 xmodels."""

    def __init__(self) -> None:
        self.converted: dict[str, ConvertedModel] = {}

    def convert(self, asset: CodirModel, context: ConversionContext) -> Result[ConvertedModel]:
        findings = FindingLog()
        model = asset
        result = ConvertedModel(name=model.name, materials=model.materials())

        if not self._materials_available(model, context, findings):
            return Result(value=None, findings=findings, confidence=0.0)

        usable = self._select_lods(model, result, findings)
        if not usable:
            findings.emit(
                "MDL_NO_USABLE_LOD",
                Category.MODEL,
                Severity.ERROR,
                f"{model.name}: no level of detail fits within Black Ops II's limits",
                source_asset=model.name,
                likely_cause=(
                    f"Every LOD exceeds {MAX_VERTS_PER_LOD} vertices. The limit is "
                    "per model, not per map."
                ),
                suggested_fix=(
                    "Split the mesh into several xmodels spawned at a shared origin, "
                    "or decimate it. Splitting preserves full detail; the budget "
                    "multiplies with the number of parts."
                ),
                auto_repairable=False,
                detail={
                    "lod_vertex_counts": [l.vertex_count for l in model.lods],
                    "limit": MAX_VERTS_PER_LOD,
                },
            )
            return Result(value=None, findings=findings, confidence=0.0)

        zone_raw = context.workspace.zone_raw
        mesh_dir = zone_raw / "model_export"
        mesh_dir.mkdir(parents=True, exist_ok=True)

        lod_entries: list[dict[str, Any]] = []
        for index, lod in enumerate(usable):
            written = self._stage_mesh(model, lod, index, mesh_dir, result, findings)
            if written is None:
                continue
            lod_entries.append(
                {
                    "distance": lod.distance or float(8000 if index == 0 else index * 2000),
                    "file": f"model_export/{written.name}",
                    LEVEL_KEY: lod.level,
                }
            )
            result.mesh_files.append(written)

        lod_entries = self._align_lod_skeletons(model, lod_entries, zone_raw, result, findings)
        lod_entries = extend_lod_ranges(lod_entries, model.lods)

        if not lod_entries:
            findings.emit(
                "MDL_NO_MESH_WRITTEN",
                Category.MODEL,
                Severity.ERROR,
                f"{model.name}: no mesh file could be staged",
                source_asset=model.name,
                auto_repairable=False,
            )
            return Result(value=None, findings=findings, confidence=0.0)

        result.lods_written = len(lod_entries)
        payload: dict[str, Any] = {
            "lods": lod_entries,
            "type": str(model.model_type),
            "flags": model.flags,
            "collLod": self._collision_lod(model, result),
            "lightingOriginRange": model.lighting_origin_range,
            "lightingOriginOffset": {
                "x": model.lighting_origin_offset.x,
                "y": model.lighting_origin_offset.y,
                "z": model.lighting_origin_offset.z,
            },
        }

        # Only a model that actually has a skeleton names a root bone. This used to
        # fall back to the model's own name, which handed every rigid prop a root
        # bone it never had: the linker then built a skeleton for it and the model
        # stopped being rigid. On mp_area51 that turned all 391 rigid source models
        # boned, including the skybox -- and a sky that is not a rigid model does
        # not draw, which is what left the sky black.
        if model.skeleton.root_name:
            payload["rootBoneName"] = model.skeleton.root_name

        # The physics preset is what the engine reads when it launches the model as a physics
        # object. Black Ops II zombies throws a gibbed limb that way, and a model with no preset
        # faults at 0x008E8CF2 on the null pointer -- zombie_coast crashed there mid-round with
        # every ported model missing it (see codport/bo2/physpresets.py).
        preset = self._physics_preset(model)
        if preset:
            payload["physPreset"] = preset
            result.notes.append(f"keeps the source physics preset {preset!r}")

        collision = self._source_collision(context, model.name)
        if collision is not None and self._black_ops_zombies(context):
            # AI is kept out by brushes (codport/convert/prop_ai_clip.py): Black Ops II's actors never test props.
            collision = self._bullet_only(collision)
        elif collision is None and self._black_ops_zombies(context):
            collision = self._entity_collision(context, model)
        if collision is not None:
            payload["contents"] = collision["contents"]
            payload["collSurfs"] = collision["collSurfs"]
            result.notes.append(
                f"carries {len(collision['collSurfs'])} collision surface(s) from the source model"
            )

        bone_info = self._source_bone_info(model)
        if bone_info:
            payload["boneInfo"] = bone_info
            result.notes.append(f"keeps the source hit boxes of {len(bone_info)} bone(s)")

        result.payload = SCHEMAS[AssetType.XMODEL].apply_defaults(payload)

        self._check_surfaces(model, usable, findings)
        result.confidence = self._confidence(model, result)
        self.converted[model.name] = result
        return Result(value=result, findings=findings, confidence=result.confidence)

    #: Contents bits that make a surface solid to players (SOLID, GLASS, PLAYERCLIP), and what
    #: they become on a Black Ops prop: CLIPSHOT|CLIPMISSILE, the contents of Black Ops' own
    #: bullet-clip brushes.
    PLAYER_SOLID: int = 0x1 | 0x10 | 0x10000
    BULLET_ONLY: int = 0x2000 | 0x80
    #: CONTENTS_PLAYERCLIP alone: solid to players, invisible to bullets and use traces.
    PLAYER_CLIP: int = 0x10000

    #: A use trace (`usetriggerrequirelookat`) stops on the used model's collision surfaces, so a
    #: solid machine swallows its own trigger: on zombie_coast no perk could be bought until the
    #: machines' surfaces came off (2026-09-18). So a model a `trigger_use` targets carries none --
    #: except behind these triggers, which open doors and clear debris: those stay solid until
    #: bought, and their scripts move or delete them.
    BLOCKER_TRIGGER_PREFIXES: tuple[str, ...] = ("zombie_door", "zombie_debris", "zombie_airlock")

    #: Black Ops' power lever: the power trigger finds it by name rather than targeting it.
    USED_BY_NAME: frozenset[str] = frozenset({"elec_switch"})

    @staticmethod
    def _black_ops_zombies(context: ConversionContext) -> bool:
        """
        Whether Black Ops' collision semantics apply: a Black Ops zombies source.

        Deliberately not every Black Ops map. The zombies evidence is in-game (zombie_coast's
        invisible walls and false floors, gone with bullet-only props), while multiplayer
        evidence points the other way -- mp_area51's world collision covers only 57% of its
        prop collision, chainlink fences among the gaps (§3l) -- so multiplayer is unchanged.
        """
        config = getattr(context, "config", None)
        return getattr(config, "source_game", "") == "t5" and config.gamemode() == "zm"

    def _entity_collision(self, context: ConversionContext, model: CodirModel) -> dict[str, Any] | None:
        """
        A Black Ops entity model's own collision, for models no static prop uses.

        Black Ops moves players against entities (`CM_ClipMoveToEntities`), so a door, lever or
        machine is solid there -- but a static model's collision is only ever in the source
        clipmap's static list, so a model used only by entities arrived with none and players
        walked through the perk machines (zombie_coast, 2026-09-18). codport's Unlinker writes
        each model's own collision as `codportCollision`; it is carried verbatim, except for a
        machine a use trigger targets (see `USE_MACHINE_TRIGGERS`).
        """
        if not model.source_path:
            return None
        used = model.name in self._use_trigger_models(context)
        placed = self._entity_models(context)
        if model.name not in placed:
            return None
        try:
            data = json.loads(Path(model.source_path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        own = data.get("codportCollision") or {}
        surfs = [
            {key: surf[key] for key in ("mins", "maxs", "boneIdx", "contents", "surfFlags", "tris") if key in surf}
            for surf in own.get("collSurfs") or []
            if surf.get("tris")
        ]
        if not surfs:
            return None
        if used:
            # Solid, the machine swallowed its own use trace (the trigger sits inside it); with
            # none, players walked through every perk machine (v50). Player clip stops players and
            # nothing else -- the look-at trace passes it, as Black Ops II's own `collision_clip_*`
            # blockers are passed.
            surfs = [dict(s, contents=self.PLAYER_CLIP) for s in surfs]
            return {"contents": self.PLAYER_CLIP, "collSurfs": surfs}
        return {"contents": int(own.get("contents") or 0), "collSurfs": surfs}

    @staticmethod
    def _source_bone_info(model: CodirModel) -> dict[str, dict[str, Any]]:
        """
        The source model's own per-bone hit boxes (XBoneInfo), by bone name.

        The engine traces bullets against these boxes and takes the hit location from the bone
        hit. They are tuned per skeleton, not derived from the mesh (a stock body model carries
        j_head's box though its head is a separate model), so the linker's computed boxes were
        wrong: on zombie_coast (2026-10-03) hitboxes were too big and head kills paid 60 points,
        the body-kill score, instead of 100. codport's Unlinker dumps them as `boneInfo`. Empty
        boxes are kept too: the source gives some bones (j_spine4 on a stock body) no box at all.
        """
        if not model.source_path:
            return {}
        try:
            data = json.loads(Path(model.source_path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        out: dict[str, dict[str, Any]] = {}
        for bone, info in (data.get("boneInfo") or {}).items():
            try:
                box = {key: [float(v) for v in info[key]] for key in ("min", "max", "offset")}
                radius = float(info["radiusSquared"])
            except (KeyError, TypeError, ValueError):
                continue
            if any(len(v) != 3 for v in box.values()):
                continue
            out[bone] = dict(box, radiusSquared=radius)
        return out

    def _entity_models(self, context: ConversionContext) -> set[str]:
        cached = getattr(self, "_entity_model_names", None)
        if cached is None:
            package = getattr(context, "package", None)
            cached = {
                e.model for e in (getattr(package, "entities", None) or [])
                if e.model and not e.model.startswith("*")
            }
            self._entity_model_names = cached
        return cached

    def _use_trigger_models(self, context: ConversionContext) -> set[str]:
        cached = getattr(self, "_use_trigger_model_names", None)
        if cached is None:
            package = getattr(context, "package", None)
            entities = list(getattr(package, "entities", None) or [])
            by_name: dict[str, list[Any]] = {}
            for e in entities:
                if e.targetname:
                    by_name.setdefault(e.targetname, []).append(e)
            cached = set()
            for e in entities:
                if e.classname != "trigger_use" or not e.target:
                    continue
                if e.targetname.startswith(self.BLOCKER_TRIGGER_PREFIXES):
                    continue
                cached |= {t.model for t in by_name.get(e.target, []) if t.model and not t.model.startswith("*")}
            for name in self.USED_BY_NAME:
                cached |= {t.model for t in by_name.get(name, []) if t.model and not t.model.startswith("*")}
            self._use_trigger_model_names = cached
        return cached

    @classmethod
    def _bullet_only(cls, collision: dict[str, Any], ai_solid: bool = False) -> dict[str, Any]:
        """
        A Black Ops static prop's collision as Black Ops used it: it stops bullets, not players.

        Black Ops traces players against world brushes, the triangle soup and entities, and
        tests static models only for bullets (OpenBLOPS: `CM_PointTraceStaticModels` is reached
        from `SV_TracePoint` alone). Black Ops II moves players against static-model collision
        as well, so carried verbatim every prop surface became new player collision: on
        zombie_coast, 773 of 2,870 placements had none of their surfaces on Black Ops' world
        collision -- icebergs, cliffs, chains, beams: invisible walls and floors above the ice.
        What players stood on in Black Ops is in the world soup, which is carried exactly.

        `ai_solid` adds CONTENTS_MONSTERCLIP. Unused for props: Black Ops II's actors never test
        static models, so AI is kept out by brushes instead (codport/convert/prop_ai_clip.py).
        """
        from codport.convert.prop_ai_clip import AI_CLIP

        extra = AI_CLIP if ai_solid else 0

        def convert(contents: int) -> int:
            if contents & cls.PLAYER_SOLID:
                return (contents & ~cls.PLAYER_SOLID) | cls.BULLET_ONLY | extra
            return contents

        surfs = [dict(s, contents=convert(int(s.get("contents") or 0))) for s in collision["collSurfs"]]
        union = 0
        for s in surfs:
            union |= int(s["contents"])
        return {"contents": union, "collSurfs": surfs}

    def _source_collision(self, context: ConversionContext, name: str) -> dict[str, Any] | None:
        """
        The source model's own collision surfaces, as the source map's clipmap records them.

        Black Ops and Black Ops II keep a static model's collision the same way: as
        triangle lists on the xmodel (`collSurfs`, identical layout in both games).
        Measured: every one of mp_area51's 4,744 collision placements, and every one of
        stock mp_nuketown_2020's 1,712, uses a model that has them, and only a few of
        those models also have collmaps. Rebuilding the placement from them reproduces
        the engine's own bounds for all 4,744 and all 1,712. They are mostly not convex
        (so they cannot become brushes) and they total 406,069 placed triangles on
        mp_area51 (so they cannot join the 16-bit collision soup). Carried verbatim on
        the model, a ported prop collides the way the original did; without them it
        draws but is not solid.
        """
        cache = getattr(self, "_collision_by_name", None)
        if cache is None:
            cache = {}
            world = getattr(getattr(context, "package", None), "world", None)
            source = getattr(world, "source_world", None)
            directory = getattr(source, "package", None)
            if directory and Path(directory).is_dir():
                from codport.formats.worldpkg import WorldPackage, WorldPackageError

                try:
                    source_package = WorldPackage.load(Path(directory))
                    entries = source_package.read_static_model_collision()
                except WorldPackageError:
                    source_package = None
                    entries = {}
                for entry in entries.values():
                    surfs = [
                        {key: surf[key] for key in ("mins", "maxs", "boneIdx", "contents", "surfFlags", "tris")}
                        for surf in entry.get("collSurfs") or []
                        if surf.get("tris")
                    ]
                    if entry.get("name") and surfs:
                        cache[str(entry["name"])] = {
                            "contents": int(entry.get("contents") or 0),
                            "collSurfs": surfs,
                        }
            self._collision_by_name = cache
        return cache.get(name)

    def _materials_available(
        self, model: CodirModel, context: ConversionContext, findings: FindingLog
    ) -> bool:
        """
        Refuse a model whose materials did not survive conversion.

        The linker rejects an xmodel with a surface whose material is missing,
        and it stops at the first one -- so letting these through would cost one
        whole build per broken model and the repair loop would crawl. Checking
        here converges in a single pass.

        Materials are converted before models precisely so this check can be
        made against real results rather than intentions.
        """
        converter = context.scratch.get("material_converter")
        if converter is None:
            return True

        database = context.bo2db
        stock = set(database.linkable_materials) if database else set()
        available = set(converter.converted) | stock

        required = [m for m in model.materials() if m]
        # A surface with no named material is given one at staging time, so an
        # empty list is not a reason to reject the model.
        missing = [m for m in required if m not in available and not m.startswith("$")]

        if not missing:
            return True

        findings.emit(
            "MDL_MATERIAL_MISSING",
            Category.MODEL,
            Severity.WARNING,
            f"{model.name}: dropped because {len(missing)} of its materials did not "
            "convert",
            source_asset=model.name,
            likely_cause=(
                "The materials were removed earlier, usually because their textures "
                "could not be supplied."
            ),
            suggested_fix=(
                "Supply the missing textures and re-convert, or accept that this "
                "model is absent from the port."
            ),
            auto_repairable=False,
            detail={"missing_materials": missing[:20]},
        )
        return False

    # ---- LOD selection ---------------------------------------------------

    def _select_lods(
        self, model: CodirModel, result: ConvertedModel, findings: FindingLog
    ) -> list[Lod]:
        """
        Choose which LODs to emit.

        Over-limit LODs are discarded rather than emitted-and-rejected, so the
        linker never sees a model it will refuse. When that removes LOD0, the
        next surviving LOD is promoted and the detail loss is reported.
        """
        with_mesh = [l for l in model.lods if l.mesh_path and Path(l.mesh_path).is_file()]
        if not with_mesh:
            return []

        fitting = [l for l in with_mesh if l.vertex_count <= MAX_VERTS_PER_LOD]
        result.lods_dropped = len(with_mesh) - len(fitting)

        if fitting and fitting[0].level > 0:
            result.promoted_lod = fitting[0].level
            original = with_mesh[0]
            reduction = (
                1.0 - (fitting[0].face_count / original.face_count)
                if original.face_count
                else 0.0
            )
            result.notes.append(
                f"LOD{fitting[0].level} promoted to LOD0; "
                f"{reduction * 100:.0f}% fewer triangles than the source LOD0"
            )
            findings.emit(
                "MDL_LOD_PROMOTED",
                Category.MODEL,
                Severity.WARNING,
                f"{model.name}: LOD0 had {original.vertex_count} vertices "
                f"(limit {MAX_VERTS_PER_LOD}); using LOD{fitting[0].level} instead",
                source_asset=model.name,
                dest_asset=model.name,
                likely_cause=(
                    "Black Ops II stores vertex indices as 16 bits, so a LOD cannot "
                    "exceed 65535 vertices."
                ),
                suggested_fix=(
                    "Accept the lower detail, or split the full-detail mesh into "
                    "several xmodels spawned at a shared origin."
                ),
                auto_repairable=True,
                confidence=max(0.3, 1.0 - reduction),
                detail={
                    "original_vertices": original.vertex_count,
                    "used_vertices": fitting[0].vertex_count,
                    "triangle_reduction": round(reduction, 3),
                },
            )

        if len(fitting) > MAX_LODS:
            findings.emit(
                "MDL_TOO_MANY_LODS",
                Category.MODEL,
                Severity.NOTE,
                f"{model.name}: {len(fitting)} LODs, Black Ops II supports {MAX_LODS}",
                source_asset=model.name,
                suggested_fix=f"Kept the first {MAX_LODS}.",
                auto_repairable=True,
            )
            fitting = fitting[:MAX_LODS]

        return fitting

    def _collision_lod(self, model: CodirModel, result: ConvertedModel) -> int:
        """
        Which LOD carries collision.

        The source's choice is honoured when it survived LOD selection.

        A source that names no collision LOD is honoured too. Defaulting to LOD0
        gave collision to models the original deliberately left without it -- a
        skybox being the clearest case, since it encloses the whole map.
        """
        source_choice = model.collision.coll_lod
        if 0 <= source_choice < result.lods_written:
            return source_choice
        return -1

    @staticmethod
    def _physics_preset(model: CodirModel) -> str | None:
        """
        The source model's physics preset, by name, or None when it has none.

        Carried by name: Black Ops and Black Ops II name their presets the same way ("gib",
        "brick", "weapon_clip_empty"), and `codport.bo2.physpresets` makes sure a preset of that
        name ships with the map. Most models have none and must keep none.
        """
        name = str(model.collision.physics_preset or "").strip()
        return name or None

    # ---- meshes ----------------------------------------------------------

    def _stage_mesh(
        self,
        model: CodirModel,
        lod: Lod,
        index: int,
        mesh_dir: Path,
        result: ConvertedModel,
        findings: FindingLog,
    ) -> Path | None:
        """
        Copy a LOD's mesh into the zone project.

        OpenAssetTools links a surface to a material by the glTF material
        *name*, so a mesh whose primitives carry no material is given one --
        otherwise the surface has nothing to render with.
        """
        source = Path(lod.mesh_path)
        destination = mesh_dir / f"{model.name}_lod{index}.glb"
        destination.parent.mkdir(parents=True, exist_ok=True)

        named = [s.material for s in lod.surfaces if s.material]
        try:
            if source.suffix.lower() in (".glb", ".gltf") and not named:
                fallback = result.materials[0] if result.materials else f"{model.name}_mtl"
                rewrite_glb_material(source, destination, fallback, node_name=model.name)
                result.notes.append(f"injected material {fallback!r}: the mesh had none")
                findings.emit(
                    "MDL_MATERIAL_INJECTED",
                    Category.MODEL,
                    Severity.NOTE,
                    f"{model.name} LOD{index}: mesh had no material; bound {fallback!r}",
                    source_asset=model.name,
                    auto_repairable=True,
                )
            else:
                shutil.copy2(source, destination)
        except Exception as exc:
            findings.emit(
                "MDL_MESH_COPY_FAILED",
                Category.MODEL,
                Severity.ERROR,
                f"{model.name} LOD{index}: could not stage the mesh",
                source_asset=model.name,
                likely_cause=f"{type(exc).__name__}: {exc}",
                auto_repairable=False,
            )
            return None

        if destination.suffix.lower() == ".glb" and len(lod.surfaces) > MAX_SURFACES_PER_LOD:
            from codport.formats.glb import merge_primitives_by_material

            try:
                before, after = merge_primitives_by_material(destination)
            except (OSError, ValueError, KeyError, struct.error):
                before = after = len(lod.surfaces)
            result.merged_surfaces[index] = after
            if after < before:
                findings.emit(
                    "MDL_SURFACES_MERGED",
                    Category.MODEL,
                    Severity.NOTE,
                    f"{model.name} LOD{index}: {before} surfaces merged into {after} by material "
                    f"(Black Ops II allows {MAX_SURFACES_PER_LOD})",
                    source_asset=model.name,
                    auto_repairable=True,
                )

        if destination.suffix.lower() == ".glb":
            from codport.formats.glb import fix_glb_skin_roots

            try:
                joined = fix_glb_skin_roots(destination)
            except (OSError, ValueError, ZeroDivisionError):
                joined = 0
            if joined:
                findings.emit(
                    "MDL_SKIN_ROOTS_JOINED",
                    Category.MODEL,
                    Severity.NOTE,
                    f"{model.name} LOD{index}: {joined} extra skeleton root(s) attached under the first",
                    source_asset=model.name,
                    likely_cause=(
                        "Black Ops models can have several root bones; Black Ops II's model loader "
                        "refuses a skin without exactly one common root node, and the map's link with it."
                    ),
                    suggested_fix="No action needed: every bone keeps its world position.",
                )

        return destination

    def _align_lod_skeletons(
        self,
        model: CodirModel,
        lod_entries: list[dict[str, Any]],
        zone_raw: Path,
        result: ConvertedModel,
        findings: FindingLog,
    ) -> list[dict[str, Any]]:
        """
        Make every LOD agree with LOD 0 about its bones, or drop the ones that cannot.

        Black Ops names a prop's skeleton per LOD -- `p_a51_air_dam_lod0_skel`,
        `p_a51_air_dam_lod1_skel` -- and sometimes omits it from a distant LOD
        entirely. The Black Ops II xmodel loader compares LOD skeletons name by
        name and refuses the *entire model* on the first mismatch:

            Cannot load xmodel "prop_suitcase_bomb": Model "..._lod2.glb" for lod
            "2" has different bone names compared to lod 0 (Index 0: tag_origin != root)

        Eight of mp_area51's 44 converted models hit this, and because the world
        places them, one refused model fails the whole link.

        Mismatching LODs are dropped rather than repaired. Renaming their skeleton
        to match LOD 0 was tried first and is not sound: the LODs differ
        structurally, not just in labels -- LOD 0 of `p_glo_bomb_stack` has no skin
        and one skeleton node, while LOD 1 has a skin and two -- so the renamed
        model still came back as `Index 0: root != p_glo_bomb_stack_lod0_skel`.
        Dropping costs far-distance detail on a handful of props; getting it wrong
        costs the entire fastfile.
        """
        if len(lod_entries) < 2:
            return lod_entries

        try:
            base_js, _ = read_glb_json(zone_raw / lod_entries[0]["file"])
        except (OSError, ValueError):
            return lod_entries

        base = glb_skeleton_signature(base_js)
        kept = [lod_entries[0]]
        dropped: list[int] = []

        for index, entry in enumerate(lod_entries[1:], start=1):
            path = zone_raw / entry["file"]
            try:
                js, _ = read_glb_json(path)
            except (OSError, ValueError):
                kept.append(entry)
                continue

            if glb_skeleton_signature(js) == base:
                kept.append(entry)
                continue

            # Most mismatches are only the per-LOD skeleton name (`x_lod1_skel` against LOD 0's
            # `x_lod0_skel`) on an otherwise identical skeleton: Coast had 389 of its 498 refused
            # LODs so. Named after LOD 0's, the skeleton is LOD 0's; anything else still differs.
            renamed = self._lod_skeleton_renamed(js, index)
            if renamed is not None and glb_skeleton_signature(renamed) == base:
                _, binary = read_glb_json(path)
                write_glb(path, renamed, binary)
                kept.append(entry)
                result.lods_renamed += 1
                continue

            # Otherwise a structural difference only -- one side skinned to a single joint binding at
            # identity, the other rigid, or the surfaces not under the skeleton node: the LOD is
            # rebuilt on LOD 0's skeleton (codport.formats.glb.conform_lod_to_base).
            from codport.formats.glb import conform_lod_to_base

            try:
                base_bin = read_glb_json(zone_raw / lod_entries[0]["file"])[1]
                conformed = conform_lod_to_base(base_js, base_bin, js, read_glb_json(path)[1])
            except (OSError, ValueError, KeyError, IndexError):
                conformed = None
            if conformed is not None:
                write_glb(path, *conformed)
                kept.append(entry)
                result.lods_renamed += 1
                continue

            dropped.append(index)
            result.lods_dropped += 1
            path.unlink(missing_ok=True)
            if path in result.mesh_files:
                result.mesh_files.remove(path)

        if dropped:
            findings.emit(
                "MDL_LOD_BONES_MISMATCH",
                Category.MODEL,
                Severity.WARNING,
                f"{model.name}: LOD(s) {dropped} dropped -- their skeleton does not match "
                "LOD 0 and Black Ops II refuses a model whose LODs disagree",
                source_asset=model.name,
                likely_cause="The source names a prop's skeleton per LOD, and a distant LOD "
                             "may carry a skin, an extra skeleton node, or none at all.",
                suggested_fix="The model still loads at its remaining detail levels; only "
                              "far-distance detail is lost.",
                auto_repairable=False,
            )

        result.lods_written = len(kept)
        return kept

    @staticmethod
    def _lod_skeleton_renamed(js: dict[str, Any], index: int) -> dict[str, Any] | None:
        """The LOD's glTF with its `_lod<index>` / `_lod<index>_skel` node names said as LOD 0's."""
        import copy
        import re

        pattern = re.compile(rf"_lod{index}(_skel)?$")
        out = copy.deepcopy(js)
        changed = False
        for node in out.get("nodes") or []:
            name = str(node.get("name", ""))
            new = pattern.sub(lambda m: "_lod0" + (m.group(1) or ""), name)
            if new != name:
                node["name"] = new
                changed = True
        return out if changed else None

    def _check_surfaces(
        self, model: CodirModel, lods: list[Lod], findings: FindingLog
    ) -> None:
        for lod in lods:
            for surface in lod.surfaces:
                if surface.over_face_limit:
                    findings.emit(
                        "MDL_FACE_LIMIT",
                        Category.MODEL,
                        Severity.ERROR,
                        f"{model.name} LOD{lod.level} surface {surface.index} has "
                        f"{surface.face_count} faces, limit is {MAX_FACES_PER_SURFACE}",
                        source_asset=model.name,
                        suggested_fix="Split the surface or assign part of it a "
                                      "second material.",
                        auto_repairable=False,
                    )
                if not surface.has_uvs:
                    findings.emit(
                        "MDL_NO_UVS",
                        Category.MODEL,
                        Severity.WARNING,
                        f"{model.name} LOD{lod.level} surface {surface.index} has no UVs",
                        source_asset=model.name,
                        likely_cause="The source mesh was exported without texture "
                                     "coordinates.",
                        suggested_fix="The surface will render with an undefined "
                                      "texture lookup; re-export with UVs.",
                        auto_repairable=False,
                    )

    def _confidence(self, model: CodirModel, result: ConvertedModel) -> float:
        """Geometry ports exactly unless we had to drop detail."""
        if result.promoted_lod >= 0:
            original = model.lods[0].face_count if model.lods else 0
            kept = next(
                (l.face_count for l in model.lods if l.level == result.promoted_lod), 0
            )
            return max(0.3, kept / original) if original else 0.5
        if result.lods_dropped:
            return 0.9
        return 0.98


def write_model(converted: ConvertedModel, zone_raw: Path) -> Path:
    """Write the xmodel definition into the zone project."""
    directory = zone_raw / "xmodel"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{converted.name}.json"
    path.write_text(json.dumps(converted.payload, indent=4), encoding="utf-8")
    return path
