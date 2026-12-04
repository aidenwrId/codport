"""
Black Ops' creeping frost screen, baked into overlay stages (codport/convert/frost_overlay.py).

Regression for zombie_coast v50 (2026-09-25): the frost filter calls were dropped because Black
Ops II has no frost shader, and the sea no longer froze the screen.
"""

from __future__ import annotations

import numpy as np

from codport.convert.frost_overlay import STAGES, frost_coverage, plan_frost, stage_name
from codport.gsc.map_patches import MAP_PATCHES


def test_coverage_is_black_ops_own_formula():
    rgba = np.zeros((1, 4, 4), np.uint8)
    rgba[0, :, :3] = 200
    rgba[0, :, 3] = [0, 64, 191, 255]            # centre ... dense edge
    early = frost_coverage(rgba, 0.2)[0, :, 3]
    # m = saturate(5 * (2 * 0.2 + A - 1)) ^ 4: the dense edge first, the centre not yet.
    assert list(early[:2]) == [0, 0] and early[3] == 255 and 0 < early[2] < 191
    late = frost_coverage(rgba, 0.6)[0, :, 3]
    assert list(late) == [0, 64, 191, 255]        # past 0.6 the coverage is the image's own alpha
    assert (frost_coverage(rgba, 0.3)[..., :3] == 200).all()


def test_stages_and_script_agree():
    assert [stage_name(i) for i in range(len(STAGES))][0] == "codport_frost_01" and len(STAGES) == 8
    frost = next(p for p in MAP_PATCHES["zombie_coast"].scripts if getattr(p, "why", "") == "the frost overlay")
    assert '"codport_frost_0" + i' in frost.text and "i <= 8" in frost.text and "0.075" in frost.text
    assert abs(STAGES[1] - STAGES[0] - 0.075) < 1e-9


def test_only_a_map_that_eases_the_frost_filter_gets_the_overlay(tmp_path):
    (tmp_path / "clientscripts").mkdir()
    (tmp_path / "images").mkdir()
    (tmp_path / "clientscripts" / "_filter.csc").write_text("enable_filter_frost( player, filterid, opacity ) {}")
    (tmp_path / "images" / "frost_test.dds").write_bytes(b"DDS ")
    assert plan_frost(tmp_path) is None          # the library alone does not count
    (tmp_path / "clientscripts" / "zombie_coast.csc").write_text("enable_filter_frost( self, 0, self._frost_opacity );")
    plan = plan_frost(tmp_path)
    assert plan is not None and plan.stages[-1] == "codport_frost_08"
