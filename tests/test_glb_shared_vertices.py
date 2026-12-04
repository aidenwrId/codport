"""
A vertex buffer several surfaces share counts once (codport/formats/glb.py, codport/codir/model.py).

zombie_coast v66: OpenAssetTools writes one vertex buffer per model that every surface indexes into.
Summed per surface, Black Ops' AK-74u view model (28 surfaces on 10,934 vertices) read as 306,152,
and 19 view models were refused as over Black Ops II's 65,535-vertex limit -- 40 weapons lost
their first-person model.
"""

from __future__ import annotations

import json
import struct

from codport.codir.model import Lod, SurfaceInfo
from codport.formats.glb import read_glb_stats


def _glb(path, primitives_per_buffer):
    accessors, meshes = [], []
    for count, prims in primitives_per_buffer:
        accessors.append({"count": count, "type": "VEC3", "componentType": 5126})
        position = len(accessors) - 1
        meshes.append({"primitives": [{"attributes": {"POSITION": position}} for _ in range(prims)]})
    data = json.dumps({"asset": {"version": "2.0"}, "accessors": accessors, "meshes": meshes}).encode()
    data += b" " * (-len(data) % 4)
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 20 + len(data)) + struct.pack("<I4s", len(data), b"JSON") + data)


def test_a_shared_buffer_counts_once(tmp_path):
    path = tmp_path / "t5_weapon_ak74u_viewmodel_lod0.glb"
    _glb(path, [(10934, 28)])
    stats = read_glb_stats(path)
    assert len(stats.primitives) == 28 and stats.vertex_count == 10934


def test_separate_buffers_still_add_up(tmp_path):
    path = tmp_path / "two.glb"
    _glb(path, [(40000, 1), (30000, 2)])
    assert read_glb_stats(path).vertex_count == 70000


def test_same_material_surfaces_merge_into_one(tmp_path):
    # v67: Black Ops' Commando view model has 45 surfaces over 26 materials; Black Ops II allows 32.
    from codport.formats.glb import merge_primitives_by_material, read_glb_json, write_glb

    indices = [struct.pack("<3H", 0, 1, 2), struct.pack("<3H", 1, 2, 3), struct.pack("<3H", 2, 3, 0)]
    binary = b"".join(indices)
    js = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 6 * i, "byteLength": 6} for i in range(3)],
        "accessors": [{"count": 4, "type": "VEC3", "componentType": 5126}]
                     + [{"bufferView": i, "componentType": 5123, "count": 3, "type": "SCALAR"} for i in range(3)],
        "materials": [{"name": "wood"}, {"name": "metal"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1 + i, "material": m}]}
                   for i, m in enumerate((0, 1, 0))],
        "nodes": [{"mesh": i, "skin": 0} for i in range(3)],
    }
    path = tmp_path / "commando.glb"
    write_glb(path, js, binary)
    assert merge_primitives_by_material(path) == (3, 2)
    out, data = read_glb_json(path)
    drawn = [n["mesh"] for n in out["nodes"] if "mesh" in n]
    assert drawn == [0, 1]
    merged = out["accessors"][out["meshes"][0]["primitives"][0]["indices"]]
    view = out["bufferViews"][merged["bufferView"]]
    assert merged["count"] == 6
    assert struct.unpack_from("<6H", data, view["byteOffset"]) == (0, 1, 2, 2, 3, 0)


def test_a_lod_counts_each_buffer_once():
    lod = Lod(surfaces=[SurfaceInfo(index=i, vertex_count=10934, vertex_buffer=0) for i in range(28)])
    assert lod.vertex_count == 10934 and not lod.over_vertex_limit
    legacy = Lod(surfaces=[SurfaceInfo(index=i, vertex_count=100) for i in range(3)])
    assert legacy.vertex_count == 300
