"""
Ported props block AI, except where Black Ops' own zombie routes cross them.

A Black Ops prop stops bullets only (ModelConverter._bullet_only): Black Ops never moved players or
AI against static models, and its zombies stayed on their path network. Black Ops II's zombies
leave it -- George chases a player directly, is pushed, or is carried by an animation -- and walked
through rocks, railings and banisters (zombie_coast v172-v174: pulled back out by script only after
entering them).

Black Ops II's actors move against `0x2820011` (actor.cpp, Actor_Physics), which holds
CONTENTS_MONSTERCLIP (0x20000); players move against `0x3818813` (bg_pmove), which does not. But
an actor's movement trace never tests static models (actor_physics.cpp hands G_TraceCapsule a
context with `staticmodels = 0`): a MONSTERCLIP prop surface stopped nothing (v168: 2,248 props
carried it and George still walked in). Actors do collide with brushes. So each AI-solid prop
collision surface becomes an axis-aligned DETAIL|MONSTERCLIP brush around it (`ai_clip_boxes`),
which only AI moves against: players and bullets are unchanged.

The one risk is a prop the source's routes run through, where a zombie would now stop. Those are
measured: every path link, swept at three heights through a zombie's body, against every placed
prop surface. A model any of whose placements a route crosses stays AI-passable. On zombie_coast
22 of 2,870 placements (72 of 12,308 links) are crossed.
"""

from __future__ import annotations

from typing import Any

import numpy as np

#: CONTENTS_MONSTERCLIP: in Black Ops II's actor movement mask, not in the player's.
AI_CLIP = 0x20000
#: DETAIL|MONSTERCLIP: Black Ops' own monster clip brushes (82 of them on zombie_coast).
AI_CLIP_BRUSH = 0x8020000
#: A box thinner than this on any axis is padded to it (a brush needs volume; a flat railing plank
#: is still a wall to a body).
MIN_BOX = 4.0
#: A prop surface lower than this gets no AI box: it is debris, a plank, a slab or a curb, not a wall. Black Ops'
#: AI never collided with props at all, and walking over these is what its paths do; boxed, zombies and George
#: stood stuck on them -- the beach under the shipfront risers on a 7-unit slab, George on 4-unit floor debris in
#: the generator room and on 40-unit slabs by the ship (v188 watchdog log, 32 rescues in one game).
MIN_WALL_HEIGHT = 48.0
#: How much wider than a zombie George is, each side: a box this close to a zombie route stops him.
BOSS_CLEARANCE = 16.0
#: Heights above a path link swept for a zombie's body (its capsule is 72 tall).
ROUTE_HEIGHTS = (20.0, 40.0, 60.0)


def _segment_hits(a: np.ndarray, b: np.ndarray, tris: np.ndarray) -> bool:
    """Whether segment a->b crosses any triangle (Moller-Trumbore, vectorised)."""
    d = b - a
    v0 = tris[:, 0]
    e1 = tris[:, 1] - v0
    e2 = tris[:, 2] - v0
    p = np.cross(d, e2)
    det = np.einsum("ij,ij->i", e1, p)
    ok = np.abs(det) > 1e-9
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    t = a - v0
    u = np.einsum("ij,ij->i", t, p) * inv
    q = np.cross(t, e1)
    v = (q @ d) * inv
    s = np.einsum("ij,ij->i", e2, q) * inv
    return bool((ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (s >= 0) & (s <= 1)).any())


def placed_prop_surfaces(package: Any, mask: int) -> list[tuple[str, np.ndarray]]:
    """(model name, world-space triangles) of every prop placement with surfaces matching `mask`."""
    from codport.formats.worldpkg import CLIP_SMODEL
    from codport.validate.collision_oracle import collsurf_vertices

    reader = getattr(package, "read_static_model_collision", None)
    blob = getattr(package, "clip_static_models", None)
    if reader is None or blob is None or not blob.present:
        return []
    entries = reader()
    placed: list[tuple[str, np.ndarray]] = []
    for record in blob.records(CLIP_SMODEL):
        entry = entries.get(int(record[0]))
        if not entry:
            continue
        parts = [
            collsurf_vertices(surf.get("tris") or [])
            for surf in entry.get("collSurfs") or []
            if int(surf.get("contents", 0)) & mask
        ]
        parts = [part for part in parts if len(part)]
        if not parts:
            continue
        origin = np.array(record[1:4], dtype="f8")
        axis = np.array(record[4:13], dtype="f8").reshape(3, 3)
        try:
            to_world = np.linalg.inv(axis.T)
        except np.linalg.LinAlgError:
            continue
        placed.append((str(entry.get("name") or ""), origin + np.concatenate(parts) @ to_world.T))
    return placed


