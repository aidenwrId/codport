"""
Offline collision checks: ask a decoded clipmap what the engine would, then
compare a source map with its port.

A port that links cleanly can still trap every player inside solid collision --
mp_area51 did, because brush-model brushes stored in local space were written as
world collision. None of that is visible to a linker or a round trip. It is visible
to a point query, which is cheap to run on both the source and the port.

What this answers, for world collision only (brush entities are separate):

* spawn points whose body is inside player-solid brushes;
* AI path nodes whose standing player hull is blocked;
* straight player-hull paths between nearby path nodes: clear in both, blocked in
  both, blocked only in the port (a barrier the source does not have), or clear
  only in the port (a wall the port lost);
* the floor height under each path node, from brushes and triangle soup.

Honest limits, which the report repeats:

* The hull is sampled at points, not swept continuously, at a few heights with a
  lift for step height. A gap narrower than the sampling step can be missed, and
  real movement (stepping, sliding, mantling, capsule rounding) is not simulated.
  Agreement here is necessary for correct collision, not proof of it.
* World brushes and the triangle soup are queried, and -- with `static_models=True` --
  every collision placement's xmodel collision surfaces, placed in world space.
  Those are triangles with no volume: they block routes and hold floors, but the
  point-in-solid spawn and hull checks do not see them. Brush entities are not queried.
* A port clipmap dumped without per-node brush lists is queried by bounds overlap,
  which matches how codport's compiler assigns brushes to leaves but is not a
  reading of the leaves themselves. The mode is recorded.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

import numpy as np

from codport.bo2.brushes import world_brush_indices
from codport.formats.worldpkg import BRUSH, BRUSHSIDE, PLANE

#: CONTENTS_SOLID | CONTENTS_PLAYERCLIP. The same bits in T5 and T6 (measured).
PLAYER_SOLID = 0x1 | 0x10000
#: A standing player: 30 x 30 x 72 in both games.
HULL_HALF = 15.0
HULL_HEIGHT = 72.0
#: How far a player steps up without jumping, used to lift path samples.
STEP_HEIGHT = 18.0
CELL = 256.0
EPS = 0.05


def _cells(mins: np.ndarray, maxs: np.ndarray) -> Iterable[tuple[int, int, int]]:
    lo = np.floor(mins / CELL).astype(int)
    hi = np.floor(maxs / CELL).astype(int)
    for x in range(lo[0], hi[0] + 1):
        for y in range(lo[1], hi[1] + 1):
            for z in range(lo[2], hi[2] + 1):
                yield (x, y, z)


def collsurf_vertices(tris: Any) -> np.ndarray:
    """
    Triangle corners, shape (k, 3, 3), from XModelCollTri_s rows (plane4, svec4, tvec4).

    A corner is where the triangle's plane meets `svec.xyz . p - svec.w` in {0, 1} and
    `tvec.xyz . p - tvec.w` in {0, 1}. Measured, not assumed: with that sign every
    reconstructed corner of all 356 mp_area51 and all 399 mp_nuketown_2020 collision
    surfaces lies inside the surface's own recorded bounds; with the other sign about
    a fifth do. Degenerate rows are dropped.
    """
    t = np.asarray(tris, dtype="f8").reshape(-1, 12)
    if not len(t):
        return np.zeros((0, 3, 3))
    system = np.stack([t[:, 0:3], t[:, 4:7], t[:, 8:11]], axis=1)
    usable = np.abs(np.linalg.det(system)) > 1e-12
    system, t = system[usable], t[usable]
    if not len(t):
        return np.zeros((0, 3, 3))
    corners = []
    for u, v in ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)):
        rhs = np.stack([t[:, 3], u + t[:, 7], v + t[:, 11]], axis=1)
        corners.append(np.linalg.solve(system, rhs[..., None])[..., 0])
    return np.stack(corners, axis=1)


def static_model_triangles(package: Any, mask: int = PLAYER_SOLID) -> tuple[np.ndarray, int]:
    """
    World-space player-solid triangles of every collision placement, and how many
    placements contributed.

    A clip placement stores `invScaledAxis`; the model-space point `l` lands at
    `origin + inv(invScaledAxis.T) @ l`. Measured: that reproduces the engine's own
    absmin/absmax exactly for 4,744 of 4,744 mp_area51 placements and 1,712 of 1,712
    mp_nuketown_2020 placements, while the transpose-free reading matches only 60-75%.
    A package without `clip_smodel_collision.json` yields nothing.
    """
    from codport.formats.worldpkg import CLIP_SMODEL

    reader = getattr(package, "read_static_model_collision", None)
    blob = getattr(package, "clip_static_models", None)
    if reader is None or blob is None or not blob.present:
        return np.zeros((0, 3, 3)), 0

    local: dict[int, np.ndarray] = {}
    for index, entry in reader().items():
        parts = [
            collsurf_vertices(surf.get("tris") or [])
            for surf in entry.get("collSurfs") or []
            if int(surf.get("contents", 0)) & mask
        ]
        parts = [p for p in parts if len(p)]
        if parts:
            local[int(index)] = np.concatenate(parts)

    placed: list[np.ndarray] = []
    for record in blob.records(CLIP_SMODEL):
        tris = local.get(int(record[0]))
        if tris is None:
            continue
        origin = np.array(record[1:4], dtype="f8")
        inv_scaled_axis = np.array(record[4:13], dtype="f8").reshape(3, 3)
        try:
            to_world = np.linalg.inv(inv_scaled_axis.T)
        except np.linalg.LinAlgError:
            continue
        placed.append(origin + tris @ to_world.T)
    return (np.concatenate(placed) if placed else np.zeros((0, 3, 3))), len(placed)


@dataclass
class ClipOracle:
    """Point and segment queries over one decoded clipmap's world collision."""

    label: str
    bmin: np.ndarray
    bmax: np.ndarray
    contents: np.ndarray
    side_planes: list[np.ndarray]
    world: np.ndarray
    tri0: np.ndarray
    tri1: np.ndarray
    tri2: np.ndarray
    mode: str
    static_placements: int = 0
    """Collision placements of xmodels whose surfaces were added to the triangles."""
    static_triangles: int = 0
    _brush_cells: dict[tuple[int, int, int], list[int]] = field(default_factory=dict)
    _big_brushes: list[int] = field(default_factory=list)
    _tri_cells: dict[tuple[int, int, int], list[int]] = field(default_factory=dict)
    _big_tris: list[int] = field(default_factory=list)

    @classmethod
    def from_package(cls, package: Any, label: str, *, brush_indices: set[int] | None = None,
                     static_models: bool = False) -> "ClipOracle":
        planes = np.array([r[0:4] for r in package.clip_planes.records(PLANE)], dtype="f8").reshape(-1, 4)
        side_plane = [r[0] for r in package.clip_brush_sides.records(BRUSHSIDE)]
        records = list(package.clip_brushes.records(BRUSH))
        bmin = np.array([r[0:3] for r in records], dtype="f8").reshape(-1, 3)
        bmax = np.array([r[4:7] for r in records], dtype="f8").reshape(-1, 3)
        contents = np.array([r[3] for r in records], dtype="i8")
        empty = np.zeros((0, 4))
        side_planes = [
            planes[[side_plane[r[8] + k] for k in range(r[7])]] if r[7] else empty
            for r in records
        ]

        if brush_indices is not None:
            world, mode = set(brush_indices), "given"
        else:
            tree = world_brush_indices(package)
            if tree is not None and tree:
                world, mode = tree, "collision-tree"
            else:
                world, mode = set(range(len(records))), "all-brushes-by-overlap"

        # Read raw: T5 dumps triIndices as a flat uint16 array (stride 2) and the soup's
        # verts as float triples, and neither needs a record layout to be understood.
        raw_verts = package.clip_verts.read() if package.clip_verts.present else b""
        verts = np.frombuffer(raw_verts[: len(raw_verts) - len(raw_verts) % 12], dtype="<f4").astype("f8").reshape(-1, 3)
        raw_tris = package.clip_tri_indices.read() if package.clip_tri_indices.present else b""
        tris = np.frombuffer(raw_tris[: len(raw_tris) - len(raw_tris) % 6], dtype="<u2").astype("i8").reshape(-1, 3)
        tris = tris[(tris < len(verts)).all(axis=1)] if len(verts) else tris[:0]

        soup = np.stack([verts[tris[:, k]] for k in range(3)], axis=1) if len(tris) else np.zeros((0, 3, 3))
        placed, placements = static_model_triangles(package) if static_models else (np.zeros((0, 3, 3)), 0)
        corners = np.concatenate([soup, placed]) if len(placed) else soup

        oracle = cls(
            label=label, bmin=bmin, bmax=bmax, contents=contents, side_planes=side_planes,
            world=np.array(sorted(world), dtype="i8"),
            tri0=corners[:, 0], tri1=corners[:, 1], tri2=corners[:, 2], mode=mode,
            static_placements=placements, static_triangles=int(len(placed)),
        )
        oracle._index()
        return oracle

    def _index(self) -> None:
        for b in self.world:
            if not (self.contents[b] & PLAYER_SOLID):
                continue
            cells = list(_cells(self.bmin[b], self.bmax[b])) if np.prod(
                np.floor(self.bmax[b] / CELL) - np.floor(self.bmin[b] / CELL) + 1) <= 64 else None
            if cells is None:
                self._big_brushes.append(int(b))
                continue
            for c in cells:
                self._brush_cells.setdefault(c, []).append(int(b))
        if len(self.tri0):
            tmin = np.minimum(np.minimum(self.tri0, self.tri1), self.tri2)
            tmax = np.maximum(np.maximum(self.tri0, self.tri1), self.tri2)
            for t in range(len(self.tri0)):
                span = np.floor(tmax[t] / CELL) - np.floor(tmin[t] / CELL) + 1
                if np.prod(span) > 64:
                    self._big_tris.append(t)
                    continue
                for c in _cells(tmin[t], tmax[t]):
                    self._tri_cells.setdefault(c, []).append(t)

    # ---- points ------------------------------------------------------------

    def solid_brushes_at(self, p: np.ndarray) -> list[int]:
        key = tuple(np.floor(p / CELL).astype(int))
        hits: list[int] = []
        for b in self._brush_cells.get(key, []) + self._big_brushes:
            if (p < self.bmin[b] - EPS).any() or (p > self.bmax[b] + EPS).any():
                continue
            planes = self.side_planes[b]
            if len(planes) and ((planes[:, 0:3] @ p - planes[:, 3]) > EPS).any():
                continue
            hits.append(b)
        return hits

    def solid_at(self, p: np.ndarray) -> bool:
        return bool(self.solid_brushes_at(p))

    def hull_points(self, origin: np.ndarray, lift: float = 1.0) -> list[np.ndarray]:
        half = HULL_HALF - 1.0
        pts = []
        for z in (lift, (lift + HULL_HEIGHT) * 0.5, HULL_HEIGHT - 2.0):
            for dx, dy in ((0.0, 0.0), (-half, -half), (half, -half), (-half, half), (half, half)):
                pts.append(origin + np.array([dx, dy, z]))
        return pts

    def hull_blocked(self, origin: np.ndarray, lift: float = 1.0) -> bool:
        return any(self.solid_at(p) for p in self.hull_points(origin, lift))

    # ---- segments ----------------------------------------------------------

    def _segment_hits_triangles(self, a: np.ndarray, b: np.ndarray) -> bool:
        if not len(self.tri0):
            return False
        candidates: set[int] = set(self._big_tris)
        for c in _cells(np.minimum(a, b), np.maximum(a, b)):
            candidates.update(self._tri_cells.get(c, ()))
        if not candidates:
            return False
        idx = np.fromiter(candidates, dtype="i8")
        v0, v1, v2 = self.tri0[idx], self.tri1[idx], self.tri2[idx]
        d = b - a
        e1, e2 = v1 - v0, v2 - v0
        h = np.cross(np.broadcast_to(d, e2.shape), e2)
        det = np.einsum("ij,ij->i", e1, h)
        ok = np.abs(det) > 1e-9
        inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
        s = a - v0
        u = inv * np.einsum("ij,ij->i", s, h)
        q = np.cross(s, e1)
        v = inv * (q @ d)
        t = inv * np.einsum("ij,ij->i", e2, q)
        hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-6) & (t < 1 - 1e-6)
        return bool(hit.any())

    def segment_blocked(self, a: np.ndarray, b: np.ndarray, step: float = 8.0) -> bool:
        """A player hull moved in a straight line from `a` to `b`, lifted by a step."""
        length = float(np.linalg.norm(b - a))
        count = max(1, int(math.ceil(length / step)))
        prev = None
        for i in range(count + 1):
            origin = a + (b - a) * (i / count)
            pts = self.hull_points(origin, lift=STEP_HEIGHT)
            if any(self.solid_at(p) for p in pts):
                return True
            if prev is not None and any(self._segment_hits_triangles(p0, p1) for p0, p1 in zip(prev, pts)):
                return True
            prev = pts
        return False

    def floor_below(self, p: np.ndarray, up: float = 32.0, down: float = 128.0) -> float | None:
        top = p + np.array([0.0, 0.0, up])
        bottom = p - np.array([0.0, 0.0, down])
        best = None
        if len(self.tri0):
            candidates: set[int] = set(self._big_tris)
            for c in _cells(np.minimum(top, bottom), np.maximum(top, bottom)):
                candidates.update(self._tri_cells.get(c, ()))
            for t in candidates:
                a, b, c = self.tri0[t], self.tri1[t], self.tri2[t]
                v0, v1 = b - a, c - a
                den = v0[0] * v1[1] - v1[0] * v0[1]
                if abs(den) < 1e-9:
                    continue
                px, py = p[0] - a[0], p[1] - a[1]
                u = (px * v1[1] - v1[0] * py) / den
                w = (v0[0] * py - px * v0[1]) / den
                if u < -1e-6 or w < -1e-6 or u + w > 1 + 1e-6:
                    continue
                z = a[2] + u * v0[2] + w * v1[2]
                if bottom[2] <= z <= top[2] and (best is None or z > best):
                    best = float(z)
        z = top[2]
        while z >= bottom[2]:
            if (best is not None and z <= best):
                break
            if self.solid_at(np.array([p[0], p[1], z])):
                best = float(z)
                break
            z -= 2.0
        return best


