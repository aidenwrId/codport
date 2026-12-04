"""
World at War effects packed as Black Ops' dumper packs its own (codport/convert/t4_fx.py).
"""

from __future__ import annotations

import json
import struct

from codport.convert.t4_fx import ELEM_DEF, T4_TO_T6_ELEM_TYPE, convert_folder, remap_flags


def _effect(elem_type=0, flags=0, color=(10, 20, 30, 40), visuals=None):
    return {
        "name": "env/test/fx_thing", "flags": 0, "efPriority": 3, "totalSize": 999, "msecLoopingLife": 0,
        "elemDefCountLooping": 1, "elemDefCountOneShot": 0, "elemDefCountEmission": 0,
        "elemDefs": [{
            "elemType": elem_type, "flags": flags, "spawnLooping": [4, 3], "spawnOneShot": [4, 3],
            "spawnRange": [0.0, 3000.0], "lifeSpanMsec": [4000, 1000], "windInfluence": 0.5,
            "atlas": {"behavior": 1, "index": 4, "fps": 0, "loopCount": 1, "colIndexBits": 1, "rowIndexBits": 1,
                      "entryCount": 4},
            "velSamples": [{}, {}],
            "visSamples": [{"base": {"color": list(color), "size": [1.0, 2.0], "scale": 3.0}, "amplitude": {}}] * 2,
            "visuals": visuals if visuals is not None else [{"material": "gfx_smoke"}],
            "sortOrder": 5, "lightingFrac": 0,
        }],
    }


def _pack(tmp_path, data):
    (tmp_path / "fx" / "env").mkdir(parents=True)
    (tmp_path / "fx" / "env" / "fx_thing.w2bfx.json").write_text(json.dumps(data))
    result = convert_folder(tmp_path)
    folder = tmp_path / "fxpkg" / "env@test@fx_thing"
    return result, folder, json.loads((folder / "effect.json").read_text())


def test_package_is_black_ops_layout(tmp_path):
    result, folder, manifest = _pack(tmp_path, _effect())
    assert result.packages == ["env/test/fx_thing"]
    assert manifest["sourceGame"] == "T4" and manifest["elems"]["stride"] == 292
    elem = (folder / "elems.bin").read_bytes()
    assert len(elem) == ELEM_DEF.size == 292
    assert struct.unpack_from("<2i", elem, 4) == (4, 3)
    assert struct.unpack_from("<f", elem, 180)[0] == 0.5
    assert elem[184:188] == bytes([0, 1, 1, 1])                 # billboard, 1 visual, 2 vel, 2 vis samples
    assert elem[172:180] == bytes([1, 4, 0, 1, 1, 1, 4, 2])
    assert struct.unpack_from("<2f", elem, 272) == (1.0, 1.0)
    assert len((folder / "vel_samples.bin").read_bytes()) == 2 * 96
    assert len((folder / "vis_samples.bin").read_bytes()) == 2 * 48


def test_colours_become_red_first(tmp_path):
    _, folder, _ = _pack(tmp_path, _effect(color=(118, 197, 255, 7)))
    assert (folder / "vis_samples.bin").read_bytes()[:4] == bytes([255, 197, 118, 7])


def test_flags_move_like_black_ops(tmp_path):
    _, folder, manifest = _pack(tmp_path, _effect(flags=1 << 14 | 1 << 13 | 1))
    flags = struct.unpack_from("<i", (folder / "elems.bin").read_bytes(), 0)[0]
    assert flags == remap_flags(1 << 14 | 1 << 13 | 1) == (1 << 14 | 1)   # 13 -> 14, 14 dropped
    assert manifest["elements"][0]["flags"] == flags


def test_element_types_and_visuals(tmp_path):
    assert T4_TO_T6_ELEM_TYPE[5] == 6 and T4_TO_T6_ELEM_TYPE[11] == 12
    _, folder, manifest = _pack(tmp_path, _effect(elem_type=10, visuals=[{"materials": ["mc/a", "wc/a"]}]))
    assert (folder / "elems.bin").read_bytes()[184] == 11
    assert manifest["elements"][0]["visuals"] == {"kind": "mark", "marks": [["mc/a", "wc/a"]]}


def test_spark_clouds_are_counted(tmp_path):
    result, folder, _ = _pack(tmp_path, _effect(elem_type=5))
    assert result.spark_clouds == 1 and (folder / "elems.bin").read_bytes()[184] == 6


def test_shared_zones_live_where_each_game_keeps_them(tmp_path):
    from codport.convert.shared_fx import SHARED_ZONES, shared_zone_path

    assert shared_zone_path(tmp_path, "t5", "common") == tmp_path / "zone" / "common" / "common.ff"
    assert shared_zone_path(tmp_path, "t4", "common") == tmp_path / "zone" / "english" / "common.ff"
    assert SHARED_ZONES["t4"]["zm"] == ("common", "code_post_gfx")


def test_trail_elements_always_carry_a_trail(tmp_path):
    # WaW trail (3) with no trail data in the dump: BO2 dereferences the trail pointer unchecked.
    _, folder, manifest = _pack(tmp_path, _effect(elem_type=3))
    trail = manifest["elements"][0]["trail"]
    assert trail and trail["vertCount"] == 2 and trail["indCount"] == 2 and trail["splitDist"] > 0
    assert len((folder / "trail_verts.bin").read_bytes()) == 2 * 20
    assert manifest["trailVertsFile"] == "trail_verts.bin" and manifest["trailIndsFile"] == "trail_inds.bin"


def test_empty_visual_names_are_dropped_and_packages_pass_the_pointer_check(tmp_path):
    from codport.validate.fx_pointers import check_folder

    _, folder, manifest = _pack(tmp_path, _effect(visuals=[{"material": ""}]))
    assert manifest["elements"][0]["visualCount"] == 0
    assert (folder / "elems.bin").read_bytes()[185] == 0
    assert check_folder(tmp_path) == []
