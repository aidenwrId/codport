"""
A material drawn in a region its technique set cannot draw is caught before install.

Regression for mp_area51 v26, mp_nuked v27 and mp_kowloon v2: one additive decal each on
`wpc_unlitdecalblend_add_j26wq580`, in emissiveTrans with only the unlit slot marked, and the game
quit silently the moment the world drew.
"""

from __future__ import annotations

import json

from codport.validate.material_regions import check_material_regions

UNLIT_ONLY = [-1, -1, 0] + [-1] * 33
STOCK_UNLIT_DECAL = [-1, -1, 0, 0] + [-1] * 28 + [1, -1, -1, -1]
LIT = [0, 1, 2, -1] + [2] * 22 + [-1] * 6 + [3, -1, -1, 4]


def _write(root, name, region, entry):
    path = root / "materials" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"cameraRegion": region, "stateBitsEntry": entry,
                                "techniqueSet": "wpc_unlitdecalblend_add_j26wq580"}))


def test_an_emissive_decal_without_the_emissive_technique_is_caught(tmp_path):
    _write(tmp_path, "wc/kow_art_graffiti", "emissiveTrans", UNLIT_ONLY)
    result = check_material_regions(tmp_path)
    assert not result["ok"]
    assert result["problems"] == [{"material": "wc/kow_art_graffiti", "region": "emissiveTrans",
                                   "missing": "emissive", "techniqueSet": "wpc_unlitdecalblend_add_j26wq580"}]


def test_a_lit_region_without_the_lit_technique_is_caught(tmp_path):
    _write(tmp_path, "wc/a51_dec_glass_broken", "litOpaque", UNLIT_ONLY)
    assert check_material_regions(tmp_path)["problems"][0]["missing"] == "lit"


def test_stock_shaped_materials_pass(tmp_path):
    _write(tmp_path, "wc/decal", "emissiveTrans", STOCK_UNLIT_DECAL)
    _write(tmp_path, "wc/wall", "litOpaque", LIT)
    _write(tmp_path, "wc/ui_thing", "none", UNLIT_ONLY)
    result = check_material_regions(tmp_path)
    assert result["ok"] and result["checked"] == 2