def route_links(package: Any) -> list[tuple[np.ndarray, np.ndarray]]:
    """Each undirected path link of the package's path graph, as its two node origins."""
    from codport.bo2.pathdata import collect_path_data

    data = collect_path_data(package)
    links = []
    for i, node in enumerate(data.nodes):
        for k in range(node.first_link, node.first_link + node.link_count):
            j = data.links[k].node_num
            if j > i:
                links.append((np.array(node.origin, dtype="f8"), np.array(data.nodes[j].origin, dtype="f8")))
    return links


def crossed_placements(package: Any, mask: int,
                       links: list[tuple[np.ndarray, np.ndarray]] | None = None) -> tuple[set[str], int, int, int]:
    """
    Models with a placement a route crosses; and the counts of crossed placements, crossed links,
    and links checked. The routes are the package's own unless given (a port read back from its
    fastfile may carry the graph only in the source).
    """
    placed = placed_prop_surfaces(package, mask)
    if links is None:
        links = route_links(package)
    bounds = [(t.reshape(-1, 3).min(0), t.reshape(-1, 3).max(0)) for _, t in placed]
    crossed: set[int] = set()
    crossed_links = 0
    for a, b in links:
        lo = np.minimum(a, b) - 16.0
        hi = np.maximum(a, b) + max(ROUTE_HEIGHTS) + 16.0
        hit = False
        for index, (mn, mx) in enumerate(bounds):
            if (mx < lo).any() or (mn > hi).any():
                continue
            tris = placed[index][1]
            if any(_segment_hits(a + (0, 0, h), b + (0, 0, h), tris) for h in ROUTE_HEIGHTS):
                crossed.add(index)
                hit = True
        crossed_links += hit
    return {placed[i][0] for i in crossed}, len(crossed), crossed_links, len(links)


def route_crossed_models(package: Any) -> set[str]:
    """Models that must stay passable to AI: some placement of theirs lies across a source route."""
    # The source's prop surfaces: any contents, since Black Ops' props are solid to bullets.
    return crossed_placements(package, 0xFFFFFFFF)[0]



def _box_crosses(mins: np.ndarray, maxs: np.ndarray, a: np.ndarray, b: np.ndarray) -> bool:
    """Whether segment a->b passes through the box (slab test)."""
    d = b - a
    t0, t1 = 0.0, 1.0
    for axis in range(3):
        if abs(d[axis]) < 1e-9:
            if a[axis] < mins[axis] or a[axis] > maxs[axis]:
                return False
            continue
        lo = (mins[axis] - a[axis]) / d[axis]
        hi = (maxs[axis] - a[axis]) / d[axis]
        if lo > hi:
            lo, hi = hi, lo
        t0, t1 = max(t0, lo), min(t1, hi)
        if t0 > t1:
            return False
    return True


def boxes_crossed(mins: np.ndarray, maxs: np.ndarray, starts: np.ndarray, ends: np.ndarray) -> bool:
    """Whether any of the segments starts[i]->ends[i] passes through the box (vectorised slab test)."""
    if not len(starts):
        return False
    d = ends - starts
    with np.errstate(divide="ignore", invalid="ignore"):
        lo = (mins - starts) / d
        hi = (maxs - starts) / d
    flat = np.abs(d) < 1e-9
    inside = (starts >= mins) & (starts <= maxs)
    lo = np.where(flat, np.where(inside, -np.inf, np.inf), lo)
    # Parallel to an axis and outside its slab: an empty interval on that axis (both ends +inf), never a hit.
    hi = np.where(flat, np.inf, hi)
    t0 = np.maximum(np.minimum(lo, hi).max(1), 0.0)
    t1 = np.minimum(np.maximum(lo, hi).min(1), 1.0)
    return bool((t0 <= t1).any())


