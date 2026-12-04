"""The Borderlands-style cel shading mod (codport/mods/celshade.py), run in the shader emulator."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

from codport.mods import celshade
from codport.shaders import d3d

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "diagnostics"))

pytestmark = pytest.mark.skipif(not d3d.available(), reason="needs Windows' HLSL compiler")


@pytest.fixture(scope="module")
def frames():
    import celshade_preview as preview

    colour, float_z = preview.scene(240, 136)
    return colour, float_z, preview.run(colour, float_z)


def _luma(c):
    return c @ np.array([0.299, 0.587, 0.114], np.float32)


def test_silhouettes_are_inked_on_the_near_side(frames):
    colour, float_z, shaded = frames
    # A step in depth between neighbours: the nearer pixel darkens to ink.
    near = float_z[:, 1:] > float_z[:, :-1] * 1.5
    ys, xs = np.nonzero(near)
    edge = _luma(shaded[ys, xs + 1]) < 0.35 * _luma(colour[ys, xs + 1]) + 1e-3
    assert edge.mean() > 0.6


def test_flat_surfaces_draw_no_lines(frames):
    colour, float_z, shaded = frames
    # The floor's middle band, well away from any object: brightness moves, but nothing turns to ink.
    band = (slice(120, 130), slice(10, 230))
    assert (_luma(shaded[band]) > 0.25 * _luma(colour[band])).all()


def test_glows_and_lights_stay_bright(frames):
    colour, float_z, shaded = frames
    bright = _luma(colour) > 1.2
    assert bright.any() and (_luma(shaded[bright]) > 0.9).all()


def test_the_technique_asks_for_the_frame_and_the_depth(tmp_path):
    import json

    zone_raw = celshade.write_sources(tmp_path)
    techset = json.loads((zone_raw / "techniquesets" / f"{celshade.TECHSET}.json").read_text())
    technique = next(t for t in techset["techniques"] if t)
    assert technique["flags"] & 0x40 and technique["flags"] & 0x2
    codes = {a["u"]["value"] for a in technique["passArray"][0]["args"] if a["type"] == 4}
    assert codes == {celshade.CODE_SCENE, celshade.CODE_FLOAT_Z}
    assert "techniqueset,codport_celshade" in (tmp_path / "zone_source" / "mod.zone").read_text()


def test_the_client_script_drives_black_ops_ii_filters():
    text = celshade.client_script()
    assert "@" not in text
    for call in ("map_material(", "set_filter_pass_material(", "set_filter_pass_constant(",
                 "set_filter_pass_enabled(", "getlocalplayers()"):
        assert call in text
    assert f'map_material( {celshade.MATERIAL_ID}, "{celshade.MATERIAL}" )' in text
