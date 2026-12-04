"""
Turn a decoded source world into world-compiler input.

This is the bridge between the world package the dumpers produce and the glTF the
Black Ops II world backend consumes. Before it existed, the backend was fed floors
clustered out of AI path-node heights and the props a map places -- so a port had
the map's *contents* in roughly the right spots but none of its architecture.

Four facts about the data shape everything here, and all four were measured rather
than assumed (see docs/WORLD_PORTING.md):

**Surfaces share vertex ranges.** On mp_area51, 6,217 surfaces reference only 675
distinct ``(firstVertex, vertexCount)`` batches -- one batch is shared by 316
surfaces. Indices are relative to the surface's ``firstVertex``, and the index
spans are disjoint and tile the whole buffer exactly. Summing per-surface
``vertexCount`` gives 23.8 million against a 234,312-vertex buffer, so treating
each surface as self-contained produces a 762 MB glTF instead of an 11 MB one.

**The compiler appends vertices per primitive.** ``BSPCreator`` sets
``indexOfFirstVertex = vertices.size()`` and then pushes every vertex of the
primitive, with no sharing between primitives. Emitting one primitive per
(batch, material) pair would therefore duplicate a batch once per material using
it. So groups are keyed on the **material alone** and each group carries only the
vertices its own triangles touch, remapped to a local range.

**Local indices are 16-bit.** A group is split once it reaches 65,535 distinct
vertices.

**Collision is a separate file with a hard cap.** If ``map_col.gltf`` is absent the
compiler builds collision from the graphics glTF, and ``ClipMapLinker`` refuses
more than 65,535 collision vertices. Feeding 234k world vertices as graphics with
no collision file therefore fails the build. The source map's own collision
triangle soup is the right input and it fits: mp_area51's is 15,814 vertices.
"""

from __future__ import annotations

import re
import math
import struct
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Container, Mapping

from codport.core.errors import Category, FindingLog, Severity
from codport.formats.worldpkg import CLIP_AABB_TREE, PARTITION, SURFACE, VERTEX, WorldPackage

#: GfxSurface flag bits, the same in Black Ops and Black Ops II (T6_Assets.h; Black Ops' own
#: shadowcasters carry 0x09, its sky 0x05, and stock mp_nuketown_2020's shadowcasters 0x19).
SURFACE_CASTS_SUN_SHADOW = 0x01
SURFACE_HAS_PRIMARY_LIGHT_CONFLICT = 0x02
SURFACE_NO_DRAW = 0x08
#: The bits a ported surface keeps from its source surface. The world compiler used to derive
#: every surface's flags from its material alone, so none kept NO_DRAW -- zombie_coast's 49
#: `wc/shadowcaster` surfaces, invisible light blockers in window openings and wall holes, drew
#: their cyan editor texture -- and none cast into the sun shadow map (6,310 of 7,134 do in
#: the source). Sky (0x04) is not carried: sky surfaces are left to the skybox model.
CARRIED_SURFACE_FLAGS = SURFACE_CASTS_SUN_SHADOW | SURFACE_HAS_PRIMARY_LIGHT_CONFLICT | SURFACE_NO_DRAW


def is_world_sky_techset(techset: str) -> bool:
    """
    Whether a source technique set draws a world sky surface (`wc_sky`).

    The skybox model's own material (`mc_sky_cubemap_hdr`) and the post effect
    `glow_apply_sky_bleed` also mention the sky, but neither is a world surface.
    """
    return techset.lower().startswith("wc_sky")

#: A glTF primitive's indices are unsigned 16-bit, so a group cannot reference
#: more distinct vertices than this. The compiler's own surface records use the
#: same width.
MAX_GROUP_VERTICES = 65535

#: `ClipMapLinker` rejects a collision world with more vertices than this.
MAX_COLLISION_VERTICES = 65535

#: The world compiler counts faces in 16 bits too, per primitive, and throws
#: rather than truncating. Collision is split across primitives to respect it.
MAX_COLLISION_FACES = 65535

#: Engine-generated world materials name their layers in brackets:
#: ``*0n_1(wc/mp_b_metal_black_trim:wc/decal_yellow_strip_rect)``.
_LAYERS = re.compile(r"\(([^)]*)\)")


def world_material_layers(name: str) -> list[str]:
    """
    The layer materials a generated world material blends, outermost first.

    Returns an empty list for a plain material name, which is the common case for
    the 134 of mp_area51's 616 world materials that are not layered.
    """
    match = _LAYERS.search(name)
    if not match:
        return []
    return [part for part in match.group(1).split(":") if part]


def resolve_world_material(name: str, known: Container[str]) -> tuple[str | None, bool]:
    """
    Map a source world material onto something that was actually converted.

    Returns ``(name, collapsed)``. `collapsed` is True when a layered material was
    reduced to its base layer, which is a real loss of fidelity worth reporting:
    the decals and blend layers painted over the base do not come across.

    Measured on mp_area51: 134 of 616 world materials are present verbatim and all
    482 of the remaining layered ones have their base layer present, so every
    world surface resolves to a real material.
    """
    if name in known:
        return name, False

    layers = world_material_layers(name)
    for layer in layers:
        if layer in known:
            return layer, True

    return None, False


def _finite_corners(vertex_data: bytes, indices) -> bool:
    """
    Every corner of a triangle at a real position. A decoded world can hold vertices whose position is
    NaN (Black Ops II's la_2 has a few on two surfaces the game never draws); written into the world glTF
    they make its JSON unreadable and the compiler refuses the whole map.
    """
    for index in indices:
        x, y, z = struct.unpack_from("<3f", vertex_data, index * VERTEX.size)
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            return False
    return True


