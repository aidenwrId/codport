"""
Black Ops' own colour grading, carried into Black Ops II through the map's LUT.

Both games end the frame the same way -- a tone curve and a film grade over the lit scene --
but build it from different parts. Read out of each game's own post shaders
(code_post_gfx `bloom_apply_ldr` + `postfx_color` for Black Ops, code_post_gfx_zm
`hdr_bloom_apply` + `hdr_create_lut2dv` for Black Ops II) and the code that feeds them:

    Black Ops (RB_BloomLDR)
      x   = 8 * scene^2 + 64 * bloom                     scene = sqrt(lit * exposure / 8)
      y   = (hable(x) - E/F) / (hable(8) - E/F)          hable(x) = (x(Ax+CB)+DE) / (x(Ax+B)+DF)
      out = film(y)                                      three colour matrices (dark/mid/light,
                                                         each colour temperature x hue x
                                                         saturation, tinted, with contrast),
                                                         a bleach term, blended by luminance
                                                         (RB_SetVisionSetColorCorrection)

    Black Ops II (hdr_bloom_apply)
      g   = sqrt(4 * scene^2 + bloom)                    scene = sqrt(lit / 2^(exposure + 2))
      s   = g                               g <= 0.75
            0.75 + 0.25 (1 - e^(-4(g - 0.75)))   above   a soft shoulder
      out = LUT(s)                                       32^3, generated each frame from the
                                                         world's `lutMaterial` image through
                                                         the vision's vc_* grade

With the exposure carried over (codport.bo2.exposure) Black Ops II's scene buffer holds Black Ops'
values scaled by a fixed factor, so g^2 = SCENE_SCALE * x for Black Ops' curve input x. Every step
after that is a function of the pixel's own colour, so the whole of Black Ops' curve and film fits
in the LUT: entry s holds film(curve(shoulder^-1(s)^2 / SCENE_SCALE)). Black Ops II's grade on top
is made neutral (identity matrices, gamma 1, saturation 1), which leaves the generated LUT equal to
the image. On zombie_coast_2 the result is within one 8-bit step of Black Ops everywhere (mean 0.16).

What this leaves out: Black Ops' bloom (Black Ops II blooms with its own settings), and the 8-bit
rounding of Black Ops' intermediate buffer. A vision the map switches to for a moment (Call of the
Dead's power-on flash) is carried as the Black Ops II grade that best maps the main vision's look
onto it, and reported with its error.
"""

from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from codport.bo2.exposure import SCENE_SCALE, T6_SHOULDER_START

#: The LUT Black Ops II samples: 32 slices (blue) of 32 x 32 (red across, green down), and the
#: world's image holds two of them one above the other (hdr_create_lut2dv blends the halves).
LUT_SIZE = 32
LUT_WIDTH = LUT_SIZE * LUT_SIZE
LUT_HEIGHT = LUT_SIZE * 2

#: Stock zm_nuked's world LUT material, whose technique set every map's shares.
LUT_TECHSET = "hdr_create_lut2dv_827z0f8q"

#: Black Ops' tone curve is normalised to this white point (RB_SetFilmCurveConstants).
T5_CURVE_WHITE = 8.0

#: Black Ops' film luminance (the postfx_color shader's weights).
T5_FILM_LUMA = np.array([0.25, 0.5, 0.25])

_BRADFORD_MA = np.array([[0.8951, -0.75019997, 0.038899999], [0.26640001, 1.7135, -0.068499997],
                         [-0.16140001, 0.036699999, 1.0296]])
_BRADFORD_MI = np.array([[0.98699301, 0.43230501, -0.008529], [-0.147054, 0.51836002, 0.040043],
                         [0.159963, 0.049291, 0.96848702]])
_SRGB_TO_XYZ = np.array([[0.41240001, 0.21259999, 0.019300001], [0.3576, 0.71520001, 0.1192],
                         [0.1805, 0.0722, 0.95050001]])
_XYZ_TO_SRGB = np.array([[3.24071, -0.96925801, 0.055635199], [-1.5372601, 1.87599, -0.203996],
                         [-0.49857101, 0.041555699, 1.05707]])


# ---- Black Ops' vision -------------------------------------------------------------------------


