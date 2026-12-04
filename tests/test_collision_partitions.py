"""Collision partitions follow the source map's own, in the order the linker builds triangles."""

import struct
from pathlib import Path

import pytest

from codport.convert import world_geometry
from codport.convert.world_geometry import CollisionMesh


def _mesh(materials, partitions):
    n = len(materials)
    return CollisionMesh(
        positions=[(float(i), 0.0, 0.0) for i in range(3 * n)],
        indices=list(range(3 * n)),
        triangle_materials=list(materials),
        triangle_partitions=list(partitions),
    )


def test_runs_follow_material_emit_order_and_break_on_partition():
    # material 7 is seen first, so all its triangles are emitted before material 3's
    mesh = _mesh([7, 3, 7, 7, 3], [10, 20, 10, 11, 20])
    assert mesh.partition_runs() == [2, 1, 2]


def test_unknown_partitions_are_one_triangle_each_and_runs_cap_at_255():
    mesh = _mesh([1] * 300 + [2, 2], [5] * 300 + [-1, -1])
    assert mesh.partition_runs() == [255, 45, 1, 1]


def test_runs_break_at_chunk_boundaries(monkeypatch):
    monkeypatch.setattr(world_geometry, "MAX_COLLISION_FACES", 4)
    mesh = _mesh([1] * 6, [9] * 6)
    assert mesh.partition_runs() == [4, 2]
    assert sum(mesh.partition_runs()) == mesh.triangle_count


def test_mismatched_lengths_give_no_runs():
    mesh = _mesh([1, 1], [1])
    assert mesh.partition_runs() == []
