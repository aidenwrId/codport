"""
World at War lightmaps (codport/convert/lightmap_t4.py): two stacked RGBA8 pages read as its world shader
reads them, rebuilt as Black Ops II's three-page lightmap at World at War's exposure.
"""

from __future__ import annotations

import struct
from types import SimpleNamespace

import numpy as np

from codport.bo2.exposure import collect_exposure
from codport.bo2.t4_photometry import T4_SUN_EXPOSURE, t6_light
from codport.convert.lightmap_t4 import build_t4_lightmap_atlas, t4_flat_diffuse
from codport.convert.lightmap_t5 import decode_hdr


def _dds(path, width, height, pixels: bytes, bits=32, masks=(0xFF0000, 0xFF00, 0xFF, 0xFF000000)):
    header = bytearray(124)
    struct.pack_into("<IIIIIII", header, 0, 124, 0x100F, height, width, width * bits // 8, 1, 1)
    struct.pack_into("<IIII", header, 72, 32, 0x41 if bits == 32 else 0x20000, 0, bits)
    struct.pack_into("<IIII", header, 88, *masks)
    path.write_bytes(b"DDS " + bytes(header) + pixels)
    return path


def test_flat_diffuse_is_ambient_plus_directional_times_k():
    page0 = np.zeros((1, 1, 4))
    page1 = np.zeros((1, 1, 4))
    page0[0, 0, :3] = (0.2, 0.3, 0.4)
    page1[0, 0, :3] = (0.5, 0.5, 0.5)
    # Alphas that decode to d = (0, 0): k = exp(0) * 0.6 + 0.4 = 1.
    page0[0, 0, 3] = 2.07999992 / 4.07999992
    page1[0, 0, 3] = 2.06451607 / 4.06451607
    diffuse, _ = t4_flat_diffuse(page0, page1)
    assert np.allclose(diffuse[0, 0], (0.7, 0.8, 0.9))


def test_atlas_is_three_pages_of_black_ops_ii_light(tmp_path):
    # One 4x4 page: secondary 4x8 (B, G, R, A bytes), primary 8x8 L8 (sun visibility).
    texel = bytes([64, 64, 64, 130])          # rgb 0.25, alpha ~ d = 0
    secondary = _dds(tmp_path / "s.dds", 4, 8, texel * 32)
    primary = _dds(tmp_path / "p.dds", 8, 8, bytes([255]) * 64, bits=8, masks=(0xFF, 0, 0, 0))
    result = build_t4_lightmap_atlas(primary, secondary, tmp_path / "atlas.dds")
    assert result.ok and (result.width, result.height) == (4, 12)
    raw = (tmp_path / "atlas.dds").read_bytes()[128:]
    rgba = np.frombuffer(raw, dtype=np.uint8).reshape(12, 4, 4)[:, :, [2, 1, 0, 3]]
    page0 = decode_hdr(rgba[:4])
    diffuse, _ = t4_flat_diffuse(np.full((1, 1, 4), [64 / 255] * 3 + [130 / 255]),
                                 np.full((1, 1, 4), [64 / 255] * 3 + [130 / 255]))
    assert np.allclose(page0[0, 0], t6_light(diffuse)[0, 0], rtol=0.02)
    assert (rgba[8:, :, 3] == 255).all()       # page 2 alpha: full sun visibility


def test_world_at_war_maps_get_their_fixed_exposure():
    exposure = collect_exposure(SimpleNamespace(source_game="T4"))
    assert exposure is not None and exposure.sun == T4_SUN_EXPOSURE and not exposure.volumes
    assert collect_exposure(SimpleNamespace(source_game="IW3")) is None