def parse_vision(text: str) -> dict[str, list[float]]:
    """A vision file's `key "values"` pairs, block comments removed."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    out: dict[str, list[float]] = {}
    for key, value in re.findall(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s+"([^"]*)"', text, flags=re.M):
        try:
            out[key] = [float(v) for v in value.split()]
        except ValueError:
            continue
    return out


def _three(values: dict[str, list[float]], key: str, default: float) -> tuple[float, float, float]:
    v = values.get(key) or []
    if len(v) >= 3:
        return (v[0], v[1], v[2])
    if len(v) == 1:
        return (v[0], v[0], v[0])
    return (default, default, default)


def _one(values: dict[str, list[float]], key: str, default: float) -> float:
    v = values.get(key) or []
    return v[0] if v else default


@dataclass
class Bo1Grade:
    """A Black Ops vision's tone curve and film grade."""

    name: str = ""
    film_enabled: bool = True
    curve_enabled: bool = True
    mid_start: float = 0.25
    mid_end: float = 0.75
    dark_feather: float = 0.0
    light_feather: float = 0.0
    color_temp: tuple[float, float, float] = (6500.0, 6500.0, 6500.0)
    hue: tuple[float, float, float] = (0.0, 0.0, 0.0)
    saturation: tuple[float, float, float] = (1.0, 1.0, 1.0)
    dark_tint: tuple[float, float, float] = (1.0, 1.0, 1.0)
    mid_tint: tuple[float, float, float] = (1.0, 1.0, 1.0)
    light_tint: tuple[float, float, float] = (1.0, 1.0, 1.0)
    bleach: tuple[float, float, float] = (0.0, 0.0, 0.0)
    contrast: tuple[float, float, float] = (1.0, 1.0, 1.0)
    shoulder: float = 0.22
    linear_strength: float = 0.3
    linear_angle: float = 0.1
    toe: float = 0.2
    toe_numerator: float = 0.01
    toe_denominator: float = 0.3
    # r_bloom*: the remap curve (RB_SetBloomConstants), per channel r, g, b and the tint channel.
    bloom_lo_gamma: tuple[float, ...] = (1.0, 1.0, 1.0, 1.0)
    bloom_hi_gamma: tuple[float, ...] = (1.0, 1.0, 1.0, 1.0)
    bloom_breakpoint: tuple[float, ...] = (1.0, 1.0, 1.0, 1.0)
    bloom_desaturation: float = 0.0
    bloom_blur_radius: float = 1.0

    @classmethod
    def from_vision(cls, name: str, values: dict[str, list[float]]) -> "Bo1Grade":
        g = cls(name=name)
        g.film_enabled = _one(values, "r_filmEnable", 1.0) != 0.0
        g.curve_enabled = _one(values, "r_sCurveEnable", 1.0) != 0.0
        g.mid_start = _one(values, "r_filmMidStart", g.mid_start)
        g.mid_end = _one(values, "r_filmMidEnd", g.mid_end)
        g.dark_feather = _one(values, "r_filmDarkFeather", g.dark_feather)
        g.light_feather = _one(values, "r_filmLightFeather", g.light_feather)
        g.color_temp = _three(values, "r_filmColorTemp", 6500.0)
        g.hue = _three(values, "r_filmHue", 0.0)
        g.saturation = _three(values, "r_filmSaturation", 1.0)
        g.dark_tint = _three(values, "r_filmDarkTint", 1.0)
        g.mid_tint = _three(values, "r_filmMidTint", 1.0)
        g.light_tint = _three(values, "r_filmLightTint", 1.0)
        g.bleach = _three(values, "r_filmBleach", 0.0)
        g.contrast = _three(values, "r_filmContrast", 1.0)
        g.shoulder = _one(values, "r_sCurveShoulderStrength", g.shoulder)
        g.linear_strength = _one(values, "r_sCurveLinearStrength", g.linear_strength)
        g.linear_angle = _one(values, "r_sCurveLinearAngle", g.linear_angle)
        g.toe = _one(values, "r_sCurveToeStrength", g.toe)
        g.toe_numerator = _one(values, "r_sCurveToeNumerator", g.toe_numerator)
        g.toe_denominator = _one(values, "r_sCurveToeDenominator", g.toe_denominator)

        def four(key: str, default: tuple[float, ...]) -> tuple[float, ...]:
            v = values.get(key) or []
            return tuple(v[:4]) if len(v) >= 4 else default

        g.bloom_lo_gamma = four("r_bloomCurveLoGamma", g.bloom_lo_gamma)
        g.bloom_hi_gamma = four("r_bloomCurveHiGamma", g.bloom_hi_gamma)
        g.bloom_breakpoint = four("r_bloomCurveBreakpoint", g.bloom_breakpoint)
        g.bloom_desaturation = four("r_bloomTintWeights", (0.0, 0.0, 0.0, 0.0))[3]
        g.bloom_blur_radius = _one(values, "r_bloomBlurRadius", g.bloom_blur_radius)
        return g


# ---- Black Ops' film maths (OpenBLOPS com_math.cpp / rb_postfx.cpp) ----------------------------


def _quantise(m: np.ndarray) -> np.ndarray:
    """Black Ops rounds each colour matrix entry to 1/1024."""
    return np.floor((m + 0.00048828125) * 1024.0) / 1024.0


