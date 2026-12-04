"""
Reader for the codport world package: a decoded source map world.

A compiled COD map keeps what you see (`GfxWorld`), what you collide with
(`clipMap_t`), its lights (`ComWorld`) and what runs (`MapEnts`) in four
separate assets that only mean anything together. Nothing public could read
them, which is why earlier ports had to *infer* a world - floors clustered out
of AI path nodes, collision fitted to model bounds - instead of carrying the
real one across.

The world package is the output of the T5 dumpers added to the vendored
OpenAssetTools fork (`vendor/oat-src/src/ObjWriting/Game/T5/World`). One
directory per map::

    worldpkg/<flattened asset name>/
        gfxworld.json      structure, references, small arrays
        gfx_verts.bin      60 bytes per vertex
        gfx_indices.bin    uint16 index buffer
        gfx_surfaces.bin   56 bytes per surface
        gfx_smodels.bin    108 bytes per static model placement
        clipmap.json       collision structure
        clip_*.bin         collision buffers
        comworld.json      primary lights
        mapents.ents       entity text

Two rules make this module cheap to use:

* **Buffers stay opaque.** A map has hundreds of thousands of vertices, and
  the conversion this feeds only needs to *rewrite material names*, never
  vertex bytes. So blobs are described, checked and copied - not parsed -
  unless something actually asks for records.
* **The manifest is authoritative, and is checked against the files.** Every
  blob states its record count and stride; `validate()` fails loudly when a
  file size disagrees or an index points outside the buffer it references. A
  truncated package is a detectable error rather than a map that loads with
  holes in it.
"""

from __future__ import annotations

import json
import struct
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Package layout version written by the dumpers. Mirrors `world_package::VERSION`.
PACKAGE_VERSION = 1

#: Directory name the dumpers group packages under, inside an OAT dump root.
PACKAGE_ROOT = "worldpkg"


# ---------------------------------------------------------------------------
# Record layouts.
#
# These mirror the `#pragma pack(1)` structs in the C++ dumpers byte for byte.
# "<" both fixes little-endian and disables native alignment padding, which is
# what keeps these sizes equal to the C++ `static_assert`s.
# ---------------------------------------------------------------------------

#: pos3f normal3f tangent3f binormalSign color4u8 texCoord2f lmapCoord2f
VERTEX = struct.Struct("<3f3f3f f 4B 2f 2f")

#: materialIndex firstVertex vertexCount triCount baseIndex lightmap probe light flags
#: himipRadiusSq vertexLayerData stream2ByteOffset mins3f maxs3f
SURFACE = struct.Struct("<I i H H i b b b B f i i 3f 3f")

#: modelIndex flags cullDist origin3f axis9f scale lightingHandle probe light
#: instMins3f instMaxs3f lightingOrigin3f groundLighting4u8
SMODEL = struct.Struct("<I i f 3f 9f f H b b 3f 3f 3f 4B")

#: normal3f dist type signbits pad2
PLANE = struct.Struct("<3f f B B 2x")

#: planeIndex cflags sflags
BRUSHSIDE = struct.Struct("<i i i")

#: mins3f contents maxs3f sideCount firstSide axialCflags6i axialSflags6i vertCount firstVert pad4
BRUSH = struct.Struct("<3f i 3f I i 6i 6i I i 4x")

#: planeIndex child0 child1
NODE = struct.Struct("<i i i")

#: firstCollAabbIndex collAabbCount brushContents terrainContents mins3f maxs3f leafBrushNode cluster pad2
LEAF = struct.Struct("<H H i i 3f 3f i h 2x")

#: mins3f maxs3f radius + leaf
SUBMODEL = struct.Struct("<3f 3f f H H i i 3f 3f i h 2x")

#: modelIndex origin3f invScaledAxis9f absmin3f absmax3f
CLIP_SMODEL = struct.Struct("<I 3f 9f 3f 3f")

#: triCount borderCount firstTri nuinds fuind firstBorder
PARTITION = struct.Struct("<6i")

#: distEq3f zBase zSlope start length
BORDER = struct.Struct("<3f 4f")

#: origin3f materialIndex childCount halfSize3f index
CLIP_AABB_TREE = struct.Struct("<3f H H 3f i")

#: uint16 brush index, one per entry of the shared leaf-brush list
LEAF_BRUSH = struct.Struct("<H")

