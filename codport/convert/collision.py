"""
Collision generation.

**This is not a BSP compiler, and it is important to say why one is not here.**

A Black Ops II world is a `GfxWorld` (what you see) plus a `ClipMap` (what you
collide with). Both are BSP-compiler output. Producing one would require not
just a compiler but a **T6 GfxWorld binary serializer** -- the exact struct
layout, pointer fixup tables and zone stream alignment for that asset. Verified
on this machine: OpenAssetTools dumps *zero* files for `gfxworld`, `clipmap`
and `comworld` even from a native Black Ops II map, so it has neither a reader
nor a writer for them. A serializer written from guesswork would produce a
fastfile that crashes the game, which is strictly worse than not having one.

What this module does instead is solve the problem people actually have with a
ported map: **you fall through it**.

Black Ops II ships a library of invisible collision primitives --
`collision_clip_*` boxes, walls, ramps, cylinders and spheres, plus
`collision_geo_*` variants that stop bullets as well as players. Placing those
as map entities is how Black Ops II mods make geometry solid without a
compiler, and it needs no new asset types at all: they are stock models,
referenced rather than rebuilt.

Two sources of collision are generated:

  **Props.** Every static model placed by the entity list has known bounds --
  read from its mesh accessor table at ingestion -- so a clip box is fitted to
  each one at its own origin and rotation.

  **Floors.** AI path nodes sit on walkable ground by definition. A source map
  carries hundreds or thousands of them (Der Riese has 1006), so clustering
  them by height and plating each cluster reconstructs the floor the original
  map had, without ever decoding its geometry.

Everything generated is reported with what it was derived from. None of it is
a substitute for looking at the map.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from codport.codir.common import Vec3
from codport.codir.entity import CodirEntity, EntityRole
from codport.core.errors import Category, FindingLog, Severity

#: Parsed form of a stock primitive name, e.g. collision_clip_128x128x10.
_BOX_RE = re.compile(
    r"^collision_(?P<kind>clip|geo)(?:_(?P<shape>wall))?_"
    r"(?P<x>\d+)x(?P<y>\d+)x(?P<z>\d+)(?:_standard)?$"
)

#: How thick a generated floor plate is. The 10-unit primitives are the
#: thinnest Black Ops II ships and are what its own maps use for flooring.
FLOOR_THICKNESS = 10

#: Path nodes within this many units of each other vertically are treated as
#: the same storey. Black Ops II's player is ~64 units tall, so half of that
#: keeps separate floors apart while tolerating ramps and steps.
STOREY_TOLERANCE = 32.0

#: A cluster smaller than this is noise, not a floor.
MIN_NODES_PER_STOREY = 8


@dataclass(frozen=True, slots=True)
class ClipPrimitive:
    """One of Black Ops II's stock invisible collision models."""

    name: str
    size: tuple[int, int, int]
    solid_to_bullets: bool
    """`collision_geo_*` stops bullets too; `collision_clip_*` is player-only."""

    @property
    def volume(self) -> int:
        return self.size[0] * self.size[1] * self.size[2]


def parse_primitives(names: set[str]) -> list[ClipPrimitive]:
    """Turn stock model names into usable primitives, ignoring exotic shapes."""
    out: list[ClipPrimitive] = []
    for name in sorted(names):
        m = _BOX_RE.match(name)
        if not m:
            continue  # ramps, cylinders and spheres need a fitter of their own
        out.append(
            ClipPrimitive(
                name=name,
                size=(int(m.group("x")), int(m.group("y")), int(m.group("z"))),
                solid_to_bullets=m.group("kind") == "geo",
            )
        )
    return out


def choose_primitive(
    want: tuple[float, float, float],
    primitives: list[ClipPrimitive],
    *,
    prefer_bullets: bool,
) -> tuple[ClipPrimitive, float] | None:
    """
    Pick the primitive that best fits a wanted size, and its scale factor.

    Preference is for the smallest primitive that is not smaller than the
    target: under-covering leaves a gap you fall through, over-covering only
    makes an invisible box slightly too big.
    """
    pool = [p for p in primitives if p.solid_to_bullets == prefer_bullets] or primitives
    if not pool:
        return None

    best: tuple[ClipPrimitive, float] | None = None
    best_cost = math.inf

    for p in pool:
        # One uniform scale: Black Ops II's modelscale key is a single float.
        needed = max(
            want[0] / p.size[0] if p.size[0] else 0.0,
            want[1] / p.size[1] if p.size[1] else 0.0,
            want[2] / p.size[2] if p.size[2] else 0.0,
        )
        scale = max(needed, 0.05)
        # Cost is how much excess volume the choice adds.
        excess = (p.size[0] * scale) * (p.size[1] * scale) * (p.size[2] * scale)
        wanted_volume = max(want[0] * want[1] * want[2], 1.0)
        cost = excess / wanted_volume
        # A scale far from 1.0 distorts the primitive; mildly discourage it.
        cost *= 1.0 + abs(math.log10(max(scale, 1e-3))) * 0.2
        if cost < best_cost:
            best_cost = cost
            best = (p, round(scale, 4))

    return best


