"""
Props collide through their models' collision surfaces (XModelCollSurf_s), in Black
Ops and in Black Ops II alike. These pin the three measured facts the port relies on:
how a collision triangle's corners are recovered, how a clip placement puts them in
the world, and that the model converter carries a source model's surfaces verbatim.
"""

from __future__ import annotations

import json
import struct
from types import SimpleNamespace

import numpy as np

from codport.convert.models import ModelConverter
from codport.formats.worldpkg import CLIP_SMODEL, WorldPackage
from codport.validate.collision_oracle import ClipOracle, collsurf_vertices, static_model_triangles


def _encode_tri(v0, v1, v2):
    """XModelCollTri_s for a triangle, using the measured sign: svec.p - svec.w = u."""
    v0, v1, v2 = (np.asarray(v, dtype="f8") for v in (v0, v1, v2))
    e1, e2 = v1 - v0, v2 - v0
    n = np.cross(e1, e2)
    n /= np.linalg.norm(n)
    dual = np.linalg.inv(np.stack([e1, e2, n], axis=1))
    s, t = dual[0], dual[1]
    return [*n, float(n @ v0), *s, float(s @ v0), *t, float(t @ v0)]


def _quad(z, size=64.0):
    a, b, c, d = (-size, -size, z), (size, -size, z), (size, size, z), (-size, size, z)
    return [_encode_tri(a, b, c), _encode_tri(a, c, d)]


def _package(tmp_path, placements, surfs, model_contents=1):
    blob = b"".join(CLIP_SMODEL.pack(*p) for p in placements)
    (tmp_path / "clip_staticmodels.bin").write_bytes(blob)
    (tmp_path / "clip_smodel_collision.json").write_text(json.dumps({
        "codportWorldPackage": 1,
        "models": [{"name": "p_crate", "index": 0, "contents": model_contents, "collSurfs": surfs}],
    }))
    (tmp_path / "clipmap.json").write_text(json.dumps({
        "codportWorldPackage": 1, "asset": "clipmap", "sourceGame": "T5", "name": "maps/mp/mp_t.d3dbsp",
        "models": ["p_crate"],
        "staticModels": {"count": len(placements), "file": "clip_staticmodels.bin", "stride": CLIP_SMODEL.size},
        "staticModelCollision": {"file": "clip_smodel_collision.json", "models": 1},
    }))
    return WorldPackage.load(tmp_path)


def _surf(tris, contents=1):
    return {"mins": [-64, -64, 0], "maxs": [64, 64, 64], "boneIdx": 0, "contents": contents,
            "surfFlags": 0, "tris": tris}


def _placement(origin, inv_scaled_axis, absmin=(0, 0, 0), absmax=(0, 0, 0)):
    return (0, *origin, *np.asarray(inv_scaled_axis, dtype="f8").reshape(9), *absmin, *absmax)


def test_triangle_corners_are_recovered_from_plane_and_edge_vectors():
    corners = [(1.0, 2.0, 3.0), (40.0, 2.0, 9.0), (5.0, 30.0, -4.0)]
    recovered = collsurf_vertices([_encode_tri(*corners)])
    assert recovered.shape == (1, 3, 3)
    assert np.allclose(recovered[0], corners, atol=1e-6)


def test_a_placement_puts_model_space_triangles_where_the_engine_does(tmp_path):
    # A yaw of 90 degrees and a scale of 2, stored the way the clipmap stores it.
    rotation = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    inv_scaled_axis = rotation / 2.0
    pkg = _package(tmp_path, [_placement((100, 200, 0), inv_scaled_axis)],
                   [_surf([_encode_tri((10, 0, 0), (0, 10, 0), (0, 0, 10))])])
    tris, placements = static_model_triangles(pkg)
    assert placements == 1 and tris.shape == (1, 3, 3)
    expected = np.array([100, 200, 0]) + np.array([[10, 0, 0], [0, 10, 0], [0, 0, 10]]) @ np.linalg.inv(inv_scaled_axis.T).T
    assert np.allclose(tris[0], expected, atol=1e-6)


def test_surfaces_that_do_not_stop_players_are_not_placed(tmp_path):
    pkg = _package(tmp_path, [_placement((0, 0, 0), np.eye(3))], [_surf(_quad(40.0), contents=0x10)])
    tris, placements = static_model_triangles(pkg)
    assert len(tris) == 0 and placements == 0


def test_a_path_node_standing_on_a_prop_finds_its_floor(tmp_path):
    pkg = _package(tmp_path, [_placement((0, 0, 0), np.eye(3))], [_surf(_quad(40.0))])
    without = ClipOracle.from_package(pkg, "world only")
    with_props = ClipOracle.from_package(pkg, "with props", static_models=True)
    node = np.array([0.0, 0.0, 44.0])
    assert without.floor_below(node) is None
    assert with_props.static_placements == 1 and with_props.static_triangles == 2
    assert abs(with_props.floor_below(node) - 40.0) < 1e-6


def test_model_converter_carries_the_source_models_collision_verbatim(tmp_path):
    surfs = [_surf(_quad(40.0)), _surf([], contents=1)]
    _package(tmp_path, [_placement((0, 0, 0), np.eye(3))], surfs, model_contents=0x11)
    context = SimpleNamespace(package=SimpleNamespace(world=SimpleNamespace(
        source_world=SimpleNamespace(package=str(tmp_path)))))
    converter = ModelConverter()
    carried = converter._source_collision(context, "p_crate")
    assert carried["contents"] == 0x11
    assert len(carried["collSurfs"]) == 1  # the surface with no triangles is not carried
    assert carried["collSurfs"][0]["tris"] == surfs[0]["tris"]
    assert converter._source_collision(context, "p_not_solid") is None


def test_no_source_world_means_no_collision_rather_than_an_error():
    context = SimpleNamespace(package=SimpleNamespace(world=None))
    assert ModelConverter()._source_collision(context, "p_crate") is None
