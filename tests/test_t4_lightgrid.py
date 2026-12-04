"""
World at War light grid colours are plain RGB bytes, lit multiplier 2 * byte / 255 (Five Nights' magenta view
model), carried as Black Ops II light at World at War's fixed exposure (codport.bo2.t4_photometry).
"""

from codport.bo2.lightgrid import decode_t4_colors
from codport.bo2.t4_photometry import T4_HDR_CONTROL, t6_light


def test_world_at_war_grid_colours_keep_their_hue():
    (r, g, b), = decode_t4_colors(bytes([176, 106, 48]))
    for value, byte in ((r, 176), (g, 106), (b, 48)):
        assert abs(value - (2 * byte / 255) ** 2 / T4_HDR_CONTROL) < 1e-9
    assert r > g > b  # warm stays warm


def test_black_ops_ii_draws_the_same_pixel():
    # Black Ops II: sqrt(light * hdrControl); World at War: the multiplier as it is.
    for multiplier in (0.0, 0.25, 1.0, 1.7):
        assert abs((t6_light(multiplier) * T4_HDR_CONTROL) ** 0.5 - multiplier) < 1e-9
