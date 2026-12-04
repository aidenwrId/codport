"""
Carrying the source map's AI path graph.

Without a graph nothing in a ported map can walk: Black Ops II moves AI between path nodes, and
the world compiler used to ship an empty graph, so zombie_coast's zombies stood where they
spawned and path-node entities crashed the load. The graph is portable -- Black Ops and Black
Ops II declare nodes, links, the visibility table and the node tree almost identically -- so
these tests pin the field mapping and, above all, the checks that refuse a graph the engine
would walk off the end of.
"""

from __future__ import annotations

import json
import struct

import pytest

from codport.bo2.pathdata import (LINK, MAX_NODES, NODE, PathData,
                                  collect_path_data, read_path_data,
                                  write_path_data)
from codport.formats.worldpkg import WorldPackage


def node_record(*, node_type=1, spawnflags=0, names=(-1, -1, -1, -1, -1), origin=(0.0, 0.0, 0.0),
                link_count=0, first_link=0):
    """One node in the dumper's 76-byte layout."""
    return NODE.pack(node_type, spawnflags, *names, 0, *origin, 0.0, 1.0, 0.0, 16.0, 0.0,
                     -1, -1, link_count, 0, first_link)


def link_record(node_num, dist=64.0):
    return LINK.pack(dist, node_num, 0, 0, 0, 0, 0, 0)


def write_package(tmp_path, nodes, links=(), *, strings=(), trees=None, roots=None,
                  vis=b"\x01\x02", node_count=None):
    """A world package holding just enough to exercise the path graph reader."""
    directory = tmp_path / "worldpkg" / "maps@test.d3dbsp"
    directory.mkdir(parents=True, exist_ok=True)

    (directory / "path_nodes.bin").write_bytes(b"".join(nodes))
    (directory / "path_links.bin").write_bytes(b"".join(links))
    (directory / "path_vis.bin").write_bytes(vis)

    if trees is None:
        trees = [{"axis": -1, "dist": 0.0, "nodes": list(range(len(nodes)))}]
        roots = [0]

    (directory / "gfxworld.json").write_text(json.dumps({
        "codportWorldPackage": 1, "asset": "gfxworld", "sourceGame": "T5",
        "name": "maps/test.d3dbsp", "materials": [], "models": [],
    }))
    (directory / "gameworld.json").write_text(json.dumps({
        "codportWorldPackage": 1,
        "asset": "gameworld",
        "sourceGame": "T5",
        "name": "maps/test.d3dbsp",
        "nodeCount": len(nodes) if node_count is None else node_count,
        "strings": list(strings),
        "nodes": {"count": len(nodes), "file": "path_nodes.bin", "stride": NODE.size},
        "links": {"count": len(links), "file": "path_links.bin", "stride": LINK.size},
        "pathVis": {"count": len(vis), "file": "path_vis.bin", "stride": 1},
        "visBytes": len(vis),
        "treeRoots": list(roots or []),
        "trees": list(trees),
    }))
    return WorldPackage.load(directory)


# ---- the mapping -----------------------------------------------------------


def test_nodes_links_and_names_are_carried(tmp_path):
    pkg = write_package(
        tmp_path,
        [node_record(node_type=3, spawnflags=8, names=(0, -1, 1, -1, -1),
                     origin=(10.0, 20.0, 30.0), link_count=2, first_link=0),
         node_record(origin=(40.0, 50.0, 60.0))],
        [link_record(1), link_record(0)],
        strings=("start_zone_spawners", "riser_location"),
    )
    graph = collect_path_data(pkg)

    assert graph.usable
    assert len(graph.nodes) == 2 and len(graph.links) == 2
    first = graph.nodes[0]
    assert first.type == 3 and first.spawnflags == 8
    assert first.origin == (10.0, 20.0, 30.0)
    assert first.link_count == 2 and first.first_link == 0
    # Names travel as indices into the string table, which the linker interns.
    assert graph.strings[first.names[0]] == "start_zone_spawners"
    assert graph.strings[first.names[2]] == "riser_location"
    assert graph.links[0].node_num == 1
    assert graph.vis == b"\x01\x02"


