"""A Black Ops map's zombies become Black Ops II zombie types, and its spawn points Black Ops II's."""

from types import SimpleNamespace

from codport.bo2.zombies_ai import (
    client_character,
    location_aitypes,
    restructure_spawns,
    server_aitype,
    zombie_types,
    zone_groups,
)
from codport.codir.common import Transform, Vec3
from codport.codir.entity import CodirEntity, EntityRole

AITYPE = """main()
{
\tself.animTree = "";
\tself.type = "zombie";
\tself.health = 175;
\tcharacter\\c_zom_soldier::main();
}
"""

CLIENT_CHARACTER = """register_gibs()
{
\tif ( self.model == "c_zom_soldier_body" )
\t{
\t\tgib_spawn.gibSpawn1 = "c_zom_soldier_g_rarmspawn";
\t\tgib_spawn.gibSpawnTag1 = "J_Elbow_RI";
\t}
}
"""


def _package(**scripts):
    return SimpleNamespace(scripts={k: SimpleNamespace(source=v) for k, v in scripts.items()})


def test_zombie_types_keep_the_map_character_health_and_gibs():
    package = _package(**{
        "aitype/zombie_x_soldier.gsc": AITYPE,
        "character/c_zom_soldier.gsc": "main() {}",
        "character/clientscripts/c_zom_soldier.csc": CLIENT_CHARACTER,
        "aitype/zombie_x_boss.gsc": 'main() { self.type = "zombie"; character\\c_boss::main(); }',
    })
    types, problems = zombie_types(package, ["zombie_x_soldier", "zombie_x_boss", "zombie_x_missing"])
    assert [(t.aitype, t.character, t.health, t.body) for t in types] == [
        ("zombie_x_soldier", "c_zom_soldier", 175, "c_zom_soldier_body")]
    assert types[0].gibs == [("gibSpawn1", "c_zom_soldier_g_rarmspawn"), ("gibSpawnTag1", "J_Elbow_RI")]
    assert set(problems) == {"zombie_x_boss", "zombie_x_missing"}

    server = server_aitype(types[0], "\n    dummy_anim_ref = %ai_zombie_walk_v1;")
    assert 'self.animtree = "zm_nuked_basic.atr";' in server and "self.health = 175;" in server
    assert "character\\c_zom_soldier::main();" in server and "%ai_zombie_walk_v1" in server
    client = client_character(types[0])
    assert 'level._gibbing_actor_models["c_zom_soldier_body"] = gib_spawn;' in client
    assert 'gib_spawn.gibspawntag1 = "J_Elbow_RI";' in client


WAW_CLIENT_CHARACTER = """matches_me()
{
\tmodel = self.model;
\tmodels = xmodelalias\\c_ger_honorguard_zomb_bodyalias::main();
\tfor(i = 0; i < models.size; i ++)
\t{
\t\tif(model == models[i])
\t\t\treturn(true);
\t}
\treturn(false);
}

register_gibs()
{
\tgib_spawn = spawnstruct();
\tgib_spawn.matches_me = ::matches_me;
\tgib_spawn.gibSpawn1 = "char_ger_honorgd_body1_g_rarmspawn";
\tgib_spawn.gibSpawnTag1 = "J_Elbow_RI";
\tlevel._gibbing_actor_models[level._gibbing_actor_models.size] = gib_spawn;
}
"""


def test_world_at_war_characters_match_bodies_by_alias():
    # zombie_cod5_prototype: without this the type was skipped and the Black Ops client character,
    # which has no main(), shipped -- `Unresolved external : "main" with 0 parameters`.
    package = _package(**{
        "aitype/zombie_ger_zombie.gsc": AITYPE.replace("c_zom_soldier", "c_ger_honorguard_zt"),
        "character/c_ger_honorguard_zt.gsc": "main() {}",
        "character/clientscripts/c_ger_honorguard_zt.csc": WAW_CLIENT_CHARACTER,
        "xmodelalias/c_ger_honorguard_zomb_bodyalias.gsc":
            'main()\n{\n\ta[0] = "c_ger_honorguard_body1";\n\ta[1] = "c_ger_honorguard_body2";\n'
            '\ta[2] = "c_ger_honorguard_body2";\n\treturn a;\n}\n',
    })
    types, problems = zombie_types(package, ["zombie_ger_zombie"])
    assert problems == {}
    assert types[0].bodies == ["c_ger_honorguard_body1", "c_ger_honorguard_body2"]
    client = client_character(types[0])
    assert "\nmain()\n" in client and "\nprecache()\n" in client
    assert "level._gibbing_actor_models[self.model];" in client
    for body in types[0].bodies:
        assert f'level._gibbing_actor_models["{body}"] = gib_spawn;' in client


