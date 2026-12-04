"""
World at War's colour grading, carried into Black Ops II through the map's LUT as codport.convert.bo1_grade
carries Black Ops'.

World at War has no tone curve: the lit frame is written as it is and graded by its film. Read out of the
game itself (CoDWaW.exe): the vision's film values are packed each frame into three constants
(0x6d2900, the refdef's film block at +0x5658)::

    d     = max(desaturation, 1/4096)
    bias  = (B, B, B, 1/d - 1)      B = brightness + 0.5 - 0.5 * contrast     (+1 and contrast negated: invert)
    base  = darkTint * contrast * d
    delta = (lightTint - darkTint) * contrast * d

and the post shader (code_post_gfx, the film pass every glow/film technique ends with) applies them::

    lum = dot(c, (0.299, 0.587, 0.114))
    out = (c * bias.w + lum) * (delta * lum + base) + bias.xyz
        = lerp(c, lum, d) * contrast * (darkTint + (lightTint - darkTint) * lum) + B

Black Ops II's side (bo1_grade's docstring): hdr_bloom_apply looks the LUT up at shoulder(g),
g = sqrt(4 * scene^2) with scene the lit shaders' output. The World at War photometry
(codport.bo2.t4_photometry) makes that output World at War's own pixel p, so g = 2p -- and with the
world drawn T4_GRADE_STOPS (2) darker when the grade is carried, g = p: World at War's 0..1 frame
sits on the LUT's linear part and the shoulder's start, and entry s holds film(shoulder^-1(s)).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from codport.bo2.t4_photometry import T4_GRADE_G_PER_PIXEL
from codport.convert import bo1_grade
from codport.convert.bo1_grade import (LUT_SIZE, LUT_WIDTH, T6Grade, fit_between, lut_coordinates,
                                       parse_vision, referenced_visions, source_visions, t6_shoulder_inverse)

#: World at War's film luminance (the film pass's dp3 weights).
T4_FILM_LUMA = np.array([0.299, 0.587, 0.114])
#: The smallest desaturation the game packs (0x8a1220: 1/4096).
T4_MIN_DESATURATION = 1.0 / 4096.0
#: Black Ops II's g per World at War pixel value: g = sqrt(4 * p^2), with the world drawn
#: T4_GRADE_STOPS darker than its light is encoded (codport.bo2.t4_photometry), so g = p.
T4_G_PER_PIXEL = T4_GRADE_G_PER_PIXEL


@dataclass(eq=True)
class T4Grade:
    """A World at War vision's film."""

    name: str = ""
    enabled: bool = False
    contrast: float = 1.0
    brightness: float = 0.0
    desaturation: float = 0.0
    invert: bool = False
    light_tint: tuple[float, float, float] = (1.0, 1.0, 1.0)
    dark_tint: tuple[float, float, float] = (1.0, 1.0, 1.0)
    glow: bool = False

    @classmethod
    def from_vision(cls, name: str, values: dict[str, list[float]]) -> "T4Grade":
        def one(key: str, default: float) -> float:
            v = values.get(key.lower()) or values.get(key)
            return float(v[0]) if v else default

        def three(key: str, default: float) -> tuple[float, float, float]:
            v = values.get(key.lower()) or values.get(key)
            if not v:
                return (default,) * 3
            v = list(v) + [v[-1]] * (3 - len(v))
            return float(v[0]), float(v[1]), float(v[2])

        return cls(name=name, enabled=one("r_filmEnable", 0.0) != 0.0, contrast=one("r_filmContrast", 1.0),
                   brightness=one("r_filmBrightness", 0.0), desaturation=one("r_filmDesaturation", 0.0),
                   invert=one("r_filmInvert", 0.0) != 0.0, light_tint=three("r_filmLightTint", 1.0),
                   dark_tint=three("r_filmDarkTint", 1.0), glow=one("r_glow", 0.0) != 0.0)

    def constants(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(bias, base, delta) as the game packs them; the identity film when disabled."""
        if not self.enabled:
            return np.array([0.0, 0.0, 0.0, 1.0 / T4_MIN_DESATURATION - 1.0]), np.full(3, T4_MIN_DESATURATION), \
                np.zeros(3)
        d = max(self.desaturation, T4_MIN_DESATURATION)
        scale = self.contrast * d
        b = self.brightness + 0.5 - 0.5 * self.contrast
        if self.invert:
            scale, b = -scale, b + 1.0
        dark, light = np.array(self.dark_tint), np.array(self.light_tint)
        return np.array([b, b, b, 1.0 / d - 1.0]), dark * scale, (light - dark) * scale


def t4_film(c: np.ndarray, grade: T4Grade) -> np.ndarray:
    """World at War's film pass on frame colours `c` ([..., 3], 0..1), saturated as the frame is."""
    bias, base, delta = grade.constants()
    c = np.clip(np.asarray(c, dtype=np.float64), 0.0, 1.0)
    lum = (c @ T4_FILM_LUMA)[..., None]
    return np.clip((c * bias[3] + lum) * (delta * lum + base) + bias[:3], 0.0, 1.0)


def t6_lut_values(grade: T4Grade) -> np.ndarray:
    """[32, 32, 32, 3] display values, indexed [blue, green, red]."""
    g = t6_shoulder_inverse(lut_coordinates())
    return t4_film(g / T4_G_PER_PIXEL, grade)


def base_lut_pixels(grade: T4Grade) -> np.ndarray:
    """The world LUT image, [64, 1024, 4] RGBA8, both halves the same (bo1_grade.base_lut_pixels)."""
    values = t6_lut_values(grade)
    half = np.zeros((LUT_SIZE, LUT_WIDTH, 4), dtype=np.uint8)
    for blue in range(LUT_SIZE):
        half[:, blue * LUT_SIZE:(blue + 1) * LUT_SIZE, :3] = np.round(values[blue] * 255.0)
    half[..., 3] = 255
    return np.concatenate([half, half], axis=0)


def _frame_samples(samples: int = 12000, seed: int = 7) -> np.ndarray:
    """World at War frame colours spread the way a lit scene's are."""
    rng = np.random.default_rng(seed)
    grey = np.exp(rng.uniform(np.log(0.01), np.log(1.0), samples))
    return np.clip(grey[:, None] * np.exp(rng.normal(0.0, 0.35, (samples, 3))), 0.0, 1.0)


def fit_grade(base: T4Grade, target: T4Grade) -> T6Grade:
    """The Black Ops II grade taking `base`'s film (the LUT's) to `target`'s."""
    c = _frame_samples()
    return fit_between(t4_film(c, base), t4_film(c, target))


#: Black Ops II bloom keys that switch its bloom off: World at War's glow has no counterpart there.
NO_BLOOM = {"vc_LOW": np.zeros(4), "vc_YL": np.array([0.0, 0.0, 0.0, 1.0]), "vc_YH": np.array([0.0, 0.0, 0.0, 1.0])}


def t6_bloom(grade: T4Grade) -> dict[str, np.ndarray] | None:
    """None (keep the donor's bloom) when the vision glows, else bloom off."""
    return None if grade.glow else dict(NO_BLOOM)


@dataclass
class T4GradePlan:
    map_name: str
    base: T4Grade
    image: str
    material: str
    visions: dict[str, T4Grade] = field(default_factory=dict)
    engine: str = "t4"


def plan_grade(map_name: str, extracted: Path, script_roots: list[Path],
               extra_roots: list[Path] | None = None) -> T4GradePlan | None:
    """
    What to build for a World at War map, or None when no vision it uses can be read.

    Visions come from the map's own dump first, then the mod tools' raw/vision (World at War's stock
    visions are loose files, not in a fastfile). The base is the map's own vision, else the first one
    its scripts apply (Five Nights: `visionset( "zombie_factory", 0.1 )`).
    """
    available = dict(source_visions(Path(extracted)))
    for root in extra_roots or ():
        folder = Path(root) / "vision"
        if folder.is_dir():
            for path in sorted(folder.glob("*.vision")):
                available.setdefault(path.stem.lower(), path)
    if not available:
        return None
    referenced = referenced_visions(script_roots, set(available), map_name)
    map_key = map_name.lower()
    base_name = map_key if map_key in available else (referenced[0] if referenced else None)
    if base_name is None:
        return None

    def load(name: str) -> T4Grade:
        return T4Grade.from_vision(name, parse_vision(available[name].read_text(encoding="utf-8", errors="replace")))

    base = load(base_name)
    plan = T4GradePlan(map_name=map_name, base=base, image=f"{map_name}_lut", material=f"{map_name}_lut")
    plan.visions[map_key] = base
    for name in referenced:
        plan.visions[name] = load(name)
    return plan


lut_iwi = bo1_grade.lut_iwi
lut_material = bo1_grade.lut_material
t6_vision = bo1_grade.t6_vision