def _temp_chromaticity(temp: float) -> np.ndarray:
    """colorTempToXYZ: the CIE daylight/Planckian xy for a temperature, as (x, y, 1 - x - y)."""
    t = min(max(temp, 1650.0), 25000.0)
    t2, t3 = t * t, t * t * t
    if t >= 4000.0:
        if t >= 7000.0:
            x = -2006400000.0 / t3 + 1901800.0 / t2 + 247.48 / t + 0.23704
        else:
            x = -4607000000.0 / t3 + 2967800.0 / t2 + 99.11 / t + 0.244063
    else:
        x = -266123900.0 / t3 - 234358.0 / t2 + 877.6956 / t + 0.17991
    if t >= 4000.0:
        y = -3.0 * x * x + 2.87 * x - 0.275
    elif x > 0.50338 or t <= 2222.0:
        y = -1.1063814 * x ** 3 - 1.3481102 * x * x + 2.18555832 * x - 0.20219683
    else:
        y = -0.9549476 * x ** 3 - 1.37418593 * x * x + 2.09137015 * x - 0.16748867
    x, y = float(np.float32(x)), float(np.float32(y))
    return np.array([x, y, 1.0 - x - y])


def color_temp_matrix(temp: float) -> np.ndarray:
    """colorTempMatrix: a Bradford adaptation from 6500K to `temp`, row-vector convention."""
    reference = _temp_chromaticity(6500.0) @ _BRADFORD_MA
    target = _temp_chromaticity(temp) @ _BRADFORD_MA
    scale = np.diag(target / reference)
    m = _SRGB_TO_XYZ @ (_BRADFORD_MA @ scale @ _BRADFORD_MI) @ _XYZ_TO_SRGB
    return _quantise(m)


def color_hue_matrix(hue: float) -> np.ndarray:
    """colorHueMatrix: a rotation about the grey axis. Every Call of Duty vision surveyed uses 0."""
    if hue == 0.0:
        return np.eye(3)
    basis1 = np.array([[0.81649655, 0.0, 0.53451085], [-0.40824828, 0.70710665, 1.0555116],
                       [-0.40824828, -0.70710677, 0.14204822]])
    basis2 = np.array([[0.84678853, -0.37795621, -0.37795624], [-0.37292805, 0.33417869, -1.0800347],
                       [0.5773502, 0.5773502, 0.5773502]])
    h = math.radians(hue)
    rot = np.array([[1.0, 0.0, 0.0], [0.0, math.cos(h), -math.sin(h)], [0.0, math.sin(h), math.cos(h)]])
    return _quantise(basis1 @ rot @ basis2)


def color_saturation_matrix(saturation: float) -> np.ndarray:
    r, g = (1.0 - saturation) * 0.25, (1.0 - saturation) * 0.5
    return np.array([[r + saturation, r, r], [g, g + saturation, g], [r, r, r + saturation]])


def film_constants(grade: Bo1Grade) -> dict[str, Any]:
    """The postfx_color shader's constants, as RB_SetVisionSetColorCorrection sets them."""
    matrices = []
    for i, tint in enumerate((grade.dark_tint, grade.mid_tint, grade.light_tint)):
        m = color_temp_matrix(grade.color_temp[i]) @ color_hue_matrix(grade.hue[i])
        m = m @ color_saturation_matrix(grade.saturation[i])
        m = m * (np.array(tint) * grade.contrast[i])[None, :]
        offset = (1.0 - grade.contrast[i]) * 0.5
        # Output channel c = dot((r, g, b, 1), (m[0][c], m[1][c], m[2][c], offset)).
        matrices.append((m, offset))

    mid_start = grade.mid_start
    mid_end = grade.mid_end if mid_start <= grade.mid_end else mid_start
    dark_start = mid_start - mid_start * grade.dark_feather
    light_end = (1.0 - mid_end) * grade.light_feather + mid_end
    if dark_start == mid_start:
        dark_start -= 0.000061035156
    if mid_end == light_end:
        light_end += 0.000061035156
    s_mul = 1.0 / (mid_start - dark_start)
    e_mul = 1.0 / (light_end - mid_end)
    return {"matrices": matrices, "bleach": np.array(grade.bleach),
            "mid": (s_mul, -dark_start * s_mul, e_mul, -mid_end * e_mul)}


def bo1_film(y: np.ndarray, grade: Bo1Grade) -> np.ndarray:
    """The postfx_color pixel shader (pimp_shader_postfx_45a4d549) over [..., 3] colours."""
    if not grade.film_enabled:
        return np.clip(y, 0.0, 1.0)
    k = film_constants(grade)
    lum = y @ T5_FILM_LUMA
    inverse = (1.0 - lum)[..., None]
    s_mul, s_add, e_mul, e_add = k["mid"]
    to_mid = np.clip(lum * s_mul + s_add, 0.0, 1.0)[..., None]
    to_light = np.clip(lum * e_mul + e_add, 0.0, 1.0)[..., None]

    def apply(index: int) -> np.ndarray:
        m, offset = k["matrices"][index]
        src = k["bleach"][index] * inverse + (1.0 - k["bleach"][index]) * y
        return np.clip(src @ m + offset, 0.0, 1.0)

    dark, mid, light = apply(0), apply(1), apply(2)
    blend = dark + to_mid * (mid - dark)
    return blend + to_light * (light - blend)


