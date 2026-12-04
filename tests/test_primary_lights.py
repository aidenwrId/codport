"""
The source map's primary lights carried into Black Ops II.

Both games add primary lights to static geometry at runtime; a port with only the sun leaves
every lamp dark. The struct and the shader constants built from it match field for field except
the type numbers, the distance attenuation and the sun (see codport.bo2.primary_lights).
"""

from __future__ import annotations

import json
import struct
from types import SimpleNamespace

import pytest

from codport.bo2.primary_lights import (DEFAULT_DEF, SATURATED_ATTENUATION, collect_primary_lights,
                                        convert_light, dds_to_iwi, write_primary_lights)


def t5_light(type_=3, attenuation=(1.0, 0.0, 0.0, 0.0), def_name="white_light", colour=(2.0, 3.0, 4.0)):
    return {
        "type": type_, "canUseShadowMap": 1, "exponent": 0, "priority": 0, "cullDist": 1000,
        "color": list(colour), "diffuseColor": list(colour) + [0.0], "specularColor": list(colour) + [0.0],
        "dir": [0.0, 0.0, -1.0], "origin": [10.0, 20.0, 30.0], "radius": 200.0,
        "cosHalfFovOuter": 0.5, "cosHalfFovInner": 0.6, "cosHalfFovExpanded": 0.5,
        "rotationLimit": 1.0, "translationLimit": 0.0, "mipDistance": 200.0,
        "attenuation": list(attenuation), "falloff": [0.0, 200.0, 0.0, 0.0], "angle": [0, 0, 0, 1],
        "aAbB": [0.75, 1.0, 0.75, 1.0], "cookieControl0": [0, 0, 1, 1], "cookieControl1": [0, 0, 0, 0],
        "cookieControl2": [0, 0, 0, 0], "defName": def_name,
    }


def test_omni_becomes_black_ops_ii_omni():
    """Black Ops' omni is 3; Black Ops II's 3 is a square spot and its omni is 5."""
    assert convert_light(t5_light(3))[0]["type"] == 5
    assert convert_light(t5_light(2))[0]["type"] == 2


def test_a_constant_attenuation_is_exact():
    out, note = convert_light(t5_light(attenuation=(1.0, 0.0, 0.0, 0.0)))
    assert note is None
    assert out["dAttenuation"] == SATURATED_ATTENUATION
    # saturate(dAttenuation / d^2) is 1 at any distance a map has.
    assert min(1.0, out["dAttenuation"] / 30000.0 ** 2) == 1.0
    assert out["roundness"] == 0.0  # an omni's roundness is unused
    # A spot's Black Ops 0 would make a Black Ops II square spot (zombie_coast v79's white wedges).
    assert convert_light(t5_light(2))[0]["roundness"] == 1.0


def test_a_constant_other_than_one_scales_the_colour():
    out, _ = convert_light(t5_light(attenuation=(0.5, 0.0, 0.0, 0.25)))
    assert out["color"] == [1.0, 1.5, 2.0]
    assert out["diffuseColor"][:3] == [1.0, 1.5, 2.0]
    assert out["roundness"] == 0.25  # attenuation.w is Black Ops II's roundness


def test_a_distance_attenuation_is_reported():
    _, note = convert_light(t5_light(attenuation=(1.0, 0.01, 0.0, 0.0)))
    assert note and "distance" in note


def test_the_sun_is_white_and_keeps_its_direction():
    sun = t5_light(1, colour=(9.5, 10.3, 11.0))
    sun["dir"] = [-0.58, 0.15, 0.8]
    out, _ = convert_light(sun, is_sun=True)
    assert out["type"] == 1 and out["color"] == [1.0, 1.0, 1.0]
    assert out["dir"] == [-0.58, 0.15, 0.8]


def test_a_gobo_uses_its_cookie():
    assert convert_light(t5_light(2, def_name="gobo_grate"))[0]["useCookie"] == 255
    assert convert_light(t5_light(2, def_name=DEFAULT_DEF))[0]["useCookie"] == 0


def _package(lights, sun=1, game="T5"):
    return SimpleNamespace(source_game=game, primary_lights=lights,
                           gfx={"lighting": {"sunPrimaryLightIndex": sun}})


def test_lights_keep_their_source_indices_and_definitions(tmp_path):
    (tmp_path / "lights").mkdir()
    (tmp_path / "lights" / "white_light.json").write_text(
        json.dumps({"name": "white_light", "image": "whitesquare", "samplerState": 114, "lmapLookupStart": 0}))
    empty = t5_light(0, def_name="")
    got = collect_primary_lights(_package([empty, t5_light(1, def_name=""), t5_light(3), t5_light(2, def_name="gobo")]), tmp_path)
    assert got.count == 4 and got.sun_index == 1
    assert [l["type"] for l in got.lights] == [0, 1, 5, 2]
    assert [d.name for d in got.defs] == ["white_light"]
    assert got.defs[0].image == "whitesquare" and got.defs[0].sampler_state == 114
    assert any("gobo" in n for n in got.notes)  # not in the dump


def test_only_black_ops_sources():
    assert collect_primary_lights(_package([t5_light(0), t5_light(1)], game="IW4"), None) is None
    assert collect_primary_lights(_package([t5_light(1)]), None) is None


def test_side_car_round_trip(tmp_path):
    got = collect_primary_lights(_package([t5_light(0, def_name=""), t5_light(1, def_name="")]), None)
    path = write_primary_lights(got, tmp_path)
    data = json.loads(path.read_text())
    assert data["sunIndex"] == 1 and len(data["lights"]) == 2
    assert write_primary_lights(None, tmp_path) is None and not path.exists()


def _dds(width, height, fourcc=b"", a8=False, mips=1):
    header = bytearray(128)
    header[:4] = b"DDS "
    struct.pack_into("<I", header, 4, 124)
    struct.pack_into("<I", header, 8, 0x1 | 0x2 | 0x4 | 0x1000 | (0x20000 if mips > 1 else 0))
    struct.pack_into("<II", header, 12, height, width)
    struct.pack_into("<I", header, 28, mips)
    struct.pack_into("<I", header, 76, 32)
    if a8:
        struct.pack_into("<I", header, 80, 0x2)  # DDPF_ALPHA
        struct.pack_into("<I", header, 88, 8)
        struct.pack_into("<I", header, 104, 0xFF)
        body = b"".join(bytes([m]) * max(1, width >> m) * max(1, height >> m) for m in range(mips))
    else:
        struct.pack_into("<I", header, 80, 0x4)
        header[84:88] = fourcc
        body = b"".join(bytes(8) * max(1, (width >> m) // 4) * max(1, (height >> m) // 4) for m in range(mips))
    struct.pack_into("<I", header, 108, 0x1000)
    return bytes(header) + body


def test_an_alpha_only_gobo_stays_alpha_only(tmp_path):
    path = tmp_path / "gobo.dds"
    path.write_bytes(_dds(8, 8, a8=True, mips=4))
    iwi = dds_to_iwi(path)
    assert iwi is not None and iwi[:4] == b"IWi\x1b"
    assert iwi[4] == 0x05  # IMG_FORMAT_BITMAP_ALPHA
    assert struct.unpack_from("<I", iwi, 32)[0] == len(iwi)  # level 0 ends the file
    assert len(iwi) == 64 + 64 + 16 + 4 + 1


def test_a_dxt1_image(tmp_path):
    path = tmp_path / "whitesquare.dds"
    path.write_bytes(_dds(8, 8, fourcc=b"DXT1", mips=2))
    iwi = dds_to_iwi(path)
    assert iwi[4] == 0x0B and len(iwi) == 64 + 32 + 8
