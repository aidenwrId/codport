"""
Shipped effect element flags are in Black Ops II's layout (codport/validate/output_audit.py, and the
flag move in the fork's FxLoaderT6 for Black Ops packages).

zombie_coast v74: Black Ops' FxElemDef flags were copied unmoved -- its 0x4000 (a quarter of its
elements) read as Black Ops II's item clip, its draw-past-fog as die-on-touch -- and the egg's sky
beam never showed. Stock zm_nuked and zm_tomb set item clip on 6 of 4,538 elements; v74 on 582 of 1,495.
"""

from __future__ import annotations

import json

from codport.validate.output_audit import check_fx_flag_layout


def _effect(root, name, flags):
    folder = root / "fxpkg" / name.replace("/", "@")
    folder.mkdir(parents=True)
    elements = [{"index": i, "flags": f} for i, f in enumerate(flags)]
    (folder / "effect.json").write_text(json.dumps({"name": name, "elements": elements}), encoding="utf-8")


def test_black_ops_flags_unmoved_block(tmp_path):
    _effect(tmp_path, "maps/zombie/fx_zmb_coast_beam_vert_shaft", [0x14086] * 5 + [0x51214082] * 3 + [0x86] * 2)
    _effect(tmp_path, "maps/zombie/fx_zmb_coast_ice_mist", [0x4086] * 100 + [0x86] * 100)
    result = check_fx_flag_layout(tmp_path)
    assert result["judged"] and not result["ok"] and result["item_clip_elements"] == 108
    assert result["examples"][0] == "maps/zombie/fx_zmb_coast_beam_vert_shaft"


def test_black_ops_ii_layout_passes(tmp_path):
    _effect(tmp_path, "maps/zombie/fx_zmb_coast_beam_vert_shaft", [0x21086] * 200 + [0x4086])
    result = check_fx_flag_layout(tmp_path)
    assert result["judged"] and result["ok"] and result["item_clip_elements"] == 1


def test_too_few_elements_are_not_judged(tmp_path):
    _effect(tmp_path, "a/b", [0x4086] * 10)
    result = check_fx_flag_layout(tmp_path)
    assert not result["judged"] and result["ok"]
