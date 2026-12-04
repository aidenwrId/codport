"""
World at War's film carried as Black Ops II's world LUT (codport/convert/t4_grade.py).
"""

from __future__ import annotations

import numpy as np

from codport.convert import t4_grade
from codport.convert.bo1_grade import lut_from_pixels, parse_vision, sample_t6_lut, t6_shoulder

FACTORY = """
r_glow "1"
r_filmEnable "1"
r_filmContrast "1.54"
r_filmBrightness "0.34"
r_filmDesaturation "0"
r_filmInvert "0"
r_filmLightTint "1 1 1"
r_filmDarkTint "0.27 0.343 0.273"
"""


def _grade(text=FACTORY, name="zombie_factory"):
    return t4_grade.T4Grade.from_vision(name, parse_vision(text))


def _shader(c, grade):
    """The film pass as the game runs it, from the packed constants (not the closed form)."""
    bias, base, delta = grade.constants()
    lum = (c @ np.array([0.298999995, 0.587000012, 0.114]))[..., None]
    t = c * bias[3] + lum
    return np.clip(t * (delta * lum + base) + bias[:3], 0, 1)


def test_film_matches_the_packed_shader():
    grade = _grade()
    c = np.random.default_rng(1).uniform(0, 1, (500, 3))
    assert np.allclose(t4_grade.t4_film(c, grade), _shader(c, grade), atol=1e-4)
    # closed form: lerp(c, lum, d) * contrast * (dark + (light - dark) * lum) + B
    lum = (c @ t4_grade.T4_FILM_LUMA)[..., None]
    dark = np.array(grade.dark_tint)
    expected = np.clip(c * 1.54 * (dark + (1 - dark) * lum) + 0.34 + 0.5 - 0.77, 0, 1)
    assert np.allclose(t4_grade.t4_film(c, grade), expected, atol=1e-3)


def test_disabled_film_is_identity_and_invert_inverts():
    off = _grade('r_filmEnable "0"')
    c = np.array([[0.1, 0.5, 0.9]])
    assert np.allclose(t4_grade.t4_film(c, off), c, atol=1e-3)
    inv = _grade('r_filmEnable "1"\nr_filmInvert "1"\nr_filmDesaturation "0"')
    assert np.allclose(t4_grade.t4_film(c, inv), 1 - c, atol=1e-3)


def test_lut_reproduces_world_at_war_through_black_ops_ii():
    grade = _grade()
    lut = lut_from_pixels(t4_grade.base_lut_pixels(grade))
    p = np.random.default_rng(2).uniform(0.02, 1.0, (400, 3))
    shown = sample_t6_lut(lut, t6_shoulder(t4_grade.T4_G_PER_PIXEL * p))
    assert np.abs(shown - t4_grade.t4_film(p, grade)).mean() * 255 < 2.0


def test_plan_prefers_the_createart_vision(tmp_path):
    (tmp_path / "vision").mkdir()
    (tmp_path / "vision" / "zombie.vision").write_text('r_filmEnable "1"\nr_filmDesaturation "0.4"')
    (tmp_path / "vision" / "zombie_factory.vision").write_text(FACTORY)
    art = tmp_path / "maps" / "createart"
    art.mkdir(parents=True)
    (art / "m_art.gsc").write_text('set_all_players_visionset( "zombie_factory", 0.1 );')
    (tmp_path / "maps" / "_zombiemode.gsc").write_text('visionset = "zombie";\nset_all_players_visionset( visionset, 2 );')
    plan = t4_grade.plan_grade("m", tmp_path, [art / "m_art.gsc", tmp_path / "maps"])
    assert plan.base.name == "zombie_factory" and plan.engine == "t4"
    assert set(plan.visions) == {"m", "zombie_factory", "zombie"}
    assert t4_grade.fit_grade(plan.base, plan.visions["zombie"]).error < 10
