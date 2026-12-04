"""
A Black Ops 3D technique set carried to Black Ops II with its own shaders: every pass Black Ops II
draws a model with, each one Black Ops' own vertex and pixel shader translated
(`codport.shaders.hlsl3d`), compiled, and bound to where Black Ops II keeps what Black Ops read.

**Techniques.** Black Ops has 130 technique slots and Black Ops II 36 (both lists read out of the
executables: BlackOps.exe's r_showTechnique names, OAT's techniqueTypeNames). A Black Ops II slot
takes the Black Ops technique of the same name; Black Ops II's square and round spot lights are
Black Ops' spot light, and a "dlight glight" slot falls back to the technique without them. A slot
Black Ops' set leaves empty stays empty; one that cannot be carried keeps the technique of the
stock set the material would otherwise draw with, so no pass is ever missing.

**Inputs, read out of both games' own lprobe shaders (2026-09-29).** The two engines feed a model
shader nearly the same things by the same names -- the fog constants and formula, the sun,
lightingLookupScale, hdrControl0, the hero lighting, the 4x4x4 light-grid cube (modelLightingSampler,
code texture 3 at t13; carried exactly by `codport.bo2.lightgrid`), the reflection probe (t15, which
the engine binds when customSamplerFlags bit 0 is set) and the sun shadow map (code texture 6 at t9,
a comparison sampler). Where they differ:

* the vertex: Black Ops packs its texture coordinate as two float16 in a UBYTE4 and its normal and
  tangent as offset bytes with a scale in w; Black Ops II hands the shader a float2 and signed
  bytes read as UNORM. The vertex adapter re-encodes exactly what Black Ops' vertex shader decodes,
  so the translated decode reproduces Black Ops' values (a half-float texture coordinate, as Black
  Ops had it);
* baseLightingCoords is Black Ops II's gridLightingCoordsAndVis;
* the probe: Black Ops' cube is gamma-encoded (the shader squares it); a port's is stored linear
  (`codport.bo2.reflection_probe`) and read as rgb / a -- the adapter takes the square root back;
* sunSpecular: Black Ops II has none; the sun's diffuse colour stands in.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from codport.shaders import d3d
from codport.shaders.hlsl3d import (Constant, Sampler, canonical_usage, order_usages, translate_stage)
from codport.shaders.sm3 import ctab_defaults, read_sm3
from codport.shaders.translate import Binding, TranslateError, r_hash

_DATA = Path(__file__).parent

#: Black Ops II's technique slots (OAT TechsetConstantsT6.h techniqueTypeNames).
T6_TECHNIQUES = [
    "depth prepass", "build shadowmap depth", "unlit", "emissive", "lit", "lit sun", "lit sun shadow",
    "lit spot", "lit spot shadow", "lit spot square", "lit spot square shadow", "lit spot round",
    "lit spot round shadow", "lit omni", "lit omni shadow", "lit dlight glight", "lit sun dlight glight",
    "lit sun shadow dlight glight", "lit spot dlight glight", "lit spot shadow dlight glight",
    "lit spot square dlight glight", "lit spot square shadow dlight glight", "lit spot round dlight glight",
    "lit spot round shadow dlight glight", "lit omni dlight glight", "lit omni shadow dlight glight",
    "light spot", "light omni", "fakelight normal", "fakelight view", "sunlight preview", "case texture",
    "solid wireframe", "shaded wireframe", "debug bumpmap", "debug performance",
]


@lru_cache(maxsize=1)
def t5_techniques() -> list[str]:
    """Black Ops' 130 technique slots, in order (read out of BlackOps.exe)."""
    return json.loads((_DATA / "t5_techniques.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def bo2_layout() -> dict[str, Any]:
    """Black Ops II's code constants: name -> buffer, byte offset, size and argument (bo2_layout_gen.py)."""
    return json.loads((_DATA / "bo2_layout.json").read_text(encoding="utf-8"))


def t5_candidates(t6_index: int) -> list[int]:
    """The Black Ops techniques a Black Ops II slot takes, best first."""
    names = t5_techniques()
    name = T6_TECHNIQUES[t6_index]
    tries = [name, name.replace(" square", "").replace(" round", "")]
    tries.append(tries[-1].replace(" dlight glight", ""))
    if name == "emissive":
        # Black Ops II draws an unlit set's material in its emissive slot; Black Ops drew the same material with
        # its unlit (or lit) technique when the set has no emissive one -- mc_unlit_replace, the lamp shades,
        # fell to Black Ops II's stock unlit shader and came out 2.7x dim (v140 captures).
        tries += ["unlit", "lit"]
    out: list[int] = []
    for n in tries:
        if n in names and names.index(n) not in out:
            out.append(names.index(n))
    return out


#: Engine textures by Black Ops sampler name: (register, dimension, code texture id, comparison, adapter).
CODE_SAMPLERS = {
    "modelLightingSampler": (13, "3d", 3, False, ""),
    "reflectionProbeSampler": (15, "cube", None, False, "codport_bo1_probe"),
    "shadowmapSamplerSun": (9, "2d", 6, True, ""),
    "shadowmapSamplerSpot": (10, "2d", 7, True, ""),
    "dlightAttenuationSampler": (11, "2d", 16, False, ""),
    "attenuationSampler": (12, "2d", 15, False, ""),
    # The frame and its depth, for refraction and water depth (Black Ops' cod7water): Black Ops II's
    # resolved post-sun copy (code texture 9) and float z (18), bound at any free register. A technique
    # that reads them must say so in its flags (TECHNIQUE_FLAGS_FOR_CODE) or the engine never makes them.
    # Black Ops II encodes both differently (its own cod7watershore): float z holds zNear / z and the
    # resolved scene reads linear as t^2 * hdrControl0.z, where Black Ops' read z and t^2 / hdrControl0.x.
    "refractMap": (None, "2d", 9, False, "codport_bo1_refract"),
    "floatZSampler": (None, "2d", 18, False, "codport_bo1_floatz"),
    # The world's outdoor mask (code texture 17), read through worldOutdoorLookupMatrix.
    "outdoorMapSampler": (None, "2d", 17, False, ""),
}
RESERVED_REGISTERS = {r for r, *_ in CODE_SAMPLERS.values() if r is not None}
#: Technique flag bits for the code textures a technique reads (read off every stock technique set:
#: resolved post-sun 0x1, resolved scene 0x2, float z 0x40).
TECHNIQUE_FLAGS_FOR_CODE = {9: 0x1, 10: 0x2, 18: 0x40}
#: Material constants a Black Ops material may leave out, with the value its material template gives
#: (envMapParms: 443 of zombie_coast's materials carry exactly this).
#: World at War's `destructibleParms` fades a destructible's vertex alpha (`alpha * (1 - .z)`,
#: vs_cooktorrance_dtex); every intact object reads zero. Black Ops' shaders never name it.
DEFAULT_CONSTANTS = {"envMapParms": (1.0, 1.0, 1.0, 1.0), "destructibleParms": (0.0, 0.0, 0.0, 0.0)}
PROBE_REGISTER = 15

#: The code constants Black Ops' water shaders read their Gerstner waves from, and the dvars' defaults.
WATER_WAVE_CONSTANTS = {f"postFxControl{i}" for i in range(7)}
WATER_WAVE_DEFAULTS = {"r_waterWaveAngle": (0.0, 0.0, 0.0, 0.0), "r_waterWaveWavelength": (1.0, 1.0, 1.0, 1.0),
                       "r_waterWaveAmplitude": (0.0, 0.0, 0.0, 0.0), "r_waterWavePhase": (0.0, 0.0, 0.0, 0.0),
                       "r_waterWaveSteepness": (0.0, 0.0, 0.0, 0.0), "r_waterWaveSpeed": (1.0, 1.0, 1.0, 1.0)}

#: Material textures a Black Ops set binds that its materials may leave out, and the engine image Black Ops
#: drew in their place: no occlusion map is no occlusion (the hero weapon sets, whose materials carry none).
DEFAULT_TEXTURES = {"occMap": "$white",
                    # Black Ops' dynamic terrain scorch: its weight is a vertex stream Black Ops II's
                    # world vertex lacks (zero: never scorched), so the image is never seen.
                    "terrainScorchTextureSampler0": "$black",
                    # A layer multiplied over the glow sets' colour, which their materials leave out: white is
                    # no change. A cloth char mask, only seen when a character burns (_characterCharredAmount).
                    "subLayerMultiply": "$white", "clothcharrMaskMap_": "$black",
                    # World at War's charred cloth colour (its character sets, 67 zombie bodies on Five Nights):
                    # only drawn where the char mask above marks a burn, and that mask is black. Black Ops'
                    # shaders never name it.
                    "clothcharrColorMap_": "$black", "clothcharrNormalMap_": "$identitynormalmap",
                    "clothcharrSpecularMap_": "$black"}

#: Black Ops constants Black Ops II keeps under another name.
#: The fx omni lights by the user's eye against Black Ops (v132: Quick Revive's and Stamin-Up's pools "too
#: bright, make it better fading"): their colour at this level, their reach at this share of the radius.
GLIGHT_LEVEL = 0.6
GLIGHT_REACH = 0.85


@dataclass(frozen=True)
class ConstantTransform:
    """
    A code constant the two engines fill differently. `hlsl` gives Black Ops' value from Black Ops II's
    constants, each named in braces (`{glightFallOffs}` reads Black Ops II's own); `inverse` gives, from a
    Black Ops value, the Black Ops II constants that produce it (the harness writes them); `negative`
    keeps the harness's Black Ops value in the range the engine fills it with.
    """

    hlsl: str
    inverse: Any
    negative: bool = False
    #: A value Black Ops' engine always filled (the harness feeds Black Ops the same).
    fixed: tuple[float, float, float, float] | None = None


#: Black Ops' frame units in the port's. Both games write a lit pixel as sqrt(saturate(light * exposure)), and
#: the port's exposure is Black Ops' POST_OFFSET_STOPS darker (codport.bo2.exposure; its LUT undoes it). But a
#: Black Ops shader that writes a colour without the exposure -- mc_unlit_replace's vertcolorsimple writes its
#: texture straight out, which is how Black Ops' lamp shades glow (decoded light 11.7 at the stair room's
#: brightest pixels) -- landed in the port POST_OFFSET_STOPS off: under Black Ops II's stock unlit shader the
#: shades came out 2.7x dim (captured, v140). So a ported shader is fed Black Ops' own exposure and its colour
#: taken into the port's units at the end: the same result for lit output (except that highlights now clip where
#: Black Ops' did), the right one for everything written without the exposure.
from codport.bo2.exposure import POST_OFFSET_STOPS as _POST_OFFSET_STOPS  # noqa: E402

EXPOSURE_SCALE = 2.0 ** _POST_OFFSET_STOPS
OUTPUT_SCALE = 2.0 ** (-_POST_OFFSET_STOPS / 2.0)
#: OFF, by what the game drew (v141-v142): with it, Black Ops' bright effects -- George's white intro spray on
#: the water, fire, flares -- came out dim to dark grey where v138-v140 drew them white as Black Ops does, and the
#: lamp shades stayed dimmer than Black Ops' (0.45 against 0.66 at the brightest 0.1%). The reasoning above holds for
#: lit output, which is the same either way; for colour written without the exposure the games evidently do not
#: relate as reasoned, and the measurement wins.
FRAME_UNITS_RESCALE = False
#: Blend states whose source colour is a factor on the frame, not a colour in it: not rescaled.
MULTIPLY_BLENDS = {("destcolor", None), ("invdestcolor", None), (None, "srccolor"), (None, "invsrccolor"),
                   ("zero", "srccolor")}


def is_multiply_blend(state: dict[str, Any] | None) -> bool:
    src, dst = str((state or {}).get("srcBlendRgb") or "").lower(), str((state or {}).get("dstBlendRgb") or "").lower()
    return any((a is None or a == src) and (b is None or b == dst) for a, b in MULTIPLY_BLENDS)


#: The four fx omni lights (glight): Black Ops fades each by saturate(d^2 * f + 1), f = -1 / radius^2; Black
#: Ops II hands its own shaders f = -1 / radius for saturate(d * f + 1)^2 (stock wpc_lit technique 15). Read
#: as it came, a light faded out within a few units: v131's Stamin-Up lit nothing.
#: The primary lights (lit omni / spot): Black Ops' shader fades by saturate(d * A.xy + A.zw) (lightFallOffA:
#: the two scales, then the two biases); Black Ops II keeps the scales in lightFallOffA.zw and the biases in
#: lightFallOffB.zw (stock wpc_lit technique 13). Read as it came, the fade was ~0 and the map's lamps and
#: lanterns lit almost nothing beyond the lightmap (v132: "lights inside buildings and lanterns are faint").
CONSTANT_TRANSFORMS: dict[str, ConstantTransform] = {
    "glightFallOffs": ConstantTransform(f"-({{glightFallOffs}} * {{glightFallOffs}}) * {GLIGHT_REACH ** -2:.6f}",
                                        lambda v: {"glightFallOffs": ((-v).clip(0.0) * GLIGHT_REACH ** 2) ** 0.5},
                                        negative=True),
    **{name: ConstantTransform(f"({{{name}}} * {GLIGHT_LEVEL:.6f})", lambda v, n=name: {n: [x / GLIGHT_LEVEL for x in v]})
       for name in ("glightReds", "glightGreens", "glightBlues")},
    # Captured (tools/gfxcap, zombie_coast, 9,707 omni draws): Black Ops fed (1, -1/radius, 0, 1); Black Ops II
    # holds -1/radius in lightFallOffA.w and (0, 1) in lightFallOffB.zw, with 4096 in lightFallOffA.z -- which
    # the earlier float4(A.zw, B.zw) handed the shader as its first scale (perks and lamps too bright, v171).
    "lightFallOffA": ConstantTransform("float4(1.0, {lightFallOffA}.w, {lightFallOffB}.zw)",
                                       lambda v: {"lightFallOffA": [0.0, 0.0, 4096.0, v[1]],
                                                  "lightFallOffB": [0.0, 0.0, v[2], v[3]]},
                                       fixed=(1.0, -0.01, 0.0, 1.0)),
    # Black Ops scales the primary light by a polynomial in distance (lightAttenuation: a + b d + c d^2),
    # from the light's `attenuation`, (1, 0, 0) on every spot and omni light of zombie_coast; Black Ops II
    # never writes that constant for a primary light (R_SetLightProperties), so it read 0 and lit nothing.
    "lightAttenuation": ConstantTransform("float4(1.0, 0.0, 0.0, 0.0)", lambda v: {},
                                          fixed=(1.0, 0.0, 0.0, 0.0)),
    # Captured (tools/gfxcap, 16 frames of zombie_coast): Black Ops fed every non-hero lit shader lightHeroScale
    # (1, 1, 1, 1); Black Ops II's own constant of that name was (0.393, 0.393, 1, 1) on some draws, and the
    # ported shaders read it -- models 61% darker than Black Ops drew them.
    "lightHeroScale": ConstantTransform("float4(1.0, 1.0, 1.0, 1.0)", lambda v: {},
                                        fixed=(1.0, 1.0, 1.0, 1.0)),
}

#: Black Ops' spot-light shaders (those reading lightConeControl2) take the primary light's fade and cone in
#: another layout, all from one falloff k per light. Captured (tools/gfxcap, zombie_coast, 1,481 spot draws,
#: 22 lights): Black Ops fed lightFallOffA (1, -k, -k, -1/radius), lightFallOffB (0, k, k, 1),
#: lightConeControl2 (((k-1)/k)^2, 1, -2, 3) and the cookie slide (0.5, 0, 0, 0.5); an omni light through the
#: same shader has k = 0, cone control 1 (1, -1, 1, 0) and 2 (0, 0, -2, 3). Black Ops II holds
#: (-k, -k, 4096, -1/radius), (k, k, 0, 1), no cone control 2 (zeros), cone control 1 (2, -0.5, 1, 1) and the
#: cookie as (0, 0.5, 0.5, 0). Read as they came, the perk machines' and Pack-a-Punch's spot lights lost
#: their cone and fade and flooded them ("perks too bright", the blown-out Pack-a-Punch sign).
_K = "{lightFallOffB}.x"
SPOT_CONSTANT_TRANSFORMS: dict[str, ConstantTransform] = {
    "lightFallOffA": ConstantTransform("float4(1.0, {lightFallOffA}.x, {lightFallOffA}.y, {lightFallOffA}.w)",
                                       lambda v: {"lightFallOffA": [v[1], v[2], 4096.0, v[3]]},
                                       fixed=(1.0, -4.0, -4.0, -0.003)),
    "lightFallOffB": ConstantTransform("float4({lightFallOffB}.z, {lightFallOffB}.x, {lightFallOffB}.y, {lightFallOffB}.w)",
                                       lambda v: {"lightFallOffB": [v[1], v[2], v[0], v[3]]},
                                       fixed=(0.0, 4.0, 4.0, 1.0)),
    "lightConeControl2": ConstantTransform(
        f"float4({_K} > 0.0 ? (({_K} - 1.0) / {_K}) * (({_K} - 1.0) / {_K}) : 0.0, {_K} > 0.0 ? 1.0 : 0.0, -2.0, 3.0)",
        lambda v: {}, fixed=(0.5625, 1.0, -2.0, 3.0)),
    "lightConeControl1": ConstantTransform(f"({_K} > 0.0 ? {{lightConeControl1}} : float4(1.0, -1.0, 1.0, 0.0))",
                                           lambda v: {"lightConeControl1": list(v)}, fixed=(2.0, -0.5, 1.0, 1.0)),
    "lightSpotCookieSlideControl": ConstantTransform("{lightSpotCookieSlideControl}.yxwz",
                                                     lambda v: {"lightSpotCookieSlideControl": [v[1], v[0], v[3], v[2]]}),
}


def constant_transform(name: str, spot: bool) -> ConstantTransform | None:
    """The conversion for a code constant, by the kind of Black Ops shader reading it (see SPOT_CONSTANT_TRANSFORMS)."""
    if spot and name in SPOT_CONSTANT_TRANSFORMS:
        return SPOT_CONSTANT_TRANSFORMS[name]
    return CONSTANT_TRANSFORMS.get(name)


if FRAME_UNITS_RESCALE:
    CONSTANT_TRANSFORMS["hdrControl0"] = ConstantTransform(
        f"float4({{hdrControl0}}.x * {EXPOSURE_SCALE!r}, 0.0, 0.0, 0.0)",
        lambda v: {"hdrControl0": [v[0] / EXPOSURE_SCALE, 0.0, EXPOSURE_SCALE / v[0], EXPOSURE_SCALE / v[0]]})

CONSTANT_ALIASES = {"baseLightingCoords": "gridLightingCoordsAndVis", "sunSpecular": "sunDiffuse",
                    "lightSpecular": "lightDiffuse", "dlightSpecular": "dlightDiffuse",
                    "__characterCharredAmount": "_characterCharredAmount"}
#: $Globals: gameTime at offset 0, as Black Ops II's own shaders read it; material constants after it.
GLOBALS_BUFFER = 2
GAME_TIME = ("gameTime", 0, 16777241)

VERTEX_STRUCT = """struct VertexInput
{
\tfloat4 position : POSITION;
\tfloat4 color : COLOR0;
\tfloat2 uv : TEXCOORD0;
\tfloat3 normal : NORMAL;
\tfloat3 tangent : TEXCOORD2;
};"""

VERTEX_PRELUDE = """// Black Ops II's signed bytes read as UNORM (its own vertex shaders' unpack).
float3 codport_bo2_unpack(float3 v) { return v >= 0.5 ? v * 2.0 - 2.0 : v * 2.0; }
// ... as Black Ops' offset bytes: its shader reads v * (1/127) - 1, scaled by w * (1/255) + 0.753.
float4 codport_bo1_normal(float3 v) { return float4((codport_bo2_unpack(v) + 1.0) * 127.0, 63.0); }
// A float as the IEEE half Black Ops stored, rounded to nearest.
uint codport_half(float f)
{
\tuint u = asuint(f) + 0x1000;
\tuint s = (u >> 16) & 0x8000;
\tint e = int((u >> 23) & 0xff) - 112;
\tif (e <= 0) return s;
\tif (e >= 31) return s | 0x7bff;
\treturn s | (uint(e) << 10) | ((u >> 13) & 0x3ff);
}
// Black Ops' texture coordinate: v in bytes x (low) and y, u in z (low) and w.
float4 codport_bo1_uv(float2 uv)
{
\tuint u = codport_half(uv.x);
\tuint v = codport_half(uv.y);
\treturn float4(v & 255, v >> 8, u & 255, u >> 8);
}"""

#: Adapters that read Black Ops II's per-scene constants (cb0): emitted only where their sampler is used.
#: zNear is PerSceneConsts row 58 (offset 928), hdrControl0 row 20 (offset 320).
ADAPTER_CODE = {
    "codport_bo1_floatz": "// Black Ops' float z is the depth; Black Ops II's holds zNear / depth.\n"
                          "float4 codport_bo1_floatz(float4 t) { return (_cb0[58].x / max(abs(t.x), 1.0e-9)).xxxx; }",
    "codport_bo1_refract": "// Black Ops reads the frame as t^2 / hdrControl0.x, Black Ops II as t^2 * hdrControl0.z.\n"
                           "float4 codport_bo1_refract(float4 t) "
                           "{ return float4(t.rgb * sqrt(max(_cb0[20].z * _cb0[20].x, 0.0)), t.a); }",
}

PIXEL_PRELUDE = """// A port's probe is stored linear and read as rgb / a; Black Ops' shader squares a gamma-encoded one.
float4 codport_bo1_probe(float4 t) { return float4(sqrt(max(t.rgb / max(t.a, 1.0e-6), 0.0)), 1.0); }"""

#: Black Ops' world lightmaps, packed by the port into the one lightmap image Black Ops II binds for a
#: world surface (t13, customSamplerFlags bit 1) as their own bytes (codport.convert.lightmap_t5,
#: pack_bo1_lightmaps: one page wide, three tall, RGBA8 -- Black Ops II will not load an image over
#: 16 MB). Each fetch reads the four texels around the coordinate, decodes them as Black Ops' hardware
#: decoded its R5G6B5, G16R16 and DXT1 images, and filters them bilinearly, clamped to the image.
LIGHTMAP_REGISTER = 13
LIGHTMAP_SAMPLERS = {"lightmapSamplerSecondary": "codport_lm_secondary",
                     "lightmapSamplerSecondaryB": "codport_lm_secondaryB",
                     "lightmapSamplerPrimary": "codport_lm_primary"}
LIGHTMAP_FLAG = 2
LIGHTMAP_PRELUDE = """uint4 codport_lm_bytes(Texture2D t, int2 p)
{
	return uint4(t.Load(int3(p, 0)) * 255.0 + 0.5);
}
int codport_lm_page(Texture2D t)
{
	uint w, h;
	t.GetDimensions(w, h);
	return int(w);
}
// Texel p of Black Ops' secondary (page wide, two pages tall): its R5G6B5 word, decoded.
float3 codport_lm_sec_texel(Texture2D t, int2 p, int page)
{
	p = clamp(p, int2(0, 0), int2(page - 1, 2 * page - 1));
	int upper = p.y >= page ? 1 : 0;
	uint4 b = codport_lm_bytes(t, int2(p.x, p.y - upper * page));
	uint v = upper ? (b.z | (b.w << 8)) : (b.x | (b.y << 8));
	return float3((v >> 11) & 31, (v >> 5) & 63, v & 31) / float3(31.0, 63.0, 31.0);
}
// Texel p of secondaryB (one page): its two 16-bit words.
float2 codport_lm_secb_texel(Texture2D t, int2 p, int page)
{
	p = clamp(p, int2(0, 0), int2(page - 1, page - 1));
	uint4 b = codport_lm_bytes(t, int2(p.x, p.y + page));
	return float2(b.x | (b.y << 8), b.z | (b.w << 8)) / 65535.0;
}
// Texel p of primary (two pages square): its green.
float codport_lm_prim_texel(Texture2D t, int2 p, int page)
{
	p = clamp(p, int2(0, 0), int2(2 * page - 1, 2 * page - 1));
	uint4 b = codport_lm_bytes(t, int2(p.x >> 1, (p.y >> 1) + 2 * page));
	uint k = uint(p.x & 1) + 2 * uint(p.y & 1);
	return (k == 0 ? b.x : k == 1 ? b.y : k == 2 ? b.z : b.w) / 255.0;
}
void codport_lm_grid(float2 uv, float2 size, out int2 p, out float2 f)
{
	float2 xy = uv * size - 0.5;
	float2 fl = floor(xy);
	p = int2(fl);
	f = xy - fl;
}
float4 codport_lm_secondary(Texture2D t, SamplerState s, float4 c, float lod)
{
	int page = codport_lm_page(t);
	int2 p; float2 f;
	codport_lm_grid(c.xy, float2(page, 2 * page), p, f);
	float3 a = lerp(codport_lm_sec_texel(t, p, page), codport_lm_sec_texel(t, p + int2(1, 0), page), f.x);
	float3 b = lerp(codport_lm_sec_texel(t, p + int2(0, 1), page), codport_lm_sec_texel(t, p + int2(1, 1), page), f.x);
	return float4(lerp(a, b, f.y), 1.0);
}
float4 codport_lm_secondaryB(Texture2D t, SamplerState s, float4 c, float lod)
{
	int page = codport_lm_page(t);
	int2 p; float2 f;
	codport_lm_grid(c.xy, float2(page, page), p, f);
	float2 a = lerp(codport_lm_secb_texel(t, p, page), codport_lm_secb_texel(t, p + int2(1, 0), page), f.x);
	float2 b = lerp(codport_lm_secb_texel(t, p + int2(0, 1), page), codport_lm_secb_texel(t, p + int2(1, 1), page), f.x);
	return float4(lerp(a, b, f.y), 1.0, 1.0);
}
float4 codport_lm_primary(Texture2D t, SamplerState s, float4 c, float lod)
{
	int page = codport_lm_page(t);
	int2 p; float2 f;
	codport_lm_grid(c.xy, float2(2 * page, 2 * page), p, f);
	float a = lerp(codport_lm_prim_texel(t, p, page), codport_lm_prim_texel(t, p + int2(1, 0), page), f.x);
	float b = lerp(codport_lm_prim_texel(t, p + int2(0, 1), page), codport_lm_prim_texel(t, p + int2(1, 1), page), f.x);
	return float4(0.0, lerp(a, b, f.y), 0.0, 1.0);
}"""

WORLD_VERTEX_STRUCT = """struct VertexInput
{
	float4 position : POSITION;
	float4 color : COLOR0;
	float2 uv : TEXCOORD0;
	float3 normal : NORMAL;
	float3 tangent : TEXCOORD2;
	float2 lmap : TEXCOORD1;
};"""

#: Black Ops' world vertex: float texture and lightmap coordinates in one float4, packed normals.
WORLD_VERTEX_INPUTS = {
    "position0": "IN.position",
    "color0": "IN.color",
    "texcoord0": "float4(IN.uv, IN.lmap)",
    # Black Ops' per-vertex foliage wind (dynamic foliage sets); Black Ops II's world vertex has none.
    "blendweight0": "float4(0, 0, 0, 0)",
    "normal0": "codport_bo1_normal(IN.normal)",
    "texcoord2": "codport_bo1_normal(IN.tangent)",
}


#: Black Ops II vertex members: member -> (HLSL declaration, vertex stream source it needs).
VERTEX_MEMBERS = {
    "position": ("float4 position : POSITION", 0),
    "color": ("float4 color : COLOR0", 1),
    "uv": ("float2 uv : TEXCOORD0", 2),
    "normal": ("float3 normal : NORMAL", 3),
    "tangent": ("float3 tangent : TEXCOORD2", 4),
    "lmap": ("float2 lmap : TEXCOORD1", 5),
}


def vertex_input_struct(inputs: dict[str, str], used_usages: set[str], template_pass: dict[str, Any]) -> str:
    """
    The VertexInput struct for exactly the members the Black Ops shader's inputs read. Every member of a
    vertex shader's input struct stays in its signature, used or not, and Black Ops II's input layout must
    supply every signature element: an unlit model's declaration has no normal or tangent stream.
    """
    routing = ((template_pass.get("vertexDecl") or {}).get("routing") or [])
    sources = {0} | {r.get("source") for r in routing if r.get("dest") or r.get("source")}
    members = []
    for usage in sorted(used_usages):
        expr = inputs.get(usage, "")
        for name, (decl, source) in VERTEX_MEMBERS.items():
            if f"IN.{name}" in expr and name not in members:
                if source not in sources:
                    raise TranslateError(f"the shader reads the vertex {name}, which this declaration does not carry")
                members.append(name)
    order = list(VERTEX_MEMBERS)
    members.sort(key=order.index)
    body = "".join(f"\t{VERTEX_MEMBERS[m][0]};\n" for m in members)
    return "struct VertexInput\n{\n" + body + "};"


#: Vertex stream sources the geometry carries: a model's or effect's packed vertex (position, colour,
#: texture coordinate, normal, tangent; output_audit.MODEL_VERTEX_SOURCES) and a world vertex (plus the
#: lightmap coordinate).
MODEL_SOURCES = frozenset({0, 1, 2, 3, 4})
WORLD_SOURCES = frozenset({0, 1, 2, 3, 4, 5})
#: Declaration destination for each source (Black Ops II's own lit declarations: position 0, colour 2,
#: texcoord 5, normal 1, tangent 7, lightmap texcoord 6).
SOURCE_DEST = {0: 0, 1: 2, 2: 5, 3: 1, 4: 7, 5: 6}


def needed_members(inputs: dict[str, str], used_usages: set[str]) -> list[str]:
    members = []
    for usage in sorted(used_usages):
        expr = inputs.get(usage, "")
        for name in VERTEX_MEMBERS:
            if f"IN.{name}" in expr and name not in members:
                members.append(name)
    order = list(VERTEX_MEMBERS)
    return sorted(members, key=order.index)


def pass_declaration(template_pass: dict[str, Any], members: list[str], geometry: frozenset) -> dict[str, Any]:
    """
    The pass's own vertex declaration, routing exactly the streams its vertex shader reads -- the stock
    set's may leave out ones the geometry carries (Black Ops II's unlit and effect sets route no normal
    or tangent, where Black Ops' shaders for the same materials read them).
    """
    sources = sorted({VERTEX_MEMBERS[m][1] for m in members} | {0})
    missing = [s for s in sources if s not in geometry]
    if missing:
        name = next(m for m in VERTEX_MEMBERS if VERTEX_MEMBERS[m][1] == missing[0])
        raise TranslateError(f"the shader reads the vertex {name}, which this geometry does not carry")
    decl = copy.deepcopy(template_pass.get("vertexDecl") or {})
    routing = [{"dest": SOURCE_DEST[s], "source": s} for s in sources]
    decl["routing"] = routing + [{"dest": 0, "source": 0}] * (16 - len(routing))
    decl["streamCount"] = len(routing)
    return decl


#: A vertex shader input semantic -> the declaration source that supplies it.
SEMANTIC_SOURCES = {"POSITION0": 0, "COLOR0": 1, "TEXCOORD0": 2, "NORMAL0": 3, "TEXCOORD2": 4, "TEXCOORD1": 5}


def check_vertex_signature(bytecode: bytes, template_pass: dict[str, Any]) -> None:
    """Every element of the compiled vertex shader's input signature is a stream the declaration carries."""
    import re

    text = d3d.disassemble(bytecode)
    block = text[text.find("// Input signature"):text.find("// Output signature")]
    routing = ((template_pass.get("vertexDecl") or {}).get("routing") or [])
    sources = {0} | {r.get("source") for r in routing if r.get("dest") or r.get("source")}
    for name, index in re.findall(r"^//\s+(\w+)\s+(\d+)\s+[xyzw]+\s+\d+\s+\w+", block, flags=re.M):
        if name == "Name":
            continue
        source = SEMANTIC_SOURCES.get(f"{name}{index}")
        if source is None or source not in sources:
            raise TranslateError(f"vertex input {name}{index} is not in the declaration")


def is_world_decl(template_pass: dict[str, Any]) -> bool:
    """A world surface's declaration routes texcoord[1] (the lightmap coordinate, source 5)."""
    routing = ((template_pass.get("vertexDecl") or {}).get("routing") or [])
    return any(r.get("source") == 5 for r in routing)


#: An effect sprite's vertex colour as Black Ops fed it. Black Ops II halves a particle's colour as it builds the
#: quad (FX_ApplyLightingFrac, t6 0x549260: `color >> 1` unlit, `0.5 * lit` lit) and its own effect shaders are
#: made for that; Black Ops' are not, so every ported effect drew at half brightness -- the lighthouse's beam,
#: the box's beam and glow (2026-10-06 vertex captures: BO1 (255,235,215), the port (127,107,87)).
#: Clamped to Black Ops' range: a lit element's colour is 0.5 * its lighting-scaled colour (up to 1 before the halving),
#: so doubled it reached 2 and the lit snow bursts (fx_mp_zombie_hand_snow_burst, lightingFrac 102) blew out white
#: (v175); Black Ops' vertex colour is a byte, never above 1.
EFFECT_VERTEX_COLOR = "float4(saturate(IN.color.rgb * 2.0), IN.color.a)"

#: Black Ops' model vertex, as Black Ops II's model vertex declaration hands it over.
MODEL_VERTEX_INPUTS = {
    "position0": "IN.position",
    "color0": "IN.color",
    "texcoord0": "codport_bo1_uv(IN.uv)",
    "normal0": "codport_bo1_normal(IN.normal)",
    "texcoord2": "codport_bo1_normal(IN.tangent)",
}


class MaterialInputs:
    """What a Black Ops material supplies: texture and constant hashes, and constant values."""

    def __init__(self, material: dict[str, Any]):
        self.textures: dict[int, dict[str, Any]] = {}
        for t in material.get("textures") or []:
            h = t.get("nameHash")
            if h is None and t.get("name"):
                h = r_hash(t["name"])
            if h is not None:
                self.textures[int(h)] = t
        self.constants: dict[int, list[float]] = {}
        for c in material.get("constants") or []:
            h = c.get("nameHash")
            if h is None and c.get("name"):
                h = r_hash(c["name"])
            if h is not None:
                self.constants[int(h)] = list(c.get("literal") or [0, 0, 0, 0])


@dataclass
class PassBinder:
    """Where one pass's Black Ops inputs come from; shared by its vertex and pixel shader."""
    material: MaterialInputs
    defaults: dict[str, tuple[float, ...]] = field(default_factory=dict)
    stage: str = "vs"
    args: dict[tuple, Binding] = field(default_factory=dict)
    material_constants: dict[str, tuple[int, list[float]]] = field(default_factory=dict)  # name -> offset, value
    material_textures: dict[str, int] = field(default_factory=dict)   # sampler name -> register
    samplers: dict[str, Sampler] = field(default_factory=dict)
    world: bool = False
    # Black Ops' water waves (r_waterWave* dvars, which the map's script sets), for a water shader: Black Ops
    # handed them to it as postFxControl0-6 (R_SetFilmConstants), which Black Ops II spends on its post effects.
    water_waves: dict[str, tuple[float, ...]] | None = None
    uses_lightmap: bool = False
    next_constant: int = 16
    notes: list[str] = field(default_factory=list)
    #: What the pixel shader's colour is multiplied by: OUTPUT_SCALE for a pass that writes a colour, 1 for one
    #: whose output is a blend factor (multiply) -- see OUTPUT_SCALE.
    output_scale: float = 1.0

    def _arg(self, kind: int, buffer: int, location: int, size: int, value: int) -> None:
        self.args[(kind, buffer, location)] = Binding(kind, buffer, location, size, value)

    def buffer_size(self, buffer: int) -> int:
        if buffer == GLOBALS_BUFFER:
            return max(self.next_constant // 16, 1) + 4
        layout = bo2_layout()["constants"]
        end = max((e["offset"] + e["size"] for e in layout.values() if isinstance(e, dict) and e.get("buffer") == buffer),
                  default=16)
        return (end + 15) // 16

    def constant(self, name: str, registers: int) -> Constant:
        vertex = self.stage == "vs"
        if self.water_waves is not None and name in WATER_WAVE_CONSTANTS:
            return self._water_constant(name)
        if name == GAME_TIME[0]:
            self._arg(3 if vertex else 5, GLOBALS_BUFFER, GAME_TIME[1], 16, GAME_TIME[2])
            return Constant(buffer=GLOBALS_BUFFER, offset=GAME_TIME[1])
        h = r_hash(name)
        known = name in bo2_layout()["constants"] or name in CONSTANT_ALIASES
        if name not in self.defaults and name in DEFAULT_CONSTANTS and not known:
            self.defaults[name] = DEFAULT_CONSTANTS[name]
        if h in self.material.constants or (name in self.defaults and not known):
            if registers != 1:
                raise TranslateError(f"material constant {name} spans {registers} registers")
            if name not in self.material_constants:
                value = self.material.constants.get(h)
                if value is None:
                    value = list(self.defaults[name][:4])
                    self.notes.append(f"{name} from the shader's default")
                self.material_constants[name] = (self.next_constant, value)
                self.next_constant += 16
            offset = self.material_constants[name][0]
            self._arg(0 if vertex else 6, GLOBALS_BUFFER, offset, 16, h)
            return Constant(buffer=GLOBALS_BUFFER, offset=offset)
        layout = bo2_layout()["constants"]
        target = name if name in layout else CONSTANT_ALIASES.get(name)
        entry = layout.get(target) if target else None
        if not isinstance(entry, dict):
            raise TranslateError(f"no Black Ops II source for code constant {name}")
        if target != name:
            self.notes.append(f"{name} read as {target}")
        if entry["size"] < 16 * registers and registers > 1:
            raise TranslateError(f"{name} is {registers} registers, Black Ops II's {target} {entry['size']} bytes")
        if "id" in entry:
            kind = 3 if vertex else 5
            if entry["buffer"] == 3 and not vertex:
                raise TranslateError(f"{name} is a per-primitive vertex constant; the pixel shader cannot bind it")
            self._arg(kind, entry["buffer"], entry["offset"], entry["size"], entry["id"])
        transform = constant_transform(name, getattr(self, "spot", False))
        if transform is not None:
            if registers != 1 or entry["offset"] % 16:
                raise TranslateError(f"{name}: a converted constant must be one whole register")
            rows = {}
            for other in re.findall(r"\{(\w+)\}", transform.hlsl):
                e = layout.get(other)
                if not isinstance(e, dict) or e["buffer"] != entry["buffer"] or e["offset"] % 16:
                    raise TranslateError(f"{name}: no Black Ops II source for {other}")
                rows[other] = f"_cb{e['buffer']}[{e['offset'] // 16}]"
            return Constant(buffer=entry["buffer"], offset=entry["offset"],
                            expr=transform.hlsl.format(**rows))
        return Constant(buffer=entry["buffer"], offset=entry["offset"])

    def water_values(self, game_time: float) -> dict[str, list[float]]:
        """postFxControl0-6 as Black Ops computed them from its water dvars at `game_time` seconds."""
        w = dict(WATER_WAVE_DEFAULTS, **(self.water_waves or {}))
        out: dict[str, list[float]] = {}
        ks = []
        for i in range(4):
            a = math.radians(w["r_waterWaveAngle"][i])
            k = 2.0 * math.pi / max(w["r_waterWaveWavelength"][i], 1e-6)
            ks.append(k)
            out[f"postFxControl{i}"] = [math.cos(a) * k, math.sin(a) * k, math.cos(a), math.sin(a)]
        out["postFxControl4"] = [math.sqrt(386.22 * ks[i]) * game_time * w["r_waterWaveSpeed"][i]
                                 + w["r_waterWavePhase"][i] for i in range(4)]
        out["postFxControl5"] = list(w["r_waterWaveAmplitude"][:4])
        out["postFxControl6"] = list(w["r_waterWaveSteepness"][:4])
        return out

    def _water_constant(self, name: str) -> Constant:
        at0, at1 = self.water_values(0.0), self.water_values(1.0)
        if name == "postFxControl4":
            # The phase runs with time: rate * gameTime.w + phase, gameTime in $Globals as Black Ops II keeps it.
            t = self.constant(GAME_TIME[0], 1)
            rate = [b - a for a, b in zip(at0[name], at1[name])]
            return Constant(expr=f"float4({', '.join(repr(v) for v in rate)}) * _cb{t.buffer}[{t.offset // 16}].wwww"
                                 f" + float4({', '.join(repr(v) for v in at0[name])})")
        return Constant(expr="float4(" + ", ".join(repr(float(v)) for v in at0[name]) + ")")

    def sampler(self, name: str, dim: str) -> Sampler:
        if self.stage == "vs":
            raise TranslateError(f"vertex texture fetch ({name})")
        if name in self.samplers:
            return self.samplers[name]
        if name in LIGHTMAP_SAMPLERS:
            if not self.world or dim != "2d":
                raise TranslateError(f"{name} outside a world surface")
            self.uses_lightmap = True
            s = Sampler(LIGHTMAP_REGISTER, "2d", function=LIGHTMAP_SAMPLERS[name])
            self.samplers[name] = s
            return s
        if name in CODE_SAMPLERS:
            register, want, code, compare, adapter = CODE_SAMPLERS[name]
            if dim != want and not (compare and dim == "2d"):
                raise TranslateError(f"{name} is {dim}, Black Ops II's {want}")
            if register is None:
                used = {s.register for s in self.samplers.values()}
                register = next(r for r in range(16) if r not in RESERVED_REGISTERS and r not in used)
            if code is not None:
                self._arg(4, 0, (register << 8) | register, 1, code)
            s = Sampler(register, want, compare, adapter, buffers=(0,) if adapter in ADAPTER_CODE else (),
                        adapter_code=ADAPTER_CODE.get(adapter, ""))
        else:
            # A sampler binds the material texture of its name, or -- the engine's convention for its
            # own samplers (colorMapSampler, normalMapSampler) -- of its name without "Sampler".
            candidates = [name] + ([name[:-len("Sampler")]] if name.endswith("Sampler") else [])
            texture_name = next((c for c in candidates if r_hash(c) in self.material.textures), None)
            if texture_name is None:
                texture_name = next((c for c in candidates if c in DEFAULT_TEXTURES), None)
                if texture_name is not None:
                    self.material.textures[r_hash(texture_name)] = {
                        "name": texture_name, "image": DEFAULT_TEXTURES[texture_name], "semantic": "2D",
                        "samplerState": {"clampU": False, "clampV": False, "clampW": False,
                                         "filter": "linear", "mipMap": "nearest"}}
                    self.notes.append(f"{texture_name} is {DEFAULT_TEXTURES[texture_name]}, as the material has none")
            if texture_name is None:
                raise TranslateError(f"sampler {name} is neither the material's nor an engine texture")
            used = {s.register for s in self.samplers.values()}
            register = next(r for r in range(16) if r not in RESERVED_REGISTERS and r not in used)
            self._arg(2, 0, (register << 8) | register, 1, r_hash(texture_name))
            self.material_textures[texture_name] = register
            s = Sampler(register, dim)
        self.samplers[name] = s
        return s


def _program(root: Path, kind: str, name: str) -> bytes:
    return (root / "shader_bin" / f"{kind}_{name}.cso").read_bytes()


def _shader_name(p: dict[str, Any], key: str) -> str:
    v = p.get(key)
    return v if isinstance(v, str) else (v or {}).get("name", "")


@dataclass
class PortedPass:
    json: dict[str, Any]
    shaders: dict[str, bytes]                   # shader_bin file name -> bytecode
    material_constants: dict[str, tuple[int, list[float]]]
    material_textures: dict[str, int]
    notes: list[str]
    binder: Any = None                          # for the offline harness (shader_harness.py)
    varyings: list[str] = field(default_factory=list)
    hlsl: tuple[str, str] = ("", "")
    manifest: dict[str, dict[str, Any]] = field(default_factory=dict)   # see shader_manifest_entry


def gfxcap_hash(data: bytes) -> str:
    """The FNV-1a 64 tools/gfxcap names a shader by (its bytecode, as the game was handed it)."""
    h = 14695981039346656037
    for b in data:
        h = ((h ^ b) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


#: Every ported shader, by its gfxcap hash: the Black Ops shader it was translated from and what each of
#: that shader's constant registers reads in the port -- so a frame captured in each game
#: (tools/diagnostics/gfxcap_compare.py) compares the values the two shaders were fed, by name.
SHADER_MANIFEST = "codport_shader_manifest.json"


def shader_manifest_entry(stage: str, source_name: str, source_code: bytes, file: str,
                          constants: dict[int, tuple[str, str]]) -> dict[str, Any]:
    return {"stage": stage, "source": gfxcap_hash(source_code), "source_name": source_name, "file": file,
            "constants": {f"c{reg}": list(v) for reg, v in sorted(constants.items())}}


#: Code matrices Black Ops II binds per primitive (the object's own: world, world-view) and per object
#: (the view's: view-projection, projection), read off its stock lit and particle-cloud passes.
PER_PRIM_MATRICES = {67109077, 67109089}
PER_OBJ_MATRICES = {67109093, 67109085}


def _ordered_args(bindings: list[Binding]) -> tuple[list[dict], int, int]:
    """Black Ops II's argument order: per-primitive (buffer 3), per-object (the view-projection), stable."""
    prim = sorted((b for b in bindings if b.type == 3 and (b.buffer == 3 or b.value in PER_PRIM_MATRICES)),
                  key=lambda b: (b.buffer != 3, b.location))
    obj = sorted((b for b in bindings if b.type == 3 and b.value in PER_OBJ_MATRICES and b not in prim),
                 key=lambda b: b.location)
    rest = [b for b in bindings if b not in prim and b not in obj]
    rest.sort(key=lambda b: (b.type, b.value if b.type in (0, 2, 6) else 0, b.buffer, b.location))
    return [b.to_json() for b in prim + obj + rest], len(prim), len(obj)


def port_pass(root: Path, source_pass: dict[str, Any], template_pass: dict[str, Any],
              material: MaterialInputs, alpha_test: str = "",
              water_waves: dict[str, tuple[float, ...]] | None = None,
              output_scale: float | None = None, world_geometry: bool = False,
              effect_geometry: bool = False) -> PortedPass:
    """
    One Black Ops pass as a Black Ops II pass (the template gives its vertex declaration and kind).

    `world_geometry`: the material draws world surfaces (a `wc/` material), whose vertices carry plain
    float texture coordinates, whether or not its declaration reads the lightmap. A world decal's has no
    lightmap coordinate, so is_world_decl alone took the chalk for a model and unpacked its float
    coordinates as Black Ops' packed halves: every one became a byte value in the hundreds, the sampler
    fell to the 1x1 mip, and the wall-buy chalk drew as its own dark average (zombie_coast v146).
    """
    vs_name, ps_name = _shader_name(source_pass, "vertexShader"), _shader_name(source_pass, "pixelShader")
    vs_code, ps_code = _program(root, "vs", vs_name), _program(root, "ps", ps_name)
    vs, ps = read_sm3(vs_code), read_sm3(ps_code)
    defaults = dict(ctab_defaults(vs_code))
    defaults.update(ctab_defaults(ps_code))
    world = is_world_decl(template_pass)
    world_vertex = world or world_geometry
    if output_scale is None:
        output_scale = OUTPUT_SCALE if FRAME_UNITS_RESCALE else 1.0
    binder = PassBinder(material, defaults, world=world, water_waves=water_waves, output_scale=output_scale)
    # Black Ops' spot-light shaders read the primary light in their own layout (SPOT_CONSTANT_TRANSFORMS).
    binder.spot = any(p.name == "lightConeControl2" for shader in (vs, ps) for p in shader.parameters)

    written = {canonical_usage(u) for r, u in vs.outputs.items() if u != "position"}
    read = {canonical_usage(u) for r, u in ps.inputs.items() if r not in ("vPos", "vFace")}
    missing = read - written
    if missing:
        raise TranslateError(f"the pixel shader reads {sorted(missing)}, which its vertex shader does not write")
    varyings = order_usages(written | read)

    binder.stage = "vs"
    vertex_inputs = dict(WORLD_VERTEX_INPUTS if world_vertex else MODEL_VERTEX_INPUTS)
    if effect_geometry and not world_vertex:
        vertex_inputs["color0"] = EFFECT_VERTEX_COLOR
    used_inputs = {canonical_usage(u) for u in vs.inputs.values()}
    members = needed_members(vertex_inputs, used_inputs)
    # A particle cloud's geometry is its one packed position stream (Black Ops II's own declaration).
    stock_sources = {r.get("source") for r in ((template_pass.get("vertexDecl") or {}).get("routing") or [])}
    geometry = WORLD_SOURCES if world_vertex else (
        frozenset({0}) if int((template_pass.get("vertexDecl") or {}).get("streamCount") or 0) == 1
        and stock_sources <= {0} else MODEL_SOURCES)
    decl_pass = dict(template_pass, vertexDecl=pass_declaration(template_pass, members, geometry))
    vstage = translate_stage(vs, binder, varyings,
                             vertex_inputs=vertex_inputs,
                             vertex_struct=vertex_input_struct(vertex_inputs, used_inputs, decl_pass),
                             prelude=VERTEX_PRELUDE)
    binder.stage = "ps"
    pstage = translate_stage(ps, binder, varyings, prelude=PIXEL_PRELUDE + ("\n" + LIGHTMAP_PRELUDE if world else ""),
                             centroid={
        canonical_usage(ps.inputs[r]) for r in ps.centroid}, alpha_test=alpha_test)
    vbytes = d3d.compile_hlsl(vstage.hlsl, "main", "vs_4_0", name=f"{vs_name}.vs.hlsl")
    check_vertex_signature(vbytes, decl_pass)
    pbytes = d3d.compile_hlsl(pstage.hlsl, "main", "ps_4_0", name=f"{ps_name}.ps.hlsl")
    from codport.shaders.d3d11check import check_pass as d3d11_check

    rejected = d3d11_check(vbytes, pbytes, decl_pass)
    if rejected:
        raise TranslateError(rejected)
    vname = f"codport_{hashlib.sha1(vbytes).hexdigest()[:12]}.hlsl"
    pname = f"codport_{hashlib.sha1(pbytes).hexdigest()[:12]}.hlsl"

    args, prim, obj = _ordered_args(list(binder.args.values()))
    out = {k: copy.deepcopy(v) for k, v in decl_pass.items()
           if k not in ("args", "vertexShader", "pixelShader")}
    out.update({
        "args": args, "perPrimArgCount": prim, "perObjArgCount": obj, "stableArgCount": len(args) - prim - obj,
        "customSamplerFlags": (int(template_pass.get("customSamplerFlags") or 0) & ~(1 | LIGHTMAP_FLAG))
                              | (1 if PROBE_REGISTER in {s.register for s in binder.samplers.values()} else 0)
                              | (LIGHTMAP_FLAG if binder.uses_lightmap else 0),
        "vertexShader": {"name": vname}, "pixelShader": {"name": pname},
    })
    manifest = {gfxcap_hash(vbytes): shader_manifest_entry("vs", vs_name, vs_code, vname, vstage.constants),
                gfxcap_hash(pbytes): shader_manifest_entry("ps", ps_name, ps_code, pname, pstage.constants)}
    return PortedPass(out, {f"vs_{vname}.cso": vbytes, f"ps_{pname}.cso": pbytes},
                      dict(binder.material_constants), dict(binder.material_textures), binder.notes,
                      binder, varyings, (vstage.hlsl, pstage.hlsl), manifest)


@dataclass
class PortedTechset:
    name: str
    json: dict[str, Any]
    shaders: dict[str, bytes]
    state_map: dict[int, int]                   # Black Ops II technique -> Black Ops technique (ported)
    kept: dict[int, str]                        # Black Ops II technique -> why the stock one was kept
    material_constants: dict[str, list[float]]
    material_textures: dict[str, int]
    notes: list[str]
    manifest: dict[str, dict[str, Any]] = field(default_factory=dict)


def port_techset(root: Path, source_techset: str, template: dict[str, Any], material: dict[str, Any],
                 name: str | None = None, template_root: Path | None = None,
                 water_waves: dict[str, tuple[float, ...]] | None = None,
                 world_geometry: bool = False, effect_geometry: bool = False) -> PortedTechset:
    """
    Black Ops' technique set `source_techset` (read from the dump at `root`) for one material, over the
    stock Black Ops II `template` set that material would otherwise draw with: every Black Ops II
    technique it can carry is Black Ops' own; the rest keep the template's.
    """
    source = json.loads((Path(root) / "techniquesets" / f"{source_techset}.json").read_text(encoding="utf-8"))
    src_techniques = source.get("techniques") or []
    tpl_techniques = template.get("techniques") or []
    inputs = MaterialInputs(material)
    # The material's alpha test for each Black Ops technique (its state bits): compiled into the port's
    # pixel shader, as Black Ops II does alpha testing in its shaders.
    bits = material.get("stateBits") or []
    entries = material.get("stateBitsEntry") or []

    def alpha_of(t5: int) -> str:
        k = entries[t5] if t5 < len(entries) else -1
        return str(bits[k].get("alphaTest") or "") if k is not None and 0 <= k < len(bits) else ""

    def scale_of(t5: int, t6: int) -> float:
        """OUTPUT_SCALE for a pass that writes a colour; 1 for the depth passes and multiply blends."""
        if t6 < 2:
            return 1.0
        k = entries[t5] if t5 < len(entries) else -1
        state = bits[k] if k is not None and 0 <= k < len(bits) else None
        return 1.0 if is_multiply_blend(state) or not FRAME_UNITS_RESCALE else OUTPUT_SCALE

    techniques: list[Any] = [None] * len(T6_TECHNIQUES)
    shaders: dict[str, bytes] = {}
    state_map: dict[int, int] = {}
    kept: dict[int, str] = {}
    constants: dict[str, list[float]] = {}
    textures: dict[str, int] = {}
    notes: list[str] = []
    manifest: dict[str, dict[str, Any]] = {}

    # Every technique's pass translated and compiled at once, on all cores (the compiler runs outside the GIL),
    # then assembled below in technique order exactly as one at a time. Each job has its own copy of the
    # material's texture table -- a pass adds engine defaults to it -- and the additions join it in order.
    def job(t6: int):
        tpl = tpl_techniques[t6] if t6 < len(tpl_techniques) else None
        if not tpl or t6 == 0:
            return None
        chosen = next((i for i in t5_candidates(t6) if i < len(src_techniques) and src_techniques[i]), None)
        if chosen is None:
            return None
        src = src_techniques[chosen]
        own = copy.copy(inputs)
        own.textures = dict(inputs.textures)
        try:
            if len(src.get("passArray") or []) != 1 or len(tpl.get("passArray") or []) != 1:
                raise TranslateError("multi-pass technique")
            result = port_pass(Path(root), src["passArray"][0], tpl["passArray"][0], own, alpha_of(chosen),
                               (water_waves or {}) if "water" in source_techset else None,
                               output_scale=scale_of(chosen, t6), world_geometry=world_geometry,
                               effect_geometry=effect_geometry)
        except (TranslateError, d3d.ShaderCompileError, OSError, KeyError) as exc:
            return exc, own.textures
        return result, own.textures

    with ThreadPoolExecutor(max_workers=max(1, os.cpu_count() or 4)) as pool:
        prepared = list(pool.map(job, range(len(T6_TECHNIQUES))))

    for t6 in range(len(T6_TECHNIQUES)):
        tpl = tpl_techniques[t6] if t6 < len(tpl_techniques) else None
        if not tpl:
            continue    # Black Ops II draws nothing here for this kind of material
        if t6 == 0:
            # No depth prepass: the lit pass lays its own depth down. A prepass that covers a pixel the lit
            # pass does not draw leaves it black, whatever is behind: Black Ops II's stock one froze the
            # flag set's waving cloth (v129 tarps), and Black Ops' own discards on the texture's alpha where
            # its lit pass discards on texture alpha times vertex alpha (v130's grates, black dots in the
            # fog; the dark outlines on the flinger). The lit technique's own coverage is the only one.
            kept[t6] = "left out: the lit pass draws its own depth"
            continue
        chosen = next((i for i in t5_candidates(t6) if i < len(src_techniques) and src_techniques[i]), None)
        if chosen is None:
            techniques[t6] = copy.deepcopy(tpl)
            kept[t6] = "Black Ops' set has no such technique"
            continue
        src = src_techniques[chosen]
        ported, added = prepared[t6]
        for h, t in added.items():
            inputs.textures.setdefault(h, t)
        if isinstance(ported, Exception):
            techniques[t6] = copy.deepcopy(tpl)
            kept[t6] = str(ported).splitlines()[0][:200]
            continue
        for cname, (offset, value) in ported.material_constants.items():
            constants.setdefault(cname, value)
        textures.update(ported.material_textures)
        notes += [n for n in ported.notes if n not in notes]
        shaders.update(ported.shaders)
        for key, entry in ported.manifest.items():
            manifest.setdefault(key, dict(entry, techset=source_techset, t6_technique=T6_TECHNIQUES[t6],
                                          t5_technique=src.get("name", "")))
        codes = {a["u"]["value"] for a in ported.json["args"] if a["type"] == 4}
        flags = int(tpl.get("flags", src.get("flags", 0)) or 0)
        for code, bit in TECHNIQUE_FLAGS_FOR_CODE.items():
            flags = flags | bit if code in codes else flags
        techniques[t6] = {"flags": flags,
                          "name": f"codport_technique_{t6}_{src.get('name', '')}",
                          "passArray": [ported.json], "passCount": 1}
        state_map[t6] = chosen
    # A kept technique is the stock one, and an embedded technique set must carry every shader it names
    # (the linker looks for them in the zone's shader_bin: "Cant find pixel shader ..." on v121). One
    # whose shaders are not in the template's dump is left out.
    for t6 in list(kept):
        tech = techniques[t6]
        if not tech:
            continue
        files: dict[str, bytes] = {}
        for p in (tech or {}).get("passArray") or []:
            for key, stage in (("vertexShader", "vs"), ("pixelShader", "ps")):
                shader = _shader_name(p, key)
                path = Path(template_root) / "shader_bin" / f"{stage}_{shader}.cso" if template_root else None
                if path is None or not path.is_file():
                    files = {}
                    break
                files[f"{stage}_{shader}.cso"] = path.read_bytes()
            else:
                continue
            break
        if files:
            shaders.update(files)
        else:
            techniques[t6] = None
            kept[t6] += "; left out (its stock shaders are not in the dump)"
    out = copy.deepcopy(template)
    out["techniques"] = [t if t else {} for t in techniques]
    digest = hashlib.sha1(json.dumps(out["techniques"], sort_keys=True).encode()).hexdigest()[:8]
    out["name"] = name or f"codport_{source_techset}_{digest}"
    return PortedTechset(out["name"], out, shaders, state_map, kept, constants, textures, notes, manifest)


def write_techset(ported: PortedTechset, zone_raw: Path) -> Path:
    zone_raw = Path(zone_raw)
    (zone_raw / "techniquesets").mkdir(parents=True, exist_ok=True)
    (zone_raw / "shader_bin").mkdir(parents=True, exist_ok=True)
    for fname, code in ported.shaders.items():
        (zone_raw / "shader_bin" / fname).write_bytes(code)
    if ported.manifest:
        # Not an asset (the zone file never names it): the key for comparing captured frames.
        manifest_path = zone_raw / SHADER_MANIFEST
        try:
            known = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            known = {}
        known.update(ported.manifest)
        manifest_path.write_text(json.dumps(known, indent=1, sort_keys=True), encoding="utf-8")
    path = zone_raw / "techniquesets" / f"{ported.name}.json"
    path.write_text(json.dumps(ported.json, indent=2), encoding="utf-8")
    return path
