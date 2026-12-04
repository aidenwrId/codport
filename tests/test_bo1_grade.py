"""
Black Ops' colour grading carried through Black Ops II's world LUT.

Black Ops finishes the frame with a tone curve and a film grade; Black Ops II with a soft shoulder
and a 32^3 LUT. The LUT is built so that Black Ops II's final image equals Black Ops'.
"""

from __future__ import annotations

import struct

import numpy as np
import pytest

from codport.convert import bo1_grade as bg

#: zombie_coast_2's film and curve, as its vision file sets them.
COAST_2 = """
r_filmEnable                  "1"
r_sCurveEnable                "1"
/* r_filmMidStart "9" -- a commented-out tweak must not be read */
r_filmMidStart                      "0.196500"
r_filmMidEnd                        "0.343875"
r_filmDarkFeather                   "0.900000"
r_filmLightFeather                  "0.887719"
r_filmColorTemp                     "6565.9048 6565.9048 6565.9048"
r_filmSaturation                    "0.7930 0.6807 0.5895"
r_filmDarkTint                      "0.7789 0.9996 0.9996"
r_filmMidTint                       "0.9261 0.9893 0.9996"
r_filmLightTint                     "0.9996 0.9996 0.9053"
r_filmBleach                        "0.0246 0.0246 0.0246"
r_filmContrast                      "1.0000 1.0000 1.0000"
r_sCurveShoulderStrength            "0.100000"
r_sCurveLinearStrength              "0.500000"
r_sCurveLinearAngle                 "0.125000"
r_sCurveToeStrength                 "0.228772"
r_sCurveToeNumerator                "0.010000"
r_sCurveToeDenominator              "0.574988"
r_filmHue                           "0.0000 0.0000 0.0000"
"""

#: zombie_coast_poweron: a different curve and 1.5 contrast.
POWER_ON = COAST_2.replace('"0.196500"', '"0.168375"').replace('"0.343875"', '"0.161375"').replace(
    '"1.0000 1.0000 1.0000"', '"1.5011 1.5017 1.5011"').replace('"0.100000"', '"0.073688"').replace(
    '"0.228772"', '"0.148228"')

STOCK_T6 = """r_filmEnable       "1"

vc_LIB "0.000000 0.000000 0.000000 0.000000"
vc_RS "0.000000 0.000000 0.000000 0.500000"
vc_RE "1.000000 1.000000 0.500000 1.000000"
vc_SMR "1.164402 0.000000 0.000000 0.002557"
vc_SMG "0.000000 1.046842 0.000000 -0.001278"
vc_SMB "0.000000 0.000000 0.803828 -0.001278"
vc_HMR "1.063636 0.000000 0.000000 0.002557"
vc_HMG "0.000000 1.063636 0.000000 -0.001278"
vc_HMB "0.000000 0.000000 0.872727 -0.001278"
vc_MMR "1.093493 0.000000 0.000000 0.002557"
vc_MMG "0.000000 1.073900 0.000000 -0.001278"
vc_MMB "0.000000 0.000000 0.839809 -0.001278"
vc_FGM "1.000000 1.000000 1.000000 0.000000"
vc_FSM "0.212585 0.715195 0.072220 0.880859"
vc_FBM "1.000000 1.000000 1.000000 0.000000"
"""


def grade(text=COAST_2, name="zombie_coast_2"):
    return bg.Bo1Grade.from_vision(name, bg.parse_vision(text))


# ---- Black Ops' maths ------------------------------------------------------------------------


def test_vision_parsing_skips_comments():
    g = grade()
    assert g.mid_start == pytest.approx(0.1965)
    assert g.saturation == (0.793, 0.6807, 0.5895)
    assert g.toe_denominator == pytest.approx(0.574988)


def test_colour_temperature_is_identity_at_6500k():
    assert np.allclose(bg.color_temp_matrix(6500.0), np.eye(3))
    warm = bg.color_temp_matrix(4435.9473)
    assert warm[0, 0] > 1.0 > warm[2, 2]  # red up, blue down


def test_saturation_blends_toward_black_ops_luminance():
    m = bg.color_saturation_matrix(0.25)
    rgb = np.array([0.8, 0.2, 0.4])
    lum = rgb @ bg.T5_FILM_LUMA
    assert rgb @ m == pytest.approx(lum + 0.25 * (rgb - lum))


