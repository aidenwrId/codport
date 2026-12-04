"""A Black Ops map's boxes and windows get the ZBarriers Black Ops II's zombie mode tears and opens."""

import math

from codport.bo2.zombies_entities import (
    BOARDS_AHEAD,
    MAGICBOX_ZBARRIER,
    WINDOW_ZBARRIER,
    add_zombies_entities,
)
from codport.codir.common import Transform, Vec3
from codport.codir.entity import CodirEntity


def _ent(classname, origin, angles=(0, 0, 0), **keys):
    return CodirEntity(classname=classname, keys=dict(keys, classname=classname),
                       transform=Transform(origin=Vec3(*origin), angles=Vec3(*angles)))


def _box(n, at, yaw, name, **extra):
    x, y, z = at
    return [
        _ent("trigger_use", (x, y, z + 18), targetname="treasure_chest_use", target=f"lid_{n}",
             script_noteworthy=name, zombie_cost="950", model=f"*{n}", **extra),
        _ent("script_model", (x + 5, y, z + 15), (0, yaw, 0), targetname=f"lid_{n}", target=f"spawn_{n}",
             model="zombie_treasure_box_lid"),
        _ent("script_origin", (x, y, z + 3), (0, yaw + 90, 0), targetname=f"spawn_{n}", target=f"base_{n}"),
        _ent("script_model", at, (0, yaw, 0), targetname=f"base_{n}", model="zombie_treasure_box"),
    ]


def test_each_chest_becomes_a_struct_and_a_named_zbarrier_where_its_box_stood():
    ents = _box(0, (100, 200, 30), 45, "start_chest", start_exclude="1")
    result = add_zombies_entities(ents, windows=False)
    assert result.chests == ["start_chest"] and result.removed == 3
    added = [e for e in result.entities if e.keys.get("codport_zombies")]
    struct = next(e for e in added if e.classname == "script_struct")
    barrier = next(e for e in added if e.classname == "zbarrier_zmcore_MagicBox")
    assert struct.keys["targetname"] == "treasure_chest_use" and struct.keys["script_noteworthy"] == "start_chest"
    assert struct.keys["start_exclude"] == "1" and struct.keys["zombie_cost"] == "950"
    assert barrier.keys["script_noteworthy"] == "start_chest_zbarrier"
    for e in (struct, barrier):
        assert (e.transform.origin.x, e.transform.origin.y, e.transform.origin.z) == (100, 200, 30)
        assert e.transform.angles.y == 45
    assert not any(e.model.startswith("zombie_treasure_box") for e in result.entities)
    assert MAGICBOX_ZBARRIER in result.zone["zbarrier"]


def test_the_box_needs_exactly_its_nine_animations():
    from codport.bo2.zombies_entities import MAGICBOX_ANIMS

    # `barrieranimtime` is a number; counting it as an animation made the donor "lack" the box
    assert len(MAGICBOX_ANIMS) == 9 and all(a.startswith("o_zombie_magic_box_") for a in MAGICBOX_ANIMS)


def test_a_broken_chain_falls_back_to_the_nearest_box_model():
    ents = _box(1, (0, 0, 0), 0, "beach_chest")
    ents[2].keys.pop("target")  # the weapon spawn no longer names the box
    result = add_zombies_entities(ents, windows=False)
    assert result.chests == ["beach_chest"]


def test_windows_follow_stock_geometry_and_rerunning_changes_nothing():
    window = _ent("script_struct", (500, 0, 60), targetname="pf1_auto1")
    plank = _ent("script_brushmodel", (500, 0, 40), targetname="pf1_auto1", model="*7")
    goal = _ent("script_struct", (452, 0, 20), (0, 0, 0), targetname="exterior_goal", target="pf1_auto1")
    result = add_zombies_entities([window, plank, goal], boxes=False)
    assert result.windows == ["pf1_auto1"]
    barrier = next(e for e in result.entities if e.classname == "zbarrier_zmcore_BasicWoodBarrier")
    b = barrier.transform.origin
    assert (round(b.x, 3), round(b.y, 3), round(b.z, 3)) == (500 - BOARDS_AHEAD, 0, 66)
    assert barrier.keys["targetname"] == "pf1_auto1" and barrier.keys["zbarriernumboards"] == "6"
    g = goal.transform.origin
    assert (round(g.x, 3), round(g.y, 3), round(g.z, 3)) == (457, 0, 62)
    assert goal.keys["codport_source_origin"] == "452 0 20"
    assert WINDOW_ZBARRIER in result.zone["zbarrier"]

    again = add_zombies_entities(result.entities, boxes=False)
    assert sum(e.classname == "zbarrier_zmcore_BasicWoodBarrier" for e in again.entities) == 1


def test_a_goal_that_does_not_face_its_window_is_turned_to_face_it():
    window = _ent("script_struct", (0, 100, 60), targetname="w")
    goal = _ent("script_struct", (0, 52, 20), (0, 0, 0), targetname="exterior_goal", target="w")
    result = add_zombies_entities([window, goal], boxes=False)
    barrier = next(e for e in result.entities if e.classname.startswith("zbarrier_"))
    assert math.isclose(barrier.transform.angles.y, 90.0)
    assert math.isclose(barrier.transform.origin.y, 100 - BOARDS_AHEAD)


