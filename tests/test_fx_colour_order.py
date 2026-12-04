"""
Shipped effect colours are red first, as Black Ops II reads them (codport/validate/output_audit.py,
and the colour swap in the fork's FxLoaderT6 for Black Ops packages).

zombie_coast v73: Black Ops keeps effect colours blue first; copied verbatim, its explosions burned
blue. Over both games' fire, explosion and spark effects Black Ops' samples run blue-first 972 to
139, Black Ops II's red-first 2,681 to 175.
"""

from __future__ import annotations

import struct

from codport.validate.output_audit import check_fx_colour_order


def _effect(root, name, colours):
    folder = root / "fxpkg" / name
    folder.mkdir(parents=True)
    data = b"".join(struct.pack("<4B20x4B20x", *c, *c) for c in colours)
    (folder / "vis_samples.bin").write_bytes(data)


def test_blue_first_warm_effects_block(tmp_path):
    _effect(tmp_path, "weapon@jackal@fx_jackal_exp", [(0, 212, 255, 78)] * 60)
    result = check_fx_colour_order(tmp_path)
    assert result["judged"] and not result["ok"] and result["blue_first_samples"] == 60


def test_red_first_warm_effects_pass_and_cold_effects_are_not_read(tmp_path):
    _effect(tmp_path, "weapon@jackal@fx_jackal_exp", [(255, 212, 0, 78)] * 60)
    _effect(tmp_path, "maps@zombie@fx_zmb_coast_ice_mist", [(0, 128, 255, 40)] * 60)
    result = check_fx_colour_order(tmp_path)
    assert result["ok"] and result["red_first_samples"] == 60 and result["warm_effects"] == 1
