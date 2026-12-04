"""
A clipmap static model with no graphics placement still collides.

Regression for staged mp_nuked: its moving truck is drawn by world surfaces
(`wc/mtl_t5_veh_movingtruck_*`) while its collision is one clipmap static model. The
port placed props from graphics placements only, so the truck was not solid and eight
routes the source blocks were open.
"""

from __future__ import annotations

import json
import struct

import numpy as np

from codport.bo2.native_world import WorldGltfBuilder, axis_to_angles
from codport.core.errors import FindingLog
from codport.formats.worldpkg import CLIP_SMODEL, SMODEL, WorldPackage

YAW_90 = [0.0, 1.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, 1.0]  # forward, left, up rows


def _gfx_record(model_index, origin, axis, scale):
    return SMODEL.pack(model_index, 0, 0.0, *origin, *axis, scale, 0, 0, 0, *(0.0,) * 9, 0, 0, 0, 0)


def _clip_record(model_index, origin, axis, scale):
    # The clipmap stores invScaledAxis, whose inverse transpose is axis.T * scale.
    inv_scaled_axis = np.linalg.inv((np.array(axis).reshape(3, 3).T * scale).T)
    return CLIP_SMODEL.pack(model_index, *origin, *inv_scaled_axis.reshape(9), *(0.0,) * 6)


def _package(tmp_path):
    (tmp_path / "gfx_smodels.bin").write_bytes(_gfx_record(0, (100.0, 0.0, 0.0), YAW_90, 1.0))
    (tmp_path / "gfxworld.json").write_text(json.dumps({
        "codportWorldPackage": 1, "asset": "gfxworld", "sourceGame": "T5", "name": "maps/mp/mp_t.d3dbsp",
        "models": ["p_crate"],
        "staticModels": {"count": 1, "file": "gfx_smodels.bin", "stride": SMODEL.size},
    }))
    clip = [_clip_record(0, (100.0, 0.0, 0.0), YAW_90, 1.0), _clip_record(1, (148.0, 201.0, -5.0), YAW_90, 2.0)]
    (tmp_path / "clip_staticmodels.bin").write_bytes(b"".join(clip))
    surf = {"mins": [0, 0, 0], "maxs": [1, 1, 1], "boneIdx": 0, "contents": 1, "surfFlags": 0, "tris": [[0.0] * 12]}
    (tmp_path / "clip_smodel_collision.json").write_text(json.dumps({"codportWorldPackage": 1, "models": [
        {"name": "p_crate", "index": 0, "contents": 1, "collSurfs": [surf]},
        {"name": "t5_veh_movingtruck", "index": 1, "contents": 0x11, "collSurfs": [surf]},
    ]}))
    (tmp_path / "clipmap.json").write_text(json.dumps({
        "codportWorldPackage": 1, "asset": "clipmap", "sourceGame": "T5", "name": "maps/mp/mp_t.d3dbsp",
        "models": ["p_crate", "t5_veh_movingtruck"],
        "staticModels": {"count": 2, "file": "clip_staticmodels.bin", "stride": CLIP_SMODEL.size},
        "staticModelCollision": {"file": "clip_smodel_collision.json", "models": 2},
    }))
    return WorldPackage.load(tmp_path)


def _builder():
    from types import SimpleNamespace

    builder = WorldGltfBuilder("mp_t", "wc/test")
    builder.collision = SimpleNamespace(positions=[(0.0, 0.0, 0.0), (64.0, 0.0, 0.0), (0.0, 64.0, 0.0)], indices=[0, 1, 2])
    return builder


def test_a_prop_the_world_draws_as_surfaces_keeps_its_collision(tmp_path):
    pkg = _package(tmp_path)
    builder = _builder()
    findings = FindingLog()
    builder.add_world_static_models(pkg, {"p_crate", "t5_veh_movingtruck"}, findings)

    drawn = [n["extras"]["xmodel"] for n in builder.nodes]
    assert drawn == ["p_crate"]  # the truck is not drawn twice
    assert [n["extras"]["xmodel"] for n in builder.collision_only_nodes] == ["t5_veh_movingtruck"]

    truck = builder.collision_only_nodes[0]
    assert truck["rotation"] == builder._quaternion(axis_to_angles(YAW_90))
    assert np.allclose(truck["scale"], [2.0, 2.0, 2.0])

    collision = [n["extras"]["xmodel"] for n in builder.build_collision()["nodes"] if "xmodel" in (n.get("extras") or {})]
    assert collision == ["p_crate", "t5_veh_movingtruck"]
    codes = [f.code for f in findings]
    assert "WORLD_PROP_COLLISION_ONLY" in codes


def test_a_collision_only_prop_whose_model_did_not_convert_is_reported(tmp_path):
    pkg = _package(tmp_path)
    builder = _builder()
    findings = FindingLog()
    builder.add_world_static_models(pkg, {"p_crate"}, findings)
    assert builder.collision_only_nodes == []
    only = [f for f in findings if f.code == "WORLD_PROP_COLLISION_ONLY"]
    assert only and only[0].detail["collision_only_missing"] == 1
