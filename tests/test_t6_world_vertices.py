"""Black Ops II world vertices read block by block, at each surface's own byte offset (formats/t6_world_vertices)."""

from __future__ import annotations

import json
import struct

import numpy as np

from codport.formats.t6_world_vertices import MARKER, PACKED_STRIDE, repack
from codport.formats.worldpkg import SURFACE, VERTEX


def _packed(x, y, z, u=0.25, v=0.75):
    half = np.array([u, v], dtype=np.float16).tobytes()
    # A normal of (0, 0, 1) in the third-based packing: components 0, 0 and the "1" code.
    normal = (0x200) | (0x200 << 10) | (0x1FF << 20)
    return (struct.pack("<3f f", x, y, z, 1.0) + bytes([255, 128, 64, 255]) + half
            + struct.pack("<I I H H", normal, normal, 32767, 65535))


def test_blocks_are_read_at_their_offsets_not_as_one_array(tmp_path):
    """Blocks sit apart (gaps), and surfaces sharing a block share its vertices -- zm_nuked's layout."""
    block_a = b"".join(_packed(i, 10.0, 20.0) for i in range(4))                 # 4 vertices at byte 0
    gap = b"\xff" * 8
    block_b = b"".join(_packed(100.0 + i, -5.0, 3.0) for i in range(3))         # 3 vertices at byte 152
    raw = block_a + gap + block_b
    offset_b = len(block_a) + len(gap)
    indices = np.array([0, 1, 2, 1, 3, 2, 0, 2, 1], dtype="<u2")                # a: 2 tris; b: 1 tri
    surfaces = [
        (0, 999, 0, 2, 0, -1, 0, 0, 1, 0.0, 0, 0, 0, 0, 0, 0, 0, 0),           # vertexCount 0, as dumped
        (0, 5, 0, 1, 6, -1, 0, 0, 1, 0.0, offset_b, 0, 0, 0, 0, 0, 0, 0),
    ]
    (tmp_path / "gfx_vd0.bin").write_bytes(raw)
    (tmp_path / "gfx_indices.bin").write_bytes(indices.tobytes())
    (tmp_path / "gfx_surfaces.bin").write_bytes(b"".join(SURFACE.pack(*s) for s in surfaces))
    (tmp_path / "gfx_verts.bin").write_bytes(b"\0" * VERTEX.size * 7)
    (tmp_path / "gfxworld.json").write_text(json.dumps({
        "vertices": {"count": 7, "file": "gfx_verts.bin", "raw": {"vd0": {"file": "gfx_vd0.bin", "bytes": len(raw)}}},
        "surfaces": {"count": 2, "file": "gfx_surfaces.bin"},
        "indices": {"count": len(indices), "file": "gfx_indices.bin"},
    }))

    done = repack(tmp_path)
    assert done == {"blocks": 2, "vertices": 7, "orphaned_surfaces": 0, "nonfinite_vertices": 0}
    records = [VERTEX.unpack_from((tmp_path / "gfx_verts.bin").read_bytes(), i * VERTEX.size) for i in range(7)]
    assert [r[0] for r in records] == [0, 1, 2, 3, 100, 101, 102]
    # (Normals decode to unit length on stock zm_nuked's 195,091 vertices; not re-derived by hand here.)
    assert records[0][10:14] == (255, 128, 64, 255)                            # colour
    assert records[0][14:16] == (0.25, 0.75)                                   # texture coordinates
    assert abs(records[0][16] - 0.5) < 1e-4 and records[0][17] == 1.0          # lightmap coordinates
    s0 = SURFACE.unpack_from((tmp_path / "gfx_surfaces.bin").read_bytes(), 0)
    s1 = SURFACE.unpack_from((tmp_path / "gfx_surfaces.bin").read_bytes(), SURFACE.size)
    assert (s0[1], s0[2]) == (0, 4) and (s1[1], s1[2]) == (4, 3)
    assert json.loads((tmp_path / "gfxworld.json").read_text())[MARKER]
    assert repack(tmp_path) is None                                             # once only
    assert (tmp_path / "gfx_verts.dumper.bin").is_file()                        # the dumper's kept
    assert PACKED_STRIDE == 36
