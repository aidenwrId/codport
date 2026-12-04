"""
Black Ops lightmaps rebuilt for Black Ops II's three-page world shader.

The formulas under test were read from both games' world pixel shaders; see the
module docstring. These tests pin the arithmetic, the layout and the refusals.
"""

from __future__ import annotations

import struct

import numpy as np
import pytest

from codport.convert.lightmap_t5 import (
    INTENSITY_SCALE,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    build_t6_lightmap_atlas,
    decode_hdr,
    encode_hdr,
)


def _dds(path, width, height, payload, *, fourcc=b"\0\0\0\0", bits=0, masks=(0, 0, 0, 0), pf_flags=0x40):
    header = bytearray(124)
    struct.pack_into("<IIIIIII", header, 0, 124, 0x1 | 0x2 | 0x4 | 0x1000, height, width, 0, 1, 1)
    struct.pack_into("<II", header, 72, 32, pf_flags)
    header[80:84] = fourcc
    struct.pack_into("<I", header, 84, bits)
    struct.pack_into("<4I", header, 88, *masks)
    struct.pack_into("<I", header, 104, 0x1000)
    path.write_bytes(b"DDS " + bytes(header) + payload)
    return path


def _secondary(path, page0=(8, 31, 8), page1=(0, 31, 0), width=PAGE_WIDTH):
    def pack(r, g, b):
        return (r << 11) | (g << 5) | b
    rows = np.empty((2 * PAGE_HEIGHT, width), dtype="<u2")
    rows[:PAGE_HEIGHT] = pack(*page0)
    rows[PAGE_HEIGHT:] = pack(*page1)
    return _dds(path, width, 2 * PAGE_HEIGHT, rows.tobytes(), bits=16, masks=(0xF800, 0x07E0, 0x001F, 0))


def _secondary_b(path, ambient=1.0, directional=0.0):
    low = int(round(ambient / INTENSITY_SCALE * 65535))
    high = int(round(directional / INTENSITY_SCALE * 65535))
    v = np.full((PAGE_HEIGHT, PAGE_WIDTH), (high << 16) | low, dtype="<u4")
    return _dds(path, PAGE_WIDTH, PAGE_HEIGHT, v.tobytes(), bits=32, masks=(0x0000FFFF, 0xFFFF0000, 0, 0))


