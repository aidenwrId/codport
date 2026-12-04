"""The grade correction measured from frame captures (codport.convert.grade_measure)."""

from __future__ import annotations

import numpy as np
import pytest

from codport.convert import grade_measure as gm


def test_the_correction_maps_the_ports_curve_onto_the_originals():
    u = np.sqrt(gm.U_EDGES[:-1] * gm.U_EDGES[1:])
    bo1 = np.tile(np.sqrt(np.clip(u, 0, 1)) * 0.9, (3, 1))
    port = np.tile(np.sqrt(np.clip(u, 0, 1)) * 0.8 + 0.04, (3, 1))       # lifted blacks, dim top: v138's stair room
    table = gm.fit_correction(bo1, port)
    fixed = gm.apply_correction(port.T, table).T
    inside = (port[0] <= port[0].max()) & (u < 1)
    assert fixed[:, inside] == pytest.approx(bo1[:, inside], abs=2e-3)
    assert np.all(np.diff(table, axis=1) >= -1e-12)                   # monotone
    assert table[:, -1] == pytest.approx(1.0) and table[:, 0] == pytest.approx(0.0)


def test_the_lit_pass_is_the_last_full_size_one_before_bloom():
    passes = [{"pass": 0, "w": 1024, "h": 2048}, {"pass": 1, "w": 1920, "h": 1080}, {"pass": 2, "w": 1920, "h": 1080},
              {"pass": 3, "w": 960, "h": 540}, {"pass": 4, "w": 240, "h": 135}, {"pass": 5, "w": 1920, "h": 1080}]
    lit, final = gm.lit_and_final(passes)
    assert lit["pass"] == 2 and final["pass"] == 5


def test_a_saved_correction_round_trips(tmp_path):
    table = np.tile(np.linspace(0, 1, gm.TABLE_SIZE) ** 1.1, (3, 1))
    gm.save_correction(tmp_path, table, {"t5_captures": ["a"]})
    assert gm.load_correction(tmp_path) == pytest.approx(table, abs=1e-6)
    assert gm.load_correction(tmp_path / "missing") is None


def test_a_new_measurement_composes_with_the_one_the_build_carried():
    grid = np.linspace(0, 1, gm.TABLE_SIZE)
    first = np.tile(grid ** 1.2, (3, 1))
    then = np.tile(grid * 0.9, (3, 1))
    both = gm.compose_corrections(first, then)
    assert both[:, 128] == pytest.approx(0.9 * grid[128] ** 1.2, abs=1e-3)
