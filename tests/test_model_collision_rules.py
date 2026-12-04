"""A Black Ops zombies map's collision behaves as Black Ops' did: props stop bullets, entities stop players."""

import json
from types import SimpleNamespace

from codport.codir.common import Transform, Vec3
from codport.codir.entity import CodirEntity
from codport.convert.models import ModelConverter


def _e(classname, targetname="", target="", model=""):
    keys = {"classname": classname}
    for k, v in (("targetname", targetname), ("target", target), ("model", model)):
        if v:
            keys[k] = v
    return CodirEntity(classname=classname, keys=keys, transform=Transform(origin=Vec3(), angles=Vec3()))


def _context(entities, mode="zm", game="t5"):
    config = SimpleNamespace(source_game=game, gamemode=lambda: mode)
    return SimpleNamespace(config=config, package=SimpleNamespace(entities=entities), scratch={})


SURF = {"mins": [0, 0, 0], "maxs": [1, 1, 1], "boneIdx": 0, "surfFlags": 0, "tris": [[0, 0, 0]]}


def test_static_props_become_bullet_only():
    col = {"contents": 0x1, "collSurfs": [dict(SURF, contents=0x1), dict(SURF, contents=0x10000 | 0x4)]}
    out = ModelConverter._bullet_only(col)
    assert [s["contents"] for s in out["collSurfs"]] == [0x2080, 0x2084]
    assert out["contents"] == 0x2084


def _model(tmp_path, name, collision=True):
    path = tmp_path / f"{name}.json"
    data = {"_type": "xmodel"}
    if collision:
        data["codportCollision"] = {"contents": 1, "collSurfs": [dict(SURF, contents=1)]}
    path.write_text(json.dumps(data))
    return SimpleNamespace(name=name, source_path=str(path))


def test_entity_models_are_solid_unless_a_use_trigger_or_lever_names_them(tmp_path):
    ents = [
        _e("trigger_use", "zombie_vending", "vending_jugg"),
        _e("script_model", "vending_jugg", model="zombie_vending_jugg"),
        _e("trigger_use", "zombie_door", "door1"),
        _e("script_model", "door1", model="p_door"),
        _e("script_model", "elec_switch", model="lever"),
        _e("script_model", "lifeboat", model="boat"),
    ]
    context = _context(ents)
    conv = ModelConverter()
    contents = {n: conv._entity_collision(context, _model(tmp_path, n))["contents"]
                for n in ("zombie_vending_jugg", "p_door", "lever", "boat")}
    # A machine or lever a use trace must reach is player clip: players stop, the trace passes.
    # v50 gave them no collision at all and players walked through every perk machine.
    assert contents == {"zombie_vending_jugg": 0x10000, "lever": 0x10000, "p_door": 0x1, "boat": 0x1}
    used = conv._entity_collision(context, _model(tmp_path, "zombie_vending_jugg"))
    assert all(s["contents"] == 0x10000 for s in used["collSurfs"])


def test_multiplayer_and_other_games_keep_their_collision_rules():
    assert ModelConverter._black_ops_zombies(_context([], "zm", "t5"))
    assert not ModelConverter._black_ops_zombies(_context([], "mp", "t5"))
    assert not ModelConverter._black_ops_zombies(_context([], "zm", "t6"))


def test_props_off_the_routes_block_ai_only():
    # CONTENTS_MONSTERCLIP: in Black Ops II's actor mask (0x2820011), not in the player's (0x3818813).
    col = {"contents": 0x1, "collSurfs": [dict(SURF, contents=0x1), dict(SURF, contents=0x4)]}
    out = ModelConverter._bullet_only(col, ai_solid=True)
    assert [s["contents"] for s in out["collSurfs"]] == [0x2080 | 0x20000, 0x4]
    assert not out["contents"] & 0x3818813 & ~0x2080
    assert ModelConverter._bullet_only(col)["collSurfs"][0]["contents"] == 0x2080