def _hable(x: np.ndarray, g: Bo1Grade) -> np.ndarray:
    a, b, c, d, e, f = g.shoulder, g.linear_strength, g.linear_angle, g.toe, g.toe_numerator, g.toe_denominator
    return (x * (a * x + c * b) + d * e) / (x * (a * x + b) + d * f)


def bo1_curve(x: np.ndarray, grade: Bo1Grade) -> np.ndarray:
    """bloom_apply_ldr's tone curve (pimp_shader_hdr_f611902e), into Black Ops' 8-bit buffer."""
    if not grade.curve_enabled:
        return np.clip(x / T5_CURVE_WHITE, 0.0, 1.0)
    offset = grade.toe_numerator / grade.toe_denominator
    white = _hable(np.float64(T5_CURVE_WHITE), grade) - offset
    return np.clip((_hable(x, grade) - offset) / white, 0.0, 1.0)


def bo1_display(x: np.ndarray, grade: Bo1Grade) -> np.ndarray:
    """What Black Ops puts on screen for a pixel whose lit value times exposure is `x`."""
    return bo1_film(bo1_curve(np.maximum(x, 0.0), grade), grade)


# ---- Black Ops II's side -----------------------------------------------------------------------


def t6_shoulder(g: np.ndarray) -> np.ndarray:
    """hdr_bloom_apply's soft clip, in the square-root domain."""
    return np.where(g > T6_SHOULDER_START,
                    T6_SHOULDER_START + 0.25 * (1.0 - np.exp(-4.0 * (g - T6_SHOULDER_START))), g)


