"""
Black Ops' exposure in Black Ops II's units.

Both engines scale all light by hdrControl0.x; Black Ops sets it to exposure / 8 and Black Ops II
to 2^-(exposure + 2). Carrying the number across unchanged lit zombie_coast 3.3x too bright.
"""

from __future__ import annotations

import json
import math
from types import SimpleNamespace

import pytest

from codport.bo2.exposure import (LUT_SIZE, LUT_WHITE_TEXEL, POST_OFFSET_STOPS, SCENE_SCALE,
                                  collect_exposure, t5_hdr_control, t6_exposure, t6_hdr_control,
                                  write_exposure)


def package(volumes=(), planes=(), sun=0.45, game="T5"):
    return SimpleNamespace(
        source_game=game,
        gfx={"lighting": {
            "sunParse": {"exposure": sun},
            "exposureVolumes": list(volumes),
            "exposureVolumePlanes": [list(p) for p in planes],
        }},
    )


def box_planes(lo, hi):
    """A Black Ops box volume: inside where every plane's dot >= 0."""
    return [
        (1, 0, 0, -lo[0]), (-1, 0, 0, hi[0]),
        (0, 1, 0, -lo[1]), (0, -1, 0, hi[1]),
        (0, 0, 1, -lo[2]), (0, 0, -1, hi[2]),
    ]


def t5_volume(first, count, exposure, **extra):
    return {"control": first | ((count - 1) << 16), "exposure": exposure,
            "luminanceIncreaseScale": extra.get("inc", 5.0), "luminanceDecreaseScale": extra.get("dec", 1.0),
            "featherRange": extra.get("fr", 0.0), "featherAdjust": extra.get("fa", 0.0)}


def t5_inside(volume, planes, point):
    """OpenBLOPS R_CheckExposureVolumes."""
    first, count = volume["control"] & 0xFFFF, ((volume["control"] >> 16) & 0xFF) + 1
    return all(sum(p[i] * point[i] for i in range(3)) + p[3] >= 0 for p in planes[first:first + count])


def t6_inside(volume, planes, point):
    """t6zm.exe 0x727f60."""
    first, count = volume.control >> 16, ((volume.control >> 8) & 0xFF) + 1
    return all(sum(p[i] * point[i] for i in range(3)) + p[3] <= 0 for p in planes[first:first + count])


def test_the_shader_constant_is_the_same_in_both_games():
    """The bare equivalence, before the offset the LUT undoes."""
    for e in (0.38, 0.45, 0.5, 0.7, 1.0, 2.0):
        assert t6_hdr_control(t6_exposure(e, offset=0.0)) == pytest.approx(t5_hdr_control(e))
        assert t6_hdr_control(t6_exposure(e)) == pytest.approx(t5_hdr_control(e) * 2 ** -POST_OFFSET_STOPS)


def test_zombie_coast_sun_exposure():
    """0.45 / 8 = 0.05625 = 2^-(2.152 + 2), then the LUT's offset: 3.907."""
    assert t6_exposure(0.45, offset=0.0) == pytest.approx(math.log2(2 / 0.45))
    assert t6_exposure(0.45) == pytest.approx(2.152 + POST_OFFSET_STOPS, abs=1e-3)
    assert t6_exposure(0.45) == pytest.approx(3.907, abs=1e-3)


def test_black_ops_white_lands_on_a_lut_texel():
    """Curve input 8 -> g = sqrt(SCENE_SCALE * 8) -> shoulder(g) = texel 29 of 31."""
    g = math.sqrt(SCENE_SCALE * 8.0)
    s = 0.75 + 0.25 * (1 - math.exp(-4 * (g - 0.75)))
    assert s * (LUT_SIZE - 1) == pytest.approx(LUT_WHITE_TEXEL)


def test_a_non_positive_exposure_has_no_equivalent():
    with pytest.raises(ValueError):
        t6_exposure(0.0)


def test_volumes_are_repacked_and_their_planes_flipped():
    planes = box_planes((0, 0, 0), (100, 100, 100)) + box_planes((200, 0, 0), (300, 50, 80))
    volumes = [t5_volume(0, 6, 0.7), t5_volume(6, 6, 0.38, inc=3.0, dec=2.0)]
    got = collect_exposure(package(volumes, planes))

    assert got.sun == pytest.approx(t6_exposure(0.45))
    assert len(got.volumes) == 2 and len(got.planes) == 12
    assert got.volumes[1].control == (6 << 16) | (5 << 8)
    assert got.volumes[1].exposure == pytest.approx(t6_exposure(0.38))
    assert (got.volumes[1].luminance_increase_scale, got.volumes[1].luminance_decrease_scale) == (3.0, 2.0)

    # The same points are inside the same volumes under each engine's own test.
    for point in [(50, 50, 50), (250, 25, 40), (150, 50, 50), (-1, 50, 50), (299, 49, 79), (301, 25, 40)]:
        for src, out in zip(volumes, got.volumes):
            assert t5_inside(src, planes, point) == t6_inside(out, got.planes, point), point


def test_a_volume_reading_the_runtime_table_takes_the_sun():
    got = collect_exposure(package([t5_volume(0, 6, -1.0)], box_planes((0, 0, 0), (1, 1, 1))))
    assert got.volumes[0].exposure == pytest.approx(got.sun)
    assert any("runtime exposure table" in n for n in got.notes)


def test_volumes_naming_missing_planes_are_left_out():
    got = collect_exposure(package([t5_volume(0, 10, 0.5)], box_planes((0, 0, 0), (1, 1, 1))))
    assert got.volumes == [] and got.planes == []
    assert got.sun == pytest.approx(t6_exposure(0.45))
    assert any("left out" in n for n in got.notes)


def test_a_feathered_volume_is_carried_and_reported():
    got = collect_exposure(package([t5_volume(0, 6, 0.5, fr=0.02, fa=0.2)], box_planes((0, 0, 0), (100, 100, 100))))
    volume = got.volumes[0]
    # At full feather Black Ops reaches exposure 0.7; Black Ops II gets there in stops, over a
    # negative distance.
    assert volume.exposure + volume.feather_adjust * -1 == pytest.approx(t6_exposure(0.7))
    assert volume.feather_range == pytest.approx(-0.02)
    assert any("feather" in n for n in got.notes)


def test_only_black_ops_sources_are_converted():
    assert collect_exposure(package(game="IW4")) is None
    assert collect_exposure(None) is None


def test_the_worldspawn_is_the_fallback_for_the_sun():
    pkg = package()
    pkg.gfx["lighting"]["sunParse"] = {}
    got = collect_exposure(pkg, {"exposure": ".5"})
    assert got.source_sun == 0.5 and got.sun == pytest.approx(2.0 + POST_OFFSET_STOPS)


def test_side_car_written_and_a_stale_one_removed(tmp_path):
    got = collect_exposure(package([t5_volume(0, 6, 0.7)], box_planes((0, 0, 0), (1, 1, 1))))
    path = write_exposure(got, tmp_path)
    data = json.loads(path.read_text())
    assert data["sunExposure"] == pytest.approx(got.sun)
    assert len(data["volumes"]) == 1 and len(data["planes"]) == 6
    assert data["volumes"][0]["control"] == (5 << 8)

    assert write_exposure(None, tmp_path) is None
    assert not path.exists()
