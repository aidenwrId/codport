"""
World triangles must reach Black Ops II facing the way stock ones do.

Regression for mp_area51 / mp_nuked v23-v24 (2026-09-15): in game the ground and the outer walls of
buildings were missing. Every stock world surveyed (6 Black Ops, 9 Black Ops II) winds a front face
clockwise about its vertex normals in index order, and its collision floors face down in index
order. glTF winds front faces counter-clockwise and the world compiler swaps two corners on load;
codport passed source order straight through, so every ported triangle arrived inside out (1.0000
of area) and the engine culled the side the player looks at.
"""

from __future__ import annotations

import json
import struct

from codport.convert.world_geometry import WorldGeometryBuilder
from codport.formats.worldpkg import SURFACE, VERTEX, WorldPackage
from codport.validate.output_audit import check_world_winding

QUAD = [(0.0, 0.0, 0.0), (64.0, 0.0, 0.0), (64.0, 64.0, 0.0), (0.0, 64.0, 0.0)]
#: A floor facing up, wound like a stock world: clockwise seen from above.
STOCK = (0, 2, 1, 0, 3, 2)
#: The same floor wound the way v24 shipped it.
PORT = (0, 1, 2, 0, 2, 3)


def _package(root, gfx, clip, bounds=((0.0, 0.0, 0.0), (64.0, 64.0, 0.0))):
    root.mkdir(parents=True, exist_ok=True)
    (root / "gfx_verts.bin").write_bytes(b"".join(
        VERTEX.pack(*p, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 255, 255, 255, 255, 0.0, 0.0, 0.0, 0.0) for p in QUAD))
    (root / "gfx_indices.bin").write_bytes(struct.pack("<6H", *gfx))
    (root / "gfx_surfaces.bin").write_bytes(SURFACE.pack(0, 0, 4, 2, 0, 0, 0, 0, 0, 0.0, 0, 0, *bounds[0], *bounds[1]))
    (root / "clip_verts.bin").write_bytes(b"".join(struct.pack("<3f", *p) for p in QUAD))
    (root / "clip_triindices.bin").write_bytes(struct.pack("<6H", *clip))
    common = {"codportWorldPackage": 1, "sourceGame": "T6", "name": "maps/mp/mp_t.d3dbsp"}
    (root / "gfxworld.json").write_text(json.dumps({
        **common, "asset": "gfxworld", "materials": ["wc/ground"],
        "vertices": {"count": 4, "file": "gfx_verts.bin", "stride": VERTEX.size},
        "indices": {"count": 6, "file": "gfx_indices.bin", "stride": 2},
        "surfaces": {"count": 1, "file": "gfx_surfaces.bin", "stride": SURFACE.size},
    }))
    (root / "clipmap.json").write_text(json.dumps({
        **common, "asset": "clipmap",
        "triSoup": {"triCount": 2,
                    "verts": {"count": 4, "file": "clip_verts.bin", "stride": 12},
                    "triIndices": {"count": 6, "file": "clip_triindices.bin", "stride": 2}},
    }))
    return WorldPackage.load(root)


def _turns_counter_clockwise_from_above(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) > 0


def test_source_triangles_are_emitted_in_gltf_winding(tmp_path):
    builder = WorldGeometryBuilder(_package(tmp_path, STOCK, STOCK), {"wc/ground"})

    (group,) = list(builder.iter_groups())
    drawn = [[group.positions[i] for i in group.indices[k:k + 3]] for k in range(0, len(group.indices), 3)]
    assert len(drawn) == 2 and all(_turns_counter_clockwise_from_above(*t) for t in drawn)

    mesh = builder.collision_mesh()
    solid = [[mesh.positions[i] for i in mesh.indices[k:k + 3]] for k in range(0, len(mesh.indices), 3)]
    assert len(solid) == 2 and all(_turns_counter_clockwise_from_above(*t) for t in solid)


def test_a_world_wound_inside_out_blocks_and_a_stock_wound_one_passes(tmp_path):
    port = check_world_winding(_package(tmp_path / "port", PORT, PORT))
    assert not port["ok"]
    assert port["graphics"]["counter_clockwise_share"] == 1.0 and not port["graphics"]["ok"]
    assert port["collision"]["floor_up_share"] == 1.0 and not port["collision"]["ok"]

    stock = check_world_winding(_package(tmp_path / "stock", STOCK, STOCK))
    assert stock["ok"] and stock["graphics"]["verified"] and stock["collision"]["verified"]
    assert stock["graphics"]["counter_clockwise_share"] == 0.0


def test_a_buffer_that_does_not_decode_is_unverified_rather_than_trusted(tmp_path):
    # Surface bounds nowhere near its vertices: the decode is wrong, so nothing is concluded.
    result = check_world_winding(_package(tmp_path, PORT, STOCK, bounds=((900.0, 900.0, 0.0), (964.0, 964.0, 0.0))))
    assert result["graphics"]["decoded"] == 0
    assert not result["graphics"]["verified"] and result["graphics"]["ok"]
    assert result["collision"]["ok"]
