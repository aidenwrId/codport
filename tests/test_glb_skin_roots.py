"""
A skin with several root joints is given one, without moving any joint.

Regression for mp_kowloon v1: `anim_int_interrogation_chair_ui` has the chair's `lod0` bone and a
separate `tag_origin` -> `origin_animate_jnt` chain. Black Ops II's loader refused it
(`Skins must have exactly one common root node`) and the whole map failed to link.
"""

from __future__ import annotations

import math

from codport.formats.glb import glb_skeleton_signature, join_skin_roots, node_world_matrices, read_glb_json, write_glb

HALF = math.sqrt(0.5)


def _chair() -> dict:
    """The node layout the T5 dumper wrote for the chair."""
    return {
        "scenes": [{"nodes": [6]}],
        "scene": 0,
        "nodes": [
            {"name": "anim_int_interrogation_chair_ui_lod0", "translation": [0, 0, 0], "rotation": [-HALF, 0, 0, HALF]},
            {"name": "tag_origin", "translation": [0, 0, 0], "rotation": [-HALF, 0, 0, HALF], "children": [2]},
            {"name": "origin_animate_jnt", "translation": [0, 0, 0], "rotation": [0, 0, 0, 1]},
            {"name": "surf0", "mesh": 0, "skin": 0},
            {"name": "surf1", "mesh": 1, "skin": 0},
            {"name": "surf2", "mesh": 2, "skin": 0},
            {"name": "anim_int_interrogation_chair_ui_lod0_skel", "children": [3, 4, 5, 0]},
        ],
        "skins": [{"joints": [0, 1, 2], "skeleton": 0, "inverseBindMatrices": 5}],
    }


def _roots(js: dict) -> list[int]:
    parents = {c: i for i, n in enumerate(js["nodes"]) for c in n.get("children", [])}
    joints = js["skins"][0]["joints"]
    return [j for j in joints if parents.get(j) not in joints]


def _close(a, b) -> bool:
    return all(abs(a[i][j] - b[i][j]) < 1e-5 for i in range(4) for j in range(4))


def test_the_chair_gets_one_root_and_no_joint_moves():
    js = _chair()
    before = node_world_matrices(js)
    signature = glb_skeleton_signature(js)

    assert join_skin_roots(js) == 1
    assert _roots(js) == [0]
    after = node_world_matrices(js)
    for joint in js["skins"][0]["joints"]:
        assert _close(before[joint], after[joint]), f"joint {joint} moved"
    assert glb_skeleton_signature(js) == signature, "bone names and order are unchanged"


def test_an_offset_rotated_extra_root_keeps_its_world_transform():
    js = {
        "nodes": [
            {"name": "root", "translation": [10.0, 0.0, 0.0], "rotation": [0.0, 0.0, HALF, HALF]},
            {"name": "tag_origin", "translation": [0.0, 5.0, 2.0], "rotation": [HALF, 0.0, 0.0, HALF]},
            {"name": "child", "translation": [1.0, 0.0, 0.0]},
        ],
        "skins": [{"joints": [0, 1, 2]}],
    }
    js["nodes"][1]["children"] = [2]
    before = node_world_matrices(js)

    assert join_skin_roots(js) == 1
    after = node_world_matrices(js)
    assert all(_close(before[i], after[i]) for i in range(3))
    assert 1 in js["nodes"][0]["children"]


def test_a_single_root_skin_is_left_alone():
    js = {"nodes": [{"name": "root", "children": [1]}, {"name": "bone"}], "skins": [{"joints": [0, 1]}]}
    assert join_skin_roots(js) == 0
    assert js["nodes"][0]["children"] == [1]


def test_the_file_is_rewritten_only_when_something_changed(tmp_path):
    path = tmp_path / "chair_lod0.glb"
    write_glb(path, _chair(), b"\x00" * 8)
    from codport.formats.glb import fix_glb_skin_roots

    assert fix_glb_skin_roots(path) == 1
    js, binary = read_glb_json(path)
    assert _roots(js) == [0] and binary[:8] == b"\x00" * 8
    assert fix_glb_skin_roots(path) == 0