def _e(classname, targetname="", role=EntityRole.UNKNOWN, origin=(0, 0, 0), **keys):
    keys = dict(keys, classname=classname)
    if targetname:
        keys["targetname"] = targetname
    return CodirEntity(classname=classname, role=role, keys=keys,
                       transform=Transform(origin=Vec3(*origin), angles=Vec3()))


def _copy(group, kind, aitype="zombie_x_soldier", origin=(0, 0, 0)):
    keys = {"script_noteworthy": "zombie_spawner", "codport_source_classname": f"actor_{aitype}"}
    if kind:
        keys["script_string"] = kind
    return _e("script_struct", group, EntityRole.ENEMY_SPAWNER, origin, **keys)


def test_spawn_points_become_black_ops_ii_locations_with_actor_spawners():
    ents = [
        _e("info_volume", "start_zone", EntityRole.INFO_VOLUME, target="start_zone_spawners",
           script_noteworthy="player_volume"),
        _e("info_volume", "beach_zone", EntityRole.INFO_VOLUME, target="beach_zone_spawners",
           script_noteworthy="player_volume"),
        _copy("start_zone_spawners", "", origin=(100, 0, 0)),
        _copy("beach_zone_spawners", "riser", aitype="zombie_x_scuba"),
        _copy("beach_zone_spawners", "faller"),
        _e("script_struct", "beach_zone_spawners_rise", script_noteworthy="find_flesh", script_string="in_snow"),
        _e("script_struct", "beach_zone_spawners_rise", script_noteworthy="riser_door", script_string="in_water"),
        _e("script_struct", "beach_zone_spawners_fall", script_noteworthy="find_flesh",
           script_string="ai_zombie_jump_down_127", script_parameters="x"),
        _e("script_struct", "elsewhere_spawners_rise", script_noteworthy="find_flesh"),
    ]
    groups = zone_groups(ents)
    assert groups == {"start_zone_spawners", "beach_zone_spawners"}
    assert location_aitypes(ents, groups) == {"zombie_x_soldier", "zombie_x_scuba"}

    result = restructure_spawns(ents, ["zombie_x_scuba", "zombie_x_soldier"])
    assert (result.removed_copies, result.risers, result.fallers, result.in_place, result.spawners) == (2, 2, 1, 1, 2)
    locs = [(e.targetname, e.keys.get("script_noteworthy"), e.keys.get("script_string"))
            for e in result.entities if e.targetname == "beach_zone_spawners"]
    assert locs == [("beach_zone_spawners", "riser_location", "find_flesh"),
                    ("beach_zone_spawners", "riser_location", None),
                    ("beach_zone_spawners", "faller_location", "find_flesh")]
    assert any(e.targetname == "elsewhere_spawners_rise" for e in result.entities)  # no zone: untouched
    spawners = [e for e in result.entities if e.classname.startswith("actor_")]
    assert [e.classname for e in spawners] == ["actor_zombie_x_scuba", "actor_zombie_x_soldier"]
    assert spawners[0].keys["script_noteworthy"] == "zombie_spawner" and spawners[0].keys["count"] == "9999"
    assert spawners[0].transform.origin.x == 132  # beside the start zone's location

    again = restructure_spawns(result.entities, ["zombie_x_scuba", "zombie_x_soldier"])
    assert sum(e.classname.startswith("actor_") for e in again.entities) == 2