import struct as _struct  # noqa: E402  (kept beside the layouts it serves)

_VEC3 = _struct.Struct("<3f")
_TRI = _struct.Struct("<3H")


def _entity_keys(entity_text: str) -> list[dict[str, str]]:
    return [dict(re.findall(r'"([^"]*)"\s+"([^"]*)"', block.group(1)))
            for block in re.finditer(r"\{([^{}]*)\}", entity_text or "")]


def _origin(keys: dict[str, str]) -> np.ndarray | None:
    try:
        return np.array([float(v) for v in keys["origin"].split()], dtype="f8")
    except (KeyError, ValueError):
        return None


def entity_origins(entity_text: str, predicate) -> list[tuple[str, np.ndarray]]:
    out = []
    for keys in _entity_keys(entity_text):
        classname = keys.get("classname", "")
        if "origin" in keys and predicate(classname):
            origin = _origin(keys)
            if origin is not None and len(origin) == 3:
                out.append((classname, origin))
    return out


#: Zombies maps put players at script structs rather than spawn classnames. Measured
#: on Black Ops' zombie_coast (4 initial, 13+ respawn points, one info_player_start)
#: and zombietron (`initial_spawn_points` plus per-area `*_spawnpoint` structs).
ZOMBIES_PLAYER_SPAWN_TARGETNAMES = frozenset({"initial_spawn_points", "player_respawn_point"})