def test_the_curve_is_normalised_to_white_8():
    g = grade()
    assert bg.bo1_curve(np.array(8.0), g) == pytest.approx(1.0)
    assert bg.bo1_curve(np.array(0.0), g) == pytest.approx(0.0, abs=1e-6)
    assert bg.bo1_curve(np.array(100.0), g) == 1.0


def test_film_with_no_grade_is_identity():
    neutral = bg.Bo1Grade(mid_start=0.3, mid_end=0.6, bleach=(0, 0, 0))
    y = np.random.default_rng(0).uniform(0, 1, (50, 3))
    assert bg.bo1_film(y, neutral) == pytest.approx(y, abs=1e-9)


# ---- the LUT -----------------------------------------------------------------------------------


def test_the_shoulder_inverts():
    s = np.linspace(0, 0.99, 50)
    assert bg.t6_shoulder(bg.t6_shoulder_inverse(s)) == pytest.approx(s, abs=1e-9)


def test_black_ops_ii_reproduces_black_ops_final_image():
    """The whole point: within one 8-bit step for any scene colour."""
    g = grade()
    lut = bg.lut_from_pixels(bg.base_lut_pixels(g))
    scene = np.random.default_rng(3).uniform(0, 1, (40000, 3)) ** 2
    x = 8 * scene * scene
    err = np.abs(bg.bo1_display(x, g) - bg.t6_display(x, lut)) * 255
    assert err.mean() < 0.3
    assert err.max() < 1.5


def test_lut_image_layout():
    """1024 x 64 RGBA8: blue picks the 32-wide slice, red runs across it, green down; halves equal."""
    pixels = bg.base_lut_pixels(bg.Bo1Grade(film_enabled=False))
    assert pixels.shape == (64, 1024, 4)
    assert (pixels[:32] == pixels[32:]).all()
    assert (pixels[..., 3] == 255).all()
    # Monotone along each axis for a neutral film.
    assert (np.diff(pixels[5, 3 * 32:4 * 32, 0].astype(int)) >= 0).all()
    assert (np.diff(pixels[:32, 7 * 32 + 5, 1].astype(int)) >= 0).all()
    assert pixels[0, 0, 0] == 0 and pixels[31, 31 * 32 + 31, 2] == 255


def test_lut_iwi_header():
    pixels = bg.base_lut_pixels(grade())
    data = bg.lut_iwi(pixels)
    assert data[:4] == b"IWi\x1b"
    fmt, flags, w, h, d = struct.unpack_from("<BBHHH", data, 4)
    assert (fmt, w, h, d) == (bg.IWI_FORMAT_RGBA, 1024, 64, 1)
    assert flags & 0x02  # no mipmaps
    assert struct.unpack_from("<I", data, 32)[0] == len(data)
    assert len(data) == 64 + 1024 * 64 * 4


def test_lut_material_names_the_image_and_stock_techset():
    m = bg.lut_material("zombie_coast_lut")
    assert m["techniqueSet"] == bg.LUT_TECHSET
    assert m["textures"][0]["image"] == "zombie_coast_lut"
    assert m["textures"][0]["name"] == "colorMap2D"


# ---- the vision files --------------------------------------------------------------------------


def test_neutral_vision_is_identity_and_keeps_other_keys():
    text = bg.t6_vision(STOCK_T6)
    values = bg.parse_vision(text)
    for band in "SMH":
        assert values[f"vc_{band}MR"] == [1, 0, 0, 0]
        assert values[f"vc_{band}MG"] == [0, 1, 0, 0]
        assert values[f"vc_{band}MB"] == [0, 0, 1, 0]
    assert values["vc_FGM"][:3] == [1, 1, 1]
    assert values["vc_FSM"][3] == 1.0
    assert values["vc_RS"] == [0, 0, 0, 0.5]  # untouched
    assert text.count("vc_SMR") == 1


def test_an_identity_grade_leaves_the_lut_alone():
    c = np.random.default_rng(1).uniform(0, 1, (100, 3))
    assert bg.T6Grade().apply(c) == pytest.approx(c, abs=1e-9)


def test_a_switched_vision_is_fitted_on_top_of_the_base():
    base, power_on = grade(), grade(POWER_ON, "zombie_coast_poweron")
    fitted = bg.fit_grade(base, power_on, samples=4000)
    assert fitted.error < 2.0  # 8-bit steps; a matrix alone manages ~10
    values = bg.parse_vision(bg.t6_vision(STOCK_T6, fitted))
    assert values["vc_FGM"][:3] == pytest.approx(list(fitted.gamma), abs=1e-5)


