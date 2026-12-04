"""
Native Black Ops II world compilation.

This is the path that produces an **actual loadable map** rather than a library
of assets: a real `GfxWorld`, `clipMap_t`, `ComWorld`, `GameWorldMp`, `MapEnts`
and `SkinnedVertsDef`.

It does not reimplement the serializer. It drives the public T6 world compiler
from OpenAssetTools PR #539 (fork LJW-Dev/OpenAssetTools, branch
`bsp-compilation`, GPL-3.0), which is invoked as a separate executable -- so
codport links against nothing GPL and the licence stays with that binary.

    CODIR world + entities
      -> map_gfx.gltf  (this module)
      -> PR #539 Linker
      -> GfxWorld / clipMap_t / ComWorld / GameWorldMp / MapEnts

**What actually goes into the world.** The source game's world shell cannot be
extracted -- no public tool reads a compiled GfxWorld -- so it is reconstructed
from what the entity list does give us:

  * **Floors** from the AI path-node cloud. Path nodes sit on walkable ground by
    definition, so clustering them by height and plating each storey recovers
    the floor the original map had. These are emitted as real world surfaces,
    which makes them both visible and solid.

  * **Props** as xmodel placements at their original positions and rotations.
    Those are the models codport already converted, referenced by name.

  * **Lighting** from the worldspawn keys, which are identical across engines.

  * **Spawns, triggers and volumes** from the entity list.

The result is the map's contents, correctly placed and solid, in a genuine BO2
world. It is not the original architecture: walls and floors that lived in the
source BSP are not recoverable, and the reconstruction is reported as such.

Coordinate systems: glTF is right-handed Y-up, Black Ops II is left-handed
Z-up. The compiler converts on the way in with
``x, y, z -> x, -z, y``, so this module emits the inverse,
``x, y, z -> x, z, -y``. Getting this wrong produces a map rotated onto its
side, which is why it is done in exactly one place: `to_gltf`.
"""

from __future__ import annotations

import re

import base64
import json
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from codport.bo2.brushes import collect_brushes, write_brushes
from codport.bo2.lightgrid import collect_light_grid, write_light_grid
from codport.bo2.pathdata import collect_path_data, write_path_data
from codport.codir.common import Vec3
from codport.codir.entity import CodirEntity, EntityRole
from codport.bo2.mp_spawns import MP_MIN_SPAWNS
from codport.convert.world_geometry import SURFACE_NO_DRAW
from codport.core.errors import Category, FindingLog, Severity

#: Path nodes within this vertical distance are one storey. The player is ~64
#: units tall; half of that separates floors while tolerating ramps and steps.
STOREY_TOLERANCE = 32.0

#: Fewer nodes than this is noise, not a floor.
MIN_NODES_PER_STOREY = 8

#: Size of one generated floor plate, in world units.
FLOOR_CELL = 128.0

#: How far below the path nodes the floor surface sits. Nodes are recorded at
#: foot height, so a surface level with them would bury the player's feet.
FLOOR_DROP = 2.0

#: Half-extent of the placeholder mesh given to an xmodel node. The compiler
#: needs a mesh present to mark an xmodel's bounds valid; the geometry itself
#: is never drawn, the referenced xmodel is.
XMODEL_MARKER_SIZE = 8.0


def _angles_axis(angles: Vec3) -> "np.ndarray":
    """
    An entity's local axes (forward, left, up) as matrix columns, from Call of Duty
    pitch/yaw/roll in degrees: world = origin + axis @ local.
    """
    pitch, yaw, roll = (math.radians(a) for a in (angles.x, angles.y, angles.z))
    cp, sp, cy, sy, cr, sr = math.cos(pitch), math.sin(pitch), math.cos(yaw), math.sin(yaw), math.cos(roll), math.sin(roll)
    forward = (cp * cy, cp * sy, -sp)
    right = (-sr * sp * cy + cr * sy, -sr * sp * sy - cr * cy, -sr * cp)
    up = (cr * sp * cy + sr * sy, cr * sp * sy - sr * cy, cr * cp)
    left = tuple(-c for c in right)
    return np.array([forward, left, up]).T


def _write_light_def_images(lights: Any, context: Any, workspace: Any, findings: FindingLog) -> None:
    """
    The attenuation images the source's light definitions draw through, as Black Ops II IWIs,
    in zone_raw/images where the linker loads them as the definitions' dependencies.
    """
    from codport.bo2.primary_lights import dds_to_iwi

    images_dir = Path(workspace.extracted) / "images"
    out_dir = Path(workspace.zone_raw) / "images"
    out_dir.mkdir(parents=True, exist_ok=True)
    for image in lights.images():
        dds = images_dir / f"{image}.dds"
        iwi = dds_to_iwi(dds) if dds.is_file() else None
        if iwi is None:
            findings.emit("LIGHT_DEF_IMAGE_MISSING", Category.WORLD, Severity.WARNING,
                          f"light definition image {image} is not in the source dump in a form that "
                          "converts; lights using it draw through $white")
            continue
        (out_dir / f"{image}.iwi").write_bytes(iwi)


def to_gltf(v: Vec3) -> list[float]:
    """
    Black Ops II (left-handed, Z-up) -> glTF (right-handed, Y-up).

    The inverse of the compiler's own conversion. Done here and nowhere else.
    """
    return [v.x, v.z, -v.y]


def axis_to_angles(axis: Sequence[float]) -> Vec3:
    """
    A Call of Duty 3x3 orientation matrix -> pitch/yaw/roll in degrees.

    The world stores a placed prop's orientation as a matrix whose rows are
    forward, left and up, while entities store pitch/yaw/roll. Converting to
    angles here means both kinds of placement reach the compiler through the one
    quaternion helper, so the handedness conversion stays in a single place
    rather than being reimplemented for matrices and drifting from it.

    When a prop points straight up or down the forward vector has no horizontal
    part; yaw and roll then describe the same rotation, so the roll is folded
    into yaw rather than recovered from a near-zero denominator.
    """
    forward_x, forward_y, forward_z = axis[0], axis[1], axis[2]
    left_z = axis[5]
    up_z = axis[8]

    horizontal = math.hypot(forward_x, forward_y)
    if horizontal > 1e-6:
        yaw = math.atan2(forward_y, forward_x)
        pitch = math.atan2(-forward_z, horizontal)
        roll = math.atan2(left_z, up_z)
    else:
        yaw = math.atan2(-axis[3], axis[4])
        pitch = math.atan2(-forward_z, horizontal)
        roll = 0.0

    return Vec3(math.degrees(pitch), math.degrees(yaw), math.degrees(roll))


def _sun_rotation(pitch: float, yaw: float) -> list[float]:
    """
    Quaternion aiming a glTF light node along the source map's sun.

    The compiler takes a light's direction as its node rotation applied to
    **+Z** -- "lights use this value for the forward angle instead in BO2" --
    not the -Z a glTF camera would use, and not the convention entity angles
    follow. So this cannot reuse the entity quaternion helper.

    The route is: Black Ops II angles -> a forward vector, that vector into
    glTF space, then the rotation carrying +Z onto it.
    """
    p, y = math.radians(pitch), math.radians(yaw)
    forward = Vec3(
        math.cos(y) * math.cos(p),
        math.sin(y) * math.cos(p),
        -math.sin(p),
    )

    target = to_gltf(forward)
    length = math.sqrt(sum(c * c for c in target)) or 1.0
    tx, ty, tz = (c / length for c in target)

    # Rotation from +Z to the target, via the half-way vector -- stable except
    # when the two are exactly opposed, which is handled separately.
    dot = tz
    if dot < -0.999999:
        return [1.0, 0.0, 0.0, 0.0]  # 180 degrees about X
    if dot > 0.999999:
        return [0.0, 0.0, 0.0, 1.0]

    # cross((0,0,1), target)
    cx, cy, cz = -ty, tx, 0.0
    w = 1.0 + dot
    norm = math.sqrt(cx * cx + cy * cy + cz * cz + w * w) or 1.0
    return [cx / norm, cy / norm, cz / norm, w / norm]


def _parse_vector(text: str) -> tuple[float, float, float] | None:
    """Parse a worldspawn `"x y z"` triple, or None if it is not one."""
    # Numbers as the engine's sscanf reads them: zombie_coast's own ".567 .613.653" is three values;
    # split on spaces it was two, and the port's sun went white (v1-v94).
    parts = re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", text or "")
    if len(parts) != 3:
        return None
    try:
        return (float(parts[0]), float(parts[1]), float(parts[2]))
    except ValueError:
        return None


