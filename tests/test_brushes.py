"""
Convex collision brush transfer.

The side-car these tests cover is read by a C++ struct layout that cannot
negotiate: a record one byte off, or a side index one past the end, is a
crash or silent wrong collision rather than an error. So the layout sizes
are asserted explicitly and every rejection path is exercised.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from codport.bo2.brushes import (
    HEADER,
    HEADER_V1,
    MAGIC,
    MAX_BRUSHES,
    OUT_BRUSH,
    OUT_BRUSH_V1,
    OUT_MODEL,
    OUT_MODEL_BRUSH,
    OUT_PLANE,
    OUT_SIDE,
    OUT_VERT,
    VERSION,
    BrushSet,
    collect_brushes,
    expected_size,
    read_brushes,
    submodel_brush_indices,
    world_brush_indices,
    write_brushes,
)
from codport.formats.worldpkg import BRUSH, BRUSHSIDE, LEAF, LEAF_BRUSH, NODE, PLANE, SUBMODEL

VERT = struct.Struct("<3f")


class FakeBlob:
    """Stands in for a worldpkg Blob over bytes held in memory."""

    def __init__(self, records: list[tuple], layout: struct.Struct):
        self.present = True
        self._data = b"".join(layout.pack(*r) for r in records)
        self.count = len(records)

    def records(self, layout: struct.Struct):
        for offset in range(0, len(self._data), layout.size):
            yield layout.unpack_from(self._data, offset)


class MissingBlob:
    present = False
    count = 0

    def records(self, layout):
        return iter(())


class FakePackage:
    def __init__(self, planes, sides, brushes, verts=None):
        self.clip_planes = FakeBlob(planes, PLANE) if planes is not None else MissingBlob()
        self.clip_brush_sides = FakeBlob(sides, BRUSHSIDE) if sides is not None else MissingBlob()
        self.clip_brushes = FakeBlob(brushes, BRUSH) if brushes is not None else MissingBlob()
        if verts is not None:
            self.clip_brush_verts = FakeBlob(verts, VERT)


def make_brush(mins=(0.0, 0.0, 0.0), maxs=(16.0, 16.0, 16.0), contents=1,
               side_count=0, first_side=0, vert_count=0, first_vert=0):
    """
    A source BRUSH record.

    Field for field: mins3f, contents, maxs3f, sideCount, firstSide,
    axialCflags[6], axialSflags[6], vertCount, firstVert.
    """
    return (*mins, contents, *maxs, side_count, first_side,
            *([contents] * 6), *([0] * 6), vert_count, first_vert)


def make_plane(normal=(1.0, 0.0, 0.0), dist=0.0):
    return (*normal, dist, 0, 0)


class TestLayout:
    def test_record_sizes_are_exactly_what_the_reader_expects(self):
        # These numbers are duplicated in BSPCreator.cpp. If one changes here
        # without changing there, brushes decode as garbage.
        assert HEADER.size == 40
        assert OUT_PLANE.size == 16
        assert OUT_SIDE.size == 12
        assert OUT_BRUSH.size == 92
        assert OUT_VERT.size == 12
        assert OUT_MODEL.size == 16
        assert OUT_MODEL_BRUSH.size == 4

    def test_version_one_layout_is_still_described(self):
        assert HEADER_V1.size == 32
        assert OUT_BRUSH_V1.size == 84


class TestCollect:
    def test_collects_planes_sides_and_brushes(self):
        pkg = FakePackage(
            planes=[make_plane(), make_plane((0.0, 1.0, 0.0), 8.0)],
            sides=[(0, 1, 0), (1, 1, 0)],
            brushes=[make_brush(side_count=2, first_side=0)],
        )
        result = collect_brushes(pkg)
        assert result.usable
        assert len(result.planes) == 2
        assert len(result.sides) == 2
        assert len(result.brushes) == 1
        assert result.world_brush_count == 1

    def test_missing_clip_data_is_rejected_not_crashed(self):
        result = collect_brushes(FakePackage(None, None, None))
        assert not result.usable
        assert "no clip brushes" in result.rejected

    def test_drops_a_brush_with_no_volume(self):
        # A zero-extent brush cannot be traced against; keeping it would put a
        # degenerate box in the leaf tree.
        pkg = FakePackage(
            planes=[make_plane()],
            sides=[(0, 1, 0)],
            brushes=[make_brush(maxs=(0.0, 16.0, 16.0)), make_brush()],
        )
        result = collect_brushes(pkg)
        assert result.dropped_degenerate == 1
        assert len(result.brushes) == 1

    def test_drops_a_brush_pointing_past_the_side_table(self):
        pkg = FakePackage(
            planes=[make_plane()],
            sides=[(0, 1, 0)],
            brushes=[make_brush(side_count=4, first_side=0), make_brush()],
        )
        result = collect_brushes(pkg)
        assert result.dropped_bad_side == 1
        assert len(result.brushes) == 1

    def test_rejects_a_side_naming_a_plane_that_does_not_exist(self):
        pkg = FakePackage(
            planes=[make_plane()],
            sides=[(7, 1, 0)],
            brushes=[make_brush(side_count=1, first_side=0)],
        )
        result = collect_brushes(pkg)
        assert not result.usable
        assert "plane 7" in result.rejected

    def test_content_flags_are_carried_through_unchanged(self):
        # T5 and T6 use the same content bitset; remapping would corrupt them.
        clip_weapon = 0x2080
        pkg = FakePackage(
            planes=[make_plane()], sides=[],
            brushes=[make_brush(contents=clip_weapon)],
        )
        result = collect_brushes(pkg)
        assert result.brushes[0][3] == clip_weapon


class TestVerts:
    """Stock Black Ops II ships polytope verts on almost every brush; so must a port."""

    def test_verts_are_carried_and_compacted(self):
        verts = [(9.0, 9.0, 9.0)] * 4 + [(float(i), 0.0, 0.0) for i in range(8)] + [(1.0, 2.0, 3.0)] * 3
        pkg = FakePackage(
            planes=[make_plane()], sides=[],
            brushes=[make_brush(vert_count=8, first_vert=4), make_brush(vert_count=3, first_vert=12)],
            verts=verts,
        )
        result = collect_brushes(pkg)
        assert [b[21:23] for b in result.brushes] == [(8, 0), (3, 8)]
        assert result.verts[:8] == [(float(i), 0.0, 0.0) for i in range(8)]
        assert result.verts[8:] == [(1.0, 2.0, 3.0)] * 3

    def test_a_vert_range_past_the_array_gives_the_brush_corners_from_its_planes(self):
        # A brush without corners crashes Black Ops II's physics (gjk_brush_t, zombie_coast v59), so
        # the source's unusable range is replaced by the corners of the brush's own box.
        pkg = FakePackage(
            planes=[make_plane()], sides=[],
            brushes=[make_brush(vert_count=8, first_vert=4)],
            verts=[(0.0, 0.0, 0.0)] * 6,
        )
        result = collect_brushes(pkg)
        assert result.dropped_bad_verts == 1
        assert len(result.brushes) == 1 and result.brushes[0][21] == 8
        assert result.computed_verts == 1


class TestWrite:
    def _simple(self):
        return collect_brushes(FakePackage(
            planes=[make_plane(), make_plane((0.0, 0.0, 1.0), 4.0)],
            sides=[(0, 1, 0), (1, 3, 0)],
            brushes=[make_brush(side_count=2, first_side=0, vert_count=2, first_vert=0),
                     make_brush(contents=0x2080)],
            verts=[(0.0, 0.0, 0.0), (16.0, 16.0, 16.0)],
        ))

    def test_writes_a_file_of_the_computed_size(self, tmp_path):
        brush_set = self._simple()
        path = write_brushes(brush_set, tmp_path / "map_brushes.bin")
        assert path is not None
        assert path.stat().st_size == expected_size(brush_set)

    def test_header_identifies_the_format(self, tmp_path):
        path = write_brushes(self._simple(), tmp_path / "b.bin")
        magic, version, planes, sides, brushes, world, verts, models, indices = HEADER.unpack_from(path.read_bytes(), 0)
        assert magic == MAGIC
        assert version == VERSION
        # 2 corners the source stored, 8 computed for the brush it stored none for.
        assert (planes, sides, brushes, world, verts, models, indices) == (2, 2, 2, 2, 10, 0, 0)

    def test_round_trips(self, tmp_path):
        brush_set = self._simple()
        path = write_brushes(brush_set, tmp_path / "b.bin")
        back = read_brushes(path)
        assert len(back.brushes) == len(brush_set.brushes)
        assert [tuple(b) for b in back.brushes] == [tuple(b) for b in brush_set.brushes]
        assert [tuple(s) for s in back.sides] == [tuple(s) for s in brush_set.sides]
        assert back.verts == brush_set.verts
        assert back.world_brush_count == brush_set.world_brush_count

    def test_a_version_one_file_is_still_read(self, tmp_path):
        path = tmp_path / "v1.bin"
        brush = make_brush()[:21]
        path.write_bytes(HEADER_V1.pack(MAGIC, 1, 1, 0, 1) + OUT_PLANE.pack(1.0, 0.0, 0.0, 0.0) + OUT_BRUSH_V1.pack(*brush))
        back = read_brushes(path)
        assert back.world_brush_count == 1
        assert back.brushes[0][21:23] == (0, 0)

    def test_nothing_is_written_when_there_is_nothing_usable(self, tmp_path):
        path = tmp_path / "b.bin"
        assert write_brushes(BrushSet(), path) is None
        assert not path.exists()

    def test_a_rejected_set_is_not_written(self, tmp_path):
        brush_set = self._simple()
        brush_set.rejected = "something was wrong"
        assert write_brushes(brush_set, tmp_path / "b.bin") is None

    def test_reading_a_foreign_file_raises(self, tmp_path):
        path = tmp_path / "b.bin"
        path.write_bytes(b"XXXX" + bytes(64))
        with pytest.raises(ValueError, match="not a brush side-car"):
            read_brushes(path)

    def test_reading_a_future_version_raises(self, tmp_path):
        path = tmp_path / "b.bin"
        path.write_bytes(HEADER.pack(MAGIC, VERSION + 1, 0, 0, 0, 0, 0, 0, 0))
        with pytest.raises(ValueError, match="version"):
            read_brushes(path)


class TreePackage(FakePackage):
    """A package with a collision tree: two world leaves and one brush-model leaf."""

    def __init__(self, brushes, *, nodes, leafs, leaf_brushes, leaf_brush_nodes, submodels=None):
        super().__init__(planes=[make_plane()], sides=[], brushes=brushes)
        self.clip_nodes = FakeBlob(nodes, NODE)
        self.clip_leafs = FakeBlob(leafs, LEAF)
        self.clip_leaf_brushes = FakeBlob([(b,) for b in leaf_brushes], LEAF_BRUSH)
        self.clip_leaf_brush_nodes = leaf_brush_nodes
        if submodels is not None:
            self.clip_submodels = FakeBlob(submodels, SUBMODEL)


def make_leaf(leaf_brush_node):
    """LEAF: firstCollAabbIndex collAabbCount brushContents terrainContents mins3f maxs3f leafBrushNode cluster."""
    return (0, 0, 1, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, leaf_brush_node, 0)


def make_submodel(leaf_brush_node, contents=0x8000001):
    """SUBMODEL: mins3f maxs3f radius + a leaf record."""
    return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, contents, 0,
            0.0, 0.0, 0.0, 0.0, 0.0, 0.0, leaf_brush_node, 0)


TRIGGER_HURT = 0x8000001


def _tree_package(*, inline_submodel_list: bool = False):
    # brush 0: world, reached directly; brush 1: world, reached only through the
    # straddle subtree of a negative-count node; brush 2: a trigger's brush,
    # reachable only from leaf 2, which no node names.
    model_node = ({"leafBrushCount": 1, "firstBrush": -1, "brushes": [2]}
                  if inline_submodel_list else {"leafBrushCount": 1, "firstBrush": -1})
    return TreePackage(
        brushes=[make_brush(), make_brush(), make_brush(mins=(-40000.0, -50000.0, -1600.0),
                                                        maxs=(40000.0, 50000.0, 1600.0),
                                                        contents=TRIGGER_HURT)],
        nodes=[(0, -1, -2)],
        leafs=[make_leaf(1), make_leaf(2), make_leaf(5)],
        leaf_brushes=[0, 1, 2],
        leaf_brush_nodes=[
            {"leafBrushCount": 0, "childOffset": [0, 0]},
            {"leafBrushCount": 1, "firstBrush": 0},
            {"leafBrushCount": -1, "childOffset": [2, 0]},
            {"leafBrushCount": 1, "firstBrush": 1},
            {"leafBrushCount": 0, "childOffset": [0, 0]},
            model_node,
        ],
        submodels=[make_submodel(0, 0), make_submodel(5)],
    )


class TestWorldFilter:
    """
    Regression: every spawn of the mp_area51 port was inside player-solid collision
    because brush-model brushes -- stored in local space -- were written as world
    collision. Two of them were map-wide trigger_hurt volumes.
    """

    def test_brush_model_brushes_are_not_world_collision(self):
        result = collect_brushes(_tree_package())
        assert result.world_filter
        assert result.world_brush_count == 2
        assert result.excluded_non_world == 1
        assert all(b[3] != TRIGGER_HURT for b in result.world_brushes)

    def test_straddle_subtree_of_a_negative_node_is_part_of_the_world(self):
        assert world_brush_indices(_tree_package()) == {0, 1}

    def test_without_a_tree_the_filter_does_not_pretend(self):
        result = collect_brushes(FakePackage(planes=[make_plane()], sides=[], brushes=[make_brush()]))
        assert not result.world_filter
        assert world_brush_indices(FakePackage(planes=[make_plane()], sides=[], brushes=[make_brush()])) is None

    def test_an_old_dump_without_submodel_lists_yields_no_models(self):
        assert submodel_brush_indices(_tree_package()) == {}
        assert collect_brushes(_tree_package()).models == []

    def test_submodel_brushes_become_their_own_model_after_the_world(self, tmp_path):
        result = collect_brushes(_tree_package(inline_submodel_list=True))
        assert result.world_brush_count == 2
        assert len(result.brushes) == 3
        assert result.models == [(1, 0, 1, TRIGGER_HURT)]
        assert result.model_brush_indices == [2]
        assert result.model_indices() == {1}
        back = read_brushes(write_brushes(result, tmp_path / "m.bin"))
        assert back.models == result.models and back.model_brush_indices == [2]
        assert back.world_brush_count == 2


REAL_SOURCE = Path(__file__).resolve().parents[1] / "projects" / "mp_area51_v17" / "extracted" / "worldpkg" / "maps@mp@mp_area51.d3dbsp"


@pytest.mark.skipif(not REAL_SOURCE.is_dir(), reason="mp_area51 source world package not on this machine")
class TestRealMapArea51:
    def test_world_brushes_exclude_the_brush_model_tail(self):
        from codport.formats.worldpkg import WorldPackage

        package = WorldPackage.load(REAL_SOURCE)
        result = collect_brushes(package)
        assert result.world_filter
        assert result.world_brush_count == 11334
        assert result.excluded_non_world == 485
        world = result.world_brushes
        assert all(not (b[3] & 1 and b[4] - b[0] > 80000 and b[6] - b[2] < 8000) for b in world), \
            "a map-wide solid slab reached the world collision"
        with_verts = sum(1 for b in world if b[21] > 0)
        assert with_verts > 11000, "the source's brush verts must travel"


class TestLimits:
    def test_more_brushes_than_the_leaf_tree_can_index_is_rejected(self):
        # LeafBrush is an unsigned short, so a brush past 65535 cannot be named.
        too_many = [make_brush() for _ in range(MAX_BRUSHES + 1)]
        result = collect_brushes(FakePackage(planes=[make_plane()], sides=[], brushes=too_many))
        assert not result.usable
        assert "leaf brush tree can index" in result.rejected