def test_a_route_through_a_prop_is_found():
    import numpy as np
    from codport.convert.prop_ai_clip import _segment_hits

    wall = np.array([[[0, -50, 0], [0, 50, 0], [0, 0, 100]]], dtype="f8")
    assert _segment_hits(np.array([-20.0, 0, 40]), np.array([20.0, 0, 40]), wall)
    assert not _segment_hits(np.array([10.0, 0, 40]), np.array([30.0, 0, 40]), wall)


def test_ai_clip_boxes_skip_routes_and_block_ai_only():
    import numpy as np
    from codport.convert.prop_ai_clip import AI_CLIP_BRUSH, boxes_crossed

    # DETAIL|MONSTERCLIP: in Black Ops II's actor mask (0x2820011), not the player's (0x3818813).
    assert AI_CLIP_BRUSH & 0x2820011 and not AI_CLIP_BRUSH & 0x3818813 & ~0x8000000
    box = (np.array([-10.0, -10, 0]), np.array([10.0, 10, 50]))
    through = (np.array([[-50.0, 0, 20]]), np.array([[50.0, 0, 20]]))
    beside = (np.array([[-50.0, 30, 20]]), np.array([[50.0, 30, 20]]))
    assert boxes_crossed(*box, *through)
    assert not boxes_crossed(*box, *beside)


def test_a_crossed_surface_stays_passable_whole():
    import numpy as np

    from codport.convert.prop_ai_clip import uncrossed_boxes

    # A long wall of two triangle pairs, x 0..200; a route crosses it at x=150 only.
    def quad(x0, x1):
        a, b, c, d = (x0, 0, 0), (x1, 0, 0), (x1, 0, 80), (x0, 0, 80)
        return [[a, b, c], [a, c, d]]

    tris = np.array(quad(0, 100) + quad(100, 200), dtype="f8")
    starts = np.array([[150.0, -50.0, 40.0]])
    ends = np.array([[150.0, 50.0, 40.0]])
    lo, hi = np.minimum(starts, ends), np.maximum(starts, ends)
    kept, dropped = uncrossed_boxes(tris, starts, ends, lo, hi)
    # Kept pieces floated zombies over the gangways (v181): a crossed surface is dropped whole.
    assert dropped == 1 and not kept


def test_a_low_prop_surface_gets_no_ai_box():
    import numpy as np

    from codport.convert.prop_ai_clip import uncrossed_boxes

    slab = np.array([[[0, 0, 0], [100, 0, 0], [100, 100, 7]], [[0, 0, 0], [100, 100, 7], [0, 100, 7]]], dtype="f8")
    wall = np.array([[[0, 0, 0], [100, 0, 0], [100, 0, 96]], [[0, 0, 0], [100, 0, 96], [0, 0, 96]]], dtype="f8")
    none = np.zeros((0, 3))
    assert uncrossed_boxes(slab, none, none, none, none) == ([], 0)
    kept, dropped = uncrossed_boxes(wall, none, none, none, none)
    assert len(kept) == 1 and dropped == 0


def test_a_box_beside_a_route_is_dropped_for_georges_width():
    import numpy as np

    from codport.convert.prop_ai_clip import BOSS_CLEARANCE, uncrossed_boxes

    # A post 10 units to the side of a route: clear of a zombie's line, inside George's width.
    post = np.array([[[10, -4, 0], [18, -4, 0], [18, 4, 96]], [[10, -4, 0], [18, 4, 96], [10, 4, 96]]], dtype="f8")
    starts = np.array([[0.0, -100.0, 40.0]])
    ends = np.array([[0.0, 100.0, 40.0]])
    lo, hi = np.minimum(starts, ends), np.maximum(starts, ends)
    assert BOSS_CLEARANCE >= 10
    assert uncrossed_boxes(post, starts, ends, lo, hi) == ([], 1)
