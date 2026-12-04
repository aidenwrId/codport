"""
The offline collision oracle has to agree with how the engine asks questions.

Regression context: the mp_area51 port put every spawn inside player-solid
collision, and nothing short of a point query could see it.
"""

from __future__ import annotations

import struct

import numpy as np
import pytest

from codport.formats.worldpkg import BRUSH, BRUSHSIDE, PLANE
from codport.validate.collision_oracle import PLAYER_SOLID, ClipOracle, compare


class RecordBlob:
    def __init__(self, records, layout):
        self.present = bool(records)
        self._data = b"".join(layout.pack(*r) for r in records)

    def records(self, layout):
        for offset in range(0, len(self._data), layout.size):
            yield layout.unpack_from(self._data, offset)

    def read(self):
        return self._data


class RawBlob:
    def __init__(self, data: bytes):
        self.present = bool(data)
        self._data = data

    def read(self):
        return self._data


def brush(mins, maxs, contents=1, side_count=0, first_side=0):
    return (*mins, contents, *maxs, side_count, first_side, *([contents] * 6), *([0] * 6), 0, 0)


class Package:
    def __init__(self, brushes=(), planes=(), sides=(), triangles=()):
        self.clip_planes = RecordBlob([(*p, 0, 0) for p in planes], PLANE)
        self.clip_brush_sides = RecordBlob(list(sides), BRUSHSIDE)
        self.clip_brushes = RecordBlob(list(brushes), BRUSH)
        verts, indices = [], []
        for tri in triangles:
            for v in tri:
                indices.append(len(verts))
                verts.append(v)
        self.clip_verts = RawBlob(b"".join(struct.pack("<3f", *v) for v in verts))
        self.clip_tri_indices = RawBlob(b"".join(struct.pack("<H", i) for i in indices))


def oracle(package, label="t"):
    return ClipOracle.from_package(package, label)


class TestPoints:
    def test_a_point_inside_a_solid_box_is_solid(self):
        o = oracle(Package(brushes=[brush((100, -32, 0), (164, 32, 64))]))
        assert o.solid_at(np.array([132.0, 0.0, 10.0]))
        assert not o.solid_at(np.array([-200.0, 0.0, 10.0]))

    def test_side_planes_cut_the_bounding_box(self):
        # x + y <= 64 inside a 64-unit box: the far corner is inside the box but
        # outside the brush. Treating a brush as its bounds oversizes it.
        n = 1.0 / np.sqrt(2.0)
        o = oracle(Package(
            brushes=[brush((0, 0, 0), (64, 64, 64), side_count=1, first_side=0)],
            planes=[(n, n, 0.0, 64.0 * n)],
            sides=[(0, 1, 0)],
        ))
        assert o.solid_at(np.array([10.0, 10.0, 10.0]))
        assert not o.solid_at(np.array([60.0, 60.0, 10.0]))

    def test_weapon_clip_does_not_stop_a_player(self):
        o = oracle(Package(brushes=[brush((0, 0, 0), (64, 64, 64), contents=0x2080)]))
        assert not o.solid_at(np.array([32.0, 32.0, 32.0]))
        assert PLAYER_SOLID & 0x10000


class TestSegments:
    WALL = [((50.0, -100.0, 0.0), (50.0, 100.0, 0.0), (50.0, 100.0, 200.0)),
            ((50.0, -100.0, 0.0), (50.0, 100.0, 200.0), (50.0, -100.0, 200.0))]

    def test_a_triangle_wall_blocks_a_path_through_it(self):
        o = oracle(Package(triangles=self.WALL))
        assert o.segment_blocked(np.array([0.0, 0.0, 0.0]), np.array([100.0, 0.0, 0.0]))

    def test_a_path_alongside_the_wall_is_clear(self):
        o = oracle(Package(triangles=self.WALL))
        assert not o.segment_blocked(np.array([0.0, 0.0, 0.0]), np.array([0.0, 40.0, 0.0]))

    def test_floor_below_reads_the_triangle_soup(self):
        floor = [((-100.0, -100.0, -4.0), (100.0, -100.0, -4.0), (100.0, 100.0, -4.0))]
        o = oracle(Package(triangles=floor))
        assert o.floor_below(np.array([50.0, -50.0, 0.0])) == pytest.approx(-4.0)


class TestCompare:
    def test_a_map_wide_slab_in_the_port_is_reported_against_the_source(self):
        entities = "\n".join([
            '{ "classname" "mp_tdm_spawn" "origin" "0 0 36" }',
            '{ "classname" "node_pathnode" "origin" "0 0 0" }',
            '{ "classname" "node_pathnode" "origin" "100 0 0" }',
        ])
        source = oracle(Package(), "source")
        port = oracle(Package(brushes=[brush((-40000, -50000, -1600), (40000, 50000, 1600), contents=0x8000001)]), "port")
        report = compare(source, port, entities)
        assert report["spawns"]["source_body_in_solid"] == 0
        assert report["spawns"]["port_body_in_solid"] == 1
        assert report["path_nodes"]["port_only_blocked"] == 2
        assert report["routes"]["port_only_blocked"] == 1