def t5_sun_colour(colour: tuple[float, float, float]) -> tuple[float, float, float]:
    """
    Black Ops' worldspawn `suncolor` as the linear colour its renderer lights with: it reads the key as sRGB.
    Captured from zombie_coast's draws (tools/gfxcap): `suncolor` ".567 .613.653", `sunlight` 11 gave
    sunDiffuse (3.095, 3.673, 4.223) = srgb_to_linear(suncolor) * 11 exactly. Black Ops II lights with
    sunCd.xyz * sunCd.w as given, so the port handed its shaders (6.237, 6.743, 7.183): a sun 1.6-2.2x too
    bright and too white.
    """
    def linear(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return (linear(colour[0]), linear(colour[1]), linear(colour[2]))


def _parse_float(text: Any) -> float | None:
    """An entity key as a number, or None. Entity values are always text."""
    try:
        return float(str(text).strip())
    except (TypeError, ValueError):
        return None


#: Entity keys that must never be copied into a glTF node's extras.
#:
#: `classname` is set explicitly. `origin` and `angles` come from the node
#: transform and the compiler skips them anyway. `model` is a hard error on a
#: brush-class node -- the compiler assigns the real brush model index itself.
#: `flags` is read by the compiler as surface/content flag *names*, so a source
#: key of that name would be parsed as something else entirely.
_WITHHELD_ENTITY_KEYS = frozenset({"classname", "origin", "angles", "model", "flags"})


def entity_surface_flags(groups: Sequence[Any]) -> int:
    """
    The one source-flag value a drawn brush model's entity node can carry (the compiler reads
    extras per node): its shadow bits if any surface has them, no-draw only when every surface
    is no-draw (no zombie_coast brush model has a no-draw face); -1 when none were carried.
    """
    carried = [g.surface_flags for g in groups if getattr(g, "surface_flags", -1) >= 0]
    if not carried:
        return -1
    flags = 0
    for value in carried:
        flags |= value & ~SURFACE_NO_DRAW
    if len(carried) == len(groups) and all(v & SURFACE_NO_DRAW for v in carried):
        flags |= SURFACE_NO_DRAW
    return flags


def _entity_extras(entity: CodirEntity) -> dict[str, str]:
    """
    Every source key the entity carries, minus the few the compiler owns.

    Deliberately not a whitelist. A whitelist looks safe and is not: it silently
    drops whatever it failed to anticipate, and the game only says so at level
    start. Carrying `targetname`/`target`/`spawnflags` but not `radius` is what
    produced

        ====================== COM_ERROR (1) ===============
        radius not specified for trigger_radius at (-5656 2440 52)

    which aborts the entire level after the map has otherwise loaded.
    """
    extras: dict[str, str] = {"classname": entity.classname}
    for key, value in (entity.keys or {}).items():
        if key in _WITHHELD_ENTITY_KEYS or value in (None, ""):
            continue
        extras[str(key)] = str(value)
    return extras


# ---------------------------------------------------------------------------
# glTF assembly
# ---------------------------------------------------------------------------


@dataclass
class _Mesh:
    """One accumulated mesh: positions, normals, UVs and indices."""

    positions: list[tuple[float, float, float]] = field(default_factory=list)
    normals: list[tuple[float, float, float]] = field(default_factory=list)
    uvs: list[tuple[float, float]] = field(default_factory=list)
    indices: list[int] = field(default_factory=list)

    def add_quad(
        self,
        corners: list[Vec3],
        normal: Vec3,
        uv_scale: float = 1.0 / 64.0,
    ) -> None:
        """Append one quad as two triangles, in glTF coordinates."""
        base = len(self.positions)
        for corner in corners:
            g = to_gltf(corner)
            self.positions.append((g[0], g[1], g[2]))
            n = to_gltf(normal)
            self.normals.append((n[0], n[1], n[2]))
            # Planar UVs from world position keeps texturing continuous across
            # adjacent plates instead of tiling each one identically.
            self.uvs.append((corner.x * uv_scale, corner.y * uv_scale))
        self.indices += [base, base + 1, base + 2, base, base + 2, base + 3]

    @property
    def empty(self) -> bool:
        return not self.indices


class WorldGltfBuilder:
    """Builds the `map_gfx.gltf` the T6 world compiler consumes."""

    def __init__(self, map_name: str, world_material: str) -> None:
        self.map_name = map_name
        self.world_material = world_material
        self.mesh = _Mesh()
        self.sky_mesh = _Mesh()
        self.sky_material: str = ""
        self.nodes: list[dict[str, Any]] = []
        #: Prop placements that collide but are not drawn: the source draws them as world
        #: surfaces and keeps only their collision as a clipmap static model.
        self.collision_only_nodes: list[dict[str, Any]] = []
        self.stats: dict[str, int] = {
            "floor_plates": 0,
            "storeys": 0,
            "xmodels": 0,
            "spawns": 0,
            "entities": 0,
            "lights": 0,
        }
        self.extensions: dict[str, Any] = {}
        self.notes: list[str] = []
        self.source_surfaces: list[dict] = []

        #: Primitives emitted from a decoded source world, one per material.
        self.world_groups: list[Any] = []
        #: The source map's collision triangle soup, written as its own map_col.
        self.collision: Any = None
        #: Extra collision-only geometry (reconstructed floors) merged into map_col.
        self.collision_extra = _Mesh()
        self.collision_partition_runs: list[int] = []
        #: Brush entities -- triggers, volumes, script brushmodels -- each a box.
        self.brush_entities: list[dict[str, Any]] = []
        #: Zombie zones, which are also brush entities but are kept addressable
        #: so a player spawn can be matched to the zone that contains it.
        self.zombie_zones: list[dict[str, Any]] = []
        #: Bounds of the source map's brush models, indexed as entities name them.
        self.brush_model_bounds: list[tuple[Vec3, Vec3]] = []
        #: The world's convex collision brushes, written beside the glTF.
        self.brush_set: Any = None
        #: The decoded source world, once read. Held because the props it places
        #: can only be resolved after model conversion has decided what exists.
        self.decoded_world: Any = None
        #: Props and surfaces carry their source reflection probe (see `_add_decoded_world`).
        self.split_by_probe = False
        #: The farthest the source draws each placed model (its placements' cull distances),
        #: carried onto the model's last LOD (`extend_model_draw_distance`).
        self.model_cull: dict[str, float] = {}
        #: The source map's baked light grid, written beside the glTF. This is what
        #: lights props and players; without it every one of them gets one flat
        #: ambient value for the whole map.
        self.light_grid: Any = None
        self.path_data: Any = None
        #: The world geometry builder, once the decoded world is emitted.
        self.geometry_builder: Any = None
        #: The source map's exposure in Black Ops II's units (codport.bo2.exposure).
        self.exposure: Any = None
        #: The source map's primary lights (codport.bo2.primary_lights), when carried.
        self.primary_lights: Any = None

    def add_world_geometry(self, builder: Any) -> Any:
        """
        Emit the decoded source world instead of a reconstruction.

        Takes a `convert.world_geometry.WorldGeometryBuilder`. Its groups become
        one glTF primitive each, carrying the map's own surfaces and their own
        materials -- walls, ceilings and terrain, not just floors inferred from
        where AI path nodes happen to sit.

        The collision mesh is not optional here. With no `map_col` file the world
        backend derives collision from the graphics mesh, and its collision vertex
        limit is 65,535; a real world's graphics buffer is several times that, so
        emitting geometry without collision turns a working build into a failing
        one. When the source collision cannot be used the caller is expected to
        fall back rather than ship half of this.
        """
        self.world_groups = self._detach_wall_chalk(list(builder.iter_groups()))
        self.collision = builder.collision_mesh()
        # Kept for the brush entities, whose own surfaces it builds (see `_add_brush_entity`).
        self.geometry_builder = builder

        plan = builder.plan
        self.stats["world_primitives"] = plan.group_count
        self.stats["world_triangles"] = plan.triangle_count
        self.stats["world_vertices"] = sum(len(g.positions) for g in self.world_groups)
        self.stats["world_materials"] = len({g.material for g in self.world_groups})
        self.stats["collision_triangles"] = plan.collision_triangle_count
        self.stats["collision_vertices"] = plan.collision_vertex_count

        self.notes.append(
            f"emitted the source world: {plan.triangle_count} triangles across "
            f"{plan.group_count} primitives, {self.stats['world_materials']} materials"
        )
        if plan.collapsed_materials:
            self.notes.append(
                f"{plan.collapsed_materials} layered world materials were reduced to their "
                "base layer, so decals and blend layers on world surfaces are missing"
            )
        if self.collision is not None:
            self.notes.append(
                f"collision comes from the source map's own triangle soup "
                f"({plan.collision_triangle_count} triangles), not from fitted primitives"
            )
        return plan

    #: World decals a script must be able to hide: the wall-buy chalk outlines. With Black Ops II's
    #: guns chosen (codport.gsc.arsenal_choice) a wall sells another gun, and its Black Ops chalk,
    #: baked into the static world, went on showing the old one (zombie_coast v86).
    CHALK_MATERIAL_TOKEN = "chalk_weapon_"
    CHALK_TARGETNAME = "codport_wall_chalk"

    def _detach_wall_chalk(self, groups: list[Any]) -> list[Any]:
        """
        Move every wall-buy chalk decal out of the static world onto its own script brushmodel.

        A chalk group holds every quad drawn with that material; each connected piece is one wall's
        outline, and becomes one `script_brushmodel` (targetname `codport_wall_chalk`,
        script_noteworthy the material) centred on itself. It is drawn exactly as before, has no
        collision, and the map's script can hide it.
        """
        from dataclasses import replace

        kept: list[Any] = []
        for group in groups:
            if self.CHALK_MATERIAL_TOKEN not in str(group.material).lower() or not group.indices:
                kept.append(group)
                continue
            for piece in _connected_pieces(group):
                piece = _lift_decal(piece)
                centre = [sum(p[i] for p in piece.positions) / len(piece.positions) for i in range(3)]
                local = [(p[0] - centre[0], p[1] - centre[1], p[2] - centre[2]) for p in piece.positions]
                piece = replace(piece, positions=local)
                lo = Vec3(*(min(p[i] for p in local) for i in range(3)))
                hi = Vec3(*(max(p[i] for p in local) for i in range(3)))
                self.brush_entities.append({
                    "name": f"brush_{len(self.brush_entities)}_script_brushmodel",
                    "translation": to_gltf(Vec3(*centre)),
                    "rotation": self._quaternion(Vec3(0.0, 0.0, 0.0)),
                    "extras": {
                        "classname": "script_brushmodel",
                        "targetname": self.CHALK_TARGETNAME,
                        "script_noteworthy": str(group.material).split("/")[-1],
                    },
                    "mins": lo,
                    "maxs": hi,
                    "gfx_groups": [piece],
                    "angles": Vec3(0.0, 0.0, 0.0),
                })
                self.stats["wall_chalk_detached"] = self.stats.get("wall_chalk_detached", 0) + 1
                # Its twin: the same quad drawing the Black Ops II gun's chalk (codport.bo2.wall_chalk),
                # hidden until those guns are chosen.
                resolver = getattr(self, "chalk_resolver", None)
                twin = resolver(tuple(centre), str(group.material), _units_per_u(piece)) if resolver is not None else None
                if twin:
                    self.brush_entities.append({
                        "name": f"brush_{len(self.brush_entities)}_script_brushmodel",
                        "translation": to_gltf(Vec3(*centre)),
                        "rotation": self._quaternion(Vec3(0.0, 0.0, 0.0)),
                        "extras": {
                            "classname": "script_brushmodel",
                            "targetname": self.CHALK_TARGETNAME + "_bo2",
                            "script_noteworthy": twin.split("/")[-1],
                        },
                        "mins": lo,
                        "maxs": hi,
                        "gfx_groups": [replace(piece, material=twin)],
                        "angles": Vec3(0.0, 0.0, 0.0),
                    })
                    self.stats["wall_chalk_bo2"] = self.stats.get("wall_chalk_bo2", 0) + 1
        return kept

    def add_source_world(self, data: dict) -> None:
        from codport.formats.worldmesh import validate_world_mesh
        self.source_surfaces = validate_world_mesh(data)['surfaces']
        self.mesh = _Mesh()
        for s in self.source_surfaces:
            base = len(self.mesh.positions)
            self.mesh.positions.extend(tuple(to_gltf(Vec3(*p))) for p in s['positions'])
            self.mesh.normals.extend(tuple(to_gltf(Vec3(*n))) for n in s['normals'])
            self.mesh.uvs.extend(tuple(uv) for uv in s['uvs'])
            self.mesh.indices.extend(base+i for i in s['indices'])
        self.stats['source_surfaces'] = len(self.source_surfaces)
        self.stats['source_triangles'] = len(self.mesh.indices)//3
        self.stats['source_vertices'] = len(self.mesh.positions)
        self.notes.append('Imported explicit world surfaces; original ClipMap, light bake and gameplay remain unverified')

    # ---- world surfaces --------------------------------------------------

    def add_floors(self, entities: Iterable[CodirEntity], target: "_Mesh | None" = None) -> None:
        """
        Reconstruct walkable floors from the AI navigation cloud.

        Emitted as real world surfaces, so they are drawn *and* collidable --
        unlike the clip-primitive fallback, which is invisible.

        `target` lets the plates go somewhere other than the drawn world. When the
        map's own geometry is being compiled the plates are not wanted on screen,
        but they are still wanted underfoot: the world backend only supports
        axis-aligned box brushes, so the source's convex brushes -- which in a COD
        map are most of the walls and many of the floors -- cannot be carried, and
        without the plates the player would see the real map and fall through it.
        """
        nodes = [
            e for e in entities
            if e.role in (EntityRole.PATH_NODE, EntityRole.NAV_HINT)
        ]
        if len(nodes) < MIN_NODES_PER_STOREY:
            self.notes.append(
                f"only {len(nodes)} path nodes; no floors could be reconstructed"
            )
            return

        for storey_z, group in self._storeys(nodes):
            cells = self._cells_for(group)
            for cx, cy in sorted(cells):
                self._add_floor_plate(cx, cy, storey_z - FLOOR_DROP, target)
                self.stats["floor_plates"] += 1
            self.stats["storeys"] += 1

    def _storeys(self, nodes: list[CodirEntity]) -> list[tuple[float, list[CodirEntity]]]:
        ordered = sorted(nodes, key=lambda e: e.transform.origin.z)
        groups: list[tuple[float, list[CodirEntity]]] = []
        current: list[CodirEntity] = []
        base: float | None = None

        for node in ordered:
            z = node.transform.origin.z
            if base is None or abs(z - base) <= STOREY_TOLERANCE:
                base = z if base is None else base
                current.append(node)
            else:
                if len(current) >= MIN_NODES_PER_STOREY:
                    groups.append(
                        (sum(n.transform.origin.z for n in current) / len(current), current)
                    )
                current = [node]
                base = z

        if len(current) >= MIN_NODES_PER_STOREY:
            groups.append(
                (sum(n.transform.origin.z for n in current) / len(current), current)
            )
        return groups

    def _cells_for(self, nodes: list[CodirEntity]) -> set[tuple[int, int]]:
        """
        Grid cells covered by this storey.

        Path nodes are sparser than the floor beneath them, so each occupied
        cell is grown by one in every direction to close the gaps between
        them. Without that the floor comes out as isolated islands.
        """
        occupied = {
            (
                int(math.floor(n.transform.origin.x / FLOOR_CELL)),
                int(math.floor(n.transform.origin.y / FLOOR_CELL)),
            )
            for n in nodes
        }
        grown: set[tuple[int, int]] = set()
        for cx, cy in occupied:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    grown.add((cx + dx, cy + dy))
        return grown

    def _add_floor_plate(self, cx: int, cy: int, z: float, target: "_Mesh | None" = None) -> None:
        x0, y0 = cx * FLOOR_CELL, cy * FLOOR_CELL
        x1, y1 = x0 + FLOOR_CELL, y0 + FLOOR_CELL
        # Counter-clockwise seen from above, so the normal points up (+Z).
        (target if target is not None else self.mesh).add_quad(
            [Vec3(x0, y0, z), Vec3(x1, y0, z), Vec3(x1, y1, z), Vec3(x0, y1, z)],
            Vec3(0.0, 0.0, 1.0),
        )

    # ---- placements ------------------------------------------------------

    def add_static_models(
        self, entities: Iterable[CodirEntity], available: set[str], entity_models: Iterable[str] = ()
    ) -> None:
        """
        Place every converted prop at its original position and rotation.

        Only models that actually converted are placed; referencing one that is
        not in the zone would fail the link. `entity_models` are models a zone loaded
        with the map already holds, which a script_model entity may name: mp_area51's
        CTF flags are `mp_flag_neutral`, in Black Ops II's own common zones.
        """
        skipped = 0
        # Remembered for `add_entities`, which emits script_models as real entities.
        self.entity_models_available = set(available) | set(entity_models)
        for entity in entities:
            if entity.role is not EntityRole.STATIC_MODEL or not entity.model:
                continue
            if entity.is_brush_model:
                continue
            # A script_model stays an entity (see `add_entities`). Baked into the world it cannot
            # be deleted: Black Ops II's _gameobjects::main deletes every entity whose
            # script_gameobjectname does not name the running gametype, and on mp_nuked and
            # mp_area51 v26 the S&D bomb sites, HQ crates and CTF flags stood in every mode.
            if getattr(entity, "classname", "") == "script_model":
                continue
            if entity.model not in available:
                skipped += 1
                continue

            # An entity prop was a script_model in the source, not a clipmap static
            # model: whether it stopped players depended on the entity, which the port
            # does not keep. Its model may still carry collision surfaces for the
            # world's own placements, so it is drawn but kept out of map_col; otherwise
            # it would become a solid static model the source never had. Measured on
            # mp_area51: 30 such props (doors, barrels, crates) put two barriers on
            # routes the source leaves clear.
            self.nodes.append(
                {
                    "name": f"xm_{self.stats['xmodels']}_{entity.model}",
                    "translation": to_gltf(entity.transform.origin),
                    "rotation": self._quaternion(entity.transform.angles),
                    "mesh": 1,  # placeholder marker; bounds come from it
                    "extras": {"xmodel": entity.model, "codport_static_collision": False},
                }
            )
            self.stats["xmodels"] += 1
            self.stats["entity_props_visual_only"] = self.stats.get("entity_props_visual_only", 0) + 1

        if skipped:
            self.notes.append(
                f"{skipped} placed models were not in the converted set and were "
                "left out of the world"
            )

    def add_world_static_models(
        self, package: Any, available: set[str], findings: FindingLog | None = None
    ) -> int:
        """
        Place the props the source world itself positions.

        A Call of Duty map holds its scenery in two different places. A handful of
        props are entities, and `add_static_models` places those. The overwhelming
        majority are static model instances inside the GfxWorld, which no entity
        ever mentions -- on mp_area51 that is 6964 placements against 194 entities.
        Reading only the entity list therefore yields a map with its architecture
        present and almost all of its scenery missing, which in a bunker map reads
        as whole walls being absent.

        Each record carries an origin, a 3x3 orientation and a uniform scale.
        Models that did not convert are skipped rather than referenced, because a
        placement pointing at an xmodel that is not in the zone fails the link.
        """
        try:
            records = list(package.read_static_models())
        except (AttributeError, ValueError, OSError):
            return 0

        model_names = list(package.model_names())
        if not records or not model_names:
            return 0

        # Models the source clipmap makes solid. The collision itself travels on the
        # converted xmodel (see ModelConverter._source_collision); here it is only
        # counted, so a solid prop lost with its model is reported, not silent.
        solid_models: set[str] = set()
        reader = getattr(package, "read_static_model_collision", None)
        if reader is not None:
            try:
                solid_models = {str(e.get("name")) for e in reader().values() if e.get("collSurfs")}
            except (ValueError, OSError):
                solid_models = set()
        solid_placed = 0
        solid_lost = 0

        placed = 0
        skipped_missing = 0
        skipped_index = 0
        for record in records:
            index = record.model_index
            if index < 0 or index >= len(model_names):
                skipped_index += 1
                continue

            name = model_names[index]
            if not name or name not in available:
                skipped_missing += 1
                if name in solid_models:
                    solid_lost += 1
                continue
            if name in solid_models:
                solid_placed += 1

            extras: dict[str, Any] = {"xmodel": name}
            if self.primary_lights is not None and record.primary_light >= 0:
                extras["codport_primary_light"] = record.primary_light
            if self.split_by_probe and record.reflection_probe >= 0:
                extras["codport_probe"] = record.reflection_probe
            # The distance the source stopped drawing this prop at. With no
            # visibility tree the port already draws far more than the original
            # did, so the one piece of culling the source does give us is worth
            # carrying rather than replacing with a single distance for the map.
            if record.cull_dist > 0.0:
                extras["cullDist"] = round(record.cull_dist, 1)
                self.model_cull[name] = max(self.model_cull.get(name, 0.0), float(record.cull_dist))

            node: dict[str, Any] = {
                "name": f"xm_{self.stats['xmodels']}_{name}",
                "translation": to_gltf(Vec3(*record.origin)),
                "rotation": self._quaternion(axis_to_angles(record.axis)),
                "mesh": 1,  # placeholder marker; the referenced xmodel is drawn
                "extras": extras,
            }
            # A scale of 0 means the source recorded none, not that the prop is
            # invisible, so it is left alone rather than collapsing the model.
            if record.scale and abs(record.scale - 1.0) > 1e-4:
                node["scale"] = [record.scale] * 3

            self.nodes.append(node)
            self.stats["xmodels"] += 1
            placed += 1

        # Collision-only placements: clipmap static models with no graphics placement. The
        # map compiler can fold a model's visuals into world surfaces and keep only its
        # collision as a static model -- mp_nuked's moving truck is drawn by world surfaces
        # (wc/mtl_t5_veh_movingtruck_*) while its collision is one clip static model, and a
        # port that places props from graphics placements alone loses it. Placing the model
        # in map_col only makes it collide without drawing it twice. The transform is the
        # clip record's own: inv(invScaledAxis.T) == axis.T * scale, measured on 4,712 of
        # mp_area51's uniquely paired placements (the rest share a model and origin).
        collision_only = 0
        collision_only_missing = 0
        clip_blob = getattr(package, "clip_static_models", None)
        if solid_models and clip_blob is not None and getattr(clip_blob, "present", False):
            import collections

            import numpy as np

            from codport.formats.worldpkg import CLIP_SMODEL

            drawn = collections.Counter(
                (model_names[r.model_index], tuple(float(np.round(c, 0)) for c in r.origin))
                for r in records if 0 <= r.model_index < len(model_names)
            )
            clip_names = list(getattr(package, "clip_model_names", None) or [])
            for clip_record in clip_blob.records(CLIP_SMODEL):
                clip_index = int(clip_record[0])
                clip_name = clip_names[clip_index] if 0 <= clip_index < len(clip_names) else ""
                key = (clip_name, tuple(float(np.round(c, 0)) for c in clip_record[1:4]))
                if drawn[key] > 0:
                    drawn[key] -= 1
                    continue
                if clip_name not in solid_models:
                    continue
                if clip_name not in available:
                    collision_only_missing += 1
                    continue
                try:
                    to_world = np.linalg.inv(np.array(clip_record[4:13], dtype=float).reshape(3, 3).T)
                except np.linalg.LinAlgError:
                    continue
                scale = float(np.linalg.norm(to_world, axis=0).mean())
                if not scale > 0.0:
                    continue
                axis_rows = [float(v) for v in (to_world / scale).T.reshape(9)]
                node = {
                    "name": f"xmc_{collision_only}_{clip_name}",
                    "translation": to_gltf(Vec3(*(float(c) for c in clip_record[1:4]))),
                    "rotation": self._quaternion(axis_to_angles(axis_rows)),
                    "mesh": 1,
                    "extras": {"xmodel": clip_name},
                }
                if abs(scale - 1.0) > 1e-4:
                    node["scale"] = [scale] * 3
                self.collision_only_nodes.append(node)
                collision_only += 1

        if findings is not None:
            findings.emit(
                "WORLD_PROPS_PLACED", Category.WORLD, Severity.INFO,
                f"placed {placed} of the {len(records)} props the source world positions",
                detail={
                    "placed": placed,
                    "total": len(records),
                    "models_unavailable": skipped_missing,
                    "bad_model_index": skipped_index,
                    "solid_placed": solid_placed,
                    "solid_lost": solid_lost,
                },
                confidence=1.0,
            )
            if solid_models:
                findings.emit(
                    "WORLD_PROP_COLLISION_CARRIED", Category.WORLD, Severity.INFO,
                    f"{solid_placed} placed props collide through their source models' own "
                    f"collision surfaces ({len(solid_models)} models)",
                    detail={"solid_placed": solid_placed, "solid_models": len(solid_models)},
                    confidence=1.0,
                )
            if solid_lost:
                findings.emit(
                    "WORLD_PROP_COLLISION_LOST", Category.WORLD, Severity.WARNING,
                    f"{solid_lost} solid props were not placed because their models did not "
                    "convert, so their collision is missing as well",
                    likely_cause="The model was dropped earlier (missing materials or no usable LOD).",
                    detail={"solid_lost": solid_lost},
                )
            if collision_only or collision_only_missing:
                findings.emit(
                    "WORLD_PROP_COLLISION_ONLY", Category.WORLD,
                    Severity.WARNING if collision_only_missing else Severity.INFO,
                    f"{collision_only} props the source draws as world surfaces keep their static-model "
                    "collision" + (f"; {collision_only_missing} could not, because their models did not convert"
                                   if collision_only_missing else ""),
                    detail={"collision_only": collision_only, "collision_only_missing": collision_only_missing},
                    confidence=1.0,
                )

        if skipped_missing:
            self.notes.append(
                f"{skipped_missing} world props reference models that are not in the "
                "zone and were left out"
            )
        if skipped_index:
            self.notes.append(
                f"{skipped_index} world props name a model index outside the world's "
                "own model list"
            )
        return placed

    def add_spawns(self, entities: Iterable[CodirEntity], gamemode: str) -> int:
        """
        Emit player spawns.

        The compiler requires at least one or it refuses to build the map. The
        `spawnpoint` value is the TEAM in multiplayer, where it must be one of
        `attacker`, `defender` or `all` -- the compiler rejects anything else.

        Zombies is different: the value is a spawnpoint *group* name, and it is
        what ties a spawn to a zone. A spawn is given the group of whichever
        zone volume contains it, so players start in the zone the original put
        them in rather than in whichever zone happens to be first.
        """
        zombies = gamemode == "zm"

        for entity in entities:
            if entity.role not in (EntityRole.PLAYER_SPAWN, EntityRole.TEAM_SPAWN):
                continue

            group = "all"
            if zombies:
                group = self._spawnpoint_group_for(entity.transform.origin)

            self.nodes.append(
                {
                    "name": f"spawn_{self.stats['spawns']}",
                    "translation": to_gltf(entity.transform.origin),
                    "rotation": self._quaternion(entity.transform.angles),
                    "extras": {"spawnpoint": group},
                }
            )
            self.stats["spawns"] += 1
        return self.stats["spawns"]

    def _spawnpoint_group_for(self, origin: Vec3) -> str:
        """
        The zombies spawnpoint group a point belongs to.

        Falls back to the first zone's group, then to `all`: a spawn with a group
        no zone claims would leave players unable to spawn at all, which is worse
        than putting them in the wrong zone.
        """
        for zone in self.zombie_zones:
            mins, maxs = zone["world_mins"], zone["world_maxs"]
            if (mins.x <= origin.x <= maxs.x
                    and mins.y <= origin.y <= maxs.y
                    and mins.z <= origin.z <= maxs.z):
                return str(zone["extras"]["spawnpoint_group"])
        if self.zombie_zones:
            return str(self.zombie_zones[0]["extras"]["spawnpoint_group"])
        return "all"

    def add_zombie_zones(self, entities: Iterable[CodirEntity]) -> int:
        """
        Emit the map's zombie zones.

        A zone is a volume that ties together where players may be and which
        zombie spawners are active while they are there. Black Ops spells this
        out in its entities, so none of it has to be invented:

            info_volume  script_noteworthy "player_volume"
                         targetname        "lighthouse1_zone"
                         target            "lighthouse1_zone_spawners"
                         model             "*1"

        `targetname` is the zone name, `target` names the spawner group, and the
        brush model gives the volume. The spawnpoint group is the one piece with
        no source spelling, so it is derived from the zone name and the same name
        is given to the spawns that fall inside the volume.

        A zone node must NOT carry a `classname`: the compiler tests for that
        first and would route the node to the generic entity path instead.
        """
        from codport.bo2.zombies_ai import zone_groups

        entities = list(entities)
        # World at War's zone volumes carry no `player_volume` mark (codport.bo2.zombies_ai.zone_groups);
        # with no zones Black Ops II killed every player on spawn as out of the playable area and
        # spawned no zombies (Five Nights, 2026-10-05).
        groups = zone_groups(entities)
        emitted = 0
        for entity in entities:
            if entity.role is not EntityRole.INFO_VOLUME:
                continue
            mark = str(entity.keys.get("script_noteworthy") or "")
            if mark != "player_volume" and not (not mark and str(entity.keys.get("target") or "") in groups):
                continue

            zone_name = str(entity.keys.get("targetname") or "").strip()
            spawner_group = str(entity.keys.get("target") or "").strip()
            if not zone_name or not spawner_group:
                continue

            bounds = self._brush_bounds_for(entity)
            if bounds is None:
                continue
            mins, maxs = bounds

            origin = entity.transform.origin
            record = {
                "name": f"zone_{emitted}_{zone_name}",
                "translation": to_gltf(origin),
                "rotation": self._quaternion(entity.transform.angles),
                "extras": {
                    "zone": zone_name,
                    "spawner_group": spawner_group,
                    "spawnpoint_group": f"{zone_name}_spawnpoints",
                },
                "mins": mins,
                "maxs": maxs,
                # World space, for deciding which zone a spawn sits in.
                "world_mins": Vec3(origin.x + mins.x, origin.y + mins.y, origin.z + mins.z),
                "world_maxs": Vec3(origin.x + maxs.x, origin.y + maxs.y, origin.z + maxs.z),
            }
            self.zombie_zones.append(record)
            self.brush_entities.append(record)
            emitted += 1

        self.stats["zombie_zones"] = emitted
        self.stats["brush_entities"] = len(self.brush_entities)
        return emitted

    def add_zombie_spawners(self, entities: Iterable[CodirEntity]) -> int:
        """
        Emit the zombie spawners, grouped the way the source grouped them.

        Each spawner's `targetname` is its group, and it matches the `target` of
        the zone that activates it. Without these a zombies map loads and is
        walkable but nothing ever spawns.
        """
        emitted = 0
        for entity in entities:
            if entity.role is not EntityRole.ENEMY_SPAWNER:
                continue
            group = str(entity.keys.get("targetname") or "").strip()
            if not group:
                continue

            self.nodes.append(
                {
                    "name": f"zspawner_{emitted}",
                    "translation": to_gltf(entity.transform.origin),
                    "rotation": self._quaternion(entity.transform.angles),
                    "extras": {"spawner": group},
                }
            )
            emitted += 1

        self.stats["zombie_spawners"] = emitted
        return emitted

    def _brush_bounds_for(self, entity: CodirEntity) -> tuple[Vec3, Vec3] | None:
        """The local bounds of the brush model an entity names, if it names one."""
        model = str(entity.keys.get("model") or "")
        if not model.startswith("*"):
            return None
        try:
            index = int(model[1:])
        except ValueError:
            return None
        if not (0 <= index < len(self.brush_model_bounds)):
            return None
        mins, maxs = self.brush_model_bounds[index]
        if maxs.x - mins.x < 1.0 or maxs.y - mins.y < 1.0 or maxs.z - mins.z < 1.0:
            return None
        return mins, maxs

    def add_planned_mp_spawns(self, entities: Iterable[CodirEntity]) -> int:
        """Free-for-all, team and start spawns over the map's densest area of AI path nodes."""
        from codport.bo2.mp_spawns import plan_mp_spawns

        entities = list(entities)
        nodes = [e.transform.origin for e in entities if e.role in (EntityRole.PATH_NODE, EntityRole.NAV_HINT)]
        planned = plan_mp_spawns([(o.x, o.y, o.z) for o in nodes])
        if not planned:
            return self.add_fallback_spawns(entities) if self.stats["spawns"] == 0 else self.stats["spawns"]
        for i, spawn in enumerate(planned):
            x, y, z = spawn.origin
            self.nodes.append(
                {
                    "name": f"spawn_planned_{i}",
                    "translation": to_gltf(Vec3(x, y, z + 8.0)),
                    "rotation": self._quaternion(Vec3(0.0, spawn.yaw, 0.0)),
                    "extras": {"spawnpoint": spawn.team},
                }
            )
            self.stats["spawns"] += 1
        teams = {t: sum(1 for s in planned if s.team == t) for t in ("all", "attacker", "defender")}
        self.notes.append(
            f"multiplayer spawns planned over the map's AI path nodes: {teams['all']} free-for-all/team, "
            f"{teams['attacker']} + {teams['defender']} team starts (codport.bo2.mp_spawns)"
        )
        return self.stats["spawns"]

    def add_fallback_spawns(self, entities: Iterable[CodirEntity], count: int = 8) -> int:
        """
        Invent spawns on the reconstructed floor when the map has none.

        A source map whose spawns are created by script, or whose spawn class
        was not recognised, would otherwise fail to build at all. Reported, not
        silent.
        """
        nodes = [
            e for e in entities
            if e.role in (EntityRole.PATH_NODE, EntityRole.NAV_HINT)
        ]
        if not nodes:
            return 0

        # Spread them through the cloud rather than clustering at one end.
        step = max(1, len(nodes) // count)
        for i, node in enumerate(nodes[::step][:count]):
            origin = node.transform.origin
            self.nodes.append(
                {
                    "name": f"spawn_fallback_{i}",
                    "translation": to_gltf(Vec3(origin.x, origin.y, origin.z + 16.0)),
                    "extras": {"spawnpoint": "all"},
                }
            )
            self.stats["spawns"] += 1

        self.notes.append(
            f"the source map had no recognised player spawns; {self.stats['spawns']} "
            "were placed on the reconstructed floor so the map can be entered"
        )
        return self.stats["spawns"]

    def _add_script_model(self, entity: CodirEntity, available: set[str] | None) -> bool:
        """
        Emit a script_model as a point entity that keeps its model.

        Scripts find these by targetname and gametypes delete them by script_gameobjectname:
        Black Ops II's `_gameobjects::main` removes every entity whose gameobject names do not
        include the running mode. mp_area51 has 211 in its source -- bomb stacks, HQ crates, CTF
        flags, doors present only in some modes. Baked into the world as visual-only props they
        could be neither found nor deleted, and had no collision at all.

        Returns False, emitting nothing, when the model did not convert: an entity naming a
        model the zone lacks would fail the link.
        """
        model = entity.model
        if not model or entity.is_brush_model:
            return False
        if available is not None and model not in available:
            return False
        extras = _entity_extras(entity)
        extras["model"] = model
        self.nodes.append(
            {
                "name": f"ent_{self.stats['entities']}_script_model",
                "translation": to_gltf(entity.transform.origin),
                "rotation": self._quaternion(entity.transform.angles),
                "extras": extras,
            }
        )
        self.stats["entities"] += 1
        self.stats["script_model_entities"] = self.stats.get("script_model_entities", 0) + 1
        return True

    def add_entities(self, entities: Iterable[CodirEntity]) -> None:
        """
        Carry the remaining gameplay entities into the world.

        Point entities -- script structs, origins, anchors -- come across
        directly. Brush-based classes (triggers, info_volumes, brushmodels) are
        skipped: the compiler requires each to be an axis-aligned six-sided box
        mesh, and the source's brush geometry lives inside a BSP that cannot be
        read. Skipping is reported, not silent.

        **Path nodes are held back, and it is not because they do not matter.**
        They are read earlier in this class to reconstruct floors and fallback
        spawns, and they are not emitted as entities. Without them a zombies
        port has no AI node graph: measured on zombie_coast, whose 2,291 nodes
        (2,173 `node_pathnode`, 59 each `node_negotiation_begin`/`end`) survive
        conversion, every barrier reports zero nodes and no zombie can move.
        Stock `zm_nuked` ships 889 of them in its own entity string, so Black
        Ops II clearly reads them from there.

        Emitting them anyway is not enough, and was tried: zombie_coast with
        all 2,291 in the entity string **crashes during load**, before the map
        script's `main()` runs at all --

            EXCEPTION_ACCESS_VIOLATION reading 0xc3b74ca9 at 0x005ffd13
            movzx eax, word ptr [esi + ebx + 4]   ; esi = [edi + 0x40]

        -- which is the path-node link walker: a u16 link count at `+0x3c`, a
        16-byte-per-link array at `+0x40`, each link's target index feeding a
        144-byte node record whose origin sits at `+0x18`. The node pointer
        itself is garbage, so the graph is half-built. The links are what is
        missing: Black Ops II's own maps carry compiled path data alongside the
        node entities, and this backend emits no such data, so the nodes arrive
        with nothing joining them up. Until the world compiler can write that,
        shipping the entities alone trades "no zombies" for "will not load".
        """
        emitted_roles = {
            EntityRole.WORLDSPAWN,
            EntityRole.INTERMISSION,
            EntityRole.PLAYER_SPAWN,
            EntityRole.TEAM_SPAWN,
            EntityRole.STATIC_MODEL,
            EntityRole.PATH_NODE,
            EntityRole.NAV_HINT,
        }
        brush_roles = {
            EntityRole.BRUSH_MODEL,
            EntityRole.TRIGGER_USE,
            EntityRole.TRIGGER_TOUCH,
            EntityRole.TRIGGER_RADIUS,
            EntityRole.TRIGGER_DAMAGE,
            EntityRole.TRIGGER_HURT,
            EntityRole.TRIGGER_LOOK,
            EntityRole.INFO_VOLUME,
            EntityRole.CLIP,
        }

        skipped_brush = 0
        orphaned: dict[str, int] = {}
        available_models = getattr(self, "entity_models_available", None)
        script_models = dropped_script_models = 0
        for entity in entities:
            # Before the role filter: script_models are STATIC_MODEL too, and they stay entities.
            if entity.role is EntityRole.STATIC_MODEL and entity.classname == "script_model":
                if self._add_script_model(entity, available_models):
                    script_models += 1
                else:
                    dropped_script_models += 1
                continue
            if entity.role in emitted_roles:
                continue
            # A brush entity the backend will build gets a real box. One it will not
            # falls through to the orphan check below, so a dangling model reference
            # is still dropped rather than shipped.
            if entity.role in brush_roles and self._add_brush_entity(entity):
                continue

            # An entity whose `model` is `"*17"` names brush model 17 inside the
            # source BSP. Triggers, volumes and script brushmodels are emitted as
            # boxes above; the classes that reach here are ones the backend builds
            # no brush for, so their reference cannot resolve -- and the entity must
            # go with it rather than ship pointing at nothing.
            #
            # This is not cosmetic. Black Ops II reads such an entity's model
            # key and parses the index with `atoi( model + 1 )`, skipping the
            # asterisk. With the key gone the pointer is null, the `+ 1` makes
            # it 1, and the map dies reading address 0x00000001 before it ever
            # appears -- which is exactly how a ported map with 23 `glass`
            # entities behaved. Stock `mp_hijacked` carries ten of them and a
            # matching `glasses` asset; a port that can build neither must not
            # keep the entities.
            if entity.is_brush_model:
                orphaned[entity.classname] = orphaned.get(entity.classname, 0) + 1
                continue

            # A brush-role entity that got neither a box nor an orphan verdict has
            # no extent to give it, so it is reported rather than shipped as a point.
            if entity.role in brush_roles:
                skipped_brush += 1
                continue

            extras = _entity_extras(entity)

            if entity.classname == "script_vehicle" and entity.keys.get("model"):
                extras["model"] = entity.keys["model"]

            # T6's native vehicle spawn reads model bounds without checking for
            # a null model (zombie_coast, r5346: 0x470794, read at 0x58).
            # A foreign zipline vehicle with no model must remain only an anchor.
            #
            # Nor may it name a vehicle type no loaded zone holds. The engine prints
            # `Could not load vehicle "misc_freefall"`, spawns it on defaultvehicle_mp,
            # and that definition's tags are not on the entity's model: G_DObjCalcBone
            # (0x477340) is handed bone -1 and DObjGetHierarchyBits (0x6d6360) reads a
            # null model at +0xc (zombie_coast v43 on tag_origin, r5346, 0x6d64a5).
            vehicle_types = getattr(self, "entity_vehicles_available", None)
            if entity.classname == "script_vehicle" and (
                not extras.get("model")
                or (available_models is not None and extras["model"] not in available_models)
                or vehicle_types is None
                or (extras.get("vehicletype") or "").lower() not in vehicle_types
            ):
                extras["classname"] = "script_origin"
                extras["codport_source_classname"] = "script_vehicle"
                for key in ("model", "vehicletype"):
                    if key in extras:
                        extras["codport_source_" + key] = extras.pop(key)
                self.notes.append(
                    f"Vehicle {entity.targetname or entity.index} became a script_origin: "
                    "no usable model or vehicle type; vehicle/zipline behaviour requires a T6 adapter"
                )

            self.nodes.append(
                {
                    "name": f"ent_{self.stats['entities']}_{entity.classname}",
                    "translation": to_gltf(entity.transform.origin),
                    "rotation": self._quaternion(entity.transform.angles),
                    "extras": extras,
                }
            )
            self.stats["entities"] += 1

        if script_models:
            self.notes.append(
                f"{script_models} script_models were emitted as entities, so scripts can find them "
                "and gametypes can delete the ones that belong to other modes"
            )
        if dropped_script_models:
            self.notes.append(
                f"{dropped_script_models} script_models were dropped: their model did not convert, "
                "and an entity naming a model the zone lacks would fail the link"
            )

        if self.brush_entities:
            self.notes.append(
                f"{len(self.brush_entities)} brush entities (triggers, volumes, "
                "script brushmodels) were emitted as axis-aligned boxes from the "
                "source's own brush model bounds"
            )

        if skipped_brush:
            self.notes.append(
                f"{skipped_brush} brush-based entities were not emitted: they name no "
                "brush model and carry no radius, so there is nothing to give them an "
                "extent"
            )

        if orphaned:
            listed = ", ".join(f"{n} x {c}" for c, n in sorted(orphaned.items()))
            self.notes.append(
                f"{sum(orphaned.values())} entities were dropped because they name "
                f"a brush model that cannot be emitted ({listed}); Black Ops II "
                "parses that reference with atoi(model + 1) and crashes reading "
                "address 1 when the key is absent"
            )
            self.stats["orphaned_brush_entities"] = sum(orphaned.values())

    #: Classes the world backend will actually build a brush for. Anything else
    #: with a `model "*N"` key becomes a point entity whose model reference dangles,
    #: which is the crash described in `add_entities`.
    BRUSH_CLASSES: tuple[str, ...] = ("script_brushmodel", "info_volume")

    def _add_brush_entity(self, entity: CodirEntity) -> bool:
        """
        Emit a trigger, volume or script brushmodel as an axis-aligned box.

        Returns False when the entity cannot be given an extent, in which case the
        caller reports it as skipped rather than shipping something the compiler
        will refuse or the game will crash on.

        Two sources of extent, both real rather than guessed:

        * a `model "*N"` key names brush model N in the source BSP, whose bounds the
          world package now carries -- and they are already *local to the entity
          origin*, which is exactly the space the backend wants brush vertices in;
        * `trigger_radius` has no brush at all, just a radius (and sometimes a
          height), so its box comes from those.

        The backend builds the brush from the bounding box of whatever vertices the
        node's mesh carries, so eight corners is the whole requirement. It also
        refuses a brush-class node that still has a `model` key, so that key is
        deliberately not copied.
        """
        classname = entity.classname
        is_brush_class = classname.startswith("trigger_") or classname in self.BRUSH_CLASSES
        if not is_brush_class:
            # A `glass` or `heli_height_lock` entity names a brush model but is not a
            # class the backend builds one for, so it would keep a dangling model
            # reference. Those stay dropped; `add_entities` explains why.
            return False

        mins = maxs = None
        model_index = -1
        model = str(entity.keys.get("model") or "")
        if model.startswith("*"):
            try:
                index = int(model[1:])
            except ValueError:
                index = -1
            model_index = index
            if 0 <= index < len(self.brush_model_bounds):
                mins, maxs = self.brush_model_bounds[index]

        if mins is None:
            radius = _parse_float(entity.keys.get("radius"))
            if radius and radius > 0.0:
                height = _parse_float(entity.keys.get("height")) or radius * 2.0
                mins = Vec3(-radius, -radius, -height * 0.5)
                maxs = Vec3(radius, radius, height * 0.5)

        if mins is None or maxs is None:
            return False

        # A zero-thickness box gives the backend a degenerate brush; nudge it to
        # something the collision system can actually test against.
        size = [maxs.x - mins.x, maxs.y - mins.y, maxs.z - mins.z]
        if min(size) < 1.0:
            pad = [0.0 if s >= 1.0 else (1.0 - s) * 0.5 for s in size]
            mins = Vec3(mins.x - pad[0], mins.y - pad[1], mins.z - pad[2])
            maxs = Vec3(maxs.x + pad[0], maxs.y + pad[1], maxs.z + pad[2])

        extras = _entity_extras(entity)
        # The compiler builds this entity's collision from the source brush model's
        # own brushes when the side-car carries them; the box below is its fallback.
        # A string, because the compiler reads every entity extra as one.
        brush_set = getattr(self, "brush_set", None)
        if model_index >= 0 and brush_set is not None and model_index in brush_set.model_indices():
            extras["codport_submodel"] = str(model_index)

        record = {
            "name": f"brush_{len(self.brush_entities)}_{classname}",
            "translation": to_gltf(entity.transform.origin),
            "rotation": self._quaternion(entity.transform.angles),
            "extras": extras,
            "mins": mins,
            "maxs": maxs,
        }

        # A script brushmodel that draws something -- a door, a window board, a debris pile,
        # a decal -- carries its own surfaces, stored relative to its origin. It is emitted in
        # map_gfx as `script_brushmodel_gfx` with those surfaces, which the compiler turns into
        # a drawn brush model; with `codport_submodel` the same model also collides with its
        # source brushes. One entity, drawn and solid, that its script can move and delete.
        builder = self.geometry_builder
        if classname == "script_brushmodel" and model_index > 0 and builder is not None:
            groups = builder.model_groups(model_index)
            if groups:
                groups = [_lift_decal(g) if self.CHALK_MATERIAL_TOKEN in str(g.material).lower() else g
                          for g in groups]
                record["gfx_groups"] = groups
                record["angles"] = entity.transform.angles
                self.stats["drawn_brush_models"] = self.stats.get("drawn_brush_models", 0) + 1

        self.brush_entities.append(record)
        self.stats["brush_entities"] = len(self.brush_entities)
        return True

    def add_worldspawn(self, worldspawn_keys: dict[str, str]) -> None:
        """Carry the source lighting across. These keys are engine-identical."""
        extras: dict[str, str] = {"classname": "worldspawn"}
        extras.update({k: str(v) for k, v in worldspawn_keys.items()})
        self.nodes.append(
            {"name": "worldspawn", "translation": [0.0, 0.0, 0.0], "extras": extras}
        )

    def add_sky(self, material: str, margin: float = 4096.0, height: float = 6144.0) -> None:
        """
        Enclose the map in a sky shell so the sky is actually drawn.

        Setting `gfxWorld->skyBoxModel` is not enough on its own. Black Ops II
        draws the skybox *through* surfaces flagged `GFX_SURFACE_IS_SKY`, and
        the compiler sets that flag from the surface material's content bits.
        A map with no such surface has nothing for the sky to show through, so
        everything past the geometry is black -- which is exactly what a port
        with only reconstructed floors looks like.

        The shell is an inward-facing box around the map, carrying the map's
        own skybox material and tagged `sky,nonsolid,nocastshadow` so it draws
        sky, does not block the player, and casts nothing.
        """
        if self.mesh.empty or not material:
            return

        self.sky_material = material
        xs = [p[0] for p in self.mesh.positions]
        ys = [-p[2] for p in self.mesh.positions]
        zs = [p[1] for p in self.mesh.positions]

        x0, x1 = min(xs) - margin, max(xs) + margin
        y0, y1 = min(ys) - margin, max(ys) + margin
        z0, z1 = min(zs) - margin, max(zs) + height

        def corner(x, y, z):
            return Vec3(x, y, z)

        # Faces wound so their normals point inward, toward the player.
        faces = [
            ([corner(x0, y0, z1), corner(x1, y0, z1), corner(x1, y1, z1), corner(x0, y1, z1)], Vec3(0, 0, -1)),
            ([corner(x0, y1, z0), corner(x1, y1, z0), corner(x1, y0, z0), corner(x0, y0, z0)], Vec3(0, 0, 1)),
            ([corner(x0, y1, z0), corner(x0, y1, z1), corner(x1, y1, z1), corner(x1, y1, z0)], Vec3(0, -1, 0)),
            ([corner(x1, y0, z0), corner(x1, y0, z1), corner(x0, y0, z1), corner(x0, y0, z0)], Vec3(0, 1, 0)),
            ([corner(x1, y1, z0), corner(x1, y1, z1), corner(x1, y0, z1), corner(x1, y0, z0)], Vec3(-1, 0, 0)),
            ([corner(x0, y0, z0), corner(x0, y0, z1), corner(x0, y1, z1), corner(x0, y1, z0)], Vec3(1, 0, 0)),
        ]
        for corners, normal in faces:
            self.sky_mesh.add_quad(corners, normal, uv_scale=1.0 / 1024.0)
        self.stats["sky_faces"] = len(faces)

    def add_sun(self, worldspawn_keys: dict[str, str]) -> None:
        """
        Emit the source map's sun as a glTF directional light.

        The world compiler takes a `KHR_lights_punctual` directional light as
        the map's sun; with none it falls back to plain white pointing straight
        down, which is why a ported map comes out evenly grey with no shape to
        anything. The source worldspawn carries the real values --
        `sundirection` as pitch/yaw/roll in degrees, `suncolor` as linear RGB,
        `sunlight` as intensity -- and they mean the same thing in both engines.
        """
        direction = _parse_vector(worldspawn_keys.get("sundirection", ""))
        colour = _parse_vector(worldspawn_keys.get("suncolor", ""))
        if direction is None:
            return

        # Colour and direction carry across: both engines write normalised RGB
        # and degrees. **Intensity does not.** Black Ops' `sunlight` is around
        # 18; the compiler's own default is 1000, chosen by its author to match
        # Black Ops II. Passing 18 through is not a dimmer sun, it is no sun --
        # which is why the map came out lit only by ambient, in the pale blue
        # of `_ambientcolor`. The units are not comparable, so rather than
        # invent a conversion the value is left out and the calibrated default
        # used.
        light = {
            "type": "directional",
            "name": "sun",
            "color": [round(c, 6) for c in t5_sun_colour(colour)] if colour else [1.0, 1.0, 1.0],
        }
        self.extensions.setdefault("KHR_lights_punctual", {"lights": []})
        self.extensions["KHR_lights_punctual"]["lights"].append(light)
        index = len(self.extensions["KHR_lights_punctual"]["lights"]) - 1

        self.nodes.append(
            {
                "name": "sun",
                "translation": [0.0, 0.0, 0.0],
                "rotation": _sun_rotation(direction[0], direction[1]),
                "extensions": {"KHR_lights_punctual": {"light": index}},
            }
        )
        self.stats["lights"] = self.stats.get("lights", 0) + 1

    def add_intermission(self, entities: Iterable[CodirEntity]) -> None:
        """The pre-spawn camera position."""
        for entity in entities:
            if entity.role is EntityRole.INTERMISSION:
                self.nodes.append(
                    {
                        "name": "intermission",
                        "translation": to_gltf(entity.transform.origin),
                        "rotation": self._quaternion(entity.transform.angles),
                        "extras": {"classname": "mp_global_intermission"},
                    }
                )
                return

        # Without one the camera sits at the origin, which is usually inside
        # the floor. Put it above the middle of the map instead.
        centre = self._centre()
        self.nodes.append(
            {
                "name": "intermission",
                "translation": to_gltf(Vec3(centre.x, centre.y, centre.z + 256.0)),
                "extras": {"classname": "mp_global_intermission"},
            }
        )
        self.notes.append("no intermission entity in the source; one was placed above the map")

    def _centre(self) -> Vec3:
        if self.mesh.empty:
            return Vec3()
        xs = [p[0] for p in self.mesh.positions]
        ys = [-p[2] for p in self.mesh.positions]
        zs = [p[1] for p in self.mesh.positions]
        return Vec3(
            (min(xs) + max(xs)) / 2.0,
            (min(ys) + max(ys)) / 2.0,
            (min(zs) + max(zs)) / 2.0,
        )

    @staticmethod
    def _quaternion(angles: Vec3) -> list[float]:
        """
        Call of Duty pitch/yaw/roll (degrees) -> glTF quaternion (XYZW).

        Applied in the glTF axis convention, so the rotation survives the
        compiler's handedness conversion along with the position.
        """
        pitch = math.radians(angles.x)
        yaw = math.radians(angles.y)
        roll = math.radians(angles.z)

        cy, sy = math.cos(yaw * 0.5), math.sin(yaw * 0.5)
        cp, sp = math.cos(pitch * 0.5), math.sin(pitch * 0.5)
        cr, sr = math.cos(roll * 0.5), math.sin(roll * 0.5)

        # COD yaw is about Z, which is glTF's +Y.
        w = cr * cp * cy + sr * sp * sy
        x = sr * cp * cy - cr * sp * sy
        z = -(cr * sp * cy + sr * cp * sy)
        y = cr * cp * sy - sr * sp * cy
        return [x, y, z, w]

    # ---- output ----------------------------------------------------------

    def build(self) -> dict[str, Any]:
        """Assemble the glTF document."""
        meshes: list[dict[str, Any]] = []
        accessors: list[dict[str, Any]] = []
        views: list[dict[str, Any]] = []
        blob = bytearray()

        def add_accessor(data: bytes, component: int, count: int, kind: str,
                         target: int, bounds: tuple | None = None) -> int:
            while len(blob) % 4:
                blob.append(0)
            offset = len(blob)
            blob.extend(data)
            views.append(
                {"buffer": 0, "byteOffset": offset, "byteLength": len(data), "target": target}
            )
            accessor: dict[str, Any] = {
                "bufferView": len(views) - 1,
                "componentType": component,
                "count": count,
                "type": kind,
            }
            if bounds:
                accessor["min"], accessor["max"] = bounds
            accessors.append(accessor)
            return len(accessors) - 1

        # --- mesh 0: the reconstructed world surfaces ---
        if self.mesh.empty and not self.world_groups:
            # A world with no surfaces cannot be compiled; give it a floor so
            # the failure is a visible empty room rather than a linker error.
            self._add_floor_plate(0, 0, 0.0)
            self.notes.append("no world surfaces were generated; emitted a single plate")

        # When a decoded source world is being emitted, the reconstruction is not
        # drawn -- but its mesh slot still has to exist. Every placed xmodel node
        # references the bounds marker as mesh 1, so dropping mesh 0 would shift
        # all 194 of them onto the wrong mesh and give them absurd bounds. A tiny
        # unreferenced placeholder keeps the indices stable at no cost.
        world_mesh_drawn = not self.mesh.empty
        if self.mesh.empty:
            self.mesh.add_quad(
                [Vec3(0, 0, 0), Vec3(1, 0, 0), Vec3(1, 1, 0), Vec3(0, 1, 0)], Vec3(0, 0, 1)
            )

        positions = b"".join(struct.pack("<3f", *p) for p in self.mesh.positions)
        normals = b"".join(struct.pack("<3f", *n) for n in self.mesh.normals)
        uvs = b"".join(struct.pack("<2f", *t) for t in self.mesh.uvs)
        indices = b"".join(struct.pack("<I", i) for i in self.mesh.indices)

        lo = [min(p[i] for p in self.mesh.positions) for i in range(3)]
        hi = [max(p[i] for p in self.mesh.positions) for i in range(3)]

        p_idx = add_accessor(positions, 5126, len(self.mesh.positions), "VEC3", 34962, (lo, hi))
        n_idx = add_accessor(normals, 5126, len(self.mesh.normals), "VEC3", 34962)
        t_idx = add_accessor(uvs, 5126, len(self.mesh.uvs), "VEC2", 34962)
        i_idx = add_accessor(indices, 5125, len(self.mesh.indices), "SCALAR", 34963)

        meshes.append(
            {
                "name": "world",
                "primitives": [
                    {
                        "attributes": {"POSITION": p_idx, "NORMAL": n_idx, "TEXCOORD_0": t_idx},
                        "indices": i_idx,
                        "material": 0,
                    }
                ],
            }
        )

        # --- mesh 1: the xmodel bounds marker ---
        marker = _Mesh()
        s = XMODEL_MARKER_SIZE
        marker.add_quad(
            [Vec3(-s, -s, 0), Vec3(s, -s, 0), Vec3(s, s, 0), Vec3(-s, s, 0)],
            Vec3(0, 0, 1),
        )
        m_pos = b"".join(struct.pack("<3f", *p) for p in marker.positions)
        m_nrm = b"".join(struct.pack("<3f", *n) for n in marker.normals)
        m_uv = b"".join(struct.pack("<2f", *t) for t in marker.uvs)
        m_idx_b = b"".join(struct.pack("<I", i) for i in marker.indices)

        mlo = [min(p[i] for p in marker.positions) for i in range(3)]
        mhi = [max(p[i] for p in marker.positions) for i in range(3)]

        mp = add_accessor(m_pos, 5126, len(marker.positions), "VEC3", 34962, (mlo, mhi))
        mn = add_accessor(m_nrm, 5126, len(marker.normals), "VEC3", 34962)
        mt = add_accessor(m_uv, 5126, len(marker.uvs), "VEC2", 34962)
        mi = add_accessor(m_idx_b, 5125, len(marker.indices), "SCALAR", 34963)

        meshes.append(
            {
                "name": "xmodel_marker",
                "primitives": [
                    {
                        "attributes": {"POSITION": mp, "NORMAL": mn, "TEXCOORD_0": mt},
                        "indices": mi,
                        "material": 0,
                    }
                ],
            }
        )

        # --- mesh 2 (optional): the sky shell ---
        sky_mesh_index: int | None = None
        if not self.sky_mesh.empty and self.sky_material:
            s_pos = b"".join(struct.pack("<3f", *p) for p in self.sky_mesh.positions)
            s_nrm = b"".join(struct.pack("<3f", *n) for n in self.sky_mesh.normals)
            s_uv = b"".join(struct.pack("<2f", *t) for t in self.sky_mesh.uvs)
            s_idx_b = b"".join(struct.pack("<I", i) for i in self.sky_mesh.indices)

            slo = [min(p[i] for p in self.sky_mesh.positions) for i in range(3)]
            shi = [max(p[i] for p in self.sky_mesh.positions) for i in range(3)]

            sp = add_accessor(s_pos, 5126, len(self.sky_mesh.positions), "VEC3", 34962, (slo, shi))
            sn = add_accessor(s_nrm, 5126, len(self.sky_mesh.normals), "VEC3", 34962)
            st = add_accessor(s_uv, 5126, len(self.sky_mesh.uvs), "VEC2", 34962)
            si = add_accessor(s_idx_b, 5125, len(self.sky_mesh.indices), "SCALAR", 34963)

            sky_mesh_index = len(meshes)
            meshes.append(
                {
                    "name": "sky",
                    "primitives": [
                        {
                            "attributes": {"POSITION": sp, "NORMAL": sn, "TEXCOORD_0": st},
                            "indices": si,
                            "material": 1,
                        }
                    ],
                }
            )

        # The reconstructed world is node 0 unless real surfaces replace it.
        skip_reconstruction = bool(self.source_surfaces or self.world_groups)
        all_nodes = (
            [] if skip_reconstruction or not world_mesh_drawn else [{"name": "world", "mesh": 0}]
        )
        if sky_mesh_index is not None:
            # `sky` is what makes the compiler flag the surface GFX_SURFACE_IS_SKY,
            # which is what the skybox model is drawn through. `nonsolid` keeps
            # the shell from blocking the player and `nocastshadow` keeps it out
            # of the sun's way.
            all_nodes.append(
                {
                    "name": "sky_shell",
                    "mesh": sky_mesh_index,
                    "extras": {"flags": "sky,nonsolid,nocastshadow"},
                }
            )
        all_nodes += self.nodes

        materials = ([{'name': self.world_material}, {'name': self.sky_material}]
                     if self.sky_material else [{'name': self.world_material}])
        for number, surface in enumerate(self.source_surfaces):
            material = surface['material']
            existing = next((i for i, m in enumerate(materials) if m['name'] == material), None)
            if existing is None:
                existing = len(materials)
                materials.append({'name': material})
            pos = [to_gltf(Vec3(*p)) for p in surface['positions']]
            nrm = [to_gltf(Vec3(*n)) for n in surface['normals']]
            bounds = ([min(p[i] for p in pos) for i in range(3)], [max(p[i] for p in pos) for i in range(3)])
            p = add_accessor(b''.join(struct.pack('<3f', *v) for v in pos), 5126, len(pos), 'VEC3', 34962, bounds)
            n = add_accessor(b''.join(struct.pack('<3f', *v) for v in nrm), 5126, len(nrm), 'VEC3', 34962)
            uv = add_accessor(b''.join(struct.pack('<2f', *v) for v in surface['uvs']), 5126, len(pos), 'VEC2', 34962)
            idx = add_accessor(b''.join(struct.pack('<H', v) for v in surface['indices']), 5123, len(surface['indices']), 'SCALAR', 34963)
            mesh_index = len(meshes)
            meshes.append({'name': f'source_surface_{number}', 'primitives': [dict(
                attributes={'POSITION': p, 'NORMAL': n, 'TEXCOORD_0': uv}, indices=idx, material=existing)]})
            all_nodes.append({'name': f'source_surface_{number}', 'mesh': mesh_index,
                              'extras': {'flags': surface.get('flags', '')}})

        # --- the decoded source world, one primitive per material ---
        #
        # Each group already carries only the vertices its own triangles touch,
        # remapped into a local 16-bit range, because the compiler appends a
        # primitive's vertices wholesale rather than sharing them. Indices are
        # therefore unsigned shorts here, not ints.
        for number, group in enumerate(self.world_groups):
            existing = next(
                (i for i, m in enumerate(materials) if m["name"] == group.material), None
            )
            if existing is None:
                existing = len(materials)
                materials.append({"name": group.material})

            pos = [to_gltf(Vec3(*p)) for p in group.positions]
            nrm = [to_gltf(Vec3(*n)) for n in group.normals]
            bounds = (
                [min(p[i] for p in pos) for i in range(3)],
                [max(p[i] for p in pos) for i in range(3)],
            )
            p = add_accessor(
                b"".join(struct.pack("<3f", *v) for v in pos), 5126, len(pos), "VEC3", 34962, bounds
            )
            n = add_accessor(
                b"".join(struct.pack("<3f", *v) for v in nrm), 5126, len(nrm), "VEC3", 34962
            )
            uv = add_accessor(
                b"".join(struct.pack("<2f", *v) for v in group.uvs), 5126, len(pos), "VEC2", 34962
            )
            idx = add_accessor(
                b"".join(struct.pack("<H", v) for v in group.indices),
                5123,
                len(group.indices),
                "SCALAR",
                34963,
            )

            attributes = {"POSITION": p, "NORMAL": n, "TEXCOORD_0": uv}

            # TEXCOORD_1 is the lightmap coordinate. The world backend packs it
            # into its own field, and until now wrote zero there for every vertex,
            # which is why a compiled map had no baked lighting no matter what
            # lightmap it was given.
            if group.lmap_uvs:
                attributes["TEXCOORD_1"] = add_accessor(
                    b"".join(struct.pack("<2f", *v) for v in group.lmap_uvs),
                    5126, len(pos), "VEC2", 34962,
                )
            # The vertex colour (codport.convert.world_geometry.SurfaceGroup.colors), normalised bytes.
            # Without it the compiler fills opaque white, and every blend layer covers its surface.
            if group.colors:
                attributes["COLOR_0"] = add_accessor(
                    bytes(c for rgba in group.colors for c in rgba), 5121, len(pos), "VEC4", 34962)
                accessors[attributes["COLOR_0"]]["normalized"] = True

            mesh_index = len(meshes)
            meshes.append(
                {
                    "name": f"world_{number}",
                    "primitives": [
                        dict(attributes=attributes, indices=idx, material=existing)
                    ],
                }
            )
            world_node: dict[str, Any] = {"name": f"world_{number}", "mesh": mesh_index}
            node_extras: dict[str, Any] = {}
            if getattr(group, "primary_light", -1) >= 0:
                node_extras["codport_primary_light"] = group.primary_light
            if getattr(group, "reflection_probe", -1) >= 0:
                node_extras["codport_probe"] = group.reflection_probe
            if getattr(group, "surface_flags", -1) >= 0:
                # The source surface's no-draw / sun-shadow bits (world_geometry.CARRIED_SURFACE_FLAGS).
                node_extras["codport_surface_flags"] = group.surface_flags
            if getattr(group, "lightmap_index", -1) >= 0:
                # The source lightmap this group bakes into, when the source has several (world linker).
                node_extras["codport_lightmap"] = group.lightmap_index
            if node_extras:
                world_node["extras"] = node_extras
            all_nodes.append(world_node)

        # --- drawn brush models, each on its own entity (see `_add_brush_entity`) ---
        for brush in self.brush_entities:
            groups = brush.get("gfx_groups")
            if not groups:
                continue
            inverse = _angles_axis(brush.get("angles") or Vec3(0.0, 0.0, 0.0)).T
            primitives = []
            for group in groups:
                existing = next(
                    (i for i, m in enumerate(materials) if m["name"] == group.material), None
                )
                if existing is None:
                    existing = len(materials)
                    materials.append({"name": group.material})
                local = [tuple(inverse @ np.array(v)) for v in group.positions]
                normals = [tuple(inverse @ np.array(v)) for v in group.normals]
                pos = [to_gltf(Vec3(*v)) for v in local]
                nrm = [to_gltf(Vec3(*v)) for v in normals]
                bounds = (
                    [min(q[i] for q in pos) for i in range(3)],
                    [max(q[i] for q in pos) for i in range(3)],
                )
                attributes = {
                    "POSITION": add_accessor(b"".join(struct.pack("<3f", *v) for v in pos), 5126,
                                             len(pos), "VEC3", 34962, bounds),
                    "NORMAL": add_accessor(b"".join(struct.pack("<3f", *v) for v in nrm), 5126,
                                           len(nrm), "VEC3", 34962),
                    "TEXCOORD_0": add_accessor(b"".join(struct.pack("<2f", *v) for v in group.uvs),
                                               5126, len(pos), "VEC2", 34962),
                }
                if group.lmap_uvs:
                    attributes["TEXCOORD_1"] = add_accessor(
                        b"".join(struct.pack("<2f", *v) for v in group.lmap_uvs), 5126, len(pos), "VEC2", 34962)
                if group.colors:
                    attributes["COLOR_0"] = add_accessor(
                        bytes(c for rgba in group.colors for c in rgba), 5121, len(pos), "VEC4", 34962)
                    accessors[attributes["COLOR_0"]]["normalized"] = True
                idx = add_accessor(b"".join(struct.pack("<H", v) for v in group.indices), 5123,
                                   len(group.indices), "SCALAR", 34963)
                primitives.append(dict(attributes=attributes, indices=idx, material=existing))
            mesh_index = len(meshes)
            meshes.append({"name": brush["name"], "primitives": primitives})
            extras = dict(brush["extras"])
            extras["classname"] = "script_brushmodel_gfx"
            if self.primary_lights is not None and groups[0].primary_light >= 0:
                # A string: the compiler reads every entity extra as one.
                extras["codport_primary_light"] = str(groups[0].primary_light)
            if groups[0].reflection_probe >= 0:
                extras["codport_probe"] = str(groups[0].reflection_probe)
            flags = entity_surface_flags(groups)
            if flags >= 0:
                extras["codport_surface_flags"] = str(flags)
            all_nodes.append({
                "name": brush["name"],
                "translation": brush["translation"],
                "rotation": brush["rotation"],
                "mesh": mesh_index,
                "extras": extras,
            })

        document: dict[str, Any] = {
            "asset": {"version": "2.0", "generator": "codport native world"},
            "scene": 0,
            "scenes": [{"nodes": list(range(len(all_nodes)))}],
            "nodes": all_nodes,
            "meshes": meshes,
            "materials": materials,
            "buffers": [
                {
                    "byteLength": len(blob),
                    "uri": "data:application/octet-stream;base64,"
                    + base64.b64encode(bytes(blob)).decode("ascii"),
                }
            ],
            "bufferViews": views,
            "accessors": accessors,
        }

        # The sun is carried as a KHR_lights_punctual directional light. Both
        # the extension list and the definitions have to be declared or the
        # compiler ignores the light node and falls back to plain white
        # pointing straight down.
        if self.extensions:
            document["extensions"] = self.extensions
            document["extensionsUsed"] = sorted(self.extensions)

        return document

    def write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.build(), separators=(",", ":")), encoding="utf-8")
        return path

    def build_collision(self) -> dict[str, Any] | None:
        """
        The separate `map_col.gltf` document, or None when there is nothing to write.

        Carries the source map's collision triangle soup -- what the player walks on
        and shoots through -- **and a copy of every non-mesh node**, which is not
        redundancy but a requirement.

        `BSPCreator::addNodeToBSP` reads entities only when it is *not* parsing the
        graphics file:

            if (hasClassname) {
                if (m_is_world_gfx && classnameVal.compare("script_brushmodel_gfx"))
                    return true;   // skip any gfx node with a classname
                ...
            }
            if (m_is_world_gfx && (hasSpawnpoint || hasZone || hasSpawner))
                return true;

        With no `map_col` file the compiler parses the graphics glTF a second time
        as collision, which is how entities, spawn points and xmodel collision used
        to arrive at all. Writing a separate collision file removes that second pass,
        so without this copy the map loses every entity -- including worldspawn and
        `mp_global_intermission`, which the compiler then refuses to build without.

        The mesh list mirrors the graphics document's first two slots for the same
        reason: xmodel nodes reference the bounds marker as mesh 1.

        Each soup triangle keeps its source clip material, whose exact surface and content
        flags travel as glTF material extras. Those flags carry the surface type, which
        decides footstep sounds and bullet penetration, and the clip, mantle and ladder bits.
        v26 shipped one flagless material for every triangle.
        """
        mesh = self.collision
        if mesh is None or not mesh.indices:
            return None

        # Collision positions are in COD space and get converted below; the extra
        # plates are already in glTF space because _Mesh.add_quad converts on the
        # way in. They are kept apart for that reason and merged after conversion.
        source_positions = [to_gltf(Vec3(*p)) for p in mesh.positions]
        source_indices = list(mesh.indices)

        extra_positions = list(self.collision_extra.positions)
        extra_indices = list(self.collision_extra.indices)
        if extra_positions:
            total = len(source_positions) + len(extra_positions)
            if total > 65535:
                # The backend indexes collision vertices with 16 bits. The source
                # soup is the faithful half, so it wins and the plates are dropped
                # rather than truncated into nonsense.
                self.notes.append(
                    f"the {len(extra_positions)} reconstructed collision plates were "
                    f"dropped: with the source soup they would need {total} vertices and "
                    "the world backend accepts 65535"
                )
                extra_positions, extra_indices = [], []
            else:
                offset = len(source_positions)
                source_indices += [i + offset for i in extra_indices]
                source_positions += [(p[0], p[1], p[2]) for p in extra_positions]
                self.stats["collision_plate_triangles"] = len(extra_indices) // 3

        blob = bytearray()
        views: list[dict[str, Any]] = []
        accessors: list[dict[str, Any]] = []

        def add_accessor(data: bytes, component: int, count: int, kind: str,
                         target: int, bounds: tuple | None = None) -> int:
            while len(blob) % 4:
                blob.append(0)
            offset = len(blob)
            blob.extend(data)
            views.append(
                {"buffer": 0, "byteOffset": offset, "byteLength": len(data), "target": target}
            )
            accessor: dict[str, Any] = {
                "bufferView": len(views) - 1,
                "componentType": component,
                "count": count,
                "type": kind,
            }
            if bounds:
                accessor["min"], accessor["max"] = bounds
            accessors.append(accessor)
            return len(accessors) - 1

        # The world compiler counts faces and vertices in 16 bits per primitive
        # and throws rather than truncating, so a big map's collision has to be
        # split across primitives. Call of the Dead's soup is 72,252 triangles;
        # one primitive would fail the load and rejecting it would cost the map
        # every solid surface.
        from codport.convert.world_geometry import CollisionMesh

        soup = CollisionMesh()
        soup.positions = list(source_positions)
        soup.indices = list(source_indices)
        # Each source triangle keeps its clip material; reconstructed plates have none.
        triangle_materials = list(getattr(mesh, "triangle_materials", None) or [])
        if len(triangle_materials) != len(mesh.indices) // 3:
            triangle_materials = [-1] * (len(mesh.indices) // 3)
        soup.triangle_materials = triangle_materials + [-1] * ((len(source_indices) - len(mesh.indices)) // 3)
        triangle_partitions = list(getattr(mesh, "triangle_partitions", None) or [])
        if len(triangle_partitions) != len(mesh.indices) // 3:
            triangle_partitions = [-1] * (len(mesh.indices) // 3)
        soup.triangle_partitions = triangle_partitions + [-1] * ((len(source_indices) - len(mesh.indices)) // 3)
        # The source's own collision partitions, in the order the linker builds them; written by
        # build_world_gltf as BSP/map_partitions.bin (see CollisionMesh.partition_runs).
        self.collision_partition_runs = (
            soup.partition_runs() if any(p >= 0 for p in soup.triangle_partitions) else []
        )
        collision_chunks = soup.material_chunks()
        if not collision_chunks:
            collision_chunks = [(-1, source_positions, source_indices)]

        # glTF material 0 stays the plain world material. Each source clip material a chunk uses
        # gets its own slot carrying its exact flags, which BSPCreator::LoadMaterials copies into
        # the clipmap: surface type, clip bits, mantle and ladder.
        source_materials = list(getattr(mesh, "materials", None) or [])
        collision_materials: list[dict[str, Any]] = [{"name": self.world_material}]
        material_slots: dict[int, int] = {}

        def material_slot(material: int) -> int:
            if not 0 <= material < len(source_materials):
                return 0
            if material not in material_slots:
                source = source_materials[material]
                collision_materials.append(
                    {
                        "name": str(source.get("name") or "") or f"codport_clip_{material}",
                        "extras": {
                            "surfaceFlags": int(source.get("surfaceFlags") or 0) & 0xFFFFFFFF,
                            "contentFlags": int(source.get("contentFlags") or 0) & 0xFFFFFFFF,
                        },
                    }
                )
                material_slots[material] = len(collision_materials) - 1
            return material_slots[material]

        self.stats["collision_chunks"] = len(collision_chunks)
        if len(collision_chunks) > 1:
            self.notes.append(
                f"collision was split across {len(collision_chunks)} primitives: the "
                f"world backend counts faces and vertices in 16 bits per primitive, "
                f"this map has {soup.triangle_count} collision triangles, and each "
                f"primitive carries one source clip material"
            )

        def add_collision_primitive(
            material: int, chunk_positions: list[tuple[float, float, float]], chunk_indices: list[int]
        ) -> dict[str, Any]:
            """One collision primitive, with the attributes a glTF reader expects."""
            chunk_bounds = (
                [min(q[i] for q in chunk_positions) for i in range(3)],
                [max(q[i] for q in chunk_positions) for i in range(3)],
            )
            # Only POSITION and the indices are read for collision; a normal
            # attribute keeps the primitive valid for readers that insist on one.
            cp = add_accessor(
                b"".join(struct.pack("<3f", *v) for v in chunk_positions),
                5126, len(chunk_positions), "VEC3", 34962, chunk_bounds,
            )
            cn = add_accessor(
                b"".join(struct.pack("<3f", 0.0, 1.0, 0.0) for _ in chunk_positions),
                5126, len(chunk_positions), "VEC3", 34962,
            )
            cuv = add_accessor(
                b"".join(struct.pack("<2f", 0.0, 0.0) for _ in chunk_positions),
                5126, len(chunk_positions), "VEC2", 34962,
            )
            ci = add_accessor(
                b"".join(struct.pack("<H", v) for v in chunk_indices),
                5123, len(chunk_indices), "SCALAR", 34963,
            )
            return {
                "attributes": {"POSITION": cp, "NORMAL": cn, "TEXCOORD_0": cuv},
                "indices": ci,
                "material": material_slot(material),
            }

        collision_primitives = [
            add_collision_primitive(material, cp, ci) for material, cp, ci in collision_chunks
        ]

        # Mesh 1 must be the xmodel bounds marker, exactly as in the graphics
        # document: the placement nodes copied below reference it by that index.
        marker = _Mesh()
        s = XMODEL_MARKER_SIZE
        marker.add_quad(
            [Vec3(-s, -s, 0), Vec3(s, -s, 0), Vec3(s, s, 0), Vec3(-s, s, 0)], Vec3(0, 0, 1)
        )
        mlo = [min(q[i] for q in marker.positions) for i in range(3)]
        mhi = [max(q[i] for q in marker.positions) for i in range(3)]
        mp = add_accessor(
            b"".join(struct.pack("<3f", *v) for v in marker.positions),
            5126, len(marker.positions), "VEC3", 34962, (mlo, mhi),
        )
        mn = add_accessor(
            b"".join(struct.pack("<3f", *v) for v in marker.normals),
            5126, len(marker.normals), "VEC3", 34962,
        )
        mt = add_accessor(
            b"".join(struct.pack("<2f", *v) for v in marker.uvs),
            5126, len(marker.uvs), "VEC2", 34962,
        )
        mi = add_accessor(
            b"".join(struct.pack("<I", v) for v in marker.indices),
            5125, len(marker.indices), "SCALAR", 34963,
        )

        # Mesh 0 is the first collision chunk and mesh 1 the xmodel marker, which
        # the placement nodes reference by that index. Any further chunks are
        # appended after the brush meshes, so neither reserved slot moves.
        nodes: list[dict[str, Any]] = [{"name": "collision", "mesh": 0}]
        # Every non-mesh node travels, except prop placements marked visual-only: the
        # collision pass turns each xmodel node into a clipmap static model, and only the
        # source clipmap's own static models should collide (see add_static_models).
        kept = [n for n in self.nodes if (n.get("extras") or {}).get("codport_static_collision", True)]
        if len(kept) != len(self.nodes):
            self.notes.append(
                f"{len(self.nodes) - len(kept)} entity props are drawn but not static collision: "
                "they were script_models in the source, not clipmap static models"
            )
        nodes += kept
        # Collision-only props: in map_col so they collide, never in map_gfx (the world
        # surfaces already draw them).
        nodes += self.collision_only_nodes
        brush_meshes: list[dict[str, Any]] = []

        # Brush entities live only here. The backend builds their brush from the
        # bounding box of the node mesh's vertices, and it only does so on the
        # collision pass -- the graphics pass skips every classname node. Their
        # visible surfaces are already in the world geometry, so nothing is lost by
        # leaving them out of the graphics document.
        # Every brush vertex lands in one array whose length the clipmap stores in a
        # uint16 -- and stores it with a cast, not a check, so overflowing it would
        # truncate silently and hand the engine a wrong count. Eight shared corners
        # per box rather than twenty-four gives three times the headroom and the
        # identical brush, because the backend only takes the bounding box of them.
        MAX_BRUSH_VERTS = 0xFFFF
        emitted_brushes = 0

        for brush in self.brush_entities:
            if brush.get("gfx_groups"):
                continue  # drawn in map_gfx, which also gives it its source brushes
            if (emitted_brushes + 1) * 8 > MAX_BRUSH_VERTS:
                self.notes.append(
                    f"{len(self.brush_entities) - emitted_brushes} brush entities were "
                    f"dropped: the clipmap stores its brush vertex count in 16 bits and "
                    f"{len(self.brush_entities)} boxes would overflow it"
                )
                break

            mins, maxs = brush["mins"], brush["maxs"]
            corners = [
                to_gltf(Vec3(x, y, z))
                for x in (mins.x, maxs.x)
                for y in (mins.y, maxs.y)
                for z in (mins.z, maxs.z)
            ]
            positions = [(c[0], c[1], c[2]) for c in corners]
            # Winding is irrelevant here -- only POSITION is read, and the brush is
            # the bounding box of it -- but a closed twelve-triangle box is the shape
            # the compiler's own warning asks for.
            box_indices = [
                0, 2, 6, 0, 6, 4,
                1, 5, 7, 1, 7, 3,
                0, 4, 5, 0, 5, 1,
                2, 3, 7, 2, 7, 6,
                0, 1, 3, 0, 3, 2,
                4, 6, 7, 4, 7, 5,
            ]

            blo = [min(q[i] for q in positions) for i in range(3)]
            bhi = [max(q[i] for q in positions) for i in range(3)]
            bp = add_accessor(
                b"".join(struct.pack("<3f", *v) for v in positions),
                5126, len(positions), "VEC3", 34962, (blo, bhi),
            )
            bn = add_accessor(
                b"".join(struct.pack("<3f", 0.0, 1.0, 0.0) for _ in positions),
                5126, len(positions), "VEC3", 34962,
            )
            bt = add_accessor(
                b"".join(struct.pack("<2f", 0.0, 0.0) for _ in positions),
                5126, len(positions), "VEC2", 34962,
            )
            bi = add_accessor(
                b"".join(struct.pack("<I", v) for v in box_indices),
                5125, len(box_indices), "SCALAR", 34963,
            )
            emitted_brushes += 1

            mesh_index = len(brush_meshes) + 2  # after the collision mesh and the marker
            brush_meshes.append(
                {
                    "name": brush["name"],
                    "primitives": [
                        {
                            "attributes": {"POSITION": bp, "NORMAL": bn, "TEXCOORD_0": bt},
                            "indices": bi,
                            "material": 0,
                        }
                    ],
                }
            )
            nodes.append(
                {
                    "name": brush["name"],
                    "mesh": mesh_index,
                    "translation": brush["translation"],
                    "rotation": brush["rotation"],
                    "extras": brush["extras"],
                }
            )

        # The collision chunks past the first sit after the brush meshes, so their
        # mesh indices start once those are counted. Each needs its own node: the
        # loader reads one mesh per node.
        first_extra_mesh = 2 + len(brush_meshes)
        for i in range(1, len(collision_primitives)):
            nodes.append({"name": f"collision_{i}", "mesh": first_extra_mesh + i - 1})

        document: dict[str, Any] = {
            "asset": {"version": "2.0", "generator": "codport source collision"},
            "scene": 0,
            "scenes": [{"nodes": list(range(len(nodes)))}],
            "nodes": nodes,
            "meshes": [
                {"name": "collision", "primitives": [collision_primitives[0]]},
                {
                    "name": "xmodel_marker",
                    "primitives": [
                        {
                            "attributes": {"POSITION": mp, "NORMAL": mn, "TEXCOORD_0": mt},
                            "indices": mi,
                            "material": 0,
                        }
                    ],
                },
                *brush_meshes,
                *(
                    {"name": f"collision_{i}", "primitives": [primitive]}
                    for i, primitive in enumerate(collision_primitives[1:], start=1)
                ),
            ],
            "materials": collision_materials,
            "buffers": [
                {
                    "byteLength": len(blob),
                    "uri": "data:application/octet-stream;base64,"
                    + base64.b64encode(bytes(blob)).decode("ascii"),
                }
            ],
            "bufferViews": views,
            "accessors": accessors,
        }

        # Light nodes reference the KHR_lights_punctual definitions by index, so the
        # extension block has to travel with them even though lights are read from
        # the graphics pass.
        if self.extensions:
            document["extensions"] = self.extensions
            document["extensionsUsed"] = sorted(self.extensions)

        return document

    def write_collision(self, path: Path) -> Path | None:
        document = self.build_collision()
        if document is None:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, separators=(",", ":")), encoding="utf-8")
        return path


# ---------------------------------------------------------------------------
# compilation
# ---------------------------------------------------------------------------


@dataclass
class NativeWorldResult:
    ok: bool = False
    stage: str = ""
    """Which step failed, so a failure is actionable rather than a mystery."""
    gltf_path: Path | None = None
    stats: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    linker_output: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "stage": self.stage,
            "gltf": str(self.gltf_path) if self.gltf_path else None,
            "stats": self.stats,
            "notes": self.notes,
        }


def _wall_chalk_resolver(context: Any):
    """The Black Ops II chalk resolver for a Black Ops zombies map's walls, or None."""
    config = getattr(context, "config", None)
    if config is None or getattr(config, "source_game", None) != "t5":
        return None
    converted = (getattr(context, "scratch", None) or {}).get("entities")
    entities = list(getattr(converted, "entities", None) or [])
    by_name = {e.keys.get("targetname"): e for e in entities if e.keys.get("targetname")}
    walls = []
    for e in entities:
        weapon = e.keys.get("zombie_weapon_upgrade")
        if not weapon:
            continue
        model = by_name.get(e.keys.get("target") or "")
        o = (model or e).transform.origin
        walls.append(((o.x, o.y, o.z), weapon))
    if not walls:
        return None
    from codport.bo2.alt_arsenal import WALL_EQUIVALENTS
    from codport.bo2.db import default_cache_path
    from codport.bo2.wall_chalk import plan_wall_chalk

    donors_root = default_cache_path().parent / "donors"
    donors = [donors_root / "zm_nuked", donors_root / "zm_nuked_patch"]
    return plan_wall_chalk(walls, WALL_EQUIVALENTS, donors, context.workspace.zone_raw)


def _units_per_u(group: Any) -> float | None:
    """World units across the full width of a decal's texture (its u from 0 to 1), from its own mapping."""
    uvs = getattr(group, "uvs", None) or []
    if len(uvs) != len(group.positions):
        return None
    ratios = []
    for i in range(0, len(group.indices) - 2, 3):
        tri = group.indices[i:i + 3]
        for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            du = abs(uvs[b][0] - uvs[a][0])
            dv = abs(uvs[b][1] - uvs[a][1])
            if du > 0.5 and dv < 0.05:
                p, q = group.positions[a], group.positions[b]
                ratios.append(math.dist(p, q) / du)
    if not ratios:
        return None
    ratios.sort()
    return ratios[len(ratios) // 2]


#: How far a wall-buy chalk decal stands off its wall, along its own normal. On the wall's plane, drawn as
#: a brush model, its depth bias did not carry it over the wall: half its pixels failed the depth test,
#: in stripes (zombie_coast v146 captures). A third of a unit is far below what the eye can see.
DECAL_LIFT = 0.35


def _lift_decal(group: Any, distance: float = DECAL_LIFT) -> Any:
    """`group` moved `distance` along its vertices' normals (the decal's front, the side it is seen from)."""
    from dataclasses import replace

    normals = getattr(group, "normals", None) or []
    if len(normals) != len(group.positions):
        return group
    lifted = []
    for p, n in zip(group.positions, normals):
        length = math.sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]) or 1.0
        lifted.append((p[0] + n[0] / length * distance, p[1] + n[1] / length * distance,
                       p[2] + n[2] / length * distance))
    return replace(group, positions=lifted)


