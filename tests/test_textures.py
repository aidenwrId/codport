"""
Texture container tests.

These cover two bugs that shipped silently and cost a debugging session:
the IWI reader reported every texture as having no mip chain (it read the
picmip table from the wrong offset), and the converter passed chainless
textures straight through, so the world's lightmap reached the game with
only its top level and distant geometry rendered untextured.
"""

from __future__ import annotations

import struct

import pytest

from codport.codir.image import PixelFormat, level_sizes
from codport.formats.dds import (
    add_mip_chain,
    ensure_block_compressed,
    read_dds_header,
    write_mipped_dds,
)
from codport.formats.iwi import IWI_HEADER_SIZE, read_iwi_header

Image = pytest.importorskip("PIL.Image")


def make_iwi(path, width, height, format_code, levels):
    """Write an IWI whose payload holds the `levels` largest mips."""
    fmt = {11: PixelFormat.DXT1, 13: PixelFormat.DXT5}[format_code]
    payload = sum(level_sizes(width, height, fmt)[:levels])
    head = bytearray(IWI_HEADER_SIZE)
    head[0:3] = b"IWi"
    head[3] = 27
    head[4] = format_code
    struct.pack_into("<HHH", head, 6, width, height, 1)
    path.write_bytes(bytes(head) + b"\0" * payload)
    return path


class TestIwiMipLevels:
    def test_full_chain_is_counted(self, tmp_path):
        p = make_iwi(tmp_path / "full.iwi", 512, 512, 13, 10)
        assert read_iwi_header(p).mip_levels == 10

    def test_top_level_only_is_not_mistaken_for_a_chain(self, tmp_path):
        # The trap: every smaller level together weighs a third of the top one,
        # so a "does it fit" test counts a lone top level as a deep chain.
        p = make_iwi(tmp_path / "bare.iwi", 1024, 2048, 11, 1)
        assert read_iwi_header(p).mip_levels == 1

    def test_partial_chain(self, tmp_path):
        p = make_iwi(tmp_path / "partial.iwi", 256, 256, 13, 4)
        assert read_iwi_header(p).mip_levels == 4

    def test_picmip_table_is_read_from_offset_32(self, tmp_path):
        p = make_iwi(tmp_path / "pic.iwi", 64, 64, 13, 7)
        data = bytearray(p.read_bytes())
        struct.pack_into("<I", data, 32, 12345)
        p.write_bytes(bytes(data))
        assert read_iwi_header(p).picmip_sizes[0] == 12345

    def test_invalid_file_reports_no_levels(self, tmp_path):
        p = tmp_path / "bad.iwi"
        p.write_bytes(b"NOPE" + b"\0" * 60)
        info = read_iwi_header(p)
        assert not info.valid
        assert info.mip_levels == 0


class TestLevelSizes:
    def test_dxt1_is_half_of_dxt5(self):
        assert level_sizes(256, 256, PixelFormat.DXT1)[0] * 2 == \
            level_sizes(256, 256, PixelFormat.DXT5)[0]

    def test_chain_length_matches_dimensions(self):
        assert len(level_sizes(1024, 2048, PixelFormat.DXT1)) == 12
        assert len(level_sizes(512, 512, PixelFormat.DXT5)) == 10

    def test_chain_never_shrinks_below_one_block(self):
        # A 1x1 level still occupies a whole 4x4 block.
        assert level_sizes(4, 4, PixelFormat.DXT1)[-1] == 8


