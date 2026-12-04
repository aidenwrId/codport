"""
Zombies zones and spawners.

A ported zombies map used to load, be walkable, and never spawn a single
zombie -- the world compiler accepts zone and spawner nodes but codport emitted
neither, and nothing in the build failed.

The mapping is read off Black Ops' own entities rather than invented. From
zombie_coast:

    info_volume  script_noteworthy "player_volume"
                 targetname        "lighthouse1_zone"
                 target            "lighthouse1_zone_spawners"
                 model             "*1"

    actor_zombie_coast_zombie_soldier
                 script_noteworthy "zombie_spawner"
                 targetname        "lighthouse2_zone_spawners"

`targetname` on the volume is the zone, `target` names the spawner group, and
the spawners carry that same group as their own `targetname`.
"""

from __future__ import annotations

import pytest

from codport.bo2.native_world import WorldGltfBuilder
from codport.codir.common import Vec3
from codport.codir.entity import CodirEntity, EntityRole


def volume(name, target, model="*1", origin=(0.0, 0.0, 0.0)):
    e = CodirEntity(classname="info_volume", role=EntityRole.INFO_VOLUME)
    e.transform.origin = Vec3(*origin)
    e.keys = {
        "classname": "info_volume",
        "script_noteworthy": "player_volume",
        "targetname": name,
        "target": target,
        "model": model,
    }
    return e


def spawner(group, origin=(0.0, 0.0, 0.0)):
    e = CodirEntity(classname="actor_zombie_coast_zombie_soldier",
                    role=EntityRole.ENEMY_SPAWNER)
    e.transform.origin = Vec3(*origin)
    e.keys = {
        "classname": "actor_zombie_coast_zombie_soldier",
        "script_noteworthy": "zombie_spawner",
        "targetname": group,
    }
    return e


def player_start(origin=(0.0, 0.0, 0.0)):
    e = CodirEntity(classname="info_player_start", role=EntityRole.PLAYER_SPAWN)
    e.transform.origin = Vec3(*origin)
    e.keys = {"classname": "info_player_start"}
    return e


@pytest.fixture
def builder():
    b = WorldGltfBuilder("zombie_coast", "wc/default")
    # Brush model 0 unused, 1 and 2 are zone volumes, local to the entity origin.
    b.brush_model_bounds = [
        (Vec3(-8, -8, -8), Vec3(8, 8, 8)),
        (Vec3(-100, -100, -50), Vec3(100, 100, 50)),
        (Vec3(-100, -100, -50), Vec3(100, 100, 50)),
    ]
    return b


class TestZones:
    def test_a_player_volume_becomes_a_zone(self, builder):
        assert builder.add_zombie_zones([volume("start_zone", "start_zone_spawners")]) == 1
        extras = builder.zombie_zones[0]["extras"]
        assert extras["zone"] == "start_zone"
        assert extras["spawner_group"] == "start_zone_spawners"
        assert extras["spawnpoint_group"] == "start_zone_spawnpoints"

    def test_a_zone_node_carries_no_classname(self, builder):
        # The compiler tests for `classname` before `zone`, so a zone that kept
        # one would be routed to the generic entity path and never become a zone.
        builder.add_zombie_zones([volume("start_zone", "start_zone_spawners")])
        assert "classname" not in builder.zombie_zones[0]["extras"]

    def test_a_zone_is_also_a_brush_entity_so_it_gets_a_volume(self, builder):
        builder.add_zombie_zones([volume("start_zone", "start_zone_spawners")])
        assert len(builder.brush_entities) == 1
        assert builder.brush_entities[0]["mins"] is not None

    def test_a_volume_that_is_not_a_player_volume_is_ignored(self, builder):
        v = volume("something", "else")
        v.keys["script_noteworthy"] = "exclusion_volume"
        assert builder.add_zombie_zones([v]) == 0

    def test_a_volume_with_no_target_is_ignored(self, builder):
        v = volume("orphan_zone", "")
        assert builder.add_zombie_zones([v]) == 0

    def test_a_volume_naming_no_brush_model_is_ignored(self, builder):
        # Without a volume there is nothing to test containment against.
        v = volume("start_zone", "start_zone_spawners", model="")
        assert builder.add_zombie_zones([v]) == 0

    def test_a_model_key_without_the_asterisk_is_not_a_brush_reference(self, builder):
        # Brush models are named "*1"; a bare "1" is some other kind of key and
        # must not be read as brush model 1.
        v = volume("start_zone", "start_zone_spawners", model="1")
        assert builder.add_zombie_zones([v]) == 0


class TestSpawners:
    def test_a_spawner_carries_its_group(self, builder):
        assert builder.add_zombie_spawners([spawner("start_zone_spawners")]) == 1
        node = builder.nodes[-1]
        assert node["extras"] == {"spawner": "start_zone_spawners"}

    def test_a_spawner_with_no_targetname_is_ignored(self, builder):
        assert builder.add_zombie_spawners([spawner("")]) == 0

    def test_spawners_group_by_targetname(self, builder):
        builder.add_zombie_spawners([
            spawner("start_zone_spawners"),
            spawner("start_zone_spawners"),
            spawner("lighthouse2_zone_spawners"),
        ])
        groups = [n["extras"]["spawner"] for n in builder.nodes if "spawner" in n["extras"]]
        assert groups.count("start_zone_spawners") == 2
        assert groups.count("lighthouse2_zone_spawners") == 1


class TestSpawnGrouping:
    def test_multiplayer_spawns_use_a_team_not_a_group(self, builder):
        # The compiler rejects any team but attacker/defender/all in multiplayer.
        builder.add_spawns([player_start()], "mp")
        assert builder.nodes[-1]["extras"]["spawnpoint"] == "all"

    def test_a_zombies_spawn_joins_the_zone_containing_it(self, builder):
        builder.add_zombie_zones([
            volume("start_zone", "start_zone_spawners", model="*1", origin=(0, 0, 0)),
            volume("far_zone", "far_zone_spawners", model="*2", origin=(1000, 0, 0)),
        ])
        builder.add_spawns([player_start((990.0, 0.0, 0.0))], "zm")
        assert builder.nodes[-1]["extras"]["spawnpoint"] == "far_zone_spawnpoints"

    def test_a_zombies_spawn_outside_every_zone_still_gets_a_group(self, builder):
        # A spawn whose group no zone claims would leave players unable to spawn.
        builder.add_zombie_zones([volume("start_zone", "start_zone_spawners")])
        builder.add_spawns([player_start((99999.0, 0.0, 0.0))], "zm")
        assert builder.nodes[-1]["extras"]["spawnpoint"] == "start_zone_spawnpoints"

    def test_a_zombies_map_with_no_zones_falls_back_to_all(self, builder):
        builder.add_spawns([player_start()], "zm")
        assert builder.nodes[-1]["extras"]["spawnpoint"] == "all"