@dataclass
class CollisionSummary:
    prop_volumes: int = 0
    floor_plates: int = 0
    storeys: list[float] = field(default_factory=list)
    entities: list[CodirEntity] = field(default_factory=list)
    models_used: set[str] = field(default_factory=set)
    skipped_props: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.entities)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "prop_volumes": self.prop_volumes,
            "floor_plates": self.floor_plates,
            "storeys": [round(z, 1) for z in self.storeys],
            "models_used": sorted(self.models_used),
            "skipped_props": self.skipped_props,
            "notes": self.notes,
        }


class CollisionGenerator:
    """Builds an invisible collision shell out of stock BO2 primitives."""

    def __init__(self, primitives: list[ClipPrimitive]) -> None:
        self.primitives = primitives
        self._index = 0

    # ---- entity construction --------------------------------------------

    def _clip_entity(
        self,
        model: str,
        origin: Vec3,
        scale: float,
        angles: Vec3 | None = None,
        note: str = "",
    ) -> CodirEntity:
        self._index += 1
        keys = {
            "classname": "script_model",
            "model": model,
            "origin": origin.to_str(),
            "targetname": f"codport_clip_{self._index}",
            "spawnflags": "1",
            "codport_generated": note or "collision",
        }
        if angles is not None and angles.length > 1e-6:
            keys["angles"] = angles.to_str()
        if abs(scale - 1.0) > 1e-3:
            keys["modelscale"] = f"{scale:g}"

        return CodirEntity(
            index=-1,
            classname="script_model",
            role=EntityRole.CLIP,
            keys=keys,
        )

    # ---- prop collision --------------------------------------------------

    def from_props(
        self, entities: Any, package: Any, summary: CollisionSummary
    ) -> None:
        """
        Fit a clip volume around every placed static model.

        Bounds come from the mesh accessor table read at ingestion, so this
        costs nothing extra and is exact for the model's local space.
        """
        for ent in entities:
            if ent.role is not EntityRole.STATIC_MODEL or not ent.model:
                continue
            if ent.is_brush_model:
                continue

            model = package.models.get(ent.model)
            if model is None or not model.bounds.valid or model.bounds.degenerate:
                summary.skipped_props += 1
                continue

            size = model.bounds.size
            want = (abs(size.x), abs(size.y), abs(size.z))
            if min(want) < 1.0:
                # Flat or tiny; not worth a collision volume of its own.
                summary.skipped_props += 1
                continue

            chosen = choose_primitive(want, self.primitives, prefer_bullets=True)
            if chosen is None:
                summary.skipped_props += 1
                continue

            primitive, scale = chosen

            # Place the volume at the model's own centre, not its origin: a
            # model's pivot is frequently at its base or off to one side.
            centre = model.bounds.centre
            origin = Vec3(
                ent.transform.origin.x + centre.x,
                ent.transform.origin.y + centre.y,
                ent.transform.origin.z + centre.z,
            )

            summary.entities.append(
                self._clip_entity(
                    primitive.name, origin, scale, ent.transform.angles,
                    note=f"prop:{ent.model}",
                )
            )
            summary.models_used.add(primitive.name)
            summary.prop_volumes += 1

    # ---- floor reconstruction -------------------------------------------

    def from_path_nodes(self, entities: Any, summary: CollisionSummary) -> None:
        """
        Rebuild floors from the AI navigation cloud.

        Path nodes mark walkable ground, so their positions are a direct record
        of where the original map's floor was -- recoverable without decoding
        any geometry. Nodes are grouped into storeys by height, and each storey
        is plated with overlapping clip boxes.
        """
        nodes = [
            e for e in entities
            if e.role in (EntityRole.PATH_NODE, EntityRole.NAV_HINT)
        ]
        if len(nodes) < MIN_NODES_PER_STOREY:
            summary.notes.append(
                f"only {len(nodes)} path nodes; too few to reconstruct floors from"
            )
            return

        for storey_z, group in self._group_by_storey(nodes):
            plates = self._plate_storey(storey_z, group, summary)
            if plates:
                summary.storeys.append(storey_z)
                summary.floor_plates += plates

    def _group_by_storey(self, nodes: list[CodirEntity]) -> list[tuple[float, list[CodirEntity]]]:
        ordered = sorted(nodes, key=lambda e: e.transform.origin.z)
        groups: list[tuple[float, list[CodirEntity]]] = []

        current: list[CodirEntity] = []
        base = None
        for node in ordered:
            z = node.transform.origin.z
            if base is None or abs(z - base) <= STOREY_TOLERANCE:
                if base is None:
                    base = z
                current.append(node)
            else:
                if len(current) >= MIN_NODES_PER_STOREY:
                    groups.append((sum(n.transform.origin.z for n in current) / len(current), current))
                current = [node]
                base = z

        if len(current) >= MIN_NODES_PER_STOREY:
            groups.append((sum(n.transform.origin.z for n in current) / len(current), current))
        return groups

    def _plate_storey(
        self, storey_z: float, nodes: list[CodirEntity], summary: CollisionSummary
    ) -> int:
        """
        Cover one storey's node cloud with floor plates.

        A grid is used rather than one huge box, so an L-shaped or scattered
        floor does not get a slab of collision over the empty space between
        its arms.
        """
        flat = [p for p in self.primitives if p.size[2] <= FLOOR_THICKNESS]
        if not flat:
            flat = self.primitives
        if not flat:
            return 0

        # Largest available plate keeps the entity count sane on a big map.
        plate = max(flat, key=lambda p: p.size[0] * p.size[1])
        cell = float(plate.size[0])

        occupied: set[tuple[int, int]] = set()
        for node in nodes:
            origin = node.transform.origin
            occupied.add((int(math.floor(origin.x / cell)), int(math.floor(origin.y / cell))))

        # Path nodes are sparser than the floor they sit on, so each occupied
        # cell is grown by one in each direction to close the gaps between them.
        grown: set[tuple[int, int]] = set()
        for (cx, cy) in occupied:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    grown.add((cx + dx, cy + dy))

        # Plates sit just below the nodes: path nodes are recorded at foot
        # height, so a plate centred on them would stand proud of the floor.
        plate_z = storey_z - (plate.size[2] / 2.0) - 1.0

        for (cx, cy) in sorted(grown):
            origin = Vec3((cx + 0.5) * cell, (cy + 0.5) * cell, plate_z)
            summary.entities.append(
                self._clip_entity(
                    plate.name, origin, 1.0, note=f"floor:z{storey_z:.0f}"
                )
            )
            summary.models_used.add(plate.name)

        return len(grown)