@dataclass(frozen=True, slots=True)
class _Layer:
    """One extra layer of a layered source material, drawn as its own blended copy."""

    index: int
    material: str
    uv_offset: int


@dataclass(frozen=True, slots=True)
class _LayerPlan:
    base: str
    stride: int
    layers: list[_Layer]


@dataclass(slots=True)
class SurfaceGroup:
    """One glTF primitive: a material plus the geometry drawn with it."""

    material: str
    positions: list[tuple[float, float, float]] = field(default_factory=list)
    normals: list[tuple[float, float, float]] = field(default_factory=list)
    uvs: list[tuple[float, float]] = field(default_factory=list)
    lmap_uvs: list[tuple[float, float]] = field(default_factory=list)
    """Lightmap coordinates. Carried separately from `uvs` because the world
    backend writes them into their own packed field, and because writing zeros
    there -- which is what it did -- is why a ported map has no baked lighting."""
    indices: list[int] = field(default_factory=list)
    #: Vertex colour, R, G, B, A bytes in Black Ops II's order (R8G8B8A8_UNORM). Both games' world
    #: shaders multiply by it and blend layers take their alpha from it; a layer copy of a layered
    #: surface (`codport.convert.world_layers`) carries its weight here.
    colors: list[tuple[int, int, int, int]] = field(default_factory=list)
    #: The source primary light every surface in the group names, when groups are split by
    #: light (the source's lights are carried); -1 otherwise.
    primary_light: int = -1
    #: The source reflection probe likewise; -1 when not split by probe.
    reflection_probe: int = -1
    #: The `CARRIED_SURFACE_FLAGS` bits every surface in the group has in the source; -1 when
    #: the geometry did not come from a decoded source world.
    surface_flags: int = -1
    #: The source lightmap every surface in the group bakes into, when groups are split by lightmap; -1 otherwise.
    lightmap_index: int = -1

    @property
    def triangle_count(self) -> int:
        return len(self.indices) // 3


