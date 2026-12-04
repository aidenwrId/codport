"""The source map's own probe cube becomes the port's reflection probe."""

import json
import struct
from pathlib import Path

import pytest

from codport.bo2.reflection_probe import PROBE_IMAGE, choose_source_probe, cube_iwi, read_cube_dds, write_probe

COAST = Path(r"C:\Users\iibug\Documents\codport\zombie_coast_bo2_v33\extracted\images")
COAST_BUILT = Path(r"C:\Users\iibug\Documents\Codex\2026-09-13\referenced-chatgpt-conversation-this-is-an-2"
                   r"\work\coast-fix\bo2\zone_raw\zombie_coast\images\codport_coast_probe_outdoor.iwi")


def _cube(path: Path, size: int, mips: int, fill: int) -> Path:
    header = bytearray(128)
    header[:4] = b"DDS "
    struct.pack_into("<IIIII", header, 4, 124, 0x1 | 0x2 | 0x4 | 0x1000 | 0x20000, size, size, 0)
    struct.pack_into("<I", header, 28, mips)
    header[84:88] = b"DXT1"
    struct.pack_into("<I", header, 112, 0xFE00)
    face = b"".join(bytes([fill]) * (max(1, (size >> m) // 4) ** 2 * 8) for m in range(mips))
    path.write_bytes(bytes(header) + face * 6)
    return path


def test_iwi_layout(tmp_path: Path):
    cube = read_cube_dds(_cube(tmp_path / "_reflection_probe1.dds", 64, 7, 3))
    iwi = cube_iwi(cube)
    fmt, flags, w, h, d = struct.unpack_from("<BBHHH", iwi, 4)
    sizes = struct.unpack_from("<8I", iwi, 32)
    assert iwi[:4] == b"IWi\x1b" and (fmt, flags, w, h, d) == (0x0B, 0x04, 64, 64, 1)
    assert sizes[0] == len(iwi)                       # through the largest level = whole file
    assert len(iwi) == 64 + 6 * sum(max(1, (64 >> m) // 4) ** 2 * 8 for m in range(7))


def test_placeholder_is_skipped_and_stale_side_car_removed(tmp_path: Path):
    images, zone = tmp_path / "images", tmp_path / "zone"
    images.mkdir()
    _cube(images / "_reflection_probe0.dds", 4, 1, 0)
    (zone / "BSP").mkdir(parents=True)
    (zone / "BSP" / "map_reflection_probe.json").write_text("{}")
    assert write_probe(images, zone) is None
    assert not (zone / "BSP" / "map_reflection_probe.json").exists()

    _cube(images / "_reflection_probe1.dds", 64, 7, 5)
    assert write_probe(images, zone) == "_reflection_probe1.dds"
    side = json.loads((zone / "BSP" / "map_reflection_probe.json").read_text())
    assert side["image"] == PROBE_IMAGE and side["mapType"] == 5 and side["semantic"] == 1 and side["category"] == 1
    assert (zone / "images" / f"{PROBE_IMAGE}.iwi").is_file()


@pytest.mark.skipif(not COAST.is_dir() or not COAST_BUILT.is_file(), reason="zombie_coast dump not present")
def test_coast_outdoor_probe_matches_the_hand_built_one():
    cube = choose_source_probe(COAST)
    assert cube.path.name == "_reflection_probe1.dds"  # storm sky and sea, not the lighthouse inside
    assert cube_iwi(cube) == COAST_BUILT.read_bytes()


def test_every_source_probe_is_carried_in_index_order(tmp_path: Path):
    images, zone = tmp_path / "images", tmp_path / "zone"
    images.mkdir()
    _cube(images / "_reflection_probe0.dds", 4, 3, 0)    # Black Ops' 4x4 black placeholder
    _cube(images / "_reflection_probe1.dds", 64, 7, 5)   # outdoors
    _cube(images / "_reflection_probe2.dds", 64, 7, 9)   # indoors
    gfx = {
        "lighting": {"reflectionProbes": [
            {"image": "*reflection_probe0", "origin": [0, 0, 0]},
            {"image": "*reflection_probe1", "origin": [-3199, -1058, 11]},
            {"image": "*reflection_probe2", "origin": [-94, 1308, 315]},
            {"image": "*reflection_probe3", "origin": [1, 2, 3]},     # no cube dumped
        ]},
        "cells": [{"reflectionProbes": [1]}, {"reflectionProbes": [2, 1]}, {"reflectionProbes": [9]}],
    }
    assert write_probe(images, zone, gfx).startswith("4 probes")
    side = json.loads((zone / "BSP" / "map_reflection_probe.json").read_text())
    # The 4x4 placeholder (probe 0, which Black Ops II hands the view model) takes the brightest real probe,
    # as a missing cube does: shipped black, the M1911 reflected black (v128).
    assert [p["image"] for p in side["probes"]] == [PROBE_IMAGE, f"{PROBE_IMAGE}1", f"{PROBE_IMAGE}2", PROBE_IMAGE]
    assert side["probes"][1]["origin"] == [-3199.0, -1058.0, 11.0]
    assert side["cellProbes"] == [1, 2]                 # what the source's cells list, no out-of-range index
    assert side["image"] == PROBE_IMAGE                 # still there for a single-probe linker
    for name in (f"{PROBE_IMAGE}{i}" for i in (1, 2)):
        assert (zone / "images" / f"{name}.iwi").is_file()
    for i in (0, 3):
        assert not (zone / "images" / f"{PROBE_IMAGE}{i}.iwi").exists()


def test_black_ops_shaders_get_black_ops_own_probe_levels(tmp_path: Path):
    """The ported shaders pick level 8 * roughness as Black Ops does: level k is Black Ops' level k."""
    from codport.bo2.reflection_probe import linear_cube_iwi

    size, mips = 16, 5
    header = bytearray(_cube(tmp_path / "c.dds", size, mips, 0).read_bytes()[:128])
    fills = [0x10, 0x40, 0x80, 0xC0, 0xF0]
    face = b"".join(bytes([fills[m]]) * (max(1, (size >> m) // 4) ** 2 * 8) for m in range(mips))
    (tmp_path / "c.dds").write_bytes(bytes(header) + face * 6)
    cube = read_cube_dds(tmp_path / "c.dds")

    def level_1_texel(data: bytes) -> bytes:
        # Levels are stored smallest first, six faces each: level 1 of 16 px is 8x8 RGBA.
        sizes = [max(1, size >> m) ** 2 * 4 * 6 for m in range(mips)]
        start = 64 + sum(sizes[2:])
        return data[start:start + 4]

    own, remapped = linear_cube_iwi(cube, bo1_levels=True), linear_cube_iwi(cube)
    assert level_1_texel(own) != level_1_texel(remapped)
