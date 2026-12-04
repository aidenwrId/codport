"""
World at War's baked light in Black Ops II's units.

World at War has no HDR exposure: its world and model shaders write their lit colour straight out --
`albedo * diffuse` for the world (ps_lm_r0c0n0s0_sm3: `mad_pp r0.xyz, r0, r1, r2`, no exposure term)
and `albedo * 2 * grid` for models (ps_cooktorrance). Black Ops II writes `sqrt(saturate(albedo^2 *
light * hdrControl0.x))` (the same final step Black Ops has; codport.bo2.exposure,
codport.shaders.lit OUTPUT_SCALE), so the same pixel needs

    light = diffuse^2 / hdrControl0.x

at whatever exposure the map is given. World at War maps get one fixed exposure: there is nothing in
the source to convert, and the value only moves where the light sits in Black Ops II's encodings.
T4_SUN_EXPOSURE 0 stops puts hdrControl0.x at 1/4, so World at War's brightest bakes (a diffuse of 2,
ambient plus directional at full) land at 16: inside the light grid's 32 (codport.bo2.lightgrid
T6_GRID_RANGE) and the lightmap's rgb / a encoding.
"""

from __future__ import annotations

import numpy as np

from codport.bo2.exposure import t6_hdr_control

#: The exposure every World at War map is given, in Black Ops II stops.
T4_SUN_EXPOSURE = 0.0
#: hdrControl0.x at that exposure.
T4_HDR_CONTROL = t6_hdr_control(T4_SUN_EXPOSURE)


def t6_light(diffuse):
    """World at War's lit multiplier (its `diffuse`) as Black Ops II light at T4_SUN_EXPOSURE."""
    if isinstance(diffuse, np.ndarray):
        return np.square(np.clip(diffuse, 0.0, None)) / T4_HDR_CONTROL
    value = max(0.0, float(diffuse))
    return value * value / T4_HDR_CONTROL


#: Stops the world is drawn darker than its light is encoded at when the map carries its World at War
#: grade (codport.convert.t4_grade): Black Ops II reads its LUT at shoulder(sqrt(4 scene^2)), so at the
#: encoding exposure World at War's pixel p lands at g = 2p, its upper half inside the shoulder's last
#: few texels (4.6 of 255 off on average, 29 at the 99th percentile on zombie_factory's film). Two stops
#: darker puts g = p: 0.17 off, 2 at the 99th -- Black Ops' own carried grade does as well.
T4_GRADE_STOPS = 2.0
#: Black Ops II's g per World at War pixel value with the grade carried.
T4_GRADE_G_PER_PIXEL = 2.0 * 2.0 ** (-T4_GRADE_STOPS / 2.0)