def lifted_segments(links: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    """Every link at every swept height, as start and end arrays."""
    if not links:
        return np.zeros((0, 3)), np.zeros((0, 3))
    a = np.array([l[0] for l in links])
    b = np.array([l[1] for l in links])
    starts = np.concatenate([a + (0, 0, h) for h in ROUTE_HEIGHTS])
    ends = np.concatenate([b + (0, 0, h) for h in ROUTE_HEIGHTS])
    return starts, ends


def ai_clip_boxes(package: Any) -> tuple[list[tuple[tuple[float, ...], tuple[float, ...]]], int]:
    """
    One AI-only box per collision surface of every prop placement, and how many boxes were left out
    because a source zombie route runs through them (a box is larger than its triangles, so routes are
    checked against the box itself).
    """
    from codport.formats.worldpkg import CLIP_SMODEL
    from codport.validate.collision_oracle import collsurf_vertices

    reader = getattr(package, "read_static_model_collision", None)
    blob = getattr(package, "clip_static_models", None)
    if reader is None or blob is None or not blob.present:
        return [], 0
    entries = reader()
    starts, ends = lifted_segments(route_links(package))
    seg_lo, seg_hi = np.minimum(starts, ends), np.maximum(starts, ends)
    boxes: list[tuple[tuple[float, ...], tuple[float, ...]]] = []
    skipped = 0
    for record in blob.records(CLIP_SMODEL):
        entry = entries.get(int(record[0]))
        if not entry:
            continue
        origin = np.array(record[1:4], dtype="f8")
        axis = np.array(record[4:13], dtype="f8").reshape(3, 3)
        try:
            to_world = np.linalg.inv(axis.T)
        except np.linalg.LinAlgError:
            continue
        for surf in entry.get("collSurfs") or []:
            local = collsurf_vertices(surf.get("tris") or [])
            if not len(local):
                continue
            world = (origin + local.reshape(-1, 3) @ to_world.T)
            kept, dropped = uncrossed_boxes(world.reshape(-1, 3, 3), starts, ends, seg_lo, seg_hi)
            boxes += kept
            skipped += dropped
    return boxes, skipped


#: How finely a crossed surface is split: halves along its longest side, at most this many times.
SPLIT_DEPTH = 8
#: Off since v181 (floating zombies); see uncrossed_boxes.
SPLIT_CROSSED = False


def _padded(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mins, maxs = points.min(0), points.max(0)
    pad = np.maximum(0.0, MIN_BOX - (maxs - mins)) / 2.0
    return mins - pad, maxs + pad


def uncrossed_boxes(tris: np.ndarray, starts: np.ndarray, ends: np.ndarray, seg_lo: np.ndarray,
                    seg_hi: np.ndarray, depth: int = 0) -> tuple[list[tuple[tuple[float, ...], tuple[float, ...]]], int]:
    """
    Boxes around a surface's triangles (T x 3 x 3) that no route crosses, and how many pieces were dropped.

    A surface whose box a route crosses is split in two along its longest side, its triangles by their
    centres, and each half tried again: only the pieces a route really runs through stay AI-passable. The
    whole surface was dropped before, and a large prop a single route grazed -- the tram by Juggernog, a
    barrier in spawn -- let zombies through all of it (master list: "Zombies have no collision ... near
    Juggernog", "... next to the M14 wallbuy").
    """
    if not len(tris):
        return [], 0
    if depth == 0:
        points = tris.reshape(-1, 3)
        if float(points[:, 2].max() - points[:, 2].min()) < MIN_WALL_HEIGHT:
            return [], 0
    mins, maxs = _padded(tris.reshape(-1, 3))
    # Tested George-wide: the routes are a zombie's, and a box a zombie passes by a hand's width stopped
    # George, half again as wide (v189 watchdog log: every remaining rescue was his, by tram seats, the
    # generator and the ship's posts). The box itself keeps its size.
    grow = np.array([BOSS_CLEARANCE, BOSS_CLEARANCE, 0.0])
    tmin, tmax = mins - grow, maxs + grow
    near = ~((seg_lo > tmax).any(1) | (seg_hi < tmin).any(1))
    if not boxes_crossed(tmin, tmax, starts[near], ends[near]):
        return [(tuple(float(v) for v in mins), tuple(float(v) for v in maxs))], 0
    # Split pieces are not kept: they sat beside the routes, and actors stand on AI-only brushes -- zombies and
    # George walked up onto them and floated over the gangways (v181). A crossed surface stays passable whole.
    if not SPLIT_CROSSED or depth >= SPLIT_DEPTH or len(tris) == 1:
        return [], 1
    centres = tris.mean(1)
    axis = int(np.argmax(centres.max(0) - centres.min(0)))
    order = np.argsort(centres[:, axis], kind="stable")
    half = len(order) // 2
    if half == 0:
        return [], 1
    kept, dropped = [], 0
    for part in (order[:half], order[half:]):
        k, d = uncrossed_boxes(tris[part], starts[near], ends[near], seg_lo[near], seg_hi[near], depth + 1)
        kept += k
        dropped += d
    return kept, dropped
