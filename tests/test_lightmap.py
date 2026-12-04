"""
A lightmap multiplies every world surface, so an undecodable one blacks out the
whole map rather than degrading it.

Black Ops mp_area51's extracted lightmap has 82.7% zero bytes and not one DXT1
colour endpoint with a red or blue bit set -- decoded, green noise on black.
Shipping it looked like a renderer bug rather than a missing input, which is why
these checks exist: a lightmap that cannot be decoded is replaced by a flat one
and reported, instead of being multiplied into the world.
"""

from __future__ import annotations

import struct

import pytest

from codport.convert.lightmap import (
    inspect_lightmap,
    write_neutral_lightmap,
)

Image = pytest.importorskip("PIL.Image")


def write_dds_rgba(path, size, colour):
    """An uncompressed BGRA DDS filled with one colour."""
    width, height = size
    header = bytearray(124)
    struct.pack_into("<IIIIIII", header, 0, 124, 0x1 | 0x2 | 0x4 | 0x1000 | 0x8,
                     height, width, width * 4, 1, 1)
    struct.pack_into("<IIII", header, 72, 32, 0x40 | 0x1, 0, 32)
    struct.pack_into("<IIII", header, 88, 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    struct.pack_into("<I", header, 104, 0x1000)
    r, g, b = colour
    path.write_bytes(b"DDS " + bytes(header) + bytes((b, g, r, 255)) * (width * height))
    return path


class TestInspect:
    def test_a_real_lightmap_is_accepted(self, tmp_path):
        p = write_dds_rgba(tmp_path / "good.dds", (64, 64), (70, 70, 100))
        check = inspect_lightmap(p)
        assert check.usable, check.reason
        assert check.live_channels == 3

    def test_a_green_only_lightmap_is_rejected(self, tmp_path):
        # Exactly the failure mode seen on mp_area51.
        p = write_dds_rgba(tmp_path / "green.dds", (64, 64), (0, 40, 0))
        check = inspect_lightmap(p)
        assert not check.usable
        assert "1 of 3 colour channels" in check.reason
        assert "R/B empty" in check.reason

    def test_an_all_black_lightmap_is_rejected(self, tmp_path):
        p = write_dds_rgba(tmp_path / "black.dds", (64, 64), (0, 0, 0))
        check = inspect_lightmap(p)
        assert not check.usable

    def test_a_dark_but_real_lightmap_is_still_accepted(self, tmp_path):
        # Night maps bake genuinely dark lightmaps; those must not be thrown away.
        p = write_dds_rgba(tmp_path / "night.dds", (64, 64), (12, 14, 20))
        check = inspect_lightmap(p)
        assert check.usable, check.reason

    def test_an_unreadable_file_is_rejected_not_raised(self, tmp_path):
        p = tmp_path / "broken.dds"
        p.write_bytes(b"not a dds at all")
        check = inspect_lightmap(p)
        assert not check.usable
        assert "could not be decoded" in check.reason

    def test_summary_is_serialisable(self, tmp_path):
        import json

        p = write_dds_rgba(tmp_path / "x.dds", (32, 32), (60, 60, 60))
        json.dumps(inspect_lightmap(p).summary())


class TestNeutralLightmap:
    def test_it_is_written_and_reads_back_as_a_usable_lightmap(self, tmp_path):
        out = write_neutral_lightmap(tmp_path / "flat.dds")
        assert out.is_file()
        check = inspect_lightmap(out)
        assert check.usable, check.reason
        assert check.live_channels == 3

    def test_it_is_uncompressed_rgba_like_stock(self, tmp_path):
        from codport.formats.dds import read_dds_header

        out = write_neutral_lightmap(tmp_path / "flat.dds")
        info = read_dds_header(out)
        # Stock Black Ops II lightmaps are RGBA8, not block compressed.
        assert not info.block_compressed
        assert info.format.name.startswith("RGBA")

    def test_level_controls_brightness(self, tmp_path):
        dark = inspect_lightmap(write_neutral_lightmap(tmp_path / "d.dds", level=32))
        bright = inspect_lightmap(write_neutral_lightmap(tmp_path / "b.dds", level=200))
        assert max(dark.channel_means) < max(bright.channel_means)

    def test_it_is_not_black(self, tmp_path):
        # The whole point is that the world is lit rather than black.
        check = inspect_lightmap(write_neutral_lightmap(tmp_path / "flat.dds"))
        assert min(check.channel_means) > 50