def player_spawn_origins(entity_text: str) -> list[tuple[str, np.ndarray]]:
    """
    Where players are put into the map.

    Multiplayer: every `mp_*spawn*` classname, exactly as before. Only a map with
    none of those is read as a zombies map: script structs named
    `initial_spawn_points`, `player_respawn_point` or `*_spawnpoint`, and
    `info_player_start`. Zombie AI spawners (`*_spawners*`, `actor_*`) are excluded
    on purpose -- zombies rise out of the ground, so their origins may sit inside
    collision in the source as well.
    """
    multiplayer = entity_origins(entity_text, lambda c: c.startswith("mp_") and "spawn" in c)
    if multiplayer:
        return multiplayer
    out = []
    for keys in _entity_keys(entity_text):
        classname = keys.get("classname", "")
        targetname = keys.get("targetname", "")
        is_struct_spawn = classname == "script_struct" and (
            targetname in ZOMBIES_PLAYER_SPAWN_TARGETNAMES or targetname.endswith("_spawnpoint")
        )
        if is_struct_spawn or classname == "info_player_start":
            origin = _origin(keys)
            if origin is not None and len(origin) == 3:
                out.append((f"{classname}:{targetname}" if targetname else classname, origin))
    return out


def compare(source: ClipOracle, port: ClipOracle, entity_text: str, *,
            pair_radius: float = 160.0, max_pairs: int = 2500) -> dict[str, Any]:
    """Run every check on both clipmaps and report where they disagree."""
    spawns = player_spawn_origins(entity_text)
    nodes = [o for _, o in entity_origins(entity_text, lambda c: c.startswith("node_"))]

    def body_in_solid(oracle: ClipOracle, origin: np.ndarray) -> bool:
        return any(oracle.solid_at(origin + np.array([0.0, 0.0, dz])) for dz in (1.0, 36.0, 70.0))

    spawn_rows = [(c, o, body_in_solid(source, o), body_in_solid(port, o)) for c, o in spawns]
    node_rows = [(o, source.hull_blocked(o, lift=2.0), port.hull_blocked(o, lift=2.0)) for o in nodes]

    pairs: list[tuple[int, int]] = []
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            d = nodes[j] - nodes[i]
            if abs(d[2]) <= 24.0 and 24.0 <= math.hypot(d[0], d[1]) <= pair_radius:
                pairs.append((i, j))
    pairs.sort(key=lambda ij: (ij[0], ij[1]))
    if len(pairs) > max_pairs:
        stride = len(pairs) / max_pairs
        pairs = [pairs[int(k * stride)] for k in range(max_pairs)]

    route = {"both_clear": 0, "both_blocked": 0, "port_only_blocked": 0, "port_only_clear": 0}
    barrier_samples: list[list[float]] = []
    missing_wall_samples: list[list[float]] = []
    for i, j in pairs:
        s = source.segment_blocked(nodes[i], nodes[j])
        p = port.segment_blocked(nodes[i], nodes[j])
        if s and p:
            route["both_blocked"] += 1
        elif not s and not p:
            route["both_clear"] += 1
        elif p:
            route["port_only_blocked"] += 1
            if len(barrier_samples) < 20:
                barrier_samples.append([*map(float, nodes[i]), *map(float, nodes[j])])
        else:
            route["port_only_clear"] += 1
            if len(missing_wall_samples) < 20:
                missing_wall_samples.append([*map(float, nodes[i]), *map(float, nodes[j])])

    floor = {"within_4": 0, "within_16": 0, "differs": 0, "source_only": 0, "port_only": 0, "neither": 0}
    floor_samples: list[list[float]] = []
    for o in nodes:
        fs, fp = source.floor_below(o + np.array([0.0, 0.0, 2.0])), port.floor_below(o + np.array([0.0, 0.0, 2.0]))
        if fs is None and fp is None:
            floor["neither"] += 1
        elif fs is None:
            floor["port_only"] += 1
        elif fp is None:
            floor["source_only"] += 1
            if len(floor_samples) < 20:
                floor_samples.append([*map(float, o), fs, -1.0])
        elif abs(fs - fp) <= 4.0:
            floor["within_4"] += 1
        elif abs(fs - fp) <= 16.0:
            floor["within_16"] += 1
        else:
            floor["differs"] += 1
            if len(floor_samples) < 20:
                floor_samples.append([*map(float, o), fs, fp])

    return {
        "source": {"label": source.label, "brush_mode": source.mode, "world_brushes": int(len(source.world)),
                   "triangles": int(len(source.tri0))},
        "port": {"label": port.label, "brush_mode": port.mode, "world_brushes": int(len(port.world)),
                 "triangles": int(len(port.tri0))},
        "spawns": {
            "total": len(spawn_rows),
            "source_body_in_solid": sum(1 for r in spawn_rows if r[2]),
            "port_body_in_solid": sum(1 for r in spawn_rows if r[3]),
            "port_only": [[r[0], *map(float, r[1])] for r in spawn_rows if r[3] and not r[2]][:20],
        },
        "path_nodes": {
            "total": len(node_rows),
            "source_hull_blocked": sum(1 for r in node_rows if r[1]),
            "port_hull_blocked": sum(1 for r in node_rows if r[2]),
            "port_only_blocked": sum(1 for r in node_rows if r[2] and not r[1]),
        },
        "routes": {"pairs": len(pairs), **route,
                   "barrier_samples": barrier_samples, "missing_wall_samples": missing_wall_samples},
        "floors": {**floor, "samples": floor_samples},
        "limits": [
            "hull sampled at points (5 columns x 3 heights), lifted 18 units on paths for steps",
            f"world brushes, triangle soup{' and placed prop collision surfaces' if source.static_triangles or port.static_triangles else ''}; "
            "props block routes and hold floors but are not seen by the point-in-solid checks; "
            "brush entity collision not queried",
            "straight lines between path nodes within 160 units and 24 units of height",
        ],
    }