def test_the_tree_pool_travels_whole_with_the_root_first(tmp_path):
    """
    `PathData.nodeTree` is a pool and `nodeTreeCount` counts all of it, not the roots.

    Measured on Black Ops' zombie_coast: all 855 structs are one tree reachable from entry 0,
    whose 428 leaves name each of the 2,291 nodes exactly once. So the pool is carried as it is,
    with the root kept where the engine starts -- index 0.
    """
    trees = [
        {"axis": 0, "dist": 12.5, "children": [1, 2]},   # 0: the root
        {"axis": -1, "dist": 0.0, "nodes": [0]},         # 1: leaf
        {"axis": -1, "dist": 0.0, "nodes": [1]},         # 2: leaf
    ]
    pkg = write_package(tmp_path, [node_record(), node_record()], trees=trees, roots=[0, 1, 2])
    graph = collect_path_data(pkg)

    assert graph.usable and graph.root_index == 0
    assert len(graph.trees) == 3
    assert graph.trees[0].axis == 0 and graph.trees[0].dist == 12.5
    assert graph.trees[0].children == (1, 2)
    assert graph.unreachable_trees == 0
    leaves = [graph.tree_nodes[t.first_node:t.first_node + t.node_count] for t in graph.trees[1:]]
    assert sorted(n for leaf in leaves for n in leaf) == [0, 1]


def test_a_pool_entry_nothing_points_at_is_reported_not_dropped(tmp_path):
    """Dropping one would renumber every index the engine walks; it is carried and counted."""
    trees = [
        {"axis": 0, "dist": 1.0, "children": [1, 1]},
        {"axis": -1, "dist": 0.0, "nodes": [0]},
        {"axis": -1, "dist": 0.0, "nodes": [0]},   # orphan
    ]
    pkg = write_package(tmp_path, [node_record()], trees=trees, roots=[0, 1, 2])
    graph = collect_path_data(pkg)

    assert graph.usable
    assert len(graph.trees) == 3
    assert graph.unreachable_trees == 1
    assert any("not reachable from the root" in note for note in graph.notes)


def test_a_pool_that_does_not_start_at_the_root_is_refused(tmp_path):
    """The engine starts at `nodeTree[0]`; a pool ordered otherwise would be walked wrongly."""
    pkg = write_package(tmp_path, [node_record()],
                        trees=[{"axis": -1, "dist": 0.0, "nodes": [0]}], roots=[7])
    graph = collect_path_data(pkg)
    assert not graph.usable
    assert any("engine's root" in note for note in graph.notes)


# ---- refusals --------------------------------------------------------------


def test_a_link_pointing_past_the_nodes_is_refused(tmp_path):
    pkg = write_package(tmp_path, [node_record(link_count=1, first_link=0)], [link_record(7)])
    graph = collect_path_data(pkg)
    assert not graph.usable
    assert any("points at node" in note for note in graph.notes)


def test_a_node_naming_links_it_does_not_have_is_refused(tmp_path):
    pkg = write_package(tmp_path, [node_record(link_count=4, first_link=0)], [link_record(0)])
    graph = collect_path_data(pkg)
    assert not graph.usable
    assert any("names links" in note for note in graph.notes)


def test_a_tree_leaf_naming_a_missing_node_is_refused(tmp_path):
    pkg = write_package(tmp_path, [node_record()],
                        trees=[{"axis": -1, "dist": 0.0, "nodes": [5]}], roots=[0])
    graph = collect_path_data(pkg)
    assert not graph.usable
    assert any("tree leaf" in note for note in graph.notes)


def test_a_graph_with_no_tree_is_not_usable(tmp_path):
    """Nodes the engine cannot look up spatially are no better than no nodes."""
    pkg = write_package(tmp_path, [node_record()], trees=[], roots=[])
    graph = collect_path_data(pkg)
    assert not graph.usable
    assert any("no path node tree" in note for note in graph.notes)


def test_a_node_naming_a_missing_string_is_refused(tmp_path):
    pkg = write_package(tmp_path, [node_record(names=(3, -1, -1, -1, -1))], strings=("only_one",))
    graph = collect_path_data(pkg)
    assert not graph.usable
    assert any("names string" in note for note in graph.notes)


