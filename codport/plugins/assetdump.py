"""
The exported-asset-dump plugin.

This is the route in for every Call of Duty whose fastfiles no public tool can
read -- Black Ops III onwards, Ghosts, Advanced Warfare, Infinite Warfare,
WWII, Modern Warfare (2019). For those titles the community workflow is to
extract with Greyhound or Wraith and work from the exported files, and this
plugin converts from exactly that.

It is also the fallback when OpenAssetTools is not installed at all, and the
way to bring in hand-authored content.

Recognised layouts:

    OpenAssetTools dump     xmodel/ model_export/ materials/ images/ maps/
    Greyhound / Wraith      exported_files/<game>/... or xmodels/ + _images/
    loose folders           any tree containing meshes and textures

What it cannot do is invent information the export did not contain. A Wraith
export has no entity list and no worldspawn, so a map ported this way arrives
as geometry and textures with no gameplay layer -- and the plugin says so
rather than producing an empty map that looks like a successful conversion.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from codport.codir.asset import CodirPackage, SourceInfo
from codport.codir.image import CodirImage, ColorSpace
from codport.codir.material import CodirMaterial, Semantic, TextureBinding, classify_surface
from codport.codir.model import CodirModel, Lod, SurfaceInfo
from codport.core.errors import Category, FindingLog, Severity
from codport.core.interfaces import Result
from codport.core.toolchain import ENGINE_LABELS
from codport.formats.dds import read_dds_header
from codport.formats.glb import read_glb_stats
from codport.formats.iwi import read_iwi_header
from codport.plugins.base import PluginCapabilities
from codport.plugins.oat import OatSourcePlugin, _DumpLayout

MESH_SUFFIXES: frozenset[str] = frozenset({".glb", ".gltf", ".obj", ".semodel", ".xmodel_export"})
IMAGE_SUFFIXES: frozenset[str] = frozenset({".dds", ".png", ".tga", ".iwi", ".jpg", ".jpeg"})

#: Filename suffixes that reveal a texture's role in Wraith/Greyhound exports.
#: These conventions are stable across the community tools.
SEMANTIC_SUFFIXES: tuple[tuple[str, Semantic], ...] = (
    ("_n", Semantic.NORMAL),
    ("_nml", Semantic.NORMAL),
    ("_normal", Semantic.NORMAL),
    ("_nog", Semantic.NORMAL),
    ("_s", Semantic.SPECULAR),
    ("_spc", Semantic.SPECULAR),
    ("_spec", Semantic.SPECULAR),
    ("_g", Semantic.GLOSS),
    ("_gloss", Semantic.GLOSS),
    ("_o", Semantic.OCCLUSION),
    ("_ao", Semantic.OCCLUSION),
    ("_e", Semantic.EMISSIVE),
    ("_glow", Semantic.EMISSIVE),
    ("_c", Semantic.COLOR),
    ("_col", Semantic.COLOR),
    ("_color", Semantic.COLOR),
    ("_d", Semantic.COLOR),
    ("_diffuse", Semantic.COLOR),
)


def semantic_from_filename(name: str) -> Semantic:
    """
    Guess a texture's role from its filename.

    Only used when no material binds the texture. It is a guess and is scored
    as one -- but getting normal maps out of the sRGB path matters enough that
    a documented convention beats treating everything as colour.
    """
    lowered = name.lower()
    for suffix, semantic in SEMANTIC_SUFFIXES:
        if lowered.endswith(suffix):
            return semantic
    return Semantic.UNKNOWN


class AssetDumpPlugin(OatSourcePlugin):
    """
    Converts from an already-extracted asset folder.

    Claims any engine, at the lowest priority, so a real fastfile plugin always
    wins when one applies.
    """

    engine = "*"
    label = "Extracted asset dump"
    priority = -100

    def __init__(self, engine_hint: str = "") -> None:
        self.engine_hint = engine_hint

    def claims(self, engine: str) -> bool:
        return True

    def capabilities(self) -> PluginCapabilities:
        return PluginCapabilities(
            fastfiles="none",
            models="full",
            materials="partial",
            images="full",
            entities="none",
            scripts="partial",
            world="none",
            collision="none",
            lighting="none",
            fx="none",
            sounds="metadata",
            animations="none",
            notes=[
                "An exported asset dump contains assets, not a map. There is no "
                "entity list, no worldspawn and no compiled world, so a port from "
                "here produces models, materials and textures that you then place "
                "yourself. Gameplay must be authored, not converted.",
                "Material data depends on what the exporter wrote. Where no "
                "material definition exists, texture roles are inferred from "
                "filename conventions and the resulting materials are marked "
                "low confidence.",
            ],
        )

    # ---- extraction is a no-op: the assets are already extracted ---------

    def extract(self, source: Path, destination: Path, context: Any) -> Result[Path]:
        findings = FindingLog()
        source = Path(source)

        if not source.is_dir():
            findings.emit(
                "DUMP_NOT_A_FOLDER",
                Category.EXTRACTION,
                Severity.FATAL,
                f"{source} is not a folder; an asset dump must be a directory",
            )
            return Result(value=None, findings=findings, confidence=0.0)

        findings.emit(
            "DUMP_IN_PLACE",
            Category.EXTRACTION,
            Severity.INFO,
            f"reading the asset dump at {source} in place; nothing is modified",
        )
        return Result(value=source, findings=findings, confidence=1.0)

    # ---- ingestion -------------------------------------------------------

    def ingest(self, extracted: Path, context: Any) -> Result[CodirPackage]:
        root = Path(extracted)
        layout = _DumpLayout(root)

        # An OpenAssetTools dump is fully structured; reuse the real ingester.
        if layout.xmodel.is_dir() and layout.materials.is_dir():
            result = super().ingest(root, context)
            if result.value is not None:
                result.findings.emit(
                    "DUMP_OAT_LAYOUT",
                    Category.EXTRACTION,
                    Severity.INFO,
                    "the dump has an OpenAssetTools layout, so full material and "
                    "model definitions were available",
                )
            return result

        return self._ingest_loose(root, context)

    def _ingest_loose(self, root: Path, context: Any) -> Result[CodirPackage]:
        """Ingest a Greyhound/Wraith-style or plain folder of assets."""
        findings = FindingLog()
        pkg = CodirPackage()
        engine = self.engine_hint or context.config.source_game or "unknown"
        pkg.source = SourceInfo(
            engine=engine,
            game_label=ENGINE_LABELS.get(engine, "Extracted assets"),
            confidence=0.5,
            map_name=context.config.source_map or root.name,
            map_type=context.config.source_map_type,
        )

        context.progress.stage("Normalise", "textures")
        self._collect_images(root, pkg, findings, context)

        context.progress.stage("Normalise", "meshes")
        self._collect_models(root, pkg, findings, context)

        context.progress.stage("Normalise", "materials")
        self._synthesise_materials(pkg, findings)

        from codport.plugins.audio import ingest_audio
        ingest_audio(root, pkg, findings)

        findings.emit(
            "DUMP_NO_GAMEPLAY",
            Category.ENTITY,
            Severity.WARNING,
            "this dump contains no entity list, so the ported map has no spawns, "
            "triggers or scripted objects",
            likely_cause="Exported asset dumps carry assets only; the map's entity "
                         "list lives in the fastfile that produced them.",
            suggested_fix="Place the converted models in Radiant and author the "
                          "gameplay layer, or source a map fastfile this tool can read.",
        )

        counts = pkg.counts()
        findings.emit(
            "INGEST_DONE",
            Category.EXTRACTION,
            Severity.INFO,
            "normalised " + ", ".join(f"{v} {k}" for k, v in counts.items() if v),
            detail=counts,
        )
        # Confidence is capped: we are inferring structure the exporter dropped.
        return Result(value=pkg, findings=findings, confidence=0.6)

    def _collect_images(
        self, root: Path, pkg: CodirPackage, findings: FindingLog, context: Any
    ) -> None:
        files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES]
        for i, path in enumerate(files):
            if i % 200 == 0:
                context.progress.progress(i, len(files), "textures")

            name = path.stem
            if name in pkg.images:
                continue

            semantic = semantic_from_filename(name)
            img = CodirImage(
                name=name,
                source_game=pkg.source.engine,
                source_path=str(path),
                file_path=str(path),
                semantic=semantic,
                byte_size=path.stat().st_size,
            )

            suffix = path.suffix.lower()
            if suffix == ".dds":
                info = read_dds_header(path)
                img.width, img.height = info.width, info.height
                img.format = info.format
                img.mip_levels = info.mip_levels
                img.has_alpha = info.has_alpha
            elif suffix == ".iwi":
                info = read_iwi_header(path)
                img.width, img.height = info.width, info.height
                img.format = info.format
                img.mip_levels = info.mip_levels
                img.extras["iwi_version"] = info.version
            else:
                self._pillow_dimensions(img, path)

            img.color_space = ColorSpace.LINEAR if semantic.is_linear else ColorSpace.SRGB
            if semantic is Semantic.UNKNOWN:
                img.notes.append(
                    "texture role could not be determined from the filename; "
                    "assumed colour, which is wrong for normal and specular maps"
                )
            pkg.images[name] = img

    def _collect_models(
        self, root: Path, pkg: CodirPackage, findings: FindingLog, context: Any
    ) -> None:
        files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in MESH_SUFFIXES]
        for i, path in enumerate(files):
            if i % 50 == 0:
                context.progress.progress(i, len(files), "meshes")

            name, level = _split_lod(path.stem)
            model = pkg.models.get(name)
            if model is None:
                model = CodirModel(
                    name=name, source_game=pkg.source.engine, source_path=str(path)
                )
                pkg.models[name] = model

            suffix = path.suffix.lower()
            lod = Lod(level=level, distance=float(level * 500), mesh_path=str(path))

            if suffix in (".glb", ".gltf"):
                stats = read_glb_stats(path)
                if stats.valid:
                    for prim in stats.primitives:
                        lod.surfaces.append(
                            SurfaceInfo(
                                index=prim.index,
                                material=prim.material,
                                vertex_count=prim.vertex_count,
                                face_count=prim.face_count,
                                has_normals=prim.has_normals,
                                has_tangents=prim.has_tangents,
                                has_uvs=prim.has_uvs,
                                has_weights=prim.has_joints,
                            )
                        )
                    lod.bounds = stats.bounds
                    if not model.bounds.valid or model.bounds.degenerate:
                        model.bounds = stats.bounds
            elif suffix == ".obj":
                self._obj_stats(path, lod)
            else:
                # SEModel and XMODEL_EXPORT carry everything needed, but the
                # linker cannot read them. Record the model so it appears in the
                # inventory, and say plainly that it needs converting first.
                model.notes.append(
                    f"{path.suffix} meshes cannot be linked into a BO2 fastfile "
                    "directly; convert them to GLB or OBJ first."
                )
                findings.emit(
                    "MDL_UNSUPPORTED_MESH_FORMAT",
                    Category.MODEL,
                    Severity.WARNING,
                    f"{name}: {path.suffix} is not a format the BO2 linker accepts",
                    source_asset=name,
                    suggested_fix="Re-export as GLB, or convert with Blender.",
                    detail={"path": str(path)},
                )

            model.lods.append(lod)
            model.lods.sort(key=lambda l: l.level)

        for model in pkg.models.values():
            for material in model.materials():
                model.ref("material", material)

    def _obj_stats(self, path: Path, lod: Lod) -> None:
        """
        Count an OBJ's geometry by scanning it.

        OBJ has no header, so this is the one mesh format that costs a full
        read. Done line-wise to keep memory flat on large exports.
        """
        verts = faces = 0
        materials: list[str] = []
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if line.startswith("v "):
                        verts += 1
                    elif line.startswith("f "):
                        # A polygon with N vertices is N-2 triangles.
                        faces += max(1, len(line.split()) - 3)
                    elif line.startswith("usemtl "):
                        m = line.split(None, 1)[1].strip()
                        if m and m not in materials:
                            materials.append(m)
        except OSError:
            return

        lod.surfaces.append(
            SurfaceInfo(
                index=0,
                material=materials[0] if materials else "",
                vertex_count=verts,
                face_count=faces,
                has_uvs=True,
            )
        )

    def _synthesise_materials(self, pkg: CodirPackage, findings: FindingLog) -> None:
        """
        Build materials from the names the meshes reference.

        A loose dump usually has no material definitions, only material *names*
        on the geometry plus a pile of textures. Matching them by name prefix is
        the best available reconstruction, and every material built this way is
        flagged so the fidelity report does not count it as a real conversion.
        """
        wanted: set[str] = set()
        for model in pkg.models.values():
            wanted.update(model.materials())

        for name in sorted(wanted):
            if not name or name in pkg.materials:
                continue

            mat = CodirMaterial(name=name, source_game=pkg.source.engine)
            mat.notes.append(
                "reconstructed from a mesh material name; the source dump had no "
                "material definition"
            )

            for image_name, img in pkg.images.items():
                if image_name.startswith(name) or name.startswith(image_name.rsplit("_", 1)[0]):
                    semantic = img.semantic if img.semantic is not Semantic.UNKNOWN else Semantic.COLOR
                    mat.textures.append(
                        TextureBinding(semantic=semantic, image=image_name, slot_name=str(semantic))
                    )
                    mat.ref("image", image_name)

            mat.surface_class = classify_surface(name)
            pkg.materials[name] = mat

        if wanted:
            findings.emit(
                "MAT_RECONSTRUCTED",
                Category.MATERIAL,
                Severity.NOTE,
                f"{len(wanted)} materials were reconstructed from mesh material names "
                "because the dump contained no material definitions",
                likely_cause="Exported asset dumps rarely preserve material definitions.",
                suggested_fix="Review the texture bindings on the Material Converter page.",
                confidence=0.4,
            )


def _split_lod(stem: str) -> tuple[str, int]:
    """
    Split `name_LOD2` / `name_lod2` into ("name", 2).

    Both Wraith and OpenAssetTools use this convention, so honouring it keeps
    a model's LOD chain together instead of importing four separate models.
    """
    lowered = stem.lower()
    for marker in ("_lod", "-lod"):
        index = lowered.rfind(marker)
        if index == -1:
            continue
        tail = stem[index + len(marker):]
        if tail.isdigit():
            return stem[:index], int(tail)
    return stem, 0