def _connected_pieces(group: Any) -> list[Any]:
    """
    Split a surface group into its connected pieces, each a group of its own.

    Triangles join when they share a vertex, by index or by position (a decal quad's corners may
    be stored twice). Every per-vertex attribute travels with its vertex.
    """
    from dataclasses import replace

    tris = [group.indices[i:i + 3] for i in range(0, len(group.indices) - 2, 3)]
    parent = list(range(len(tris)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner: dict[Any, int] = {}
    for t, tri in enumerate(tris):
        for v in tri:
            p = group.positions[v]
            for key in (("i", v), ("p", round(p[0], 1), round(p[1], 1), round(p[2], 1))):
                if key in owner:
                    parent[find(t)] = find(owner[key])
                else:
                    owner[key] = t

    pieces: dict[int, list[list[int]]] = {}
    for t, tri in enumerate(tris):
        pieces.setdefault(find(t), []).append(tri)

    out = []
    for piece_tris in pieces.values():
        remap: dict[int, int] = {}
        for tri in piece_tris:
            for v in tri:
                remap.setdefault(v, len(remap))
        order = sorted(remap, key=remap.get)

        def pick(values: list) -> list:
            return [values[v] for v in order] if values else []

        out.append(replace(
            group,
            positions=pick(group.positions),
            normals=pick(group.normals),
            uvs=pick(group.uvs),
            lmap_uvs=pick(group.lmap_uvs),
            colors=pick(group.colors),
            indices=[remap[v] for tri in piece_tris for v in tri],
        ))
    return out


def _report_path_data(graph: Any, findings: FindingLog) -> None:
    """
    Say whether anything in this map will be able to walk.

    Worth a finding either way. A map with no graph still loads, still looks right and is
    still walkable by the player -- and every AI in it stands still, which is not something
    to discover in game.
    """
    if graph is None:
        return

    if not graph.usable:
        findings.emit(
            "WORLD_PATHDATA_ABSENT", Category.WORLD, Severity.WARNING,
            "the source map's AI path graph was not carried, so nothing in the map can "
            "walk: zombies and other AI stand where they spawn",
            likely_cause=(graph.notes[0] if graph.notes
                          else "The source world package contains no game world."),
            suggested_fix=(
                "Re-extract the source map with an Unlinker that dumps the game world. "
                "Without a graph, AI movement cannot work at all."
            ),
            detail=graph.summary(),
        )
        return

    findings.emit(
        "WORLD_PATHDATA_PORTED", Category.WORLD, Severity.INFO,
        f"carried the source map's path graph: {len(graph.nodes)} nodes, "
        f"{len(graph.links)} links, {len(graph.trees)} tree nodes",
        likely_cause=(
            "Black Ops and Black Ops II declare nodes, links, the visibility table and the "
            "node tree almost identically, so the graph is converted field by field."
        ),
        suggested_fix=(
            "The runtime-only parts the source cannot supply (the smooth cache, link flags) "
            "are left at the engine's own empty values."
        ),
        detail=graph.summary(),
    )


def _report_light_grid(grid: Any, findings: FindingLog) -> None:
    """
    Say what happened to the light grid, and be specific about what is missing.

    A ported grid is a real improvement and a partial one at the same time: the
    spatial variation is the source's own, the directional variation is not
    there. Reporting it as simply "ported" would overstate it.
    """
    if grid is None:
        return

    if not grid.usable:
        findings.emit(
            "WORLD_LIGHTGRID_ABSENT", Category.LIGHTING, Severity.WARNING,
            "the source map's baked light grid was not carried, so props and players "
            "are lit by one ambient value for the whole map",
            likely_cause=(grid.notes[0] if grid.notes
                          else "The source world package contains no light grid."),
            suggested_fix="Re-extract the source map with the world-capable Unlinker.",
            detail=grid.summary(),
        )
        return

    findings.emit(
        "WORLD_LIGHTGRID_PORTED", Category.LIGHTING, Severity.INFO,
        f"carried the source map's light grid: {len(grid.samples)} samples over "
        f"{len(grid.entries)} grid points",
        likely_cause=(
            "The grid's spatial index is identical in both games and is copied "
            "verbatim; each sample is converted to its ambient term."
        ),
        suggested_fix=(
            "Directional shading from the grid is still absent: Black Ops stores 56 "
            "radiance samples per point and does not record which directions they "
            "are, so only the average survives. Props are lit by the right amount of "
            "light for where they stand, but not yet from the right side."
        ),
        confidence=0.75,
        detail=grid.summary(),
    )


def _add_decoded_world(builder: "WorldGltfBuilder", context: Any, findings: FindingLog) -> bool:
    """
    Emit the decoded source world, or report why it was not used and return False.

    Refuses on all-or-nothing terms. Graphics without collision is not a partial
    win: with no `map_col` the compiler derives collision from the graphics mesh
    and rejects anything over 65,535 collision vertices, so emitting a real world
    without its collision converts a working build into a failing one. Falling back
    to the reconstruction is the correct outcome in that case, and saying so is the
    difference between a known limitation and a mystery.
    """
    package = context.package
    world = getattr(package, "world", None)
    source = getattr(world, "source_world", None)
    if source is None or not source.usable:
        return False

    directory = Path(source.package)
    if not directory.is_dir():
        findings.emit(
            "WORLD_GEO_PACKAGE_MISSING", Category.WORLD, Severity.WARNING,
            f"the decoded world package is no longer at {directory}",
            suggested_fix="Re-extract the source map.",
        )
        return False

    from codport.convert.world_geometry import (
        plan_world_geometry,
        report_world_geometry,
    )
    from codport.formats.worldpkg import WorldPackage, WorldPackageError

    # Only materials that were actually converted can be referenced; anything else
    # would be an unresolvable dependency at link time.
    material_converter = context.scratch.get("material_converter")
    known = set(getattr(material_converter, "converted", None) or package.materials)

    try:
        loaded = WorldPackage.load(directory)
    except WorldPackageError as exc:
        findings.emit(
            "WORLD_GEO_PACKAGE_UNREADABLE", Category.WORLD, Severity.WARNING,
            f"the decoded world package could not be read: {exc}",
        )
        return False

    # Source technique sets pick out the sky surfaces, which Black Ops II leaves to the skybox
    # model; the GfxWorld's own sky start surfaces cannot be used as surface indexes.
    source_techsets = {
        name: str(getattr(material, "source_techset", "") or "")
        for name, material in (getattr(package, "materials", None) or {}).items()
    }
    geometry = plan_world_geometry(loaded, known, findings, source_techsets)

    # The source's own primary lights (codport.bo2.primary_lights). When they are carried, every
    # surface, prop and grid cell keeps the light the source gave it, so groups split by light.
    from codport.bo2.primary_lights import collect_primary_lights

    workspace = getattr(context, "workspace", None)
    extracted = Path(workspace.extracted) if workspace is not None and getattr(workspace, "extracted", None) else None
    builder.primary_lights = collect_primary_lights(loaded, extracted)
    if builder.primary_lights is not None:
        geometry.split_by_light = True
        builder.notes.extend(builder.primary_lights.notes)

    # The source's reflection probes (codport.bo2.reflection_probe): with more than one, every
    # surface and prop keeps the probe the source gave it.
    from codport.bo2.reflection_probe import source_probe_list

    if len(source_probe_list(getattr(loaded, "gfx", None))[0]) > 1:
        geometry.split_by_probe = True
        builder.split_by_probe = True

    # The source's lightmaps, when it baked into several and each was ported (World at War's Nuketown: five;
    # codport.convert.lightmap_t4): every surface keeps the one it was baked into. One lightmap: no split.
    if int((getattr(world, "extras", None) or {}).get("world_lightmap_count") or 1) > 1:
        geometry.split_by_lightmap = True

    builder.chalk_resolver = _wall_chalk_resolver(context)
    plan = builder.add_world_geometry(geometry)
    report_world_geometry(plan, findings)
    if builder.chalk_resolver is not None and context is not None:
        context.scratch["wall_chalk_assets"] = list(builder.chalk_resolver.built)

    # The map's baked light grid. The lightmap covers the world's own surfaces; the
    # grid lights everything standing on them, so without it the props and the
    # players are the one part of the scene that is not really lit. With the source's lights
    # carried, each cell keeps the light it names.
    if builder.primary_lights is not None:
        builder.light_grid = collect_light_grid(loaded, primary_light_count=builder.primary_lights.count)
    else:
        builder.light_grid = collect_light_grid(loaded)
    _report_light_grid(builder.light_grid, findings)

    # The map's AI path graph. Without it nothing in the map can walk: Black Ops II moves
    # AI between path nodes, and a port with no graph leaves every zombie standing where it
    # spawned.
    builder.path_data = collect_path_data(loaded)
    _report_path_data(builder.path_data, findings)

    # Kept for the prop pass, which runs after models have been converted and so
    # cannot happen here: only then is it known which models can be referenced.
    builder.decoded_world = loaded

    # Brush model extents, indexed the way entities name them ("*17"). These let the
    # triggers and volumes be emitted as real boxes instead of being skipped; the
    # bounds are already local to the entity origin, which is the space the backend
    # wants brush vertices in.
    builder.brush_model_bounds = [
        (
            Vec3(*(model.get("bounds", {}).get("mins") or [0.0, 0.0, 0.0])),
            Vec3(*(model.get("bounds", {}).get("maxs") or [0.0, 0.0, 0.0])),
        )
        for model in loaded.brush_models
    ]

    # The world's convex collision brushes. The triangle soup above is the floor
    # and the terrain; these are the walls, and glTF has no way to carry them.
    # A Black Ops zombies map's props stop bullets only; AI-only brushes around them keep its zombies and its
    # boss out of them, as its path network did in Black Ops (codport.convert.prop_ai_clip).
    config = getattr(context, "config", None)
    ai_clip = (getattr(config, "source_game", None) == "t5" and callable(getattr(config, "gamemode", None))
               and config.gamemode() == "zm")
    builder.brush_set = collect_brushes(loaded, ai_clip_props=ai_clip)
    # The World score reads this rather than assuming brushes shipped.
    if builder.brush_set.usable:
        plan.collision_brush_count = len(builder.brush_set.brushes)
    if builder.brush_set.rejected:
        findings.emit(
            "WORLD_BRUSHES_REJECTED", Category.WORLD, Severity.WARNING,
            f"the source brushes cannot be used: {builder.brush_set.rejected}",
            likely_cause="The extracted clipmap is larger or more damaged than the "
                         "clipmap format can express.",
            suggested_fix="Walls will not be solid; collision falls back to the "
                          "triangle soup alone.",
            detail=builder.brush_set.summary(),
        )
    elif builder.brush_set.usable:
        dropped = builder.brush_set.dropped_degenerate + builder.brush_set.dropped_bad_side
        findings.emit(
            "WORLD_BRUSHES_PORTED", Category.WORLD, Severity.INFO,
            f"{len(builder.brush_set.brushes)} collision brushes ported"
            + (f" ({dropped} unusable ones dropped)" if dropped else ""),
            detail=builder.brush_set.summary(),
        )
        if builder.brush_set.excluded_non_world:
            findings.emit(
                "WORLD_BRUSHES_SUBMODEL_EXCLUDED", Category.COLLISION, Severity.NOTE,
                f"{builder.brush_set.excluded_non_world} brushes belong to brush models "
                "(triggers, glass, script brushmodels, brush dynEnts) and were kept out of "
                "the world collision",
                likely_cause="Those brushes are stored in each brush model's local space; "
                             "as world collision they sat around the map origin and "
                             "enclosed every spawn point.",
                suggested_fix="Brush entities still get an axis-aligned box from their "
                              "brush model bounds; their real shapes are not yet carried.",
                detail=builder.brush_set.summary(),
            )
        if not builder.brush_set.world_filter:
            findings.emit(
                "WORLD_BRUSHES_UNFILTERED", Category.COLLISION, Severity.ERROR,
                "the source collision tree was not available, so world brushes could not be "
                "told apart from brush-model brushes",
                likely_cause="The world package predates the collision tree dump.",
                suggested_fix="Re-extract with the world-capable Unlinker; brush-model "
                              "brushes written as world collision can enclose the spawns.",
                auto_repairable=False,
                detail=builder.brush_set.summary(),
            )

    if not plan.usable:
        findings.emit(
            "WORLD_GEO_UNUSABLE", Category.WORLD, Severity.WARNING,
            "the decoded world produced no emittable geometry; falling back to the "
            "reconstructed world",
            detail=plan.to_dict(),
        )
        builder.world_groups = []
        builder.collision = None
        return False

    if builder.collision is None:
        findings.emit(
            "WORLD_GEO_NO_COLLISION", Category.WORLD, Severity.WARNING,
            "the decoded world has geometry but no usable collision, so it is not "
            "emitted; falling back to the reconstructed world",
            likely_cause=plan.collision_rejected
            or "The source collision triangle soup was missing.",
            suggested_fix="Without a collision file the world backend derives collision "
                          "from the graphics mesh and rejects it for exceeding 65,535 "
                          "vertices, which would fail the build outright.",
            detail=plan.to_dict(),
        )
        builder.world_groups = []
        return False

    findings.emit(
        "WORLD_GEO_EMITTED", Category.WORLD, Severity.INFO,
        f"emitted the source world: {plan.triangle_count} triangles across "
        f"{plan.group_count} primitives, with {plan.collision_triangle_count} "
        "collision triangles from the source map's own soup",
        detail=plan.to_dict(),
    )
    context.scratch["world_geometry"] = plan
    return True


#: How much farther a model's last LOD reaches than Black Ops drew it, so a wide field of view does not
#: cull it early. Black Ops II stops drawing a model at distance * ramp scale >= its last LOD's distance
#: (R_AddStaticModelSurfacesCamera; entities alike), with the scale 2.1186 * tanHalfFovY
#: (R_SetLodOrigin, 0x40079857): about 1 at the classic 65 degrees Black Ops' distances were tuned for,
#: 2.7 at Plutonium's 120. v129 at a wide view: the power levers, the boat behind power and the rocks
#: vanished until approached. The last LOD is stretched by tan(60)/tan(32.5), so up to a 120 degree
#: view every model draws at least as far as Black Ops drew it.
FOV_LOD_COMPENSATION = math.tan(math.radians(60.0)) / math.tan(math.radians(32.5))


def extend_model_draw_distance(zone_raw: Path, model_cull: dict[str, float],
                               extracted: Path | None = None) -> int:
    """
    Carry the source's draw distance onto every source model's last LOD.

    Black Ops ends a prop's LOD chain short -- `p_zom_ice_chunk_rock_a` at 2000 -- and draws it
    out to the placement's own cull distance (up to 5000 on zombie_coast). Black Ops II ignores a
    placement's cull distance (R_FixupSmodelCullOutDists sets it to the last LOD's) and stops
    drawing a model at its last LOD, so the port's props vanished a short way off (v108). The last
    LOD reaches the farthest placement's cull distance (or the source's own last LOD), times
    FOV_LOD_COMPENSATION. Computed from the source each time, so a rerun does not stretch it again.
    Returns how many models changed.
    """
    names = set(model_cull)
    source_dir = Path(extracted) / "xmodel" if extracted else None
    if source_dir is not None and source_dir.is_dir():
        names |= {p.stem for p in source_dir.glob("*.json")}
    changed = 0
    for name in sorted(names):
        path = Path(zone_raw) / "xmodel" / f"{name}.json"
        try:
            spec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        lods = spec.get("lods") or []
        if not lods:
            continue
        base = float(model_cull.get(name, 0.0))
        source = source_dir / f"{name}.json" if source_dir is not None else None
        if source is not None and source.is_file():
            try:
                source_lods = json.loads(source.read_text(encoding="utf-8")).get("lods") or []
                base = max(base, float(source_lods[-1].get("distance") or 0.0) if source_lods else 0.0)
            except (OSError, ValueError, AttributeError):
                pass
        if base <= 0.0:
            continue
        target = float(round(base * FOV_LOD_COMPENSATION, 1))
        if float(lods[-1].get("distance") or 0.0) >= target:
            continue
        lods[-1]["distance"] = target
        path.write_text(json.dumps(spec, indent=4), encoding="utf-8")
        changed += 1
    return changed


def build_world_gltf(context: Any, findings: FindingLog) -> NativeWorldResult:
    """
    Emit `BSP/map_gfx.gltf` for the T6 world compiler.

    Returns a result describing what went in. The caller links it; this only
    prepares the input, so a failure here is reported before any build starts.
    """
    result = NativeWorldResult(stage="gltf")
    package = context.package
    workspace = context.workspace

    if package is None:
        findings.emit(
            "WORLD_NATIVE_NO_PACKAGE", Category.WORLD, Severity.ERROR,
            "native world compilation needs an analysed map",
        )
        return result

    converted = context.scratch.get("entities")
    entities = converted.entities if converted else list(package.entities)
    if not entities:
        findings.emit(
            "WORLD_NATIVE_NO_ENTITIES", Category.WORLD, Severity.ERROR,
            "native world compilation needs an entity list and this map has none",
            suggested_fix="Check that the source map's mapents asset was extracted.",
        )
        return result

    material = _world_material(context)
    builder = WorldGltfBuilder(
        map_name=workspace.config.output_map_name() or "map", world_material=material
    )

    source_mesh = getattr(package.world, 'extras', {}).get('world_mesh')
    if source_mesh:
        try:
            builder.add_source_world(source_mesh)
        except ValueError as exc:
            findings.emit('WORLD_MESH_INVALID', Category.WORLD, Severity.ERROR, str(exc))
            return result
    elif _add_decoded_world(builder, context, findings):
        brushes = builder.brush_set
        if brushes is not None and brushes.usable and brushes.world_filter:
            # The map's own collision is emitted -- triangle soup and world brushes --
            # so no floor is reconstructed. The plates were a stand-in for brushes
            # the backend could not take, and against the real collision they were
            # fabrication: on mp_area51, 1,527 of 1,733 reached past a ledge into
            # open air above a lower floor, where they are invisible barriers over
            # stairs, drops and pits. Without them 557 of 576 path nodes still stand
            # on real collision; the rest stand on props.
            findings.emit(
                "WORLD_FLOOR_PLATES_OMITTED", Category.COLLISION, Severity.NOTE,
                "no floor plates were reconstructed: the source map's own collision "
                "brushes and triangle soup are emitted",
                confidence=1.0,
            )
        else:
            # The surfaces are drawn but the walls could not be carried, so plates
            # stay in the collision mesh as the only thing to stand on.
            builder.add_floors(entities, target=builder.collision_extra)
    else:
        # Nothing decoded, or it could not be used in full. Reconstructing floors
        # from the AI path-node cloud is the fallback, not the plan.
        builder.add_floors(entities)

    model_converter = context.scratch.get("model_converter")
    available = set(model_converter.converted) if model_converter else set(package.models)
    # A script_model entity may also name a model that a zone loaded with the map already holds.
    entity_models: set[str] = set()
    toolchain = getattr(context, "toolchain", None)
    if toolchain is not None:
        from codport.bo2.runtime_zones import runtime_contained

        try:
            entity_models = runtime_contained(toolchain, context.config.gamemode(), "xmodel")
        except (AttributeError, OSError):
            entity_models = set()
    builder.add_static_models(entities, available, entity_models)
    # The vehicle types a script_vehicle may name: only those a zone loaded with the map holds.
    vehicle_types: set[str] = set()
    if toolchain is not None:
        try:
            vehicle_types = runtime_contained(toolchain, context.config.gamemode(), "vehicle")
        except (AttributeError, OSError):
            vehicle_types = set()
    builder.entity_vehicles_available = {v.lower() for v in vehicle_types}

    # The props the world positions itself. These are the bulk of a map's scenery
    # and no entity mentions them, so without this pass the map keeps its
    # architecture and loses almost everything standing in it.
    if builder.decoded_world is not None:
        builder.add_world_static_models(builder.decoded_world, available, findings)

    builder.add_entities(entities)

    # Read the worldspawn straight off the entity list rather than from the
    # world converter's output. That converter runs *after* this one, so its
    # result is always absent here -- which silently dropped every lighting key
    # the source map had (`suncolor`, `sundirection`, `sunlight`,
    # `_ambientcolor`, `northyaw`) and left the map lit by nothing.
    world = context.scratch.get("world")
    worldspawn_keys = dict(getattr(world, "worldspawn_keys", None) or {})
    if not worldspawn_keys:
        source = next(
            (e for e in entities if e.role is EntityRole.WORLDSPAWN), None
        )
        if source is not None:
            worldspawn_keys = {
                k: v for k, v in source.keys.items() if k != "classname"
            }

    # Fog. Both games blend the fog colour in before the exposure multiply (Black Ops' lmap_cfa90338
    # vertex shader: lerp(fogColor, sunFogColor) * fogColor.w; Black Ops II takes the scaled colour),
    # so with exposure carried exactly (codport.bo2.exposure) Black Ops' own values are Black Ops
    # II's. v27's white fog on mp_nuked predates that. The fog is the one Black Ops actually shows
    # outdoors (codport.convert.fog.applied_fog): zombie_coast's createart fog never runs, and its
    # client exterior trigger's does, through a builtin Black Ops II does not have.
    if str(getattr(builder.decoded_world, "source_game", "")).upper() == "T5":
        from codport.convert.fog import applied_fog, volfog_keys

        workspace = getattr(context, "workspace", None)
        extracted = Path(workspace.extracted) if workspace is not None and getattr(workspace, "extracted", None) else None
        map_name = str(getattr(getattr(context, "config", None), "source_map", "") or "")
        if extracted is not None and map_name:
            art_path = extracted / "maps" / "createart" / f"{map_name}_art.gsc"
            art = art_path.read_text(encoding="utf-8", errors="replace") if art_path.is_file() else ""
            clients = {str(p.relative_to(extracted)): p.read_text(encoding="utf-8", errors="replace")
                       for p in sorted((extracted / "clientscripts").glob("*.csc"))} if (extracted / "clientscripts").is_dir() else {}
            fog, where = applied_fog(art, clients)
            if fog is not None:
                worldspawn_keys.update(volfog_keys(fog))
                builder.notes.append(f"fog carried from {where}")
                builder.stats["fog_source"] = where

    # Black Ops' exposure is linear and Black Ops II's is in stops (codport.bo2.exposure): the
    # same number lights the map 3.3x brighter on zombie_coast. Converted here, with the source's
    # exposure volumes, so the worldspawn and the side-car agree.
    from codport.bo2.exposure import collect_exposure

    exposure = collect_exposure(builder.decoded_world, worldspawn_keys)
    builder.exposure = exposure
    if exposure is not None:
        worldspawn_keys["exposure"] = f"{exposure.sun:.4f}"
        builder.notes.extend(exposure.notes)

    # The world LUT carrying the source's own grading (codport.convert.bo1_grade), when the
    # pipeline wrote one. Black Ops II reads it from GfxWorld::lutMaterial, which the OAT fork
    # fills from this key.
    grade = getattr(context, "scratch", {}).get("bo1_grade")
    if grade is not None:
        worldspawn_keys["lutmaterial"] = grade.material
        if getattr(grade, "engine", "t5") == "t4" and exposure is not None:
            # World at War's LUT is built for the world drawn darker than its light is encoded.
            from codport.bo2.t4_photometry import T4_GRADE_STOPS

            exposure.sun += T4_GRADE_STOPS
            worldspawn_keys["exposure"] = f"{exposure.sun:.4f}"

    builder.add_worldspawn(worldspawn_keys)
    builder.add_sun(worldspawn_keys)

    # The sky shell needs the map's own skybox material. The compiler finds the
    # skybox *model* by name -- "skybox_" + the map name -- but nothing draws it
    # without a surface flagged as sky to show it through.
    skybox = _skybox_material(context)
    if skybox:
        builder.add_sky(skybox)
    builder.add_intermission(entities)

    gamemode = context.config.gamemode()

    # Zombies zones and spawners. Zones go first: a player spawn takes the
    # spawnpoint group of the zone containing it, so the zones have to exist
    # before the spawns are placed.
    if gamemode == "zm":
        zones = builder.add_zombie_zones(entities)
        if context.scratch.get("zombies_spawn_locations"):
            # Black Ops II's own layout was built from the source's spawners and rise points
            # (`codport.bo2.zombies_ai`): locations are structs, spawners are actors. The
            # compiler's `spawner` nodes would add a riser, pointing straight up, at every
            # Black Ops spawner on top of that (zombie_coast, 2026-09-17).
            pass
        else:
            spawners = builder.add_zombie_spawners(entities)
            _report_zombie_world(builder, zones, spawners, findings)

    placed = builder.add_spawns(entities, gamemode)
    if gamemode != "zm" and placed < MP_MIN_SPAWNS:
        # A campaign level (or a zombies map taken to multiplayer) brings one start point or none: spawns are
        # planned over its AI path nodes (codport.bo2.mp_spawns).
        builder.add_planned_mp_spawns(entities)
    elif placed == 0:
        builder.add_fallback_spawns(entities)

    if builder.stats["spawns"] == 0:
        findings.emit(
            "WORLD_NATIVE_NO_SPAWNS", Category.WORLD, Severity.ERROR,
            "the map has no player spawns and none could be generated",
            likely_cause="No spawn entities and no path nodes to place them on.",
            suggested_fix="The world compiler refuses to build a map nobody can enter.",
        )
        return result

    bsp_dir = workspace.zone_raw / "BSP"
    result.gltf_path = builder.write(bsp_dir / "map_gfx.gltf")

    # The collision file is written only when a decoded world supplied one. A stale
    # map_col.gltf left over from a previous run would silently become the collision
    # for a reconstructed world it does not match, so an absent one is removed.
    collision_path = bsp_dir / "map_col.gltf"
    if builder.write_collision(collision_path) is None and collision_path.exists():
        collision_path.unlink()

    # The source's collision partitions for that collision, or none: a stale file whose counts
    # no longer add up is ignored by the linker, but one that happens to would misgroup it.
    partitions_path = bsp_dir / "map_partitions.bin"
    runs = getattr(builder, "collision_partition_runs", None) or []
    if collision_path.exists() and runs:
        partitions_path.write_bytes(b"CPCP" + struct.pack(f"<II{len(runs)}I", 1, len(runs), *runs))
        builder.stats["collision_partitions"] = len(runs)
    elif partitions_path.exists():
        partitions_path.unlink()

    # The convex brushes, for the same reason and with the same care: a stale
    # map_brushes.bin would put another map's walls in this one.
    brush_path = bsp_dir / "map_brushes.bin"
    written = write_brushes(builder.brush_set, brush_path) if builder.brush_set else None
    if written is None:
        if brush_path.exists():
            brush_path.unlink()
    else:
        builder.stats["world_brushes"] = len(builder.brush_set.brushes)

    # The baked light grid, same again. This is what lights every prop and every
    # player; a stale file would light this map by another map's bake.
    grid_path = bsp_dir / "map_lightgrid.bin"
    grid = builder.light_grid
    if grid is not None and write_light_grid(grid, grid_path) is not None:
        builder.stats["light_grid_samples"] = len(grid.samples)
        builder.stats["light_grid_entries"] = len(grid.entries)
    elif grid_path.exists():
        grid_path.unlink()

    # The AI path graph, same again: a stale file would give this map another map's nodes,
    # which is worse than having none.
    path_data_path = bsp_dir / "map_pathdata.bin"
    graph = builder.path_data
    if graph is not None and write_path_data(graph, path_data_path) is not None:
        builder.stats["path_nodes"] = len(graph.nodes)
        builder.stats["path_links"] = len(graph.links)
    elif path_data_path.exists():
        path_data_path.unlink()

    extended = extend_model_draw_distance(workspace.zone_raw, builder.model_cull, workspace.extracted)
    if extended:
        builder.stats["models_draw_distance_extended"] = extended

    from codport.bo2.primary_lights import write_primary_lights

    if write_primary_lights(builder.primary_lights, workspace.zone_raw) is not None:
        builder.stats["primary_lights"] = builder.primary_lights.count
        _write_light_def_images(builder.primary_lights, context, workspace, findings)

    from codport.bo2.exposure import write_exposure

    if write_exposure(builder.exposure, workspace.zone_raw) is not None:
        builder.stats["exposure_sun"] = round(builder.exposure.sun, 4)
        builder.stats["exposure_volumes"] = len(builder.exposure.volumes)

    # The map's own reflection probe, from the source dump's probe cubes (see
    # codport.bo2.reflection_probe); without it the linker binds `$black`.
    from codport.bo2.reflection_probe import write_probe

    try:
        # Black Ops' own shaders draw nearly every surface when the port carries them: its mip chain as it is.
        bo1_levels = bool(getattr(getattr(workspace.config, "build", None), "port_shaders", False))
        probe = write_probe(workspace.extracted / "images", workspace.zone_raw,
                            getattr(builder.decoded_world, "gfx", None), bo1_levels)
    except (OSError, ValueError) as exc:
        probe = None
        findings.emit(
            "WORLD_PROBE_FAILED", Category.WORLD, Severity.WARNING,
            f"the source map's reflection probe could not be converted: {exc}",
            likely_cause="Reflective surfaces fall back to the linker's $black placeholder.",
        )
    if probe:
        builder.stats["reflection_probe"] = probe

    # The source world's own hero-only lights, as they are (codport.bo2.hero_lights): Black Ops and
    # Black Ops II share the struct. zombie_coast has none (v95-v99 invented one from the sun, which
    # left its M1911 as black as without it).
    from codport.bo2.hero_lights import source_hero_lights, write_hero_lights

    heroes = source_hero_lights(getattr(builder.decoded_world, "gfx", None))
    write_hero_lights(workspace.zone_raw, heroes)
    builder.stats["hero_lights"] = len(heroes)

    # The source's outdoor map, which outdoor-only effects (falling snow) test against (codport.bo2.outdoor).
    from codport.bo2.outdoor import write_outdoor

    try:
        outdoor = write_outdoor(getattr(builder.decoded_world, "gfx", None), workspace.extracted / "images",
                                workspace.zone_raw)
    except (OSError, ValueError):
        outdoor = None
    if outdoor:
        builder.stats["outdoor_image"] = outdoor
        context.scratch["outdoor_image"] = outdoor

    result.stats = dict(builder.stats)
    result.notes = list(builder.notes)
    result.ok = True

    if builder.world_groups:
        summary = (
            f"world input built from the source map: {builder.stats.get('world_triangles', 0)} "
            f"triangles across {builder.stats.get('world_primitives', 0)} primitives, "
            f"{builder.stats.get('collision_triangles', 0)} collision triangles, "
            f"{builder.stats['xmodels']} placed models, {builder.stats['spawns']} spawns"
        )
    else:
        summary = (
            f"world input built: {builder.stats['floor_plates']} floor plates across "
            f"{builder.stats['storeys']} storeys, {builder.stats['xmodels']} placed models, "
            f"{builder.stats['spawns']} spawns"
        )

    findings.emit(
        "WORLD_NATIVE_GLTF",
        Category.WORLD,
        Severity.INFO,
        summary,
        detail=result.to_dict(),
        confidence=0.6,
    )
    for note in builder.notes:
        findings.emit("WORLD_NATIVE_NOTE", Category.WORLD, Severity.NOTE, note)

    return result


#: The scripts the T6 world compiler insists a map has. If the map's own .gsc
#: is present it requires all five of the others too, and refuses to link
#: without them -- so any that the port did not produce are written as stubs.
REQUIRED_MAP_SCRIPTS: tuple[str, ...] = (
    "maps/mp/{name}.gsc",
    "maps/mp/{name}_amb.gsc",
    "maps/mp/{name}_fx.gsc",
    "clientscripts/mp/{name}.csc",
    "clientscripts/mp/{name}_amb.csc",
    "clientscripts/mp/{name}_fx.csc",
)

#: Entry points Black Ops II calls on a map script. A stub must define them or
#: the engine errors when it tries to start the map.
_STUB_BODY = """// Generated by codport.
//
// Black Ops II requires this script to exist for the map to load. The source
// map had no equivalent, so this is a stub that defines the entry points the
// engine calls and does nothing else.

main()
{
}

init()
{
}
"""


#: A multiplayer map's own scripts, when the source brought none (a campaign level: Black Ops II ships its
#: scripts as bytecode, and a campaign one is campaign logic anyway). The shape of every stock map's
#: (mp_raid.gsc / .csc): effects, the shared loader, ambience, the minimap, and on the client the wait for
#: the client to connect. An empty main() skipped _load::main, which sets the level up for every game mode.
_MP_MAIN_GSC = """// Generated by codport: the standard multiplayer map entry, shaped as a stock map's (mp_raid).
#include maps\\mp\\_utility;

main()
{
	maps\\mp\\{name}_fx::main();
	maps\\mp\\_load::main();
	maps\\mp\\{name}_amb::main();
{minimap}	setdvar( "compassmaxrange", "2100" );
}
"""

_MP_MAIN_CSC = """// Generated by codport: the standard multiplayer client entry, shaped as a stock map's (mp_raid).
#include clientscripts\\mp\\_utility;

main()
{
	clientscripts\\mp\\_load::main();
	clientscripts\\mp\\{name}_fx::main();
	thread clientscripts\\mp\\_audio::audio_init( 0 );
	thread clientscripts\\mp\\{name}_amb::main();
	setsaveddvar( "compassmaxrange", "2100" );
	waitforclient( 0 );
}
"""


def _mp_main_script(rel: str, name: str, zone: Any, source: str | None = None) -> str | None:
    """
    The standard body for a multiplayer map's own server or client script, or None for the others.

    `source` is the source map's name when the port is built under another (`build.output_map`): its
    effects scripts are translated under the source's name, and the entry calls them there.
    """
    source = source or name
    if rel == f"maps/mp/{name}.gsc":
        minimap = f"compass_map_{name}"
        has_minimap = any(getattr(e, "name", "") == minimap for e in getattr(zone, "entries", []) or [])
        line = f'\tmaps\\mp\\_compass::setupminimap( "{minimap}" );\n' if has_minimap else ""
        body = _MP_MAIN_GSC.replace("{name}_fx", source + "_fx").replace("{name}", name)
        return body.replace("{minimap}", line)
    if rel == f"clientscripts/mp/{name}.csc":
        return _MP_MAIN_CSC.replace("{name}_fx", source + "_fx").replace("{name}", name)
    return None


def _report_zombie_world(
    builder: Any, zones: int, spawners: int, findings: FindingLog
) -> None:
    """
    Say plainly whether the map can actually play zombies.

    A zombies map with no zones or no spawners still loads and is walkable, and
    nothing in the build fails -- it is simply a map where no zombie ever
    arrives. That is worth an explicit finding rather than silence.
    """
    if zones and spawners:
        # A spawner group no zone activates never runs, so the link between them
        # is the thing to check rather than the two counts.
        zone_groups = {str(z["extras"]["spawner_group"]) for z in builder.zombie_zones}
        spawner_groups = {
            str(n["extras"]["spawner"])
            for n in builder.nodes
            if "spawner" in (n.get("extras") or {})
        }
        orphaned = spawner_groups - zone_groups
        unfed = zone_groups - spawner_groups

        findings.emit(
            "WORLD_ZM_READY", Category.WORLD, Severity.INFO,
            f"{zones} zombie zones and {spawners} spawners ported, "
            f"linked by {len(zone_groups & spawner_groups)} shared spawner groups",
            detail={
                "zones": zones,
                "spawners": spawners,
                "spawner_groups_without_a_zone": sorted(orphaned),
                "zones_without_a_spawner": sorted(unfed),
            },
        )
        if orphaned or unfed:
            findings.emit(
                "WORLD_ZM_UNLINKED", Category.WORLD, Severity.WARNING,
                f"{len(orphaned)} spawner groups belong to no zone and {len(unfed)} "
                "zones have no spawners; zombies will not arrive in those areas",
                likely_cause="The source map names these groups from script rather "
                             "than from its entity keys.",
                detail={"orphaned": sorted(orphaned), "unfed": sorted(unfed)},
            )
        return

    findings.emit(
        # No zones is not survivable: Black Ops II kills a player standing in no zone the moment he
        # spawns (Five Nights, 2026-10-05), so it blocks the build; spawners alone missing only warn.
        "WORLD_ZM_NO_SPAWNING", Category.WORLD, Severity.ERROR if not zones else Severity.WARNING,
        f"this zombies map ported {zones} zones and {spawners} spawners, so no "
        "zombies will spawn",
        likely_cause="The source map has no info_volume player_volume entities, or "
                     "no enemy spawners, or their brush models were not recovered.",
        suggested_fix="The map will load and be walkable but will not play zombies.",
        detail={"zones": zones, "spawners": spawners},
    )


def write_required_scripts(context: Any, zone: Any, findings: FindingLog) -> list[str]:
    """
    Make sure every script the world compiler demands exists.

    Returns the script names so the caller can compile them alongside the
    translated ones. **No zone entry is added here.** Black Ops II reads scripts
    out of a fastfile as compiled bytecode, and these are still source text at
    this point; they are listed only once they have compiled.

    Scripts the port already translated are left alone; only the gaps are
    stubbed, and each stub is reported so nobody mistakes an empty ambient
    script for a converted one.
    """
    workspace = context.workspace
    name = workspace.config.output_map_name() or "map"
    source = workspace.config.source_map or name
    written: list[str] = []
    stubbed: list[str] = []

    for template in REQUIRED_MAP_SCRIPTS:
        rel = template.format(name=name)
        path = workspace.zone_raw / rel

        # Always written: whatever is there is a previous build's output, and the scripts this run translates
        # are written after this (the world is compiled before the scripts). Kept, a previous build's file
        # outlived what replaced it: a re-run of la_2 shipped the first run's empty stubs as bytecode, and a
        # multiplayer build of zombie_coast its first attempt's translated zombies ambience, which no longer
        # compiled ("zombie_coast_amb.gsc:447: unexpected }") and left the map's entry calling nothing.
        path.parent.mkdir(parents=True, exist_ok=True)
        body = _mp_main_script(rel, name, zone, source) if workspace.config.gamemode() != "zm" else None
        path.write_text(body or _STUB_BODY, encoding="utf-8")
        stubbed.append(rel)

        written.append(rel)

    if stubbed:
        findings.emit(
            "WORLD_NATIVE_SCRIPT_STUBS",
            Category.SCRIPT,
            Severity.NOTE,
            f"{len(stubbed)} required map scripts were stubbed so the world could link",
            likely_cause=(
                "The T6 world compiler requires a fixed set of map and client "
                "scripts to exist, and the source map did not provide all of them "
                "-- client scripts in particular are compiled separately and are "
                "not ported."
            ),
            suggested_fix="The stubs define the engine's entry points and do nothing.",
            detail={"stubbed": stubbed},
        )

    return written


#: Materials that must never texture the floor because they do not draw.
#:
#: `clip_weapon` is the one that bit: it blocks bullets and renders nothing, so
#: picking it made every reconstructed floor solid and **invisible**, and the
#: map appeared as props floating in blackness. Alphabetical order put it first
#: among the converted materials, so the fallback chose it every time.
NON_RENDERING: tuple[str, ...] = (
    "clip", "invisible", "shadow", "portal", "trigger", "nodraw", "caulk",
    "hint", "occluder", "sky",
)

#: Per-map interface materials. They are 2D and drawn by the HUD, so texturing
#: world geometry with one is meaningless -- and they sort ahead of everything
#: alphabetically, which is exactly how a fallback finds them.
INTERFACE_MATERIALS: tuple[str, ...] = (
    "compass_map_", "loadscreen_", "hud_", "menu_",
)

#: Names that read as ground.
GROUND_HINTS: tuple[str, ...] = (
    "ground", "dirt", "asphalt", "concrete", "gravel", "sand", "tarmac",
    "pavement", "runway", "road", "floor", "terrain",
)

#: Failing that, something deliberately neutral. These are the names modelling
#: tools leave behind on untextured or placeholder surfaces, so they are the
#: least wrong thing to tile across a floor that was never in the source.
NEUTRAL_HINTS: tuple[str, ...] = ("lambert", "grey", "gray", "default", "global_color")


def _skybox_material(context: Any) -> str:
    """
    The map's own skybox material, if it converted.

    Named after the map, exactly as the compiler names the skybox model, so a
    map whose sky came across has both halves and one whose did not gets
    neither rather than a shell textured with something wrong.
    """
    converter = context.scratch.get("material_converter")
    if converter is None:
        return ""
    name = context.workspace.config.source_map or ""
    if not name:
        return ""
    wanted = f"skybox_{name}".lower()
    for candidate in converter.converted:
        leaf = candidate.rsplit("/", 1)[-1].lower()
        if leaf == wanted or leaf == f"mtl_{wanted}":
            return candidate
    return ""


def _world_material(context: Any) -> str:
    """
    Pick the material the reconstructed floor is textured with.

    The floor is invented -- it is fitted to the AI path-node cloud, not
    recovered -- so no material is *correct*. What matters is that it **draws**:
    the source map's own ground materials live in the GfxWorld, which cannot be
    read, so there is nothing faithful to reach for, and the only real mistake
    available is choosing something invisible.
    """
    converter = context.scratch.get("material_converter")
    candidates: list[str] = []

    if converter is not None and converter.converted:
        for name, converted in converter.converted.items():
            lowered = name.lower()
            if any(bad in lowered for bad in NON_RENDERING):
                continue
            if any(lowered.startswith(ui) or f"/{ui}" in lowered
                   for ui in INTERFACE_MATERIALS):
                continue

            payload = getattr(converted, "payload", {}) or {}
            colour = next(
                (
                    t for t in (payload.get("textures") or [])
                    if (t.get("name") or "").lower() == "colormap"
                ),
                None,
            )
            # A placeholder colour map is a flat fill, which is no better than
            # the invisible material it would replace.
            image = (colour or {}).get("image") or ""
            if not image or image.startswith("$"):
                continue
            candidates.append(name)

    if candidates:
        for hints in (GROUND_HINTS, NEUTRAL_HINTS):
            hit = sorted(n for n in candidates if any(h in n.lower() for h in hints))
            if hit:
                return hit[0]
        return sorted(candidates)[0]

    database = context.bo2db
    if database is not None and database.linkable_materials:
        usable = sorted(
            m for m in database.linkable_materials
            if not any(bad in m.lower() for bad in NON_RENDERING)
        )
        if usable:
            return usable[0]
    return "default"