_EXPECTED_SIZES = {
    "LEAF_BRUSH": (LEAF_BRUSH, 2),
    "VERTEX": (VERTEX, 60),
    "SURFACE": (SURFACE, 56),
    "SMODEL": (SMODEL, 108),
    "PLANE": (PLANE, 20),
    "BRUSHSIDE": (BRUSHSIDE, 12),
    "BRUSH": (BRUSH, 96),
    "NODE": (NODE, 12),
    "LEAF": (LEAF, 44),
    "SUBMODEL": (SUBMODEL, 72),
    "CLIP_SMODEL": (CLIP_SMODEL, 76),
    "PARTITION": (PARTITION, 24),
    "BORDER": (BORDER, 28),
    "CLIP_AABB_TREE": (CLIP_AABB_TREE, 32),
}

# A layout that silently disagrees with the writer would decode every field at
# the wrong offset and still "work", so the agreement is asserted at import.
for _name, (_layout, _size) in _EXPECTED_SIZES.items():
    if _layout.size != _size:
        raise AssertionError(f"world package layout {_name} is {_layout.size} bytes, expected {_size}")


class WorldPackageError(Exception):
    """A package is missing, unreadable, or structurally inconsistent."""


@dataclass(frozen=True, slots=True)
class Blob:
    """
    One binary side-car, described by the manifest and located on disk.

    `count` and `stride` come from the manifest; `path` may not exist when the
    source world simply had none of this array (a map with no static models has
    no `gfx_smodels.bin`), which is why `present` is separate from `valid`.
    """

    name: str
    path: Path
    count: int
    stride: int

    @property
    def present(self) -> bool:
        return self.count > 0 and self.path.is_file()

    @property
    def expected_bytes(self) -> int:
        return self.count * self.stride

    @property
    def actual_bytes(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return -1

    def read(self) -> bytes:
        """Whole blob as bytes. Used for pass-through copies into a target package."""
        if not self.present:
            return b""
        return self.path.read_bytes()

    def records(self, layout: struct.Struct, *, prefix: bool = False) -> Iterator[tuple[Any, ...]]:
        """
        Decodes records one at a time.

        `iter_unpack` streams rather than materialising a list, because a large
        map's vertex buffer would otherwise be a few hundred megabytes of Python
        tuples for no reason.

        `prefix` reads `layout` from the front of longer records: a dumper that
        appends fields keeps the ones before them where they were.
        """
        if not self.present:
            return
        if layout.size != self.stride and not (prefix and self.stride > layout.size):
            raise WorldPackageError(
                f"{self.name}: manifest stride {self.stride} does not match layout {layout.size}"
            )
        data = self.path.read_bytes()
        if self.stride == layout.size:
            usable = len(data) - (len(data) % layout.size)
            yield from layout.iter_unpack(data[:usable])
            return
        for at in range(0, len(data) - self.stride + 1, self.stride):
            yield layout.unpack_from(data, at)


@dataclass(slots=True)
class StaticModelPlacement:
    """
    One prop the world positions, decoded from a `gfx_smodels.bin` record.

    `model_index` indexes the world's own model table rather than naming the
    model, so a placement is meaningless without `WorldPackage.model_names()`.
    """

    model_index: int
    flags: int
    cull_dist: float
    origin: tuple[float, float, float]
    axis: tuple[float, ...]
    """Row-major 3x3: forward, left, up."""
    scale: float
    #: The source's reflection probe and primary light for this prop (-1 when unknown).
    reflection_probe: int = -1
    primary_light: int = -1

    @classmethod
    def from_record(cls, record: tuple[Any, ...]) -> "StaticModelPlacement":
        return cls(
            model_index=int(record[0]),
            flags=int(record[1]),
            cull_dist=float(record[2]),
            origin=(float(record[3]), float(record[4]), float(record[5])),
            axis=tuple(float(v) for v in record[6:15]),
            scale=float(record[15]),
            reflection_probe=int(record[17]) & 0xFF if len(record) > 18 else -1,
            primary_light=int(record[18]) & 0xFF if len(record) > 18 else -1,
        )


def _blob(directory: Path, section: Any, default_name: str = "") -> Blob:
    """Builds a Blob from a manifest section of the form {count, file, stride}."""
    if not isinstance(section, dict):
        return Blob(default_name, directory / default_name, 0, 0)
    name = str(section.get("file") or default_name)
    return Blob(
        name=name,
        path=directory / name if name else directory,
        count=int(section.get("count") or 0),
        stride=int(section.get("stride") or 0),
    )


@dataclass(slots=True)
class WorldPackage:
    """
    A decoded source world, ready to be translated to a target.

    Every field is optional because packages are written per asset: a zone may
    contain a GfxWorld but no ComWorld, and that is a real (if dim) map rather
    than a broken package.
    """

    directory: Path
    gfx: dict[str, Any] | None = None
    clip: dict[str, Any] | None = None
    com: dict[str, Any] | None = None
    entity_string: str | None = None
    notes: list[str] = field(default_factory=list)

    # -- loading ----------------------------------------------------------

    @classmethod
    def load(cls, directory: Path) -> "WorldPackage":
        directory = Path(directory)
        if not directory.is_dir():
            raise WorldPackageError(f"no world package directory at {directory}")

        # A Black Ops II world's vertices are read from the raw stream, surface by surface, before anything
        # uses them (codport.formats.t6_world_vertices): the dumper's records put a third of them at NaN.
        from codport.formats.t6_world_vertices import repack

        try:
            repacked = repack(directory)
        except (OSError, ValueError, struct.error) as exc:
            repacked = None
            repack_error = f"{type(exc).__name__}: {exc}"
        else:
            repack_error = ""

        pkg = cls(directory=directory)
        if repacked:
            pkg.notes.append(f"Black Ops II vertices decoded surface by surface: {repacked}")
        if repack_error:
            pkg.notes.append(f"Black Ops II vertices could not be repacked: {repack_error}")
        pkg.gfx = _read_manifest(directory / "gfxworld.json")
        pkg.clip = _read_manifest(directory / "clipmap.json")
        pkg.com = _read_manifest(directory / "comworld.json")

        ents = directory / "mapents.ents"
        if ents.is_file():
            # Entity strings are ASCII with embedded quotes; a stray byte from a
            # localised map must not abort the whole load.
            pkg.entity_string = ents.read_text(encoding="utf-8", errors="replace")

        if pkg.gfx is None and pkg.clip is None:
            raise WorldPackageError(f"{directory} has neither gfxworld.json nor clipmap.json")

        for manifest in (pkg.gfx, pkg.clip, pkg.com):
            if manifest is None:
                continue
            version = manifest.get("codportWorldPackage")
            if version != PACKAGE_VERSION:
                pkg.notes.append(
                    f"package version {version!r} differs from expected {PACKAGE_VERSION}"
                )
        return pkg

    @classmethod
    def discover(cls, dump_root: Path) -> list["WorldPackage"]:
        """
        Finds every package under an OAT dump directory.

        Searched recursively: the Unlinker's output layout puts the dump root at
        a different depth depending on how it was invoked, and a port that
        silently found no world is exactly the failure this project keeps
        re-learning to detect early.
        """
        dump_root = Path(dump_root)
        found: list[WorldPackage] = []
        seen: set[Path] = set()

        for marker in sorted(dump_root.rglob("gfxworld.json")) + sorted(dump_root.rglob("clipmap.json")):
            directory = marker.parent
            if directory in seen:
                continue
            seen.add(directory)
            try:
                found.append(cls.load(directory))
            except WorldPackageError:
                continue
        return found

    # -- identity ---------------------------------------------------------

    @property
    def asset_name(self) -> str:
        for manifest in (self.gfx, self.clip, self.com):
            if manifest and manifest.get("name"):
                return str(manifest["name"])
        return self.directory.name.replace("@", "/")

    @property
    def map_name(self) -> str:
        """Bare map name, e.g. "mp_area51" from "maps/mp/mp_area51.d3dbsp"."""
        stem = self.asset_name.rsplit("/", 1)[-1]
        for suffix in (".d3dbsp", ".bsp"):
            if stem.endswith(suffix):
                return stem[: -len(suffix)]
        return stem

    @property
    def source_game(self) -> str:
        for manifest in (self.gfx, self.clip, self.com):
            if manifest and manifest.get("sourceGame"):
                return str(manifest["sourceGame"])
        return ""

    @property
    def bounds(self) -> tuple[list[float], list[float]]:
        if self.gfx and isinstance(self.gfx.get("bounds"), dict):
            b = self.gfx["bounds"]
            return list(b.get("mins") or [0.0] * 3), list(b.get("maxs") or [0.0] * 3)
        return [0.0] * 3, [0.0] * 3

    # -- graphics ---------------------------------------------------------

    @property
    def vertices(self) -> Blob:
        return _blob(self.directory, (self.gfx or {}).get("vertices"), "gfx_verts.bin")

    @property
    def indices(self) -> Blob:
        return _blob(self.directory, (self.gfx or {}).get("indices"), "gfx_indices.bin")

    @property
    def vertex_layer_data(self) -> Blob:
        """Black Ops' layered-surface stream (each extra layer's UVs and normal transform), as bytes."""
        return _blob(self.directory, (self.gfx or {}).get("vertexLayerData"), "gfx_vld.bin")

    @property
    def surfaces(self) -> Blob:
        return _blob(self.directory, (self.gfx or {}).get("surfaces"), "gfx_surfaces.bin")

    @property
    def static_models(self) -> Blob:
        return _blob(self.directory, (self.gfx or {}).get("staticModels"), "gfx_smodels.bin")

    @property
    def materials(self) -> list[str]:
        return list((self.gfx or {}).get("materials") or [])

    @property
    def models(self) -> list[str]:
        return list((self.gfx or {}).get("models") or [])

    def model_names(self) -> list[str]:
        """
        The world's model table, which static model placements index into.

        Order is significant: a placement stores an index, not a name.
        """
        return self.models

    def read_static_models(self) -> Iterator["StaticModelPlacement"]:
        """
        Every prop the world positions.

        These are not entities. A Call of Duty map keeps a handful of props in the
        entity list and the overwhelming majority here, so a port that reads only
        entities recovers almost none of the map's scenery.
        """
        # Black Ops II's dumper appends invScaleSq, colorsIndex, visibility and the SH lighting
        # (140 bytes); the 108 before them are this layout.
        for record in self.static_models.records(SMODEL, prefix=True):
            yield StaticModelPlacement.from_record(record)

    @property
    def triangle_count(self) -> int:
        """
        Total triangles across all world surfaces.

        Taken from the dumper's own tally rather than recomputed, so a mismatch
        against the surface records is something `validate()` can report instead
        of something that quietly disappears.
        """
        return int(((self.gfx or {}).get("surfaces") or {}).get("triangleTotal") or 0)

    @property
    def lightmaps(self) -> list[dict[str, str]]:
        return list(((self.gfx or {}).get("lighting") or {}).get("lightmaps") or [])

    @property
    def brush_models(self) -> list[dict[str, Any]]:
        return list((self.gfx or {}).get("brushModels") or [])

    @property
    def cells(self) -> list[dict[str, Any]]:
        return list((self.gfx or {}).get("cells") or [])

    # -- collision --------------------------------------------------------

    @property
    def clip_planes(self) -> Blob:
        return _blob(self.directory, (self.clip or {}).get("planes"), "clip_planes.bin")

    @property
    def clip_brush_sides(self) -> Blob:
        return _blob(self.directory, (self.clip or {}).get("brushSides"), "clip_brushsides.bin")

    @property
    def clip_brushes(self) -> Blob:
        return _blob(self.directory, (self.clip or {}).get("brushes"), "clip_brushes.bin")

    @property
    def clip_materials(self) -> list[dict[str, Any]]:
        return list((self.clip or {}).get("materials") or [])

    # The collision BSP. T5 packages keep the leaf-brush tree under `tree`; the T6
    # dumper writes `leafBrushNodes` and `leafBrushes` at the top level. Both are
    # read, so a source and a target package answer the same questions.

    @property
    def clip_nodes(self) -> Blob:
        return _blob(self.directory, ((self.clip or {}).get("tree") or {}).get("nodes"), "clip_nodes.bin")

    @property
    def clip_leafs(self) -> Blob:
        return _blob(self.directory, ((self.clip or {}).get("tree") or {}).get("leafs"), "clip_leafs.bin")

    @property
    def clip_leaf_brushes(self) -> Blob:
        clip = self.clip or {}
        section = ((clip.get("tree") or {}).get("leafBrushes")) or clip.get("leafBrushes")
        return _blob(self.directory, section, "clip_leafbrushes.bin")

    @property
    def clip_brush_verts(self) -> Blob:
        clip = self.clip or {}
        section = ((clip.get("triSoup") or {}).get("brushVerts")) or clip.get("brushVerts")
        return _blob(self.directory, section, "clip_brushverts.bin")

    @property
    def clip_verts(self) -> Blob:
        return _blob(self.directory, ((self.clip or {}).get("triSoup") or {}).get("verts"), "clip_verts.bin")

    @property
    def clip_tri_indices(self) -> Blob:
        return _blob(self.directory, ((self.clip or {}).get("triSoup") or {}).get("triIndices"), "clip_triindices.bin")

    @property
    def clip_submodels(self) -> Blob:
        return _blob(self.directory, (self.clip or {}).get("subModels"), "clip_cmodels.bin")

    @property
    def clip_leaf_brush_nodes(self) -> list[dict[str, Any]]:
        clip = self.clip or {}
        return list(((clip.get("tree") or {}).get("leafBrushNodes")) or clip.get("leafBrushNodes") or [])

    @property
    def clip_static_models(self) -> Blob:
        """Collision placements of xmodels: the props the source map made solid."""
        return _blob(self.directory, (self.clip or {}).get("staticModels"), "clip_staticmodels.bin")

    @property
    def clip_model_names(self) -> list[str]:
        """The clipmap's own model table, which `clip_static_models` records index."""
        return list((self.clip or {}).get("models") or [])

    def read_static_model_collision(self) -> dict[int, dict[str, Any]]:
        """
        What each collision placement's xmodel collides as, by clip model index.

        Written by world Unlinkers that dump `clip_smodel_collision.json`. An older
        package yields an empty mapping, which means "not recorded", not "no collision".
        """
        section = (self.clip or {}).get("staticModelCollision")
        if not isinstance(section, dict):
            return {}
        path = self.directory / str(section.get("file") or "clip_smodel_collision.json")
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise WorldPackageError(f"{path.name}: unreadable ({exc})") from exc
        return {int(entry["index"]): entry for entry in data.get("models") or [] if "index" in entry}

    @property
    def collision_triangle_count(self) -> int:
        return int(((self.clip or {}).get("triSoup") or {}).get("triCount") or 0)

    # -- lighting ---------------------------------------------------------

    @property
    def primary_lights(self) -> list[dict[str, Any]]:
        return list((self.com or {}).get("primaryLights") or [])

    @property
    def sun(self) -> dict[str, Any]:
        return dict(((self.gfx or {}).get("lighting") or {}).get("sunParse") or {})

    @property
    def light_grid(self) -> dict[str, Any]:
        return dict((self.gfx or {}).get("lightGrid") or {})

    # -- verification -----------------------------------------------------

    def all_blobs(self) -> list[Blob]:
        blobs = [self.vertices, self.indices, self.surfaces, self.static_models]
        blobs += [self.clip_planes, self.clip_brush_sides, self.clip_brushes]

        gfx = self.gfx or {}
        blobs.append(_blob(self.directory, gfx.get("planes"), "gfx_planes.bin"))

        tri_soup = (self.clip or {}).get("triSoup") or {}
        for key, default in (
            ("verts", "clip_verts.bin"),
            ("brushVerts", "clip_brushverts.bin"),
            ("triIndices", "clip_triindices.bin"),
            ("uinds", "clip_uinds.bin"),
            ("partitions", "clip_partitions.bin"),
            ("borders", "clip_borders.bin"),
            ("aabbTrees", "clip_aabbtrees.bin"),
        ):
            blobs.append(_blob(self.directory, tri_soup.get(key), default))

        tree = (self.clip or {}).get("tree") or {}
        for key, default in (
            ("nodes", "clip_nodes.bin"),
            ("leafs", "clip_leafs.bin"),
            ("leafBrushes", "clip_leafbrushes.bin"),
            ("leafSurfaces", "clip_leafsurfaces.bin"),
        ):
            blobs.append(_blob(self.directory, tree.get(key), default))

        for key, default in (("subModels", "clip_cmodels.bin"), ("staticModels", "clip_staticmodels.bin")):
            blobs.append(_blob(self.directory, (self.clip or {}).get(key), default))

        return [b for b in blobs if b.count > 0]

    def validate(self) -> list[str]:
        """
        Structural check of the package. Empty result means consistent.

        This is the acceptance test the project's own audit asked for: counts and
        bounds must agree, and a truncated or mis-strided buffer must be rejected
        rather than half-read. Every problem is reported, not just the first,
        because one bad dump usually breaks several arrays at once.
        """
        problems: list[str] = []

        for blob in self.all_blobs():
            if blob.stride <= 0:
                problems.append(f"{blob.name}: manifest gives no record stride")
                continue
            if not blob.path.is_file():
                problems.append(f"{blob.name}: manifest declares {blob.count} records but the file is missing")
                continue
            actual = blob.actual_bytes
            if actual != blob.expected_bytes:
                problems.append(
                    f"{blob.name}: {actual} bytes on disk, manifest implies "
                    f"{blob.count}x{blob.stride}={blob.expected_bytes}"
                )

        problems.extend(self._validate_surfaces())
        problems.extend(self._validate_brushes())
        problems.extend(self._validate_bounds())
        return problems

    def _validate_surfaces(self) -> list[str]:
        """Every surface must address vertices and indices that actually exist."""
        problems: list[str] = []
        surfaces, vertices, indices = self.surfaces, self.vertices, self.indices
        if not surfaces.present:
            return problems

        material_count = len(self.materials)
        triangles = 0
        for number, record in enumerate(surfaces.records(SURFACE)):
            material_index, first_vertex, vertex_count, tri_count, base_index = record[0:5]
            triangles += tri_count

            if material_count and material_index >= material_count:
                problems.append(f"surface {number}: material index {material_index} outside table of {material_count}")
            if vertices.count and first_vertex + vertex_count > vertices.count:
                problems.append(
                    f"surface {number}: vertices {first_vertex}..{first_vertex + vertex_count} "
                    f"exceed buffer of {vertices.count}"
                )
            if indices.count and base_index + tri_count * 3 > indices.count:
                problems.append(
                    f"surface {number}: indices {base_index}..{base_index + tri_count * 3} "
                    f"exceed buffer of {indices.count}"
                )
            if len(problems) > 64:
                problems.append("... further surface problems suppressed")
                return problems

        declared = self.triangle_count
        if declared and declared != triangles:
            problems.append(f"surface triangle total {triangles} disagrees with manifest {declared}")
        return problems

    def _validate_brushes(self) -> list[str]:
        """Brush sides and their planes must resolve; an unresolved plane is corruption."""
        problems: list[str] = []

        unresolved = int((self.clip or {}).get("unresolvedBrushSidePlanes") or 0)
        if unresolved:
            problems.append(f"{unresolved} brush sides reference a plane outside the plane array")

        brushes, sides, planes = self.clip_brushes, self.clip_brush_sides, self.clip_planes
        if not brushes.present:
            return problems

        for number, record in enumerate(brushes.records(BRUSH)):
            side_count, first_side = record[7], record[8]
            if side_count and sides.count and (first_side < 0 or first_side + side_count > sides.count):
                problems.append(
                    f"brush {number}: sides {first_side}..{first_side + side_count} exceed {sides.count}"
                )
            if len(problems) > 64:
                problems.append("... further brush problems suppressed")
                return problems

        if sides.present and planes.count:
            for number, (plane_index, _cflags, _sflags) in enumerate(sides.records(BRUSHSIDE)):
                if plane_index >= planes.count:
                    problems.append(f"brush side {number}: plane index {plane_index} outside {planes.count}")
                    if len(problems) > 64:
                        problems.append("... further brush side problems suppressed")
                        break
        return problems

    def _validate_bounds(self) -> list[str]:
        mins, maxs = self.bounds
        if len(mins) != 3 or len(maxs) != 3:
            return ["world bounds are not two 3-component vectors"]
        if all(a == 0.0 for a in mins) and all(b == 0.0 for b in maxs):
            # A real map always has extent. Zero bounds mean the GfxWorld header
            # was not read, which would place every later decision on sand.
            return ["world bounds are empty"]
        if any(a > b for a, b in zip(mins, maxs, strict=True)):
            return [f"world bounds are inverted: mins={mins} maxs={maxs}"]
        return []

    # -- reporting --------------------------------------------------------

    def summary(self) -> dict[str, Any]:
        """Compact description for reports, logs and the fidelity denominator."""
        mins, maxs = self.bounds
        return {
            "asset": self.asset_name,
            "map": self.map_name,
            "source_game": self.source_game,
            "bounds": {"mins": mins, "maxs": maxs},
            "vertex_count": self.vertices.count,
            "index_count": self.indices.count,
            "surface_count": self.surfaces.count,
            "triangle_count": self.triangle_count,
            "static_model_count": self.static_models.count,
            "material_count": len(self.materials),
            "model_count": len(self.models),
            "brush_model_count": len(self.brush_models),
            "cell_count": len(self.cells),
            "lightmap_count": len(self.lightmaps),
            "primary_light_count": len(self.primary_lights),
            "collision": {
                "brush_count": self.clip_brushes.count,
                "brush_side_count": self.clip_brush_sides.count,
                "plane_count": self.clip_planes.count,
                "triangle_count": self.collision_triangle_count,
                "material_count": len(self.clip_materials),
            },
            "has_light_grid": bool(self.light_grid.get("entryCount")),
            "has_entities": bool(self.entity_string),
            "notes": list(self.notes),
        }


def _read_manifest(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorldPackageError(f"{path.name} is not readable JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise WorldPackageError(f"{path.name} does not contain a JSON object")
    return data
