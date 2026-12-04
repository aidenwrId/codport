"""
Traversal scripts go where the game looks for them (codport/bo2/traversals.py, output_audit).

Regression for zombie_coast v57 (2026-09-25), in game: the node animscript
`zombie_jump_up_to_climb_reverse_coast` was looked for as
`maps/mp/animscripts/traverse/zombie_jump_up_to_climb_reverse_co.gsc` and linked a stub.
"""

from __future__ import annotations

from pathlib import Path

from codport.bo2.pathdata import PathData, PathNode
from codport.bo2.traversals import traversal_script_path
from codport.validate.output_audit import check_traversal_scripts


def test_the_path_is_truncated_as_the_game_truncates_it():
    assert traversal_script_path("zombie_jump_up_to_climb_reverse_coast") == \
        "maps/mp/animscripts/traverse/zombie_jump_up_to_climb_reverse_co.gsc"
    assert traversal_script_path("zombie_zipline_traverse_lighthouse") == \
        "maps/mp/animscripts/traverse/zombie_zipline_traverse_lighthouse.gsc"


def test_a_node_whose_script_is_not_where_the_game_looks_blocks(tmp_path: Path, monkeypatch):
    raw = tmp_path / "zone_raw"
    (raw / "BSP").mkdir(parents=True)
    data = PathData(strings=["zombie_jump_up_to_climb_reverse_coast", "zombie_mantle_over_40"],
                    nodes=[PathNode(names=(-1, -1, -1, -1, 0)), PathNode(names=(-1, -1, -1, -1, 1))])
    (raw / "BSP" / "map_pathdata.bin").write_bytes(b"")
    monkeypatch.setattr("codport.bo2.pathdata.read_path_data", lambda path: data)
    full = "script,maps/mp/animscripts/traverse/zombie_jump_up_to_climb_reverse_coast.gsc\n"
    report = check_traversal_scripts(raw, full, {"scriptparsetree": {"maps/mp/animscripts/traverse/zombie_mantle_over_40.gsc"}})
    assert report["missing"] == {"zombie_jump_up_to_climb_reverse_coast":
                                 "maps/mp/animscripts/traverse/zombie_jump_up_to_climb_reverse_co.gsc"}
    fixed = "script," + traversal_script_path("zombie_jump_up_to_climb_reverse_coast") + "\n"
    assert check_traversal_scripts(raw, fixed, {"scriptparsetree": {"maps/mp/animscripts/traverse/zombie_mantle_over_40.gsc"}})["ok"]