def test_the_same_vision_fits_to_identity():
    fitted = bg.fit_grade(grade(), grade(), samples=2000)
    assert fitted.error < 0.05


# ---- which visions ---------------------------------------------------------------------------------


def test_referenced_visions_ignore_non_vision_literals(tmp_path):
    main = tmp_path / "zombie_coast.csc"
    main.write_text('level._coast_vision_set = "zombie_coast_2";\n'
                    'level._coast_power_burst_vision_set = "zombie_coast_powerOn";\n')
    other = tmp_path / "amb.gsc"
    other.write_text('self create_and_play_director_vox("water");\n')
    known = {"zombie_coast_2", "zombie_coast_poweron", "water"}
    assert bg.referenced_visions([main, tmp_path], known, "zombie_coast") == ["zombie_coast_2", "zombie_coast_poweron"]


def test_plan_prefers_the_map_vision_then_the_first_applied(tmp_path):
    vision = tmp_path / "vision"
    vision.mkdir()
    (vision / "zombie_coast_2.vision").write_text(COAST_2)
    (vision / "zombie_coast_poweron.vision").write_text(POWER_ON)
    scripts = tmp_path / "clientscripts"
    scripts.mkdir()
    (scripts / "zombie_coast.csc").write_text('a = "zombie_coast_2"; // vision\nb = "zombie_coast_poweron";\n')
    plan = bg.plan_grade("zombie_coast", tmp_path, [scripts / "zombie_coast.csc", scripts])
    assert plan.base.name == "zombie_coast_2"
    assert plan.material == "zombie_coast_lut"
    assert set(plan.visions) == {"zombie_coast", "zombie_coast_2", "zombie_coast_poweron"}
    assert plan.visions["zombie_coast"] is plan.base

    (vision / "zombie_coast.vision").write_text(POWER_ON)
    assert bg.plan_grade("zombie_coast", tmp_path, [scripts]).base.name == "zombie_coast"


def test_no_visions_no_plan(tmp_path):
    assert bg.plan_grade("mp_x", tmp_path, [tmp_path]) is None


def test_bloom_carries_black_ops_curve_exactly_when_the_breakpoint_covers_the_ldr_range():
    from codport.bo2.exposure import SCENE_SCALE
    from codport.convert import bo1_grade

    values = bo1_grade.parse_vision('r_bloomCurveLoGamma "0.6554 0.8634 0.7926 1.0"\n'
                                    'r_bloomCurveBreakpoint "1 1 1 1"\nr_bloomCurveHiGamma "1 1 1 1"\n')
    grade = bo1_grade.Bo1Grade.from_vision("v", values)
    keys = bo1_grade.t6_bloom(grade)
    assert np.allclose(keys["vc_LIG"][:3], [1 / 0.6554, 1 / 0.8634, 1 / 0.7926], rtol=1e-4)
    assert np.allclose(keys["vc_LOW"][:3], 8 * SCENE_SCALE, rtol=1e-4)
    assert np.allclose(keys["vc_LIW"], 8 * SCENE_SCALE)
    assert keys["vc_RGBH"][:3].sum() + keys["vc_RGBL"][:3].sum() == pytest.approx(3.0)
    # Black Ops' own curve: white blooms as bright as the scene's white.
    assert bo1_grade.bo1_bloom_curve(np.array([1.0]), grade, 0)[0] == pytest.approx(1.0)
    text = bo1_grade.t6_vision('vc_LIW "32 32 32 32"\n', None, keys)
    assert f'vc_LIW "{8 * SCENE_SCALE:.6f}' in text and "vc_YH" in text


def test_grade_calibration_fits_matched_shots_and_keeps_white():
    """v131 against Black Ops: greener, more saturated, brighter; a fit from the pairs corrects it."""
    import numpy as np

    from codport.convert.bo1_grade import GradeCalibration, fit_calibration

    rng = np.random.default_rng(1)
    original = rng.uniform(0.05, 0.5, (4000, 3))
    port = np.power(original / np.array([0.83, 0.8, 0.8]), 1 / np.array([0.86, 0.88, 0.85]))
    cal = fit_calibration([(port, original)])
    assert np.allclose(cal.gain, [0.83, 0.8, 0.8], atol=0.02)
    assert np.allclose(cal.gamma, [0.86, 0.88, 0.85], atol=0.02)
    assert np.allclose(cal.apply(np.ones((1, 3))), 1.0)
    assert np.allclose(cal.apply(np.zeros((1, 3))), 0.0, atol=1e-3)
    assert GradeCalibration.from_dict(cal.to_dict()) == cal
