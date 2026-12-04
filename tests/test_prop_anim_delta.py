"""
Black Ops' fxanim props are delta animations of one joint; as a delta on a Black Ops II script model, the joint's
motion went to the entity and the prop stayed still (zombie_coast's lifeboats and crane hooks, 2026-10-06).
"""

from __future__ import annotations

import struct

from codport.bo2.carried_animtrees import is_prop_tree, without_delta


def _cpxa(name: str, loop: int, delta: int) -> bytes:
    raw = name.encode()
    return (b"CPXA" + struct.pack("<II", 1, len(raw)) + raw + struct.pack("<6H", 48, 2, 6, 0, 0, 149)
            + bytes([loop, delta, 0, 0]) + b"rest")


def test_the_delta_flag_is_cleared_and_nothing_else_changes():
    data = _cpxa("fxanim_zom_ship_lifeboat_anim", 1, 1)
    out = without_delta(data)
    flags = 4 + 8 + len("fxanim_zom_ship_lifeboat_anim") + 12
    assert out[flags] == 1 and out[flags + 1] == 0
    assert out[:flags + 1] == data[:flags + 1] and out[flags + 2:] == data[flags + 2:]


def test_only_fxanim_trees_are_props():
    assert is_prop_tree("fxanim_props_dlc3")
    assert not is_prop_tree("zombie_coast")


def test_not_a_cpxa_is_left_alone():
    assert without_delta(b"not an animation") == b"not an animation"