def _primary(path, lit_left_half=True):
    blocks = np.zeros((2 * PAGE_HEIGHT // 4, 2 * PAGE_WIDTH // 4, 4), dtype="<u2")
    if lit_left_half:
        blocks[:, : blocks.shape[1] // 2, 0] = 0x07E0      # c0 = full green
        blocks[:, : blocks.shape[1] // 2, 1] = 0x0000      # c1 = black, indices 0 -> c0
    return _dds(path, 2 * PAGE_WIDTH, 2 * PAGE_HEIGHT, blocks.tobytes(), fourcc=b"DXT1", pf_flags=0x4)


def _read_atlas(path):
    data = path.read_bytes()
    height, width = struct.unpack_from("<II", data, 12)
    bgra = np.frombuffer(data[128:], dtype=np.uint8).reshape(height, width, 4)
    return bgra[:, :, [2, 1, 0, 3]]


def test_neutral_chromaticity_decodes_to_the_intensity_on_every_channel(tmp_path):
    result = build_t6_lightmap_atlas(
        _primary(tmp_path / "p.dds"), _secondary(tmp_path / "s.dds"),
        _secondary_b(tmp_path / "b.dds", ambient=1.0), tmp_path / "atlas.dds",
    )
    assert result.ok, result.reason
    assert (result.width, result.height) == (512, 3072)
    atlas = _read_atlas(result.path)
    ambient = decode_hdr(atlas[:PAGE_HEIGHT])[500, 250]
    r = 8 / 31
    expected = np.array([4 * r, 2 * (1 - 2 * r), 4 * r])
    assert ambient == pytest.approx(expected, abs=0.02)


def test_page_one_carries_no_directional_colour(tmp_path):
    result = build_t6_lightmap_atlas(
        _primary(tmp_path / "p.dds"), _secondary(tmp_path / "s.dds"),
        _secondary_b(tmp_path / "b.dds", ambient=1.0, directional=2.0), tmp_path / "atlas.dds",
    )
    atlas = _read_atlas(result.path)
    page1 = atlas[PAGE_HEIGHT:2 * PAGE_HEIGHT]
    assert (page1[:, :, :3] == 0).all() and (page1[:, :, 3] == 255).all()


def test_the_directional_term_is_folded_into_ambient_with_the_shaders_k(tmp_path):
    # Direction green 31/63 gives d ~ (-0.03, -0.03): k ~ exp(-0.002) * 0.6 + 0.4.
    result = build_t6_lightmap_atlas(
        _primary(tmp_path / "p.dds"), _secondary(tmp_path / "s.dds", page1=(8, 31, 8)),
        _secondary_b(tmp_path / "b.dds", ambient=1.0, directional=1.0), tmp_path / "atlas.dds",
    )
    atlas = _read_atlas(result.path)
    total = decode_hdr(atlas[:PAGE_HEIGHT])[10, 10]
    g = 31 / 63 * 4 - 2
    k = np.exp(-2 * g * g) * 0.6 + 0.4
    r = 8 / 31
    base = np.array([4 * r, 2 * (1 - 2 * r), 4 * r])
    assert total == pytest.approx(base * (1 + k), rel=0.03)


def test_hdr_values_above_one_survive_the_shaders_decode():
    values = np.array([[[0.25, 0.5, 0.75], [5.0, 3.0, 1.0], [40.0, 20.0, 60.0]]])
    decoded = decode_hdr(encode_hdr(values))
    assert decoded == pytest.approx(values, rel=0.03)


def test_primary_visibility_becomes_page_two_alpha(tmp_path):
    result = build_t6_lightmap_atlas(
        _primary(tmp_path / "p.dds", lit_left_half=True), _secondary(tmp_path / "s.dds"),
        _secondary_b(tmp_path / "b.dds"), tmp_path / "atlas.dds",
    )
    page2 = _read_atlas(result.path)[2 * PAGE_HEIGHT:]
    assert page2[100, 10, 3] == 255
    assert page2[100, PAGE_WIDTH - 10, 3] == 0


def test_an_unexpected_page_shape_is_refused_not_guessed(tmp_path):
    result = build_t6_lightmap_atlas(
        _primary(tmp_path / "p.dds"), _secondary(tmp_path / "s.dds", width=256),
        _secondary_b(tmp_path / "b.dds"), tmp_path / "atlas.dds",
    )
    assert not result.ok
    assert "expected 512x2048" in result.reason
    assert not (tmp_path / "atlas.dds").exists()


def _set(tmp_path, page_width, page_height, *, primary_width=None):
    """A uniform lightmap set of any page size: neutral ambient 1, green primary."""
    rows = np.full((2 * page_height, page_width), (8 << 11) | (31 << 5) | 8, dtype="<u2")
    sec = _dds(tmp_path / "s.dds", page_width, 2 * page_height, rows.tobytes(),
               bits=16, masks=(0xF800, 0x07E0, 0x001F, 0))
    low = int(round(1.0 / INTENSITY_SCALE * 65535))
    words = np.full((page_height, page_width), low, dtype="<u4")
    sec_b = _dds(tmp_path / "b.dds", page_width, page_height, words.tobytes(),
                 bits=32, masks=(0x0000FFFF, 0xFFFF0000, 0, 0))
    pw = primary_width or 2 * page_width
    blocks = np.zeros((2 * page_height // 4, pw // 4, 4), dtype="<u2")
    blocks[:, :, 0] = 0x07E0
    primary = _dds(tmp_path / "p.dds", pw, 2 * page_height, blocks.tobytes(), fourcc=b"DXT1", pf_flags=0x4)
    return primary, sec, sec_b


def test_the_page_size_is_read_from_the_set_not_assumed(tmp_path):
    # mp_nuked's set is a 1024x1024 page; a 256x512 page keeps the test fast and
    # exercises the same derivation.
    primary, sec, sec_b = _set(tmp_path, 256, 512)
    result = build_t6_lightmap_atlas(primary, sec, sec_b, tmp_path / "atlas.dds")
    assert result.ok, result.reason
    assert (result.width, result.height) == (256, 1536)
    atlas = _read_atlas(result.path)
    assert atlas.shape == (1536, 256, 4)
    r = 8 / 31
    assert decode_hdr(atlas[:512])[100, 100] == pytest.approx([4 * r, 2 * (1 - 2 * r), 4 * r], abs=0.02)
    assert (atlas[1024:, :, 3] == 255).all()


def test_a_primary_that_does_not_match_the_page_is_refused(tmp_path):
    primary, sec, sec_b = _set(tmp_path, 256, 512, primary_width=1024)
    result = build_t6_lightmap_atlas(primary, sec, sec_b, tmp_path / "atlas.dds")
    assert not result.ok
    assert "expected 512x1024 DXT1" in result.reason
