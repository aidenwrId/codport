"""
Every collision brush gets its corners (codport/bo2/brushes.py `brush_vertices`, output_audit).

Regression for zombie_coast v59 (2026-09-25), in game: an access violation at t6zm.exe 0x6b836b --
`gjk_brush_t`'s support function read the first corner of a brush with none (count 0, pointer null).
Black Ops stored no corners for 111 of Coast's brushes, 22 of them solid.
"""

from __future__ import annotations

from codport.bo2.brushes import brush_vertices


def test_a_box_brush_has_its_eight_corners():
    corners = brush_vertices((0.0, 0.0, 0.0), (2.0, 4.0, 8.0), [])
    assert len(corners) == 8
    assert (2.0, 4.0, 8.0) in [tuple(round(c, 6) for c in p) for p in corners]


def test_a_cut_brush_has_the_corners_of_the_cut():
    # The unit cube cut by the plane x + y <= 1 (normal (1,1,0)/sqrt2, distance 1/sqrt2): a triangular prism.
    s = 2 ** -0.5
    corners = brush_vertices((0.0, 0.0, 0.0), (1.0, 1.0, 1.0), [(s, s, 0.0, s)])
    rounded = {tuple(round(c, 4) for c in p) for p in corners}
    assert rounded == {(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
                       (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (0.0, 1.0, 1.0)}