def generate_collision(
    context: Any, findings: FindingLog
) -> CollisionSummary:
    """
    Build the collision shell for the converted map.

    Returns the generated entities; the caller appends them to the entity list
    and references the stock models it used.
    """
    summary = CollisionSummary()
    package = context.package
    database = context.bo2db

    if package is None:
        return summary

    stock = database.stock_collision_models if database else set()
    primitives = parse_primitives(stock)

    if not primitives:
        findings.emit(
            "COL_NO_PRIMITIVES",
            Category.COLLISION,
            Severity.WARNING,
            "Black Ops II's stock collision primitives are unknown, so no "
            "collision could be generated",
            likely_cause="The BO2 database was built without reading a zone that "
                         "contains the collision_clip_* models.",
            suggested_fix="Rebuild the database with a Black Ops II install set.",
        )
        return summary

    converted = context.scratch.get("entities")
    entities = converted.entities if converted else list(package.entities)

    generator = CollisionGenerator(primitives)
    generator.from_props(entities, package, summary)
    generator.from_path_nodes(entities, summary)

    if not summary.entities:
        findings.emit(
            "COL_NONE_GENERATED",
            Category.COLLISION,
            Severity.WARNING,
            "no collision could be generated for this map",
            likely_cause="The map has no placed static models with usable bounds and "
                         "too few path nodes to reconstruct floors from.",
            suggested_fix="The ported map will have nothing solid in it.",
        )
        return summary

    findings.emit(
        "COL_GENERATED",
        Category.COLLISION,
        Severity.NOTE,
        f"generated {summary.total} collision volumes "
        f"({summary.prop_volumes} around props, {summary.floor_plates} floor plates "
        f"across {len(summary.storeys)} storeys)",
        likely_cause=(
            "Black Ops II has no public BSP compiler, so collision is assembled "
            "from the game's own invisible clip primitives instead of being "
            "compiled into a ClipMap."
        ),
        suggested_fix=(
            "Floors are reconstructed from the AI path-node cloud and props are "
            "boxed by their mesh bounds. This is an approximation of the original "
            "collision and needs walking through in game."
        ),
        confidence=0.55,
        detail=summary.to_dict(),
    )

    if summary.skipped_props:
        findings.emit(
            "COL_PROPS_SKIPPED",
            Category.COLLISION,
            Severity.NOTE,
            f"{summary.skipped_props} placed models got no collision volume",
            likely_cause="Their meshes had no usable bounds, or they are too thin "
                         "for a box to be meaningful.",
        )

    return summary
