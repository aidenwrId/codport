"""Multiplayer spawns planned over a campaign level's AI path nodes (codport/bo2/mp_spawns.py)."""

from __future__ import annotations

import itertools
import math

import numpy as np

from codport.bo2.mp_spawns import plan_mp_spawns


def _level():
    """A long level: a dense 3,000-unit square of fighting, and a sparse road running 40,000 units away."""
    rng = np.random.default_rng(3)
    arena = [(x, y, 0.0) for x, y in rng.uniform(0, 3000, (400, 2))]
    road = [(3000 + i * 400.0, 1500.0, 0.0) for i in range(100)]
    return arena, road


def test_spawns_gather_in_the_densest_area():
    arena, road = _level()
    spawns = plan_mp_spawns(arena + road)
    xs = [s.origin[0] for s in spawns]
    assert max(xs) < 3000 + 3072 and min(xs) >= 0          # not strung down the road


def test_spawns_are_spread_and_face_the_middle():
    arena, _ = _level()
    spawns = [s for s in plan_mp_spawns(arena) if s.team == "all"]
    assert len(spawns) == 24
    assert min(math.dist(a.origin, b.origin) for a, b in itertools.combinations(spawns, 2)) >= 160
    middle = np.mean([p for p in arena], 0)
    for s in spawns:
        facing = (math.cos(math.radians(s.yaw)), math.sin(math.radians(s.yaw)))
        towards = middle[:2] - np.array(s.origin[:2])
        assert np.dot(facing, towards) > 0


def test_team_starts_sit_at_opposite_ends():
    arena, _ = _level()
    spawns = plan_mp_spawns(arena)
    attackers = np.array([s.origin for s in spawns if s.team == "attacker"])
    defenders = np.array([s.origin for s in spawns if s.team == "defender"])
    assert len(attackers) == len(defenders) == 6
    assert np.linalg.norm(attackers.mean(0) - defenders.mean(0)) > 2000


def test_nothing_to_stand_on_plans_nothing():
    assert plan_mp_spawns([]) == []


def test_a_campaign_level_gets_the_standard_multiplayer_scripts():
    """Stubs with an empty main() skipped _load::main; a stock map's shape is written instead (mp_raid)."""
    from types import SimpleNamespace

    from codport.bo2.native_world import _mp_main_script

    with_minimap = SimpleNamespace(entries=[SimpleNamespace(name="compass_map_la_2")])
    server = _mp_main_script("maps/mp/la_2.gsc", "la_2", with_minimap)
    assert r"maps\mp\_load::main();" in server and r"maps\mp\la_2_fx::main();" in server
    assert 'setupminimap( "compass_map_la_2" )' in server
    assert "setupminimap" not in _mp_main_script("maps/mp/la_2.gsc", "la_2", SimpleNamespace(entries=[]))
    client = _mp_main_script("clientscripts/mp/la_2.csc", "la_2", with_minimap)
    assert client.rstrip().endswith("waitforclient( 0 );\n}") and r"clientscripts\mp\_load::main();" in client
    assert _mp_main_script("maps/mp/la_2_fx.gsc", "la_2", with_minimap) is None


def test_black_ops_ii_campaign_levels_are_detected_by_name(tmp_path):
    """la_2 read as "unknown", which hid that it needs the campaign-to-multiplayer handling."""
    from codport.detect.detector import Detector

    header = b"TAff0100" + (147).to_bytes(4, "little") + b"PHEEBs71" + bytes(64)
    for name, expected in (("la_2", "campaign"), ("pakistan_3", "campaign"), ("mp_raid", "multiplayer"),
                           ("zm_transit", "zombies")):
        folder = tmp_path / name
        folder.mkdir()
        (folder / f"{name}.ff").write_bytes(header)
        result = Detector().detect(folder)
        assert result.map_name == name and result.map_type == expected, (name, result.map_type)
