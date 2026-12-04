"""
Black Ops II guns on Black Ops walls: chalk at the gun's true size, the model over it (v153: "all
wallbuys messed up kinda in size").
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from codport.bo2.native_world import _units_per_u
from codport.bo2.wall_chalk import render_chalk
from codport.gsc.arsenal_choice import choice_script
from tests.test_board_skin import _board_glb


def test_a_chalk_quad_says_how_many_units_its_image_spans():
    quad = SimpleNamespace(positions=[(0, 0, 0), (36, 0, 0), (36, 18, 0), (0, 18, 0)],
                           uvs=[(0, 1), (1, 1), (1, 0), (0, 0)], indices=[0, 1, 2, 0, 2, 3])
    assert abs(_units_per_u(quad) - 36.0) < 1e-6


def test_the_gun_is_drawn_at_its_true_size_on_the_wall(tmp_path):
    glb = tmp_path / "gun.glb"
    _board_glb(glb)                                     # 104 units long
    filled = np.asarray(render_chalk(glb))
    true = np.asarray(render_chalk(glb, units=208.0))  # the image spans twice the gun
    width = lambda a: np.ptp(np.nonzero(a.max(axis=0) > 40)[0])
    assert width(filled) > 400
    assert abs(width(true) - 256) < 20


def test_each_wall_moves_its_model_by_its_own_shift():
    text = choice_script(["a"], ["b"], {"ak74u_zm": "ak74u_t6_zm", "m14_zm": "m14_t6_zm"},
                         wall_shifts={"m14_zm": (2.01, 0.78, 0.59)})
    assert "level.codport_wall_shift[1] = ( 2.01, 0.78, 0.59 );" in text
    assert "level.codport_wall_shift[0]" not in text
    assert "model.origin = model.origin + anglestoforward( model.angles ) * shift[0]" in text