class TestMipGeneration:
    def test_writes_a_full_chain(self, tmp_path):
        src = Image.new("RGBA", (64, 64), (120, 90, 60, 255))
        out = tmp_path / "gen.dds"
        ok, message = write_mipped_dds(src, out, PixelFormat.DXT1)
        assert ok, message
        info = read_dds_header(out)
        assert info.mip_levels == len(level_sizes(64, 64, PixelFormat.DXT1))
        assert info.format is PixelFormat.DXT1

    def test_pitch_is_one_row_of_blocks(self, tmp_path):
        # ImageConverter strides off this field; the top level's size sends it
        # past the end of the file and it hangs.
        out = tmp_path / "pitch.dds"
        write_mipped_dds(Image.new("RGBA", (64, 64)), out, PixelFormat.DXT1)
        (pitch,) = struct.unpack_from("<I", out.read_bytes(), 4 + 16)
        assert pitch == (64 // 4) * 8

    def test_depth_is_one(self, tmp_path):
        out = tmp_path / "depth.dds"
        write_mipped_dds(Image.new("RGBA", (32, 32)), out, PixelFormat.DXT1)
        (depth,) = struct.unpack_from("<I", out.read_bytes(), 4 + 20)
        assert depth == 1

    def test_top_level_is_preserved_when_supplied(self, tmp_path):
        out = tmp_path / "kept.dds"
        size = level_sizes(32, 32, PixelFormat.DXT1)[0]
        top = bytes(range(256)) * (size // 256)
        ok, _ = write_mipped_dds(
            Image.new("RGBA", (32, 32)), out, PixelFormat.DXT1, top_level=top
        )
        assert ok
        written = out.read_bytes()[4 + 124:]
        assert written[:size] == top


class TestCubemaps:
    """
    A sky material samples a cube. Losing five of the six faces -- or reporting
    a cubemap as flat so something else flattens it -- renders the sky black,
    which is how this was found.
    """

    def _cubemap_dds(self, tmp_path, width=8, height=8, name="cube.dds"):
        """An uncompressed BGRA cubemap, laid out the way a dumped one is."""
        header = bytearray(124)
        struct.pack_into("<IIIIIII", header, 0, 124, 0x1 | 0x2 | 0x4 | 0x1000,
                         height, width, width * 4, 1, 1)
        # DDPF_RGB, 32bpp, BGRA masks.
        struct.pack_into("<IIII", header, 72, 32, 0x40, 0, 32)
        struct.pack_into("<IIII", header, 88, 0x00FF0000, 0x0000FF00, 0x000000FF, 0)
        struct.pack_into("<I", header, 104, 0x1000 | 0x8)
        struct.pack_into("<I", header, 108, 0x200 | 0xFC00)

        # Each face a distinct colour, so a dropped or reordered face shows up.
        faces = b""
        for index in range(6):
            pixel = bytes((index * 40 % 256, 255 - index * 30, index * 20 % 256, 255))
            faces += pixel * (width * height)

        path = tmp_path / name
        path.write_bytes(b"DDS " + bytes(header) + faces)
        return path

    def test_cubemap_is_detected(self, tmp_path):
        # caps2 sits at header offset 108; reading 4 bytes further lands on
        # caps3, which is always zero, and every cubemap reads as flat.
        info = read_dds_header(self._cubemap_dds(tmp_path))
        assert info.is_cubemap
        assert info.face_count == 6

    def test_a_flat_texture_is_not_reported_as_a_cubemap(self, tmp_path):
        flat = tmp_path / "flat.dds"
        Image.new("RGBA", (8, 8)).save(flat, format="DDS", pixel_format="DXT1")
        info = read_dds_header(flat)
        assert not info.is_cubemap
        assert info.face_count == 1

    def test_all_six_faces_are_read_back(self, tmp_path):
        from codport.formats.dds import read_faces

        path = self._cubemap_dds(tmp_path)
        faces = read_faces(path)
        assert len(faces) == 6
        # Distinct colours in, distinct colours out, in order.
        corners = [f.getpixel((0, 0)) for f in faces]
        assert len(set(corners)) == 6

    def test_reencoding_keeps_all_six_faces(self, tmp_path):
        src = self._cubemap_dds(tmp_path)
        dst = tmp_path / "out.dds"
        ok, message = ensure_block_compressed(src, dst, PixelFormat.DXT1)
        assert ok, message

        out = read_dds_header(dst)
        assert out.is_cubemap
        face = level_sizes(out.width, out.height, PixelFormat.DXT1)[0]
        assert dst.stat().st_size - 4 - 124 == face * 6

    def test_a_compressed_cubemap_is_never_given_a_mip_chain(self, tmp_path):
        # Adding one would mean decoding it, which flattens it to face 0.
        src = self._cubemap_dds(tmp_path)
        compressed = tmp_path / "compressed.dds"
        ensure_block_compressed(src, compressed, PixelFormat.DXT1)

        dst = tmp_path / "chained.dds"
        ok, message = add_mip_chain(compressed, dst)
        assert ok
        assert dst.read_bytes() == compressed.read_bytes(), message


class TestAddMipChain:
    def _chainless_dds(self, tmp_path, size=(64, 64)):
        src = tmp_path / "src.dds"
        Image.new("RGBA", size, (200, 40, 40, 255)).save(
            src, format="DDS", pixel_format="DXT1"
        )
        return src

    def test_adds_a_chain_to_a_chainless_texture(self, tmp_path):
        src = self._chainless_dds(tmp_path)
        assert read_dds_header(src).mip_levels == 1

        dst = tmp_path / "out.dds"
        ok, message = add_mip_chain(src, dst)
        assert ok, message
        assert read_dds_header(dst).mip_levels == \
            len(level_sizes(64, 64, PixelFormat.DXT1))

    def test_leaves_level_zero_byte_identical(self, tmp_path):
        # Baked lighting must not pick up a generation of re-encoding just to
        # gain the smaller levels.
        src = self._chainless_dds(tmp_path)
        dst = tmp_path / "out.dds"
        add_mip_chain(src, dst)

        top = level_sizes(64, 64, PixelFormat.DXT1)[0]
        head = 4 + 124
        assert src.read_bytes()[head:head + top] == dst.read_bytes()[head:head + top]

    def test_already_chained_texture_is_copied_untouched(self, tmp_path):
        src = tmp_path / "chained.dds"
        write_mipped_dds(Image.new("RGBA", (64, 64)), src, PixelFormat.DXT1)
        dst = tmp_path / "out.dds"

        ok, _ = add_mip_chain(src, dst)
        assert ok
        assert dst.read_bytes() == src.read_bytes()
