"""
Infrared scopes and their thermal characters (codport/bo2/thermal.py).

zombie_coast v147: the upgraded Scavenger's scope was blue, as in Black Ops, but its zombies did not
glow -- Black Ops II draws the IR view only for a weapon with `infrared` set, and a character glows only
through its materials' `thermalMaterial`.
"""

from __future__ import annotations

import json

from codport.bo2.thermal import SUFFIX, TEMPLATE, is_infrared_scope, thermal_material, write_thermal_materials
from tests.test_board_skin import _board_glb

TEMPLATE_JSON = {
    "techniqueSet": "mc_sw4_3d_thermal_w9wzw265",
    "textures": [{"name": "Thermal_Map", "image": "c_zom_zombie1_body_ir"},
                 {"name": "Thermal_Gradient", "image": "thermal_gradient2"},
                 {"name": "Normal_Map", "image": "c_zom_zombie1_body_n"},
                 {"name": "radiantDiffuseMap", "image": "sw_radiant_default"}],
}


def test_ir_scopes_are_the_ir_overlays():
    assert is_infrared_scope({"adsOverlayShader": "scope_overlay_nsp3a_ir"})
    assert not is_infrared_scope({"adsOverlayShader": "scope_overlay_m40a3"})
    assert not is_infrared_scope({})


def test_the_heat_map_is_black_ops_own_where_it_has_one():
    sparkly = {"textures": [{"name": "Diffuse_MapSampler", "image": "body_c"}, {"name": "Heat_Map", "image": "body_h"},
                            {"name": "Normal_Map", "image": "body_n"}]}
    images = {t["name"]: t["image"] for t in thermal_material(TEMPLATE_JSON, sparkly)["textures"]}
    assert images["Thermal_Map"] == "body_h" and images["Normal_Map"] == "body_n"
    assert images["Thermal_Gradient"] == "thermal_gradient2"
    cloth = {"textures": [{"name": "Diffuse_MapSampler", "image": "coat_c"}]}
    images = {t["name"]: t["image"] for t in thermal_material(TEMPLATE_JSON, cloth)["textures"]}
    assert images["Thermal_Map"] == "coat_c" and images["Normal_Map"] == "c_zom_zombie1_body_n"
    assert thermal_material(TEMPLATE_JSON, {"textures": []}) is None


def test_character_materials_are_linked_to_their_thermal_copies(tmp_path):
    raw, donor = tmp_path / "raw", tmp_path / "donor"
    _board_glb(raw / "model_export" / "c_zom_body_lod0.glb", material="mc/mtl_c_zom_body")
    _board_glb(raw / "model_export" / "p_crate_lod0.glb", material="mc/mtl_crate")
    (raw / "xmodel").mkdir(parents=True)
    for name in ("c_zom_body", "p_crate"):
        (raw / "xmodel" / f"{name}.json").write_text(
            json.dumps({"lods": [{"file": f"model_export/{name}_lod0.glb"}]}), encoding="utf-8")
    (raw / "materials" / "mc").mkdir(parents=True)
    for name in ("mtl_c_zom_body", "mtl_crate"):
        (raw / "materials" / "mc" / f"{name}.json").write_text(
            json.dumps({"textures": [{"name": "Diffuse_MapSampler", "image": f"{name}_c"}]}), encoding="utf-8")
    (donor / "materials" / "mc").mkdir(parents=True)
    (donor / "materials" / f"{TEMPLATE}.json").write_text(json.dumps(TEMPLATE_JSON), encoding="utf-8")

    result = write_thermal_materials(raw, [donor])

    assert result.linked == ["mc/mtl_c_zom_body"] and result.written == ["mc/mtl_c_zom_body" + SUFFIX]
    body = json.loads((raw / "materials" / "mc" / "mtl_c_zom_body.json").read_text(encoding="utf-8"))
    assert body["thermalMaterial"] == "mc/mtl_c_zom_body" + SUFFIX
    crate = json.loads((raw / "materials" / "mc" / "mtl_crate.json").read_text(encoding="utf-8"))
    assert "thermalMaterial" not in crate