@dataclass(slots=True)
class CollisionMesh:
    """The source map's collision triangle soup, ready to emit."""

    positions: list[tuple[float, float, float]] = field(default_factory=list)
    indices: list[int] = field(default_factory=list)
    #: Per triangle, an index into `materials`, or -1 where the source records none.
    triangle_materials: list[int] = field(default_factory=list)
    #: The source clipmap's materials: `name`, `surfaceFlags`, `contentFlags`.
    materials: list[dict[str, Any]] = field(default_factory=list)
    #: Per triangle, the source collision partition it belongs to, or -1 where none is recorded.
    triangle_partitions: list[int] = field(default_factory=list)

    @property
    def triangle_count(self) -> int:
        return len(self.indices) // 3

    def partition_runs(self) -> list[int]:
        """
        Triangle counts of the collision partitions, in the order the world compiler builds them.

        Black Ops II collides a player against each collision partition's hull, so a partition must
        be a small local patch. The OAT world linker grouped every `trisPerPartition` consecutive
        triangles of a surface -- and a surface is one material map-wide -- so on zombie_coast hulls
        spanned hundreds of units of open air: players floated and hit invisible walls (2026-09-18).
        The OAT fork reads these counts from `BSP/map_partitions.bin` instead.

        The linker builds collision in the order this mesh is emitted (`material_chunks`: materials
        first-seen, source order within, split into chunks; each chunk is its own surface), which
        was checked against a built clipmap. A run ends where the source partition changes, at a
        chunk boundary and at 255 triangles; triangles with no source partition are one apiece.
        """
        if len(self.triangle_partitions) != self.triangle_count or len(self.triangle_materials) != self.triangle_count:
            return []
        grouped: dict[int, list[int]] = {}
        for triangle, material in enumerate(self.triangle_materials):
            grouped.setdefault(material, []).append(triangle)
        runs: list[int] = []
        for triangles in grouped.values():
            indices = [i for t in triangles for i in self.indices[3 * t:3 * t + 3]]
            sizes = [len(chunk) // 3 for _, chunk in CollisionMesh(positions=self.positions, indices=indices).chunks()]
            at = 0
            for size in sizes:
                current, count = None, 0
                for t in triangles[at:at + size]:
                    partition = self.triangle_partitions[t]
                    if count and (partition != current or partition < 0 or count == 255):
                        runs.append(count)
                        count = 0
                    current = partition
                    count += 1
                if count:
                    runs.append(count)
                at += size
        return runs

    def material_chunks(self) -> list[tuple[int, list[tuple[float, float, float]], list[int]]]:
        """
        `chunks`, grouped first by source material: `(material, positions, indices)`.

        A primitive carries one material and the material carries the flags. One primitive for
        everything gave mp_nuked v26 a single flagless clip material for all 7,492 soup triangles
        against the source's 48: no surface type on its ground, so no footsteps, and bullet
        penetration as if the ground were nothing.
        """
        if len(self.triangle_materials) != self.triangle_count:
            return [(-1, positions, indices) for positions, indices in self.chunks()]
        grouped: dict[int, list[int]] = {}
        for triangle, material in enumerate(self.triangle_materials):
            grouped.setdefault(material, []).extend(self.indices[3 * triangle:3 * triangle + 3])
        out: list[tuple[int, list[tuple[float, float, float]], list[int]]] = []
        for material, indices in grouped.items():
            part = CollisionMesh(positions=self.positions, indices=indices)
            out += [(material, positions, chunk) for positions, chunk in part.chunks()]
        return out

    def chunks(self) -> list[tuple[list[tuple[float, float, float]], list[int]]]:
        """
        The soup split into pieces the world compiler will accept.

        It counts both faces and vertices in 16 bits, **per primitive**, and
        throws rather than truncating. One primitive is only enough for a small
        map: mp_area51's collision is 22,052 triangles, but Call of the Dead's
        is 72,252 and fails the load outright.

        Splitting keeps every triangle, which rejecting the soup would not --
        the pieces are separate primitives to the loader and the same collision
        to the player. Each chunk is re-indexed against only the vertices it
        uses, so both limits hold at once: 65,535 triangles could otherwise
        reference three times that many vertices.
        """
        chunks: list[tuple[list[tuple[float, float, float]], list[int]]] = []

        positions: list[tuple[float, float, float]] = []
        indices: list[int] = []
        remap: dict[int, int] = {}

        for triangle in range(0, len(self.indices) - 2, 3):
            corners = self.indices[triangle:triangle + 3]

            # A triangle adds up to three vertices, so the check leaves room for
            # all three rather than stopping once the cap is already reached.
            new_vertices = sum(1 for c in set(corners) if c not in remap)
            if indices and (
                len(indices) // 3 >= MAX_COLLISION_FACES
                or len(positions) + new_vertices > MAX_COLLISION_VERTICES
            ):
                chunks.append((positions, indices))
                positions, indices, remap = [], [], {}

            for corner in corners:
                local = remap.get(corner)
                if local is None:
                    local = len(positions)
                    remap[corner] = local
                    positions.append(self.positions[corner])
                indices.append(local)

        if indices:
            chunks.append((positions, indices))
        return chunks


@dataclass(slots=True)
class WorldGeometryPlan:
    """
    What can be emitted, and what it cost to get there.

    Deliberately separate from the emitting: whether the geometry is usable is a
    question worth answering before a glTF is written, and the answer belongs in
    the report either way.
    """

    package: Path
    map_name: str = ""
    material_count: int = 0
    surface_count: int = 0
    triangle_count: int = 0
    vertex_count: int = 0
    group_count: int = 0
    collapsed_materials: int = 0
    #: Layered materials drawn as their base plus a blended copy per layer (world_layers).
    layered_materials: int = 0
    layer_groups: int = 0
    layer_triangles: int = 0
    #: Layers not drawn: a kind with no single-layer equivalent, a layer material not converted,
    #: or a surface whose layer records run past the source's layer data.
    layers_dropped: int = 0
    unresolved_materials: list[str] = field(default_factory=list)
    dropped_surfaces: int = 0
    degenerate_triangles: int = 0
    #: Triangles left out for a corner at a non-finite (NaN) position in the source.
    nonfinite_triangles: int = 0
    split_groups: int = 0
    collision_triangle_count: int = 0
    collision_vertex_count: int = 0
    #: Convex collision brushes carried across. These are what make walls solid,
    #: so the World score reads this rather than assuming it.
    collision_brush_count: int = 0
    collision_rejected: str = ""
    #: Source sky surfaces left out. Black Ops II draws the sky only through the skybox
    #: model; no stock world carries a sky surface (0 of 4 surveyed).
    sky_surfaces: int = 0
    sky_triangles: int = 0
    #: How many sky surfaces the source GfxWorld declares (`skySurfCount`). Only a cross-check:
    #: `sky.startSurfs` are not indexes into the dumped surface array.
    sky_start_surfaces: int = 0
    #: Surfaces belonging to brush models (doors, window boards, debris, decals). They are
    #: stored relative to their entity and are drawn on it, never baked into the world.
    brush_model_surfaces: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        return self.triangle_count > 0 and self.group_count > 0

    @property
    def has_collision(self) -> bool:
        return self.collision_triangle_count > 0 and not self.collision_rejected

    def to_dict(self) -> dict[str, Any]:
        return {
            "package": str(self.package),
            "map_name": self.map_name,
            "material_count": self.material_count,
            "surface_count": self.surface_count,
            "triangle_count": self.triangle_count,
            "vertex_count": self.vertex_count,
            "group_count": self.group_count,
            "collapsed_materials": self.collapsed_materials,
            "layered_materials": self.layered_materials,
            "layer_groups": self.layer_groups,
            "layer_triangles": self.layer_triangles,
            "layers_dropped": self.layers_dropped,
            "unresolved_materials": self.unresolved_materials[:20],
            "unresolved_material_count": len(self.unresolved_materials),
            "dropped_surfaces": self.dropped_surfaces,
            "degenerate_triangles": self.degenerate_triangles,
            "split_groups": self.split_groups,
            "collision_triangle_count": self.collision_triangle_count,
            "collision_vertex_count": self.collision_vertex_count,
            "collision_brush_count": self.collision_brush_count,
            "collision_rejected": self.collision_rejected,
            "sky_surfaces": self.sky_surfaces,
            "sky_triangles": self.sky_triangles,
            "sky_start_surfaces": self.sky_start_surfaces,
            "brush_model_surfaces": self.brush_model_surfaces,
            "usable": self.usable,
            "has_collision": self.has_collision,
            "notes": self.notes,
        }


class WorldGeometryBuilder:
    """
    Reads a world package and yields compiler-ready surface groups.

    Vertex data is pulled straight from the package's blob and sliced, never
    decoded wholesale: a map's vertex buffer is tens of megabytes and only the
    referenced vertices are needed.
    """

    def __init__(
        self,
        package: WorldPackage,
        known_materials: Container[str],
        source_techsets: Mapping[str, str] | None = None,
    ) -> None:
        self._pkg = package
        self._known = known_materials
        #: Source material name -> its source technique set. Without it no surface is
        #: treated as sky: keeping a sky box is a visible fault, removing walls is a worse one.
        self._source_techsets: Mapping[str, str] = source_techsets or {}
        self._resolved: dict[int, str | None] | None = None
        self._layer_plans_cache: dict[int, _LayerPlan] | None = None
        #: Black Ops and World at War store the vertex colour B, G, R, A (D3DCOLOR; the two games'
        #: GfxWorldVertex is the same struct); Black Ops II R, G, B, A.
        self._bgra = package.source_game.lower() in ("t4", "t5")
        self.plan = WorldGeometryPlan(package=package.directory, map_name=package.map_name)
        #: Split groups by each surface's source primary light, so the compiled surfaces keep it.
        #: Set when the source's lights are carried (codport.bo2.primary_lights).
        self.split_by_light = False
        #: Split groups by each surface's source reflection probe likewise, when the source's
        #: probes are carried (codport.bo2.reflection_probe).
        self.split_by_probe = False
        #: Split groups by each surface's source lightmap, when the source baked into several and each is
        #: ported (World at War's Nuketown: five; codport.convert.lightmap_t4). Off: one lightmap, as before.
        self.split_by_lightmap = False

    # -- materials --------------------------------------------------------

    def resolve_materials(self) -> dict[int, str | None]:
        """
        Map every source world material onto a converted one, once.

        Done eagerly and separately from emitting so the caller can report what
        will be lost *before* spending a minute building geometry -- and so the
        same loss is not reported once per surface that happens to use it.
        """
        if self._resolved is not None:
            return self._resolved

        resolved: dict[int, str | None] = {}
        plan = self.plan
        plan.material_count = len(self._pkg.materials)
        plan.vertex_count = self._pkg.vertices.count

        layer_plans = self._layer_plans()
        for number, name in enumerate(self._pkg.materials):
            if number in layer_plans:
                resolved[number] = layer_plans[number].base
                plan.layered_materials += 1
                continue
            target, collapsed = resolve_world_material(name, self._known)
            resolved[number] = target
            if target is None:
                plan.unresolved_materials.append(name)
            elif collapsed:
                plan.collapsed_materials += 1

        self._resolved = resolved
        return resolved

    def _layer_plans(self) -> dict[int, "_LayerPlan"]:
        """
        Source material index -> how its layered surfaces are drawn (codport.convert.world_layers).

        Only for Black Ops sources with the layer data dumped, a layered technique set whose record
        size is known, and a converted base. A layer whose kind has no single-layer equivalent
        (alpha test) or whose material was not converted is left out and counted.
        """
        if self._layer_plans_cache is not None:
            return self._layer_plans_cache
        from codport.convert.world_layers import (
            UV_OFFSET,
            generated_material,
            layer_specs,
            layer_stride,
            layered_parts,
        )

        plans: dict[int, _LayerPlan] = {}
        pkg = self._pkg
        if pkg.source_game.lower() in ("t4", "t5") and pkg.vertex_layer_data.present:
            for number, name in enumerate(pkg.materials):
                parts = layered_parts(name)
                if parts is None or parts[1][0] not in self._known:
                    continue
                layers = parts[1]
                specs = layer_specs(self._source_techsets.get(generated_material(name) or "", ""))
                stride = layer_stride(specs)
                if stride is None or len(specs) != len(layers):
                    continue
                drawn: list[_Layer] = []
                for spec in specs[1:]:
                    material = layers[spec.index]
                    if spec.kind in ("b", "m") and material in self._known and spec.index in UV_OFFSET:
                        drawn.append(_Layer(spec.index, material, UV_OFFSET[spec.index]))
                    else:
                        self.plan.layers_dropped += 1
                plans[number] = _LayerPlan(layers[0], stride, drawn)
        self._layer_plans_cache = plans
        return plans

    def resolved_material_names(self) -> list[str]:
        """Distinct converted materials the emitted world will reference."""
        names = {name for name in self.resolve_materials().values() if name}
        names.update(layer.material for plan in self._layer_plans().values() for layer in plan.layers)
        return sorted(names)

    # -- graphics ---------------------------------------------------------

    def world_surface_count(self, total: int) -> int:
        """
        How many leading surfaces are the world's own; the rest belong to brush models.

        Brush model 0 is the world (startSurfIndex 0). Every other brush model -- a door, a
        window's boards, a debris pile, a decal -- keeps its surfaces after the world's and
        *relative to its entity's origin*: zombie_coast's first window board spans +-37 units
        around 0,0,0. Baked into the world as they were until 2026-09-24, all 197 of Coast's
        drawn brush models piled up at the map origin, turned and out of place, and could never
        be moved or deleted by the scripts that own them.
        """
        models = self._pkg.brush_models
        if models:
            world = models[0]
            if int(world.get("startSurfIndex", 0)) == 0 and int(world.get("surfaceCount", 0)) > 0:
                return min(total, int(world["surfaceCount"]))
        counts = (self._pkg.gfx or {}).get("counts") or {}
        static = int(counts.get("staticSurfaceCount") or 0)
        return min(total, static) if static > 0 else total

    def brush_model_range(self, model_index: int) -> tuple[int, int]:
        """(first surface, count) of brush model `model_index`, or (0, 0) when it draws nothing."""
        models = self._pkg.brush_models
        if not 0 < model_index < len(models):
            return (0, 0)
        start = int(models[model_index].get("startSurfIndex", 0xFFFFFFFF))
        count = int(models[model_index].get("surfaceCount", 0))
        if count <= 0 or start >= 0xFFFFFFFF:
            return (0, 0)
        return (start, count)

    def iter_groups(self) -> Iterator[SurfaceGroup]:
        """
        Groups of triangles sharing one resolved material, for the world's own surfaces.

        A generator so that only one group's worth of Python objects exists at a
        time; the caller is serialising into a binary blob as it goes.
        """
        yield from self._groups(None)

    def model_groups(self, model_index: int) -> list[SurfaceGroup]:
        """One brush model's surfaces, in its entity's local space (as the source stores them)."""
        start, count = self.brush_model_range(model_index)
        if count == 0:
            return []
        return list(self._groups(range(start, start + count), count_plan=False))

    def _groups(self, only: range | None, count_plan: bool = True) -> Iterator[SurfaceGroup]:
        pkg = self._pkg
        plan = self.plan
        resolved = self.resolve_materials()

        if not pkg.surfaces.present or not pkg.vertices.present or not pkg.indices.present:
            if count_plan:
                plan.notes.append("the world package has no geometry buffers")
            return

        vertex_data = pkg.vertices.path.read_bytes()
        index_data = pkg.indices.path.read_bytes()
        indices = struct.unpack_from(f"<{pkg.indices.count}H", index_data, 0)
        layer_plans = self._layer_plans()
        layer_data = pkg.vertex_layer_data.path.read_bytes() if layer_plans else b""

        # (material, primary light, reflection probe, carried flags, tinted) -> absolute-index
        # triangles. A layered surface's base is untinted: its vertex colour holds layer weights.
        triangles: dict[tuple[str, int, int, int, bool], list[int]] = {}
        # (layer material, light, probe, flags, layer index) -> (absolute vertex, UV byte offset)
        layer_triangles: dict[tuple[str, int, int, int, int], list[tuple[int, int]]] = {}

        records = list(pkg.surfaces.records(SURFACE))
        sky_surfaces = self._sky_surfaces(records)
        # World at War has no no-draw bit: its shadow casters (`wc/caulk_shadow`, technique set
        # `wc_tools`) are ordinary surfaces the renderer leaves out of the cells, and they drew their
        # "Caulk Shadow" editor texture across Nuketown (2026-10-05). They keep casting sun shadow.
        tool_materials: set[int] = set()
        if pkg.source_game.lower() == "t4":
            tool_materials = {i for i, name in enumerate(pkg.materials)
                              if str(self._source_techsets.get(name, "")).lower().startswith("wc_tools")}
        world_count = self.world_surface_count(len(records))
        if count_plan:
            plan.sky_start_surfaces = len(((pkg.gfx or {}).get("sky") or {}).get("startSurfs") or [])
        selected = only if only is not None else range(len(records))

        for surface_index in selected:
            if not 0 <= surface_index < len(records):
                continue
            record = records[surface_index]
            material_index, first_vertex, vertex_count, tri_count, base_index = record[0:5]
            if only is None and surface_index >= world_count:
                plan.brush_model_surfaces += 1
                continue
            if count_plan:
                plan.surface_count += 1

            if surface_index in sky_surfaces:
                if count_plan:
                    plan.sky_surfaces += 1
                    plan.sky_triangles += int(tri_count)
                continue

            target = resolved.get(material_index)
            if vertex_count < 3 and tri_count >= 1:
                # Black Ops II's surfaces come out of the dumper with a vertex count of 0 (la_2: 24,437 of
                # 24,454), and every one was dropped: the map had 91 triangles of world. The triangles and
                # their indices are whole, and the indices run from the surface's first vertex, so the count is
                # the highest index + 1 -- kept only when that stays inside the vertex buffer.
                start, end = int(base_index), int(base_index) + int(tri_count) * 3
                if 0 <= start and end <= len(indices):
                    derived = max(indices[start:end]) + 1
                    if int(first_vertex) + derived <= pkg.vertices.count:
                        vertex_count = derived
            if target is None or vertex_count < 3 or tri_count < 1:
                if count_plan:
                    plan.dropped_surfaces += 1
                continue

            light = int(record[7]) & 0xFF if self.split_by_light else -1
            probe = int(record[6]) & 0xFF if self.split_by_probe else -1
            lightmap = int(record[5]) & 0xFF if self.split_by_lightmap else -1
            flags = int(record[8]) & CARRIED_SURFACE_FLAGS
            if material_index in tool_materials:
                flags |= SURFACE_NO_DRAW
            layer_plan = layer_plans.get(material_index)
            layer_buckets: list[tuple[list[tuple[int, int]], int]] = []
            if layer_plan is not None:
                layer_base = int(record[10])
                end = layer_base + (vertex_count - 1) * layer_plan.stride
                for layer in layer_plan.layers:
                    if layer_base < 0 or end + layer.uv_offset + 8 > len(layer_data):
                        if count_plan:
                            plan.layers_dropped += 1
                        continue
                    key = (layer.material, light, probe, flags, layer.index, lightmap)
                    layer_buckets.append((layer_triangles.setdefault(key, []), layer_base + layer.uv_offset))
            bucket = triangles.setdefault((target, light, probe, flags, layer_plan is None, lightmap), [])
            for triangle in range(tri_count):
                start = base_index + triangle * 3
                a, b, c = indices[start], indices[start + 1], indices[start + 2]
                if a == b or b == c or a == c:
                    if count_plan:
                        plan.degenerate_triangles += 1
                    continue
                # Indices are relative to the surface's first vertex. Emitted as (a, c, b):
                # Black Ops winds a front face clockwise about its vertex normals (0.0000 of
                # area agrees on 6 Black Ops and 9 Black Ops II stock worlds), glTF winds it
                # counter-clockwise, and the compiler swaps two corners on load. Passed
                # through in source order every ported triangle came out inverted (v24:
                # 1.0000), so the ground from above and walls from outside were culled.
                bucket.append(first_vertex + a)
                bucket.append(first_vertex + c)
                bucket.append(first_vertex + b)
                for layer_bucket, uv_base in layer_buckets:
                    for corner in (a, c, b):
                        layer_bucket.append((first_vertex + corner, uv_base + corner * layer_plan.stride))

        for (material, light, probe, flags, tinted, lightmap), absolute in triangles.items():
            if not absolute:
                continue
            for group in self._split(material, absolute, vertex_data, tinted):
                group.primary_light = light
                group.reflection_probe = probe
                group.surface_flags = flags
                group.lightmap_index = lightmap
                if count_plan:
                    plan.group_count += 1
                    plan.triangle_count += group.triangle_count
                yield group

        # Layer 1 over the base, then layer 2 over that: Black Ops' own order.
        from codport.convert.world_layers import WEIGHT_BYTE

        for (material, light, probe, flags, index, lightmap), entries in sorted(layer_triangles.items(),
                                                                                key=lambda kv: kv[0][4]):
            if not entries:
                continue
            for group in self._split_layer(material, entries, vertex_data, layer_data, WEIGHT_BYTE[index]):
                group.primary_light = light
                group.reflection_probe = probe
                group.surface_flags = flags
                group.lightmap_index = lightmap
                if count_plan:
                    plan.group_count += 1
                    plan.layer_groups += 1
                    plan.layer_triangles += group.triangle_count
                    plan.triangle_count += group.triangle_count
                yield group

    def _sky_surfaces(self, records: list[tuple[Any, ...]]) -> set[int]:
        """
        The source's sky surfaces: those drawn with a world sky technique set (`wc_sky`).

        Found by technique, not by `sky.startSurfs`. Those values are not indexes into the
        dumped surface array: on mp_area51 they are 893-898, which there are hangar metal
        walls, while the six `wc/sky_night` surfaces are 5452-5457 (mp_nuked: 372-377 against
        3171-3176). Read as indexes they removed 141 wall surfaces in v24 and kept the sky.
        Their count still agrees with the technique (six on both maps) and is checked.
        """
        resolved = self.resolve_materials()
        sky_materials = {
            number
            for number, name in enumerate(self._pkg.materials)
            if is_world_sky_techset(
                self._source_techsets.get(name)
                or self._source_techsets.get(resolved.get(number) or "", "")
            )
        }
        return {i for i, record in enumerate(records) if int(record[0]) in sky_materials}

    def _colour(self, vertex_data: bytes, offset: int, tinted: bool) -> tuple[int, int, int, int]:
        if not tinted:
            return (255, 255, 255, 255)
        b0, b1, b2, b3 = vertex_data[offset + 40: offset + 44]
        return (b2, b1, b0, b3) if self._bgra else (b0, b1, b2, b3)

    def _split_layer(
        self,
        material: str,
        entries: list[tuple[int, int]],
        vertex_data: bytes,
        layer_data: bytes,
        weight_byte: int,
    ) -> Iterator[SurfaceGroup]:
        """
        One layer of layered surfaces: the base's positions, normals and lightmap coordinates, the
        layer's own texture coordinates (from the layer data), and its weight in vertex alpha.
        """
        group = SurfaceGroup(material=material)
        local: dict[tuple[int, int], int] = {}
        for triangle in range(0, len(entries), 3):
            corners = entries[triangle: triangle + 3]
            if not _finite_corners(vertex_data, [c[0] for c in corners]):
                self.plan.nonfinite_triangles += 1
                continue
            unseen = sum(1 for v in corners if v not in local)
            if local and len(local) + unseen > MAX_GROUP_VERTICES:
                yield group
                self.plan.split_groups += 1
                group = SurfaceGroup(material=material)
                local = {}
            for entry in corners:
                mapped = local.get(entry)
                if mapped is None:
                    mapped = len(local)
                    local[entry] = mapped
                    absolute_index, uv_at = entry
                    offset = absolute_index * VERTEX.size
                    group.positions.append(struct.unpack_from("<3f", vertex_data, offset))
                    group.normals.append(struct.unpack_from("<3f", vertex_data, offset + 12))
                    group.uvs.append(struct.unpack_from("<2f", layer_data, uv_at))
                    group.lmap_uvs.append(struct.unpack_from("<2f", vertex_data, offset + 52))
                    group.colors.append((255, 255, 255, vertex_data[offset + 40 + weight_byte]))
                group.indices.append(mapped)
        if group.indices:
            yield group

    def _split(
        self, material: str, absolute: list[int], vertex_data: bytes, tinted: bool = True
    ) -> Iterator[SurfaceGroup]:
        """
        Build one or more primitives for a material.

        Vertices are compacted per primitive -- only those the triangles touch are
        emitted, remapped into a local range -- which is what keeps a shared batch
        from being duplicated once per material. A primitive is closed off when it
        reaches the 16-bit index limit.
        """
        group = SurfaceGroup(material=material)
        local: dict[int, int] = {}

        for triangle in range(0, len(absolute), 3):
            corners = absolute[triangle: triangle + 3]
            if not _finite_corners(vertex_data, corners):
                self.plan.nonfinite_triangles += 1
                continue

            # Closing the group must happen on a triangle boundary, and only when
            # the triangle would actually push past the limit.
            unseen = sum(1 for v in corners if v not in local)
            if local and len(local) + unseen > MAX_GROUP_VERTICES:
                yield group
                self.plan.split_groups += 1
                group = SurfaceGroup(material=material)
                local = {}

            for absolute_index in corners:
                mapped = local.get(absolute_index)
                if mapped is None:
                    mapped = len(local)
                    local[absolute_index] = mapped
                    offset = absolute_index * VERTEX.size
                    px, py, pz = struct.unpack_from("<3f", vertex_data, offset)
                    nx, ny, nz = struct.unpack_from("<3f", vertex_data, offset + 12)
                    u, v = struct.unpack_from("<2f", vertex_data, offset + 44)
                    lu, lv = struct.unpack_from("<2f", vertex_data, offset + 52)
                    group.positions.append((px, py, pz))
                    group.normals.append((nx, ny, nz))
                    group.uvs.append((u, v))
                    group.lmap_uvs.append((lu, lv))
                    group.colors.append(self._colour(vertex_data, offset, tinted))
                group.indices.append(mapped)

        if group.indices:
            yield group

    # -- collision --------------------------------------------------------

    def collision_mesh(self) -> CollisionMesh | None:
        """
        The source map's collision triangle soup.

        Emitted as its own `map_col.gltf`, which is not optional once real world
        geometry is used for graphics: with no collision file the compiler derives
        collision from the graphics mesh, and `ClipMapLinker` rejects more than
        65,535 collision vertices. A real map's collision soup is far smaller than
        its visible geometry, so this both fits and is more faithful.
        """
        pkg = self._pkg
        plan = self.plan

        tri_soup = (pkg.clip or {}).get("triSoup") or {}
        verts = tri_soup.get("verts") or {}
        tri_indices = tri_soup.get("triIndices") or {}

        vertex_file = pkg.directory / str(verts.get("file") or "clip_verts.bin")
        index_file = pkg.directory / str(tri_indices.get("file") or "clip_triindices.bin")
        vertex_count = int(verts.get("count") or 0)
        index_count = int(tri_indices.get("count") or 0)

        if not vertex_count or not index_count or not vertex_file.is_file() or not index_file.is_file():
            plan.collision_rejected = "the world package has no collision triangle soup"
            return None

        # A soup larger than the backend's 16-bit counts is split across
        # primitives rather than rejected -- see `CollisionMesh.chunks`. Throwing
        # it away would cost the map every solid surface it has.
        positions = list(struct.iter_unpack("<3f", vertex_file.read_bytes()))
        raw = struct.unpack_from(f"<{index_count}H", index_file.read_bytes(), 0)

        mesh = CollisionMesh()
        mesh.positions = [(p[0], p[1], p[2]) for p in positions[:vertex_count]]
        mesh.materials = [dict(m) for m in ((pkg.clip or {}).get("materials") or []) if isinstance(m, dict)]
        owners = self._collision_triangle_materials(tri_soup, len(raw) // 3, len(mesh.materials))
        partition_of = self._collision_triangle_partitions(tri_soup, len(raw) // 3)

        for triangle in range(0, len(raw) - 2, 3):
            a, b, c = raw[triangle], raw[triangle + 1], raw[triangle + 2]
            if a == b or b == c or a == c:
                continue
            if max(a, b, c) >= vertex_count:
                continue
            # Reversed into glTF winding for the same reason as the graphics: stock collision
            # floors face down in index order (0.0001-0.057 of floor area faces +z on Black
            # Ops II), and source order made v24's face up (0.9997).
            mesh.indices.extend((a, c, b))
            mesh.triangle_materials.append(owners[triangle // 3])
            mesh.triangle_partitions.append(partition_of[triangle // 3])

        plan.collision_vertex_count = len(mesh.positions)
        plan.collision_triangle_count = mesh.triangle_count
        if not mesh.indices:
            plan.collision_rejected = "the collision triangle soup decoded to no usable triangles"
            return None
        return mesh

    def _collision_triangle_partitions(self, tri_soup: Mapping[str, Any], triangle_count: int) -> list[int]:
        """The source collision partition of every soup triangle, or -1 where none covers it."""
        owners = [-1] * triangle_count
        partitions = tri_soup.get("partitions") or {}
        partition_file = self._pkg.directory / str(partitions.get("file") or "clip_partitions.bin")
        if not partition_file.is_file():
            return owners
        blob = partition_file.read_bytes()
        count = min(int(partitions.get("count") or 0), len(blob) // PARTITION.size)
        for partition in range(count):
            tri_count, _borders, first_tri, _nuinds, _fuind, _first_border = PARTITION.unpack_from(
                blob, partition * PARTITION.size
            )
            for t in range(max(first_tri, 0), min(first_tri + tri_count, triangle_count)):
                if owners[t] < 0:
                    owners[t] = partition
        return owners

    def _collision_triangle_materials(
        self, tri_soup: Mapping[str, Any], triangle_count: int, material_count: int
    ) -> list[int]:
        """
        The source clip material of every soup triangle, or -1 where none is recorded.

        The soup's materials live on its AABB tree: a leaf names a material and a partition, and
        the partition names a run of triangles. Measured: all 7,492 of mp_nuked's triangles and
        22,016 of mp_area51's 22,052 are covered, none by two materials.

        The flags are copied exactly, content bits included. Most soup triangles carry no SOLID
        bit -- 0x2080 on source mp_nuked's carpets and sand -- and so do 27,843 of stock
        mp_nuketown_2020's 37,480, astroturf and sidewalks among them.
        """
        owners = [-1] * triangle_count
        trees = tri_soup.get("aabbTrees") or {}
        partitions = tri_soup.get("partitions") or {}
        tree_file = self._pkg.directory / str(trees.get("file") or "clip_aabbtrees.bin")
        partition_file = self._pkg.directory / str(partitions.get("file") or "clip_partitions.bin")
        if not tree_file.is_file() or not partition_file.is_file():
            return owners

        tree_blob = tree_file.read_bytes()
        partition_blob = partition_file.read_bytes()
        tree_count = min(int(trees.get("count") or 0), len(tree_blob) // CLIP_AABB_TREE.size)
        partition_count = min(int(partitions.get("count") or 0), len(partition_blob) // PARTITION.size)
        for node in range(tree_count):
            _x, _y, _z, material, children, _hx, _hy, _hz, partition = CLIP_AABB_TREE.unpack_from(
                tree_blob, node * CLIP_AABB_TREE.size
            )
            if children or not 0 <= partition < partition_count or not 0 <= material < material_count:
                continue
            tri_count, _borders, first_tri, _nuinds, _fuind, _first_border = PARTITION.unpack_from(
                partition_blob, partition * PARTITION.size
            )
            for t in range(max(first_tri, 0), min(first_tri + tri_count, triangle_count)):
                if owners[t] < 0:
                    owners[t] = material
        return owners


def plan_world_geometry(
    package: WorldPackage,
    known_materials: Container[str],
    findings: FindingLog,
    source_techsets: Mapping[str, str] | None = None,
) -> WorldGeometryBuilder:
    """
    Prepare a builder and report what the emit will not carry.

    Material resolution runs here, before any geometry is built, so a caller can
    see the cost up front rather than after spending a minute on it.
    """
    builder = WorldGeometryBuilder(package, known_materials, source_techsets)
    plan = builder.plan
    builder.resolve_materials()

    if plan.unresolved_materials:
        findings.emit(
            "WORLD_GEO_MATERIAL_UNRESOLVED",
            Category.WORLD,
            Severity.WARNING,
            f"{len(plan.unresolved_materials)} of {plan.material_count} world materials "
            "could not be resolved; their surfaces will not be emitted",
            likely_cause="The material was not in the converted set, and neither was any "
                         "layer it names.",
            suggested_fix="Check that the source game's shared zones were harvested; world "
                          "materials often live outside the map fastfile.",
            detail={"materials": plan.unresolved_materials[:20]},
        )

    if plan.collapsed_materials:
        findings.emit(
            "WORLD_GEO_MATERIAL_COLLAPSED",
            Category.WORLD,
            Severity.NOTE,
            f"{plan.collapsed_materials} layered world materials were reduced to their "
            "base layer",
            likely_cause="Black Ops II world materials are matched one to one; the source "
                         "blends two or three layers per surface and only the base carries "
                         "across.",
            suggested_fix="Expect missing decals, dirt and blend edges on world surfaces. "
                          "The geometry and its base texture are unaffected.",
        )
    return builder


def report_world_geometry(plan: WorldGeometryPlan, findings: FindingLog) -> None:
    """
    Report what the emit actually produced. Call after iterating the groups.

    Counts like dropped surfaces and split groups are only known once the geometry
    has been walked, and they are exactly the numbers that explain a map with holes
    in it -- so they are reported rather than left in a return value nobody reads.
    """
    if plan.dropped_surfaces:
        findings.emit(
            "WORLD_GEO_SURFACES_DROPPED",
            Category.WORLD,
            Severity.WARNING,
            f"{plan.dropped_surfaces} of {plan.surface_count} world surfaces were not emitted",
            likely_cause="Their material did not resolve, or the surface had no triangles.",
        )

    if plan.degenerate_triangles:
        findings.emit(
            "WORLD_GEO_DEGENERATE_TRIANGLES",
            Category.WORLD,
            Severity.NOTE,
            f"{plan.degenerate_triangles} degenerate triangles were skipped",
            likely_cause="Zero-area triangles exist in shipped maps and would be rejected "
                         "by the world backend.",
        )

    if plan.sky_surfaces:
        findings.emit(
            "WORLD_SKY_SURFACES_EXCLUDED",
            Category.WORLD,
            Severity.INFO,
            f"{plan.sky_surfaces} sky surfaces ({plan.sky_triangles} triangles) were left to the "
            "skybox model instead of being drawn as world geometry",
            likely_cause="Black Ops draws its sky surfaces in a sky pass; Black Ops II draws the "
                         "sky only through the skybox model, and no stock world carries a sky "
                         "surface; drawn as world geometry it is a lit box around the map.",
            detail={"sky_surfaces": plan.sky_surfaces, "sky_triangles": plan.sky_triangles},
            confidence=1.0,
        )

    if plan.sky_surfaces != plan.sky_start_surfaces:
        findings.emit(
            "WORLD_SKY_SURFACES_MISMATCH",
            Category.WORLD,
            Severity.WARNING,
            f"{plan.sky_surfaces} surfaces use a world sky technique set but the source world "
            f"declares {plan.sky_start_surfaces} sky surfaces",
            likely_cause="Source technique sets were not available, or a sky material is layered "
                         "or named unusually.",
            suggested_fix="Check the emitted world for a sky box drawn as geometry (ground and "
                          "outer walls hidden) or for missing wall surfaces.",
            detail={"sky_surfaces": plan.sky_surfaces, "declared": plan.sky_start_surfaces},
        )

    if plan.split_groups:
        findings.emit(
            "WORLD_GEO_GROUPS_SPLIT",
            Category.WORLD,
            Severity.NOTE,
            f"{plan.split_groups} material groups were split to stay within the 16-bit "
            "index limit",
        )

    if plan.collision_rejected:
        findings.emit(
            "WORLD_GEO_COLLISION_REJECTED",
            Category.WORLD,
            Severity.ERROR,
            f"the source collision could not be used: {plan.collision_rejected}",
            likely_cause="With no collision file the world backend derives collision from "
                         "the graphics mesh, which for a real world exceeds its vertex "
                         "limit and fails the build.",
            suggested_fix="Fall back to the reconstructed world rather than emitting "
                          "graphics with no collision.",
        )
