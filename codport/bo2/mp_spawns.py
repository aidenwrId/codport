"""
Multiplayer spawns for a map that never had any: a campaign level (Black Ops II's la_2 has one
info_player_start) or a zombies map taken to multiplayer.

The map's AI path nodes are the evidence of where people can stand: every one is on walkable ground the
designers expected someone to fight over. The planner

1. finds the densest fighting area (the node with the most nodes within `radius`), so a level that runs for
   kilometres becomes one arena rather than spawns spread down a freeway;
2. spreads `count` free-for-all / team deathmatch spawns across it by farthest-point sampling (no two closer
   than `spacing`), each facing the middle of the arena;
3. takes the two ends of the arena farthest apart as the team starts (attacker / defender, `starts` each).

The compiler turns "all" into mp_tdm_spawn / mp_dm_spawn / mp_dom_spawn and attacker / defender into every
mode's start spawns (MapEntsLinker.cpp), so these cover team deathmatch, free-for-all, domination and the
start of every other mode.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

#: A map with fewer spawns than this gets planned ones added.
MP_MIN_SPAWNS = 8


@dataclass(frozen=True)
class PlannedSpawn:
    origin: tuple[float, float, float]
    yaw: float
    team: str               # "all", "attacker" or "defender"


def _dedupe(points: np.ndarray, spacing: float) -> np.ndarray:
    kept: list[np.ndarray] = []
    for p in points:
        if all(np.linalg.norm(p - q) >= spacing for q in kept[-256:]):
            kept.append(p)
    return np.array(kept) if kept else points[:0]


def _yaw_towards(src: np.ndarray, dst: np.ndarray) -> float:
    return math.degrees(math.atan2(float(dst[1] - src[1]), float(dst[0] - src[0])))


def plan_mp_spawns(points, count: int = 24, starts: int = 6, radius: float = 3072.0,
                   spacing: float = 160.0) -> list[PlannedSpawn]:
    """Spawns planned over `points` (x, y, z node origins). Empty when there are none."""
    pts = np.asarray([tuple(p) for p in points], dtype=np.float64).reshape(-1, 3)
    if len(pts) == 0:
        return []
    if len(pts) > 4000:                          # keep the pairwise pass small; the shape survives
        pts = pts[np.linspace(0, len(pts) - 1, 4000).astype(int)]
    flat = pts[:, :2]
    d2 = ((flat[:, None, :] - flat[None, :, :]) ** 2).sum(-1)
    density = (d2 <= radius * radius).sum(1)
    centre = pts[int(np.argmax(density))]
    region = pts[((flat - centre[:2]) ** 2).sum(1) <= radius * radius]
    region = _dedupe(region, spacing)
    if len(region) == 0:
        return []
    middle = region.mean(0)

    # Free-for-all / team deathmatch: farthest-point sampling from the arena's edge.
    chosen = [int(np.argmax(((region - middle) ** 2).sum(1)))]
    dist = ((region - region[chosen[0]]) ** 2).sum(1)
    while len(chosen) < min(count, len(region)):
        nxt = int(np.argmax(dist))
        if dist[nxt] <= 0:
            break
        chosen.append(nxt)
        dist = np.minimum(dist, ((region - region[nxt]) ** 2).sum(1))
    out = [PlannedSpawn(tuple(float(v) for v in region[i]), _yaw_towards(region[i], middle), "all") for i in chosen]

    # Team starts: the two ends of the arena farthest apart, the nearest points around each.
    end_a = region[int(np.argmax(((region - middle) ** 2).sum(1)))]
    end_b = region[int(np.argmax(((region - end_a) ** 2).sum(1)))]
    if np.linalg.norm(end_a - end_b) >= spacing * 2:
        for team, end in (("attacker", end_a), ("defender", end_b)):
            order = np.argsort(((region - end) ** 2).sum(1))[:starts]
            out += [PlannedSpawn(tuple(float(v) for v in region[i]), _yaw_towards(region[i], middle), team)
                    for i in order]
    return out