def t6_shoulder_inverse(s: np.ndarray) -> np.ndarray:
    s = np.asarray(s, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        above = T6_SHOULDER_START - np.log(np.maximum(1.0 - (s - T6_SHOULDER_START) / 0.25, 1e-12)) / 4.0
    return np.where(s > T6_SHOULDER_START, above, s)


def lut_coordinates() -> np.ndarray:
    """[32, 32, 32, 3] LUT coordinates indexed [blue, green, red]."""
    axis = np.arange(LUT_SIZE) / (LUT_SIZE - 1.0)
    b, g, r = np.meshgrid(axis, axis, axis, indexing="ij")
    return np.stack([r, g, b], axis=-1)


def t6_lut_values(grade: Bo1Grade) -> np.ndarray:
    """[32, 32, 32, 3] display values in [0, 1], indexed [blue, green, red]."""
    s = lut_coordinates()
    g = t6_shoulder_inverse(s)
    x = g * g / SCENE_SCALE
    return np.clip(bo1_display(x, grade), 0.0, 1.0)


def base_lut_pixels(grade: Bo1Grade) -> np.ndarray:
    """The world LUT image, [64, 1024, 4] RGBA8, both halves the same."""
    values = t6_lut_values(grade)
    half = np.zeros((LUT_SIZE, LUT_WIDTH, 4), dtype=np.uint8)
    for blue in range(LUT_SIZE):
        half[:, blue * LUT_SIZE:(blue + 1) * LUT_SIZE, :3] = np.round(values[blue] * 255.0)
    half[..., 3] = 255
    return np.concatenate([half, half], axis=0)


def sample_t6_lut(values: np.ndarray, s: np.ndarray) -> np.ndarray:
    """Trilinear lookup, as hdr_bloom_apply filters between texels and slices."""
    p = np.clip(s, 0.0, 1.0) * (LUT_SIZE - 1)
    i0 = np.floor(p).astype(int)
    i0 = np.minimum(i0, LUT_SIZE - 2)
    f = p - i0
    out = 0.0
    for db in (0, 1):
        for dg in (0, 1):
            for dr in (0, 1):
                w = ((f[..., 2] if db else 1 - f[..., 2]) * (f[..., 1] if dg else 1 - f[..., 1])
                     * (f[..., 0] if dr else 1 - f[..., 0]))
                out = out + w[..., None] * values[i0[..., 2] + db, i0[..., 1] + dg, i0[..., 0] + dr]
    return out


def t6_display(x: np.ndarray, lut: np.ndarray) -> np.ndarray:
    """What Black Ops II shows (no bloom) through `lut` for a pixel Black Ops' curve would see as x."""
    return sample_t6_lut(lut, t6_shoulder(np.sqrt(SCENE_SCALE * np.maximum(np.asarray(x), 0.0))))


def lut_from_pixels(pixels: np.ndarray) -> np.ndarray:
    """The top half of a base LUT image as [blue, green, red, 3] values in [0, 1]."""
    out = np.zeros((LUT_SIZE, LUT_SIZE, LUT_SIZE, 3))
    for blue in range(LUT_SIZE):
        out[blue] = pixels[:LUT_SIZE, blue * LUT_SIZE:(blue + 1) * LUT_SIZE, :3] / 255.0
    return out


# ---- the image, the material, the vision files ---------------------------------------------------


IWI_FORMAT_RGBA = 0x01
IWI_FLAGS = 0x01 | 0x02 | 0x40 | 0x80  # no picmip, no mipmaps, clamp u, clamp v


def lut_iwi(pixels: np.ndarray) -> bytes:
    """An uncompressed RGBA8 IWI v27 of the LUT."""
    height, width = pixels.shape[:2]
    body = np.ascontiguousarray(pixels, dtype=np.uint8).tobytes()
    size = 64 + len(body)
    header = (b"IWi" + bytes([27]) + struct.pack("<BBHHHf", IWI_FORMAT_RGBA, IWI_FLAGS, width, height, 1, 0.0)
              + bytes(16) + struct.pack("<8I", size, 0, 0, 0, 0, 0, 0, 0))
    return header + body


def lut_material(image: str) -> dict[str, Any]:
    """Stock zm_nuked's `zm_nuketown_lut`, naming this map's image."""
    return {
        "$schema": "http://openassettools.dev/schema/material.v1.json",
        "_game": "t6",
        "_type": "material",
        "_version": 1,
        "cameraRegion": "none",
        "constants": [],
        "contents": 1,
        "gameFlags": [],
        "layeredSurfaceTypes": 536870912,
        "sortKey": 4,
        "stateBits": [{
            "alphaTest": "disabled", "blendOpAlpha": "disabled", "blendOpRgb": "disabled",
            "colorWriteAlpha": True, "colorWriteRgb": True, "cullFace": "back",
            "depthTest": "disabled", "depthWrite": False, "dstBlendAlpha": "zero", "dstBlendRgb": "zero",
            "polygonOffset": "offset0", "polymodeLine": False, "srcBlendAlpha": "one", "srcBlendRgb": "one",
        }],
        "stateBitsEntry": [-1, -1, 0] + [-1] * 33,
        "stateFlags": 0,
        "surfaceFlags": 0,
        "surfaceTypeBits": 0,
        "techniqueSet": LUT_TECHSET,
        "textureAtlas": {"columns": 1, "rows": 1},
        "textures": [{
            "image": image, "isMatureContent": False, "name": "colorMap2D",
            "samplerState": {"clampU": True, "clampV": True, "clampW": True, "filter": "nearest",
                             "mipMap": "disabled"},
            "semantic": "color14Map",
        }],
    }


#: The vc_ keys this writes; everything else in the template (levels, reviveFX) is kept.
_NEUTRAL_KEYS = ("vc_SMR", "vc_SMG", "vc_SMB", "vc_MMR", "vc_MMG", "vc_MMB", "vc_HMR", "vc_HMG",
                 "vc_HMB", "vc_FGM", "vc_FSM", "vc_FBM")


#: Black Ops II's saturation luminance (every stock vc_FSM carries these Rec.709 weights).
T6_LUMA = np.array([0.212585, 0.715195, 0.072220])


@dataclass
class T6Grade:
    """A Black Ops II vision grade: one matrix in all three bands, per-channel gamma, saturation."""

    matrix: np.ndarray = field(default_factory=lambda: np.hstack([np.eye(3), np.zeros((3, 1))]))
    gamma: np.ndarray = field(default_factory=lambda: np.ones(3))
    saturation: float = 1.0
    error: float = 0.0
    """Mean distance from the Black Ops vision it stands for, in 8-bit steps."""

    def apply(self, c: np.ndarray) -> np.ndarray:
        """hdr_create_lut2dv on base-LUT values `c` ([..., 3], display domain) with this grade."""
        lin = np.concatenate([c * c, np.ones(c.shape[:-1] + (1,))], axis=-1) @ self.matrix.T
        lin = np.clip(lin, 0.0, 1.0)
        with np.errstate(divide="ignore", invalid="ignore"):
            lin = np.where(lin > 0.0, np.power(np.maximum(lin, 1e-30), self.gamma), 0.0)
        lum = lin @ T6_LUMA
        out = lum[..., None] + self.saturation * (lin - lum[..., None])
        return np.sqrt(np.clip(out, 0.0, 1.0))


# ---- bloom ---------------------------------------------------------------------------------------
#
# Black Ops blooms every frame (RB_BloomLDR, always run by RB_ProcessPostEffects) and adds it before its
# tone curve (bloom_apply_ldr: x = 8 scene^2 + 64 bloom). Per channel, before the blur:
#
#     downsample   d = scene^2 / 8                                  (bloom_downsample_ldr)
#     remap        lo = min(d / b, 1)^(1 / loGamma) * b              b = breakpoint * 4 / 32
#                  hi = clamp((d - b) / (1 - b))^(1 / hiGamma) * (1 - b)
#     applied      64 (lo + hi)
#
# so with y = scene^2 in [0, 1] (the LDR frame) the bloom is 8 r(y) in the units of the scene's 8 y.
# Black Ops II (RB_SetBloomRemapConstants, hdr_bloom_downsample, hdr_bloom_combine_hilo, hdr_bloom_apply)
# thresholds on luminance, then per channel levels in (vc_LIB, vc_LIW), gamma (vc_LIG), levels out
# (vc_LOB, vc_LOW), and adds hi * vc_RGBH + lo * vc_RGBL inside g = sqrt(4 scene^2 + bloom), where
# 4 scene^2 = SCENE_SCALE * x. So Black Ops' curve is Black Ops II's with the threshold open, levels in
# 0 .. 8 SCENE_SCALE (y itself), gamma 1 / loGamma and levels out to 8 SCENE_SCALE: exact whenever the
# breakpoint puts the whole LDR range in the lo segment (breakpoint >= 1; zombie_coast's is 1), fitted
# otherwise. The blur is Black Ops II's own (its two levels half and half); only its shape differs.

BLOOM_THRESHOLD = 1e-4


def bo1_bloom_curve(y: np.ndarray, grade: "Bo1Grade", channel: int) -> np.ndarray:
    """Black Ops' remap for LDR y = scene^2, in units of y (so 8 * this is added to 8 * y)."""
    d = np.asarray(y, dtype=np.float64) / 8.0
    b = min(max(grade.bloom_breakpoint[channel] * 4.0, 3.0517578e-5), 32.0) / 32.0
    lo_g = grade.bloom_lo_gamma[0] and grade.bloom_lo_gamma[channel] or 0.1
    hi_g = grade.bloom_hi_gamma[0] and grade.bloom_hi_gamma[channel] or 0.1
    lo = np.power(np.clip(d / b, 0.0, 1.0), 1.0 / lo_g) * b
    hi = np.power(np.clip((d - b) / max(1.0 - b, 1e-9), 0.0, 1.0), 1.0 / hi_g) * (1.0 - b)
    return (lo + hi) * 8.0


def t6_bloom(grade: "Bo1Grade") -> dict[str, np.ndarray]:
    """Black Ops II's bloom keys carrying `grade`'s bloom curve (see above)."""
    y = np.linspace(1e-3, 1.0, 400)
    gammas, scales = [], []
    for c in range(3):
        target = bo1_bloom_curve(y, grade, c)
        if not np.any(target > 0):
            gammas.append(1.0)
            scales.append(0.0)
            continue
        # a * y^p through the curve, in log space where it is positive.
        mask = target > 1e-9
        p, log_a = np.polyfit(np.log(y[mask]), np.log(target[mask]), 1)
        gammas.append(float(p))
        scales.append(float(np.exp(log_a)))
    top = 8.0 * SCENE_SCALE
    return {
        "vc_LIB": np.zeros(4),
        "vc_LIW": np.full(4, top),
        "vc_LIG": np.array(gammas + [1.0]),
        "vc_LOB": np.zeros(4),
        "vc_LOW": np.array([top * a for a in scales] + [0.0]),
        "vc_RGBH": np.array([0.5, 0.5, 0.5, BLOOM_THRESHOLD]),
        "vc_RGBL": np.array([0.5, 0.5, 0.5, 1.0]),
        "vc_YH": np.array([0.0, 0.0, 0.0, BLOOM_THRESHOLD]),
        "vc_YL": np.array([0.0, 0.0, 0.0, 1.0]),
    }


def t6_vision(template: str, grade: T6Grade | None = None, bloom: dict[str, np.ndarray] | None = None) -> str:
    """
    A Black Ops II vision carrying `grade`, identity when None.

    The same matrix goes in the shadow, mid and highlight slots, so the range weights (vc_RS,
    vc_RE) cannot change the result; the blend is full. Every other key in `template` is kept.
    """
    grade = grade or T6Grade()
    values: dict[str, np.ndarray] = {}
    for band in "SMH":
        for i, c in enumerate("RGB"):
            values[f"vc_{band}M{c}"] = grade.matrix[i]
    values["vc_FGM"] = np.append(grade.gamma, 0.0)
    values["vc_FSM"] = np.append(T6_LUMA, grade.saturation)
    values["vc_FBM"] = np.array([1.0, 1.0, 1.0, 0.0])
    values.update(bloom or {})

    lines, seen = [], set()
    for line in template.splitlines():
        words = line.split()
        key = words[0] if words else ""
        if key in values:
            seen.add(key)
            lines.append(f'{key} "{" ".join(f"{v:.6f}" for v in values[key])}"')
        else:
            lines.append(line)
    for key in list(_NEUTRAL_KEYS) + sorted(bloom or {}):
        if key not in seen:
            lines.append(f'{key} "{" ".join(f"{v:.6f}" for v in values[key])}"')
    if not any(line.split()[:1] == ["r_filmEnable"] for line in lines):
        lines.insert(0, 'r_filmEnable       "1"')
    return "\n".join(lines) + "\n"


def _scene_samples(samples: int, seed: int) -> np.ndarray:
    """Black Ops curve inputs spread the way a lit scene's are: log-uniform grey, tinted."""
    rng = np.random.default_rng(seed)
    grey = np.exp(rng.uniform(math.log(0.005), math.log(8.0), samples))
    return grey[:, None] * np.exp(rng.normal(0.0, 0.35, (samples, 3)))


def fit_grade(base: Bo1Grade, target: Bo1Grade, samples: int = 12000, seed: int = 7) -> T6Grade:
    """
    The Black Ops II grade taking `base`'s look (which the LUT carries) to `target`'s.

    Black Ops II grades the LUT's output, so this fits base(x) -> target(x) over scene values x:
    a linear solve for the matrix, then Levenberg-Marquardt over matrix, gamma and saturation.
    """
    x = _scene_samples(samples, seed)
    return fit_between(bo1_display(x, base), bo1_display(x, target))


def fit_between(src: np.ndarray, dst: np.ndarray) -> T6Grade:
    """The Black Ops II grade taking display values `src` ([n, 3]) closest to `dst`."""
    samples = src.shape[0]
    a = np.hstack([src ** 2, np.ones((samples, 1))])
    m0, *_ = np.linalg.lstsq(a, dst ** 2, rcond=None)
    params = np.concatenate([m0.T.ravel(), np.ones(3), [1.0]])
    lower = np.r_[[-4.0] * 12, [0.2] * 3, [0.0]]
    upper = np.r_[[4.0] * 12, [5.0] * 3, [3.0]]

    def grade_of(p: np.ndarray) -> T6Grade:
        return T6Grade(matrix=p[:12].reshape(3, 4).copy(), gamma=p[12:15].copy(), saturation=float(p[15]))

    def residual(p: np.ndarray) -> np.ndarray:
        return (grade_of(p).apply(src) - dst).ravel()

    r = residual(params)
    cost = float(r @ r)
    damping = 1e-3
    for _ in range(60):
        jac = np.empty((r.size, params.size))
        for i in range(params.size):
            step = 1e-6 * max(1.0, abs(params[i]))
            probe = params.copy()
            probe[i] += step
            jac[:, i] = (residual(probe) - r) / step
        jtj, jtr = jac.T @ jac, jac.T @ r
        improved = False
        delta = np.zeros_like(params)
        for _ in range(10):
            delta = np.linalg.solve(jtj + damping * np.diag(np.diag(jtj) + 1e-12), -jtr)
            candidate = np.clip(params + delta, lower, upper)
            rc = residual(candidate)
            if float(rc @ rc) < cost:
                params, r, cost = candidate, rc, float(rc @ rc)
                damping = max(damping / 3.0, 1e-9)
                improved = True
                break
            damping *= 4.0
        if not improved or np.abs(delta).max() < 1e-7:
            break

    grade = grade_of(params)
    grade.error = float(np.abs(grade.apply(src) - dst).mean() * 255.0)
    return grade


# ---- which visions a map uses --------------------------------------------------------------------


def source_visions(extracted: Path) -> dict[str, Path]:
    folder = Path(extracted) / "vision"
    return {p.stem.lower(): p for p in sorted(folder.glob("*.vision"))} if folder.is_dir() else {}


def referenced_visions(script_roots: list[Path], known: set[str], map_name: str = "") -> list[str]:
    """
    Vision names the scripts apply, in the order first seen (list the main client script first).

    A literal counts when its line mentions a vision or the name carries the map's prefix: Call of
    the Dead also has a `water.vision`, and its scripts' only "water" is a dialogue alias.
    """
    prefix = map_name.lower()
    found: list[str] = []
    for root in script_roots:
        root = Path(root)
        if not root.exists():
            continue
        files = [root] if root.is_file() else sorted(root.rglob("*.csc")) + sorted(root.rglob("*.gsc"))
        for path in files:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in text.splitlines():
                lowered = line.lower()
                for literal in re.findall(r'"([A-Za-z0-9_]+)"', line):
                    name = literal.lower()
                    if name not in known or name in found:
                        continue
                    if "vision" in lowered or (prefix and name.startswith(prefix)):
                        found.append(name)
    return found


@dataclass
class GradePlan:
    map_name: str
    base: Bo1Grade
    image: str
    material: str
    visions: dict[str, Bo1Grade] = field(default_factory=dict)
    """Every vision name to ship, lower-case, with the Black Ops grade it should reproduce."""


def plan_grade(map_name: str, extracted: Path, script_roots: list[Path]) -> GradePlan | None:
    """
    What to build for a Black Ops map, or None when its visions are not in the extraction.

    The base grade is the map's own vision when it has one, else the first vision its main client
    script applies (Call of the Dead: zombie_coast_2, set in zombie_coast.csc's main).
    """
    available = source_visions(extracted)
    if not available:
        return None
    referenced = referenced_visions(script_roots, set(available), map_name)
    map_key = map_name.lower()
    base_name = map_key if map_key in available else (referenced[0] if referenced else None)
    if base_name is None:
        return None

    def load(name: str) -> Bo1Grade:
        return Bo1Grade.from_vision(name, parse_vision(available[name].read_text(encoding="utf-8", errors="replace")))

    base = load(base_name)
    plan = GradePlan(map_name=map_name, base=base, image=f"{map_name}_lut", material=f"{map_name}_lut")
    plan.visions[map_key] = base
    for name in referenced:
        plan.visions[name] = load(name)
    return plan


# ---- calibration against the original -----------------------------------------------------------

#: Where a project keeps its calibration (tools/diagnostics/calibrate_grade.py writes it).
CALIBRATION_FILE = "grade_calibration.json"


@dataclass
class GradeCalibration:
    """
    A per-channel correction measured from matched screenshots (Black Ops II port against Black Ops),
    applied to the LUT's output: y = gain * x^gamma below `knee`, blended smoothly back to x at white so
    lights and the sky keep their top end. What the model above leaves between the two games -- the
    scene's level at the LUT, the bloom -- shows in the pictures, so the pictures correct it (zombie_coast
    v131: the port greener and more saturated than Black Ops, its highlights brighter).
    """

    gain: tuple[float, float, float] = (1.0, 1.0, 1.0)
    gamma: tuple[float, float, float] = (1.0, 1.0, 1.0)
    knee: float = 0.4
    pairs: int = 0
    #: Where the correction is gone: above it lamps, lanterns and lit windows keep their full brightness
    #: (v132 with the correction running to white: "the lights inside buildings and lanterns are faint").
    knee_end: float = 0.7

    def apply(self, values: np.ndarray) -> np.ndarray:
        x = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
        y = np.asarray(self.gain) * np.power(np.maximum(x, 1e-6), np.asarray(self.gamma))
        t = np.clip((x - self.knee) / max(self.knee_end - self.knee, 1e-6), 0.0, 1.0)
        t = t * t * (3.0 - 2.0 * t)
        return np.clip(y * (1.0 - t) + x * t, 0.0, 1.0)

    def to_dict(self) -> dict[str, Any]:
        return {"gain": list(self.gain), "gamma": list(self.gamma), "knee": self.knee, "knee_end": self.knee_end,
                "pairs": self.pairs}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GradeCalibration":
        return cls(tuple(float(v) for v in data["gain"]), tuple(float(v) for v in data["gamma"]),
                   float(data.get("knee", 0.4)), int(data.get("pairs", 0)), float(data.get("knee_end", 0.7)))


def fit_calibration(pairs: list[tuple[np.ndarray, np.ndarray]], knee: float = 0.4,
                    knee_end: float = 0.7) -> GradeCalibration:
    """
    Fit a GradeCalibration from (port pixels, original pixels) pairs, [N, 3] in [0, 1], of the same places.
    Matched by quantile per channel (the shots need not line up pixel for pixel), then y = gain * x^gamma in
    the log domain over the 2nd to 98th percentiles.
    """
    q = np.linspace(2, 98, 49)
    xs, ys = [], []
    for port, original in pairs:
        xs.append(np.stack([np.percentile(port[:, c], q) for c in range(3)], 1))
        ys.append(np.stack([np.percentile(original[:, c], q) for c in range(3)], 1))
    x, y = np.concatenate(xs), np.concatenate(ys)
    gain, gamma = [], []
    for c in range(3):
        keep = (x[:, c] > 1e-3) & (y[:, c] > 1e-3)
        a = np.stack([np.ones(keep.sum()), np.log(x[keep, c])], 1)
        (log_gain, g), *_ = np.linalg.lstsq(a, np.log(y[keep, c]), rcond=None)
        gain.append(float(np.exp(log_gain)))
        gamma.append(float(g))
    return GradeCalibration(tuple(gain), tuple(gamma), knee, len(pairs), knee_end)


def load_calibration(project: Path) -> GradeCalibration | None:
    import json

    path = Path(project) / "overrides" / CALIBRATION_FILE
    try:
        return GradeCalibration.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError):
        return None