def test_with_black_ops_planks_the_barrier_stands_on_the_ground_below_them():
    """
    zombie_coast v71: the ZBarrier stood on the planks' centre, 30 above the ground, and the zombies'
    attack spots and climb animations started there -- some stood behind the barriers for good.
    Stock: on the ground (4 above the goal), yaw only, the boards' tags across the window.
    """
    from codport.bo2.zombies_entities import BOARD_TAGS_MEAN, _axis

    goal = _ent("script_struct", (0, -48, 0), (0, 90, 0), targetname="exterior_goal", target="w1")
    window = _ent("script_struct", (0, 0, 0), (2, 90, -3), targetname="w1")
    planks = [
        _ent("script_brushmodel", (0, 0, 10 * i), targetname="w1", model=f"*{i + 1}", script_parameters="board",
             script_noteworthy=str(i + 1))
        for i in range(6)
    ]
    clip = _ent("script_brushmodel", (0, 0, 30), targetname="w1", model="*9", script_noteworthy="clip")
    bounds = [(Vec3(0, 0, 0), Vec3(0, 0, 0))] + [(Vec3(-40, -2, -3), Vec3(40, 2, 3))] * 6 + [(Vec3(0, 0, 0), Vec3(0, 0, 0))] * 3
    result = add_zombies_entities([goal, window, *planks, clip], boxes=False, brush_bounds=bounds)
    assert result.aligned == ["w1"]
    barrier = next(e for e in result.entities if e.classname == "zbarrier_zmcore_BasicWoodBarrier")
    a = barrier.transform.angles
    assert (a.x, a.z) == (0.0, 0.0) and abs(a.y - 90) < 1e-9
    forward, left, up = _axis(a)
    o = barrier.transform.origin
    tags = [(o.x, o.y)[i] + BOARD_TAGS_MEAN[0] * forward[i] + BOARD_TAGS_MEAN[1] * left[i] for i in range(2)]
    # Planks span z -3..53 at x 0, y 0: across, the tags' mean lands on (0, 0).
    assert all(abs(t) < 1e-6 for t in tags)
    assert abs(o.z - 4.0) < 1e-9
    g = goal.transform.origin
    assert abs(g.z - 0.0) < 1e-9 and abs((o.y - g.y) - 3.0) < 1e-9


def test_black_ops_chest_trigger_and_rubble_go_with_the_box():
    # zombie_coast v71: the bear pile stood in every box and the hint-less Black Ops trigger took the
    # use key from some angles (MISSING_ACTIVATE_TRIGGER_TEXT).
    ents = _box(0, (100, 200, 30), 45, "start_chest") + [
        _ent("script_model", (104, 200, 30), model="zombie_coast_bearpile", script_noteworthy="start_chest_rubble"),
        _ent("script_model", (900, 200, 30), model="zombie_coast_bearpile", script_noteworthy="other_chest_rubble"),
    ]
    result = add_zombies_entities(ents, windows=False)
    left = [(e.classname, e.keys.get("script_noteworthy")) for e in result.entities if not e.keys.get("codport_zombies")]
    assert ("trigger_use", "start_chest") not in left and ("script_model", "start_chest_rubble") not in left
    assert ("script_model", "other_chest_rubble") in left


def test_the_audit_blocks_a_barrier_standing_in_the_window():
    from codport.validate.output_audit import check_barrier_ground

    source = '{\n"targetname" "exterior_goal"\n"target" "w1"\n"origin" "0 -48 100"\n}\n'
    high = '{\n"classname" "zbarrier_zmcore_BasicWoodBarrier"\n"targetname" "w1"\n"origin" "0 -3 130"\n}\n'
    low = '{\n"classname" "zbarrier_zmcore_BasicWoodBarrier"\n"targetname" "w1"\n"origin" "0 -30 104"\n}\n'
    assert check_barrier_ground(high, source)["off_ground"] == {"w1": 30.0}
    assert check_barrier_ground(low, source)["ok"]


def test_a_door_sound_key_becomes_the_alias_black_ops_ii_plays():
    # Black Ops' play_sound_at_pos looked script_sound up in level.zombie_sounds; Black Ops II's
    # door_activate plays it as the alias itself (zombie_coast v160: "the door is missing a sound").
    from codport.bo2.zombies_entities import add_sound_table, resolve_sound_keys

    script = (
        'init_sounds()\n{\n'
        '\tmaps\\mp\\zombies\\_zm_utility::add_sound( "ship_door", "zmb_ship_door" );\n'
        '\tadd_sound("lighthouse_double_door", "zmb_lighthouse_double_door");\n}\n'
    )
    table = add_sound_table([script, None, ""])
    assert table == {"ship_door": "zmb_ship_door", "lighthouse_double_door": "zmb_lighthouse_double_door"}

    door = _ent("script_model", (0, 0, 0), targetname="ship_door1", script_sound="ship_door")
    alias = _ent("script_model", (0, 0, 0), targetname="already", script_sound="zmb_ship_door")
    plain = _ent("script_model", (0, 0, 0), targetname="other", script_sound="evt_not_a_key")
    silent = _ent("script_model", (0, 0, 0), targetname="silent")
    changed = resolve_sound_keys([door, alias, plain, silent], table)
    assert changed == ["ship_door1: ship_door -> zmb_ship_door"]
    assert door.keys["script_sound"] == "zmb_ship_door"
    assert alias.keys["script_sound"] == "zmb_ship_door" and plain.keys["script_sound"] == "evt_not_a_key"
    assert "script_sound" not in silent.keys
