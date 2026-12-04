"""
The source map's convex collision brushes, handed to the T6 world compiler.

glTF can carry triangles, so the collision *soup* -- floors, terrain, ramps --
travels in `map_col.gltf`. It cannot carry convex brushes, and brushes are what
a Call of Duty map's walls are made of: mp_area51 has 11,819 of them against
22,052 collision triangles. Without them the map is a floor you fall off and
walls you walk through.

So brushes travel beside the glTF in a fixed-layout side-car, `map_brushes.bin`,
which the fork's BSP creator reads and `ClipMapLinker` writes into `clipMap_t`.

**T5 and T6 content flags are the same bitset.** Verified by decoding the
extracted values against T6's `surfaceTypeToFlagMap`: the largest group,
0x00002080, is CLIPSHOT|CLIPMISSILE (weapon clip), and 0x08000001 is
DETAIL|SOLID -- both exactly what a map is mostly made of. Measured again across
four stock maps: brush contents histograms share the same values. Flags are
therefore copied through rather than remapped, and a remapping table would be a
fabrication.

**Only WORLD brushes belong in the world tree.** A compiled map's brush array also
holds every brush model's brushes -- triggers, glass, script brushmodels, brush
dynEnts -- and those are stored in the brush model's *local* space, reached only
through submodel leaves the world's node tree never descends into. mp_area51 has
11,334 world brushes followed by a contiguous tail of 485 such brushes, among
them two `trigger_hurt` kill volumes 82,432 x 113,664 units wide with contents
DETAIL|SOLID. Writing the whole array as world collision put them at their local
coordinates -- a solid slab around the map origin -- and put the body of every
one of the port's 259 spawn points inside player-solid collision, while the
source, queried the way the engine queries it, has 0 of 256. That was the
"trapped in a box" bug. The world set is taken from the collision tree itself.

Brush-model brushes are still carried, as **source models**: each submodel's own
brush list, which the compiler attaches to the matching brush entity instead of
building it a box. The lists exist only in packages dumped by a world Unlinker
that writes per-node brush lists; older packages yield none and brush entities
fall back to boxes.

**Brush verts travel too.** Every brush's polytope vertices are carried: Black Ops
stores them on 11,786 of 11,819 brushes and stock Black Ops II on almost all of
its own (mp_nuketown_2020: 9,250 of 9,284). Both games' verts lie on the brush's
planes and span exactly its bounds, so the data is the same thing in both.

Layout v2, little-endian throughout::

    header  magic "CPBR", uint32 version = 2, uint32 planeCount,
            uint32 sideCount, uint32 brushCount, uint32 worldBrushCount,
            uint32 vertCount, uint32 modelCount, uint32 modelBrushIndexCount,
            4 bytes reserved                                            (40 bytes)
    planes  float normal[3], float dist                                  (16 each)
    sides   int32 planeIndex, int32 cflags, int32 sflags                 (12 each)
    brushes float mins[3], int32 contents, float maxs[3],
            uint32 sideCount, int32 firstSide,
            int32 axialCflags[6], int32 axialSflags[6],
            uint32 vertCount, int32 firstVert                            (92 each)
    verts   float xyz[3]                                                 (12 each)
    models  uint32 sourceIndex, uint32 firstModelBrush,
            uint32 modelBrushCount, int32 contents                       (16 each)
    indices uint32 brush index, each >= worldBrushCount                   (4 each)

Brushes `[0, worldBrushCount)` are the world; the rest belong to models. Version 1
(a 32-byte header, 84-byte brushes, nothing after them) is still read.

A brush's six axis-aligned planes are implied by its bounds, which is how T6
stores them too -- `sides` holds only the non-axial ones. 64% of mp_area51's
brushes have none at all.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codport.formats.worldpkg import BRUSH, BRUSHSIDE, LEAF, LEAF_BRUSH, NODE, PLANE, SUBMODEL

MAGIC = b"CPBR"
VERSION = 2

HEADER = struct.Struct("<4s I I I I I I I I 4x")
OUT_PLANE = struct.Struct("<3f f")
OUT_SIDE = struct.Struct("<i i i")
OUT_BRUSH = struct.Struct("<3f i 3f I i 6i 6i I i")
OUT_VERT = struct.Struct("<3f")
OUT_MODEL = struct.Struct("<I I I i")
OUT_MODEL_BRUSH = struct.Struct("<I")

#: The version 1 layout, still readable.
HEADER_V1 = struct.Struct("<4s I I I I 12x")
OUT_BRUSH_V1 = struct.Struct("<3f i 3f I i 6i 6i")

_EXPECTED = (
    (HEADER, 40), (OUT_PLANE, 16), (OUT_SIDE, 12), (OUT_BRUSH, 92), (OUT_VERT, 12),
    (OUT_MODEL, 16), (OUT_MODEL_BRUSH, 4), (HEADER_V1, 32), (OUT_BRUSH_V1, 84),
)
for _layout, _size in _EXPECTED:
    if _layout.size != _size:
        raise AssertionError(f"brush side-car layout is {_layout.size} bytes, expected {_size}")

#: The reader indexes sides with int32 and brushes with uint16 in the leaf tree,
#: so a map past this has to be rejected rather than silently truncated.
MAX_BRUSHES = 0xFFFF

VERT = struct.Struct("<3f")


@dataclass(slots=True)
class BrushSet:
    """Brushes ready to be written, with the reasons any were dropped."""

    planes: list[tuple[float, float, float, float]] = field(default_factory=list)
    sides: list[tuple[int, int, int]] = field(default_factory=list)
    brushes: list[tuple[Any, ...]] = field(default_factory=list)
    """World brushes first, then model brushes; see `world_brush_count`."""
    verts: list[tuple[float, float, float]] = field(default_factory=list)
    world_brush_count: int = 0
    models: list[tuple[int, int, int, int]] = field(default_factory=list)
    """(source submodel index, first index into `model_brush_indices`, count, contents)"""
    model_brush_indices: list[int] = field(default_factory=list)
    dropped_degenerate: int = 0
    dropped_bad_side: int = 0
    dropped_bad_verts: int = 0
    computed_verts: int = 0
    """Brushes the source stored no corners for, given them from their planes (`brush_vertices`)."""
    rejected: str = ""
    excluded_non_world: int = 0
    """Brushes reachable only through brush-model leaves, kept out of the world."""
    ai_clip_brushes: int = 0
    """AI-only boxes added around props (codport.convert.prop_ai_clip.ai_clip_boxes)."""
    ai_clip_skipped: int = 0
    """Prop boxes left out because a source zombie route runs through them."""
    world_filter: bool = False
    """True when the collision tree was available to tell world brushes apart."""

    @property
    def usable(self) -> bool:
        return bool(self.brushes) and not self.rejected

    @property
    def world_brushes(self) -> list[tuple[Any, ...]]:
        return self.brushes[: self.world_brush_count]

    def model_indices(self) -> set[int]:
        """Source submodel indices that carry their own brushes."""
        return {model[0] for model in self.models}

    def summary(self) -> dict[str, Any]:
        return {
            "brushes": len(self.brushes),
            "world_brushes": self.world_brush_count,
            "model_brushes": len(self.brushes) - self.world_brush_count,
            "models": len(self.models),
            "verts": len(self.verts),
            "computed_verts": self.computed_verts,
            "sides": len(self.sides),
            "planes": len(self.planes),
            "dropped_degenerate": self.dropped_degenerate,
            "dropped_bad_side": self.dropped_bad_side,
            "dropped_bad_verts": self.dropped_bad_verts,
            "excluded_non_world": self.excluded_non_world,
            "world_filter": self.world_filter,
            "ai_clip_brushes": self.ai_clip_brushes,
            "ai_clip_skipped": self.ai_clip_skipped,
            "rejected": self.rejected,
        }


def _walk_leaf_brush_tree(nodes: list[dict[str, Any]], leaf_brushes: list[int], start: int) -> list[int]:
    """
    Brush indices under one leaf-brush node, in discovery order.

    A node with a positive count lists brushes -- by `firstBrush` into the shared
    list, or inline as `brushes` when it owns its list. Otherwise its children sit
    at `i + childOffset[k]`, and a negative count also owns a subtree at `i + 1`
    holding the brushes that straddle the split. Measured, not assumed: on
    mp_area51 that reading references every one of 19,890 nodes exactly once but
    one, where ignoring `i + 1` orphans 3,010.
    """
    out: list[int] = []
    seen_brushes: set[int] = set()
    stack, seen = [start], set()
    count = len(nodes)
    while stack:
        i = stack.pop()
        if i <= 0 or i >= count or i in seen:
            continue
        seen.add(i)
        node = nodes[i]
        brush_count = int(node.get("leafBrushCount") or 0)
        if brush_count > 0:
            inline = node.get("brushes")
            if inline:
                found = [int(b) for b in inline]
            else:
                first = int(node.get("firstBrush", -1))
                found = list(leaf_brushes[first:first + brush_count]) if first >= 0 else []
            for brush in found:
                if brush not in seen_brushes:
                    seen_brushes.add(brush)
                    out.append(brush)
            continue
        # Pushed in reverse so the straddle subtree is visited before the children.
        for offset in reversed(node.get("childOffset") or (0, 0)):
            if int(offset):
                stack.append(i + int(offset))
        if brush_count < 0:
            stack.append(i + 1)
    return out


def _tree_parts(package: Any) -> tuple[list[dict[str, Any]], list[int]] | None:
    lb_blob = getattr(package, "clip_leaf_brushes", None)
    lb_nodes = list(getattr(package, "clip_leaf_brush_nodes", None) or [])
    if lb_blob is None or not lb_nodes:
        return None
    leaf_brushes = [r[0] for r in lb_blob.records(LEAF_BRUSH)] if lb_blob.present else []
    return lb_nodes, leaf_brushes


def world_brush_indices(package: Any) -> set[int] | None:
    """
    Indices of the brushes the world's own collision tree can reach.

    None when the package carries no collision tree, which a caller must treat as
    "cannot tell", not as "all of them".

    The node tree is walked from node 0: a negative child is leaf `-1 - child`.
    Brush models' leaves live in the same leaf array but no node names them. Each
    reached leaf's leaf-brush tree is then walked; see `_walk_leaf_brush_tree`.
    """
    nodes_blob = getattr(package, "clip_nodes", None)
    leafs_blob = getattr(package, "clip_leafs", None)
    parts = _tree_parts(package)
    if nodes_blob is None or leafs_blob is None or parts is None or not leafs_blob.present:
        return None
    lb_nodes, leaf_brushes = parts

    nodes = list(nodes_blob.records(NODE)) if nodes_blob.present else []
    leafs = list(leafs_blob.records(LEAF))

    reached_leaves: set[int] = set()
    if nodes:
        stack, seen = [0], set()
        while stack:
            index = stack.pop()
            if index in seen or not (0 <= index < len(nodes)):
                continue
            seen.add(index)
            for child in nodes[index][1:3]:
                if child < 0:
                    reached_leaves.add(-1 - child)
                else:
                    stack.append(child)
    elif leafs:
        reached_leaves.add(0)

    world: set[int] = set()
    for leaf_index in reached_leaves:
        if 0 <= leaf_index < len(leafs) and leafs[leaf_index][10]:
            world.update(_walk_leaf_brush_tree(lb_nodes, leaf_brushes, int(leafs[leaf_index][10])))
    return world


def submodel_brush_indices(package: Any) -> dict[int, list[int]]:
    """
    Each brush model's own brushes, by source submodel index.

    Empty for packages whose dumper did not write per-node brush lists: a brush
    model's leaf owns its list rather than pointing into the shared one, so without
    the inline values there is nothing to read and no guess is made.
    """
    subs_blob = getattr(package, "clip_submodels", None)
    parts = _tree_parts(package)
    if subs_blob is None or parts is None or not subs_blob.present:
        return {}
    lb_nodes, leaf_brushes = parts
    out: dict[int, list[int]] = {}
    for index, record in enumerate(subs_blob.records(SUBMODEL)):
        if index == 0:
            continue
        start = int(record[17])
        if start <= 0:
            continue
        brushes = _walk_leaf_brush_tree(lb_nodes, leaf_brushes, start)
        if brushes:
            out[index] = brushes
    return out


def brush_vertices(mins: tuple[float, float, float], maxs: tuple[float, float, float],
                   planes: list[tuple[float, float, float, float]], epsilon: float = 0.05) -> list[tuple[float, float, float]]:
    """
    The corners of a brush: every point where three of its planes meet that lies inside all of them.

    A brush is the intersection of half-spaces `dot(n, p) <= d` -- its six axial bounds and the
    planes of its sides. Black Ops II's physics collides a body with a brush through its corners
    (`gjk_brush_t`, t6zm.exe 0x6b8350, reads the first corner before checking the count), so a solid
    brush without them is an access violation the first time a ragdoll or a gib touches it
    (zombie_coast v59, 2026-09-25: 111 of Black Ops' brushes carry none, 22 of them solid).
    """
    half_spaces = [((1.0, 0.0, 0.0), maxs[0]), ((-1.0, 0.0, 0.0), -mins[0]),
                   ((0.0, 1.0, 0.0), maxs[1]), ((0.0, -1.0, 0.0), -mins[1]),
                   ((0.0, 0.0, 1.0), maxs[2]), ((0.0, 0.0, -1.0), -mins[2])]
    half_spaces += [((a, b, c), d) for a, b, c, d in planes]

    def solve(p1, p2, p3):
        (a1, b1, c1), d1 = p1
        (a2, b2, c2), d2 = p2
        (a3, b3, c3), d3 = p3
        det = a1 * (b2 * c3 - b3 * c2) - b1 * (a2 * c3 - a3 * c2) + c1 * (a2 * b3 - a3 * b2)
        if abs(det) < 1e-9:
            return None
        x = (d1 * (b2 * c3 - b3 * c2) - b1 * (d2 * c3 - d3 * c2) + c1 * (d2 * b3 - d3 * b2)) / det
        y = (a1 * (d2 * c3 - d3 * c2) - d1 * (a2 * c3 - a3 * c2) + c1 * (a2 * d3 - a3 * d2)) / det
        z = (a1 * (b2 * d3 - b3 * d2) - b1 * (a2 * d3 - a3 * d2) + d1 * (a2 * b3 - a3 * b2)) / det
        return x, y, z

    corners: list[tuple[float, float, float]] = []
    count = len(half_spaces)
    for i in range(count):
        for j in range(i + 1, count):
            for k in range(j + 1, count):
                point = solve(half_spaces[i], half_spaces[j], half_spaces[k])
                if point is None:
                    continue
                if all(n[0] * point[0] + n[1] * point[1] + n[2] * point[2] <= d + epsilon for n, d in half_spaces):
                    if not any(max(abs(point[a] - q[a]) for a in range(3)) < epsilon for q in corners):
                        corners.append(point)
    return corners


def collect_brushes(package: Any, ai_clip_props: bool = False) -> BrushSet:
    """
    Read a world package's clip brushes into a writable set.

    A brush with no volume cannot be traced against and a brush pointing at a
    side outside the table would be read out of bounds by the compiler, so both
    are dropped here where the count can be reported rather than in C++ where
    it would be a crash.
    """
    result = BrushSet()

    planes_blob = package.clip_planes
    sides_blob = package.clip_brush_sides
    brushes_blob = package.clip_brushes

    if not (planes_blob.present and sides_blob.present and brushes_blob.present):
        result.rejected = "the world package has no clip brushes"
        return result

    # PLANE is normal3f dist type signbits; type and signbits are derived from
    # the normal by the compiler, so only the plane equation travels.
    result.planes = [(r[0], r[1], r[2], r[3]) for r in planes_blob.records(PLANE)]
    result.sides = [(r[0], r[1], r[2]) for r in sides_blob.records(BRUSHSIDE)]

    plane_count = len(result.planes)
    side_count = len(result.sides)

    verts_blob = getattr(package, "clip_brush_verts", None)
    source_verts: list[tuple[float, float, float]] = (
        [tuple(r) for r in verts_blob.records(VERT)]
        if verts_blob is not None and getattr(verts_blob, "present", False) else []
    )

    source = list(brushes_blob.records(BRUSH))

    # World brushes only in the world tree; see the module docstring for what the
    # rest did there.
    world = world_brush_indices(package)
    result.world_filter = world is not None

    def emit(record: tuple[Any, ...]) -> int | None:
        mins = record[0:3]
        contents = record[3]
        maxs = record[4:7]
        num_sides = record[7]
        first_side = record[8]
        axial_cflags = record[9:15]
        axial_sflags = record[15:21]
        vert_count = record[21] if len(record) > 21 else 0
        first_vert = record[22] if len(record) > 22 else 0

        if any(hi <= lo for lo, hi in zip(mins, maxs)):
            result.dropped_degenerate += 1
            return None
        if num_sides and (first_side < 0 or first_side + num_sides > side_count):
            result.dropped_bad_side += 1
            return None

        out_first, out_count = 0, 0
        if vert_count:
            if first_vert < 0 or first_vert + vert_count > len(source_verts):
                result.dropped_bad_verts += 1
            else:
                out_first, out_count = len(result.verts), vert_count
                result.verts.extend(source_verts[first_vert:first_vert + vert_count])
        if not out_count:
            # The source stored none: the corners from the brush's own planes (`brush_vertices`).
            planes = [result.planes[result.sides[s][0]] for s in range(first_side, first_side + num_sides)
                      if 0 <= result.sides[s][0] < plane_count]
            corners = brush_vertices(tuple(mins), tuple(maxs), planes)
            if corners:
                out_first, out_count = len(result.verts), len(corners)
                result.verts.extend(corners)
                result.computed_verts += 1

        result.brushes.append(
            (*mins, contents, *maxs, num_sides, first_side, *axial_cflags, *axial_sflags,
             out_count, out_first)
        )
        return len(result.brushes) - 1

    for index, record in enumerate(source):
        if world is not None and index not in world:
            result.excluded_non_world += 1
            continue
        emit(record)
    if ai_clip_props:
        # Black Ops' props stop bullets only, and Black Ops II's AI never tests props at all: walls of AI-only
        # brush around them keep zombies and George out (codport.convert.prop_ai_clip).
        from codport.convert.prop_ai_clip import AI_CLIP_BRUSH, ai_clip_boxes

        boxes, result.ai_clip_skipped = ai_clip_boxes(package)
        for mins, maxs in boxes:
            if emit((*mins, AI_CLIP_BRUSH, *maxs, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)) is not None:
                result.ai_clip_brushes += 1
    result.world_brush_count = len(result.brushes)

    if world is not None:
        written: dict[int, int] = {}
        for sub_index, brush_indices in sorted(submodel_brush_indices(package).items()):
            members: list[int] = []
            contents = 0
            for brush_index in brush_indices:
                if not (0 <= brush_index < len(source)) or brush_index in world:
                    continue
                if brush_index not in written:
                    out = emit(source[brush_index])
                    if out is None:
                        continue
                    written[brush_index] = out
                members.append(written[brush_index])
                contents |= int(source[brush_index][3])
            if members:
                result.models.append((sub_index, len(result.model_brush_indices), len(members), contents))
                result.model_brush_indices.extend(members)

    if len(result.brushes) > MAX_BRUSHES:
        result.rejected = (
            f"{len(result.brushes)} brushes exceed the {MAX_BRUSHES} the clipmap's "
            "leaf brush tree can index"
        )
        return result

    bad_plane = next(
        (i for i, (plane_index, _c, _s) in enumerate(result.sides)
         if plane_index < 0 or plane_index >= plane_count),
        None,
    )
    if bad_plane is not None:
        result.rejected = (
            f"brush side {bad_plane} names plane {result.sides[bad_plane][0]} "
            f"but only {plane_count} were extracted"
        )

    return result


def write_brushes(brush_set: BrushSet, path: Path) -> Path | None:
    """Write the side-car, or None when there is nothing usable to write."""
    if not brush_set.usable:
        return None

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        fh.write(
            HEADER.pack(
                MAGIC, VERSION,
                len(brush_set.planes), len(brush_set.sides), len(brush_set.brushes),
                brush_set.world_brush_count, len(brush_set.verts),
                len(brush_set.models), len(brush_set.model_brush_indices),
            )
        )
        for plane in brush_set.planes:
            fh.write(OUT_PLANE.pack(*plane))
        for side in brush_set.sides:
            fh.write(OUT_SIDE.pack(*side))
        for brush in brush_set.brushes:
            fh.write(OUT_BRUSH.pack(*brush))
        for vert in brush_set.verts:
            fh.write(OUT_VERT.pack(*vert))
        for model in brush_set.models:
            fh.write(OUT_MODEL.pack(*model))
        for index in brush_set.model_brush_indices:
            fh.write(OUT_MODEL_BRUSH.pack(index))
    return path


def expected_size(brush_set: BrushSet) -> int:
    """What a written side-car should weigh, for verifying a round trip."""
    return (
        HEADER.size
        + OUT_PLANE.size * len(brush_set.planes)
        + OUT_SIDE.size * len(brush_set.sides)
        + OUT_BRUSH.size * len(brush_set.brushes)
        + OUT_VERT.size * len(brush_set.verts)
        + OUT_MODEL.size * len(brush_set.models)
        + OUT_MODEL_BRUSH.size * len(brush_set.model_brush_indices)
    )


def read_brushes(path: Path) -> BrushSet:
    """Read a side-car back. Used by tests to prove the writer round-trips."""
    data = Path(path).read_bytes()
    if len(data) < 8:
        raise ValueError("not a brush side-car (too short)")
    magic, version = struct.unpack_from("<4s I", data, 0)
    if magic != MAGIC:
        raise ValueError(f"not a brush side-car (magic {magic!r})")
    if version not in (1, VERSION):
        raise ValueError(f"brush side-car version {version}, expected {VERSION}")

    result = BrushSet()
    if version == 1:
        _m, _v, plane_count, side_count, brush_count = HEADER_V1.unpack_from(data, 0)
        world_count, vert_count, model_count, index_count = brush_count, 0, 0, 0
        offset, brush_layout = HEADER_V1.size, OUT_BRUSH_V1
    else:
        (_m, _v, plane_count, side_count, brush_count, world_count,
         vert_count, model_count, index_count) = HEADER.unpack_from(data, 0)
        offset, brush_layout = HEADER.size, OUT_BRUSH

    for _ in range(plane_count):
        result.planes.append(OUT_PLANE.unpack_from(data, offset))
        offset += OUT_PLANE.size
    for _ in range(side_count):
        result.sides.append(OUT_SIDE.unpack_from(data, offset))
        offset += OUT_SIDE.size
    for _ in range(brush_count):
        record = brush_layout.unpack_from(data, offset)
        result.brushes.append(record if version != 1 else (*record, 0, 0))
        offset += brush_layout.size
    for _ in range(vert_count):
        result.verts.append(OUT_VERT.unpack_from(data, offset))
        offset += OUT_VERT.size
    for _ in range(model_count):
        result.models.append(OUT_MODEL.unpack_from(data, offset))
        offset += OUT_MODEL.size
    for _ in range(index_count):
        result.model_brush_indices.append(OUT_MODEL_BRUSH.unpack_from(data, offset)[0])
        offset += OUT_MODEL_BRUSH.size
    result.world_brush_count = world_count
    return result