def test_a_world_with_no_game_world_is_not_an_error(tmp_path):
    directory = tmp_path / "worldpkg" / "maps@bare.d3dbsp"
    directory.mkdir(parents=True)
    (directory / "gfxworld.json").write_text(json.dumps({
        "codportWorldPackage": 1, "asset": "gfxworld", "sourceGame": "T5",
        "name": "maps/bare.d3dbsp", "materials": [], "models": [],
    }))
    graph = collect_path_data(WorldPackage.load(directory))
    assert not graph.usable and graph.notes == []


def test_too_many_nodes_for_a_16_bit_index_is_refused(tmp_path):
    pkg = write_package(tmp_path, [node_record()], node_count=MAX_NODES + 1)
    graph = collect_path_data(pkg)
    assert not graph.usable
    assert any("16-bit node index" in note for note in graph.notes)


# ---- the side-car ----------------------------------------------------------


def test_side_car_round_trips(tmp_path):
    pkg = write_package(
        tmp_path,
        [node_record(node_type=2, names=(0, -1, -1, -1, -1), origin=(1.0, 2.0, 3.0),
                     link_count=1, first_link=0),
         node_record(origin=(4.0, 5.0, 6.0))],
        [link_record(1, dist=32.0)],
        strings=("barrier_begin",),
        trees=[{"axis": -1, "dist": 0.0, "nodes": [0, 1]}],
        roots=[0],
    )
    graph = collect_path_data(pkg)
    path = write_path_data(graph, tmp_path / "map_pathdata.bin")
    assert path is not None

    back = read_path_data(path)
    assert [n.origin for n in back.nodes] == [n.origin for n in graph.nodes]
    assert [n.names for n in back.nodes] == [n.names for n in graph.nodes]
    assert [(l.node_num, l.dist) for l in back.links] == [(1, 32.0)]
    assert back.strings == ["barrier_begin"]
    assert back.vis == graph.vis
    assert back.root_index == 0
    assert back.tree_nodes == [0, 1]


def test_an_unusable_graph_writes_nothing(tmp_path):
    assert write_path_data(PathData(), tmp_path / "map_pathdata.bin") is None
    assert not (tmp_path / "map_pathdata.bin").exists()


def test_reader_rejects_a_foreign_file(tmp_path):
    path = tmp_path / "map_pathdata.bin"
    path.write_bytes(b"NOPE" + bytes(60))
    with pytest.raises(ValueError, match="not a path data side-car"):
        read_path_data(path)


def test_the_header_is_64_bytes():
    """The world compiler reads the arrays at a fixed offset; see BSPCreator.cpp."""
    from codport.bo2.pathdata import HEADER, TREE
    assert HEADER.size == 64
    assert (NODE.size, LINK.size, TREE.size) == (76, 12, 24)


def test_black_ops_cover_node_types_are_translated(tmp_path):
    """
    The two `nodeType` enums diverge at 0x8..0xA.

    Black Ops' COVER_WIDE_RIGHT, COVER_WIDE_LEFT and COVER_PILLAR are Black Ops II's
    COVER_PILLAR, AMBUSH and EXPOSED at the same numbers, so copying the raw value changes
    what the node tells the AI to do.
    """
    pkg = write_package(tmp_path, [node_record(node_type=0x8), node_record(node_type=0x9),
                                   node_record(node_type=0xA), node_record(node_type=0x11)])
    graph = collect_path_data(pkg)
    assert graph.usable
    assert [n.type for n in graph.nodes] == [0x6, 0x7, 0x8, 0x11]


def test_a_node_type_black_ops_ii_does_not_have_is_refused(tmp_path):
    pkg = write_package(tmp_path, [node_record(node_type=0x40)])
    graph = collect_path_data(pkg)
    assert not graph.usable
    assert any("no equivalent" in note for note in graph.notes)


def test_root_count_and_report_path_data(tmp_path):
    from codport.bo2.native_world import _report_path_data
    from codport.core.errors import FindingLog

    pkg = write_package(tmp_path, [node_record(), node_record()], [link_record(1), link_record(0)])
    graph = collect_path_data(pkg)
    assert graph.usable
    assert graph.root_count == 1

    findings = FindingLog()
    _report_path_data(graph, findings)
    assert any(f.code == "WORLD_PATHDATA_PORTED" for f in findings)


