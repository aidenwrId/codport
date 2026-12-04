"""A decoded world's NaN vertices never reach the world glTF (la_2: the compiler refused the whole map)."""

from __future__ import annotations

import json
import math
import struct

from codport.convert.world_geometry import _finite_corners
from codport.formats.worldpkg import VERTEX


def _vertices(*positions):
    data = bytearray()
    for x, y, z in positions:
        data += VERTEX.pack(x, y, z, 0, 0, 1, 1, 0, 0, 1, 255, 255, 255, 255, 0, 0, 0, 0)
    return bytes(data)


def test_a_triangle_touching_a_nan_vertex_is_refused():
    data = _vertices((0, 0, 0), (1, 0, 0), (0, 1, 0), (1598.0, math.nan, -1.0))
    assert _finite_corners(data, [0, 1, 2])
    assert not _finite_corners(data, [0, 1, 3])


def test_a_nan_bound_is_what_broke_the_gltf():
    """json.dumps writes NaN as a bare literal no strict JSON reader takes."""
    text = json.dumps({"min": [1598.0, math.nan, -1.0]})
    assert "NaN" in text
    try:
        json.loads(text, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    except ValueError:
        pass
    else:
        raise AssertionError("expected the strict read to refuse NaN")
    assert struct.calcsize("<3f") == 12
