"""
The LODs a port keeps cover the distances the dropped ones did.

Regression for zombie_coast v50 (2026-09-25): 160 models kept only LOD 0 at its own distance, so
zombies vanished at 300 units (source 6,000-10,000) and the ship's windows at 500 (source 4,000).
"""

from __future__ import annotations

import json

from codport.codir.model import Lod
from codport.convert.models import LEVEL_KEY, extend_lod_ranges
from codport.validate.output_audit import check_model_draw_distance

SOURCE = [Lod(level=0, distance=300.0), Lod(level=1, distance=600.0),
          Lod(level=2, distance=900.0), Lod(level=3, distance=10315.99)]


def _entry(level, distance):
    return {"distance": distance, "file": f"model_export/m_lod{level}.glb", LEVEL_KEY: level}


def test_a_lone_lod0_draws_to_the_last_source_distance():
    out = extend_lod_ranges([_entry(0, 300.0)], SOURCE)
    assert out == [{"distance": 10315.99, "file": "model_export/m_lod0.glb"}]


def test_a_dropped_middle_lod_is_covered_by_the_one_before_it():
    out = extend_lod_ranges([_entry(0, 300.0), _entry(2, 900.0)], SOURCE)
    assert [e["distance"] for e in out] == [600.0, 10315.99]


def test_a_promoted_lod_reaches_the_end_too():
    out = extend_lod_ranges([_entry(1, 600.0)], SOURCE)
    assert [e["distance"] for e in out] == [10315.99]


def test_nothing_changes_when_every_lod_is_kept():
    kept = [_entry(i, lod.distance) for i, lod in enumerate(SOURCE)]
    assert [e["distance"] for e in extend_lod_ranges(kept, SOURCE)] == [l.distance for l in SOURCE]


def test_the_audit_blocks_a_model_culled_before_its_source(tmp_path):
    port, source = tmp_path / "port", tmp_path / "source"
    port.mkdir(), source.mkdir()
    (source / "p_zom_ship_window_01.json").write_text(json.dumps({"lods": [{"distance": d} for d in (500, 1000, 2000, 4000)]}))
    (port / "p_zom_ship_window_01.json").write_text(json.dumps({"lods": [{"distance": 500}]}))
    report = check_model_draw_distance(port, source)
    assert not report["ok"] and report["culled_early"][0]["source"] == 4000
    (port / "p_zom_ship_window_01.json").write_text(json.dumps({"lods": [{"distance": 4000}]}))
    assert not check_model_draw_distance(port, source)["ok"]   # no wide-view margin
    from codport.bo2.native_world import FOV_LOD_COMPENSATION

    (port / "p_zom_ship_window_01.json").write_text(json.dumps({"lods": [{"distance": 4000 * FOV_LOD_COMPENSATION}]}))
    assert check_model_draw_distance(port, source)["ok"]
