"""Black Ops' world water is drawn with Black Ops II's copy of its own shader, inputs carried by hash."""

from __future__ import annotations

import json

from codport.convert import water

#: zombie_coast's sea, as OAT dumps it (constants with and without names).
COAST_OCEAN = {
    "techniqueSet": "wc_cod7water_cp_vg_co",
    "constants": [
        {"literal": [0.12, 0.99, 0.12, -0.99], "nameFragment": "waterHiNorma", "nameHash": 27397098},
        {"literal": [1.0, 1.0, 1.0, 1.0], "nameFragment": "waterCustomR", "nameHash": 214290547},
        {"literal": [0.04, 0.05, 0.07, 0.08], "nameFragment": "waterNormalS", "nameHash": 323802060},
        {"literal": [0.05, 0.99, 0.05, -0.99], "nameFragment": "waterLoNorma", "nameHash": 1855396200},
        {"literal": [1.0, -0.5, 1.0, -0.5], "nameFragment": "waterNormalS", "nameHash": 2251460126},
        {"literal": [0.0007, 0.0, 0.0007, 0.0], "nameFragment": "waterBobWeav", "nameHash": 2303793277},
        {"literal": [444.4, 10.7, 0.25, 0.05], "nameFragment": "waterControl", "nameHash": 2815841958},
        {"literal": [1420.2, 54.9, 0.0204, 0.9796], "nameFragment": "waterControl", "nameHash": 2815841959},
        {"literal": [0.125, 0.15, 0.2, 1.0], "name": "waterColorN"},
        {"literal": [0.125, 0.15, 0.2, 0.0001], "name": "waterColorF"},
        {"literal": [0.05, 0.05, 0.05, 1.0], "name": "waterColorS"},
        {"literal": [0.0005, 0.0005, 0.002, 0.002], "nameFragment": "waterNormalP", "nameHash": 3341333671},
    ],
    "textures": [
        {"image": "ocean_waves_bump", "nameHash": 449481358, "semantic": "normalMap", "samplerState": {}},
        {"image": "ocean_waves_bump", "nameHash": 449481359, "semantic": "normalMap", "samplerState": {}},
        {"image": "zom_ocean_skybox_ft", "nameHash": 4185072168, "semantic": "colorMap",
         "samplerState": {"clampU": True, "clampV": True, "clampW": True}},
    ],
}


def test_the_name_hash_is_the_one_both_games_use():
    # Values read off Black Ops II's own technique sets and Black Ops' own material.
    assert water.r_hash("waterColorN") == 3178532486
    assert water.r_hash("waterColorS") == 3178532507
    assert water.r_hash("waterControlVar0") == 2815841959
    assert water.r_hash("normalMap00") == 449481359
    assert water.r_hash("customReflectionMap") == 4185072168
    assert all(water.r_hash(name) == h for h, name in water.T6_WATER_CONSTANTS.items())


def test_only_the_open_water_shader_is_recognised():
    assert water.is_source_water("wc_cod7water_cp_vg_co")
    assert not water.is_source_water("wc_cod7watershore_something")
    assert not water.is_source_water("wc_l_sm_r0c0n0s0")


def test_coasts_sea_keeps_its_own_values_and_images(tmp_path):
    source = tmp_path / "zom_ocean_water_dynamic.json"
    source.write_text(json.dumps(COAST_OCEAN), encoding="utf-8")
    techset, payload, images, notes = water.water_material(
        source, ["2", "4", "10", "200"], {"ocean_waves_bump", "zom_ocean_skybox_ft"})
    assert techset == water.T6_WATER_REFLECTIVE          # it has the custom reflection map
    constants = {c["name"]: c["literal"] for c in payload["constants"]}
    assert constants["waterColorN"] == [0.125, 0.15, 0.2, 1.0]
    assert constants["waterControlVar0"] == [1420.2, 54.9, 0.0204, 0.9796]
    assert constants["waterCustomReflectionProbeScale"] == [1.0, 1.0, 1.0, 1.0]
    assert "waterColorF" not in constants                # no variant reads it
    slots = {t["name"]: t for t in payload["textures"]}
    assert slots["normalMap00"]["image"] == slots["normalMap01"]["image"] == "ocean_waves_bump"
    assert slots["customReflectionMap"]["image"] == "zom_ocean_skybox_ft"
    assert slots["customReflectionMap"]["samplerState"]["clampU"] is True
    assert sorted(images) == ["ocean_waves_bump", "zom_ocean_skybox_ft"]
    # The renderer walks both tables forward in ascending hash order (v46 faulted at 0x77c253 on a
    # sea whose constants were in name order).
    for table in ("constants", "textures"):
        hashes = [water.r_hash(e["name"]) for e in payload[table]]
        assert hashes == sorted(hashes), table
    assert payload["cameraRegion"] == "litOpaque" and payload["sortKey"] == 4
    assert len(payload["stateBitsEntry"]) == 36
    assert any("waterBobWeave" in n for n in notes)


def test_without_a_reflection_map_the_plain_variant_is_used_and_missing_images_are_filled(tmp_path):
    data = dict(COAST_OCEAN)
    data["textures"] = COAST_OCEAN["textures"][:2]
    data["constants"] = [c for c in COAST_OCEAN["constants"] if c.get("nameHash") != 214290547]
    source = tmp_path / "pool.json"
    source.write_text(json.dumps(data), encoding="utf-8")
    techset, payload, images, notes = water.water_material(source, [], set())
    assert techset == water.T6_WATER_PLAIN
    assert {t["image"] for t in payload["textures"]} == {"$identitynormalmap"}
    assert images == []


def test_a_material_missing_a_needed_constant_is_left_to_the_matcher(tmp_path):
    data = dict(COAST_OCEAN)
    data["constants"] = [c for c in COAST_OCEAN["constants"] if c.get("name") != "waterColorN"]
    source = tmp_path / "broken.json"
    source.write_text(json.dumps(data), encoding="utf-8")
    assert water.water_material(source, [], set()) is None


def test_every_material_payload_is_ordered_by_hash():
    from codport.bo2.schema import SCHEMAS, AssetType

    payload = SCHEMAS[AssetType.MATERIAL].apply_defaults({
        "techniqueSet": "x",
        "constants": [{"name": "waterNormalScrollSpeed"}, {"name": "waterLoNormalScroll"},
                      {"name": "waterHiNormalScroll"}, {"nameFragment": "waterNormalP", "nameHash": 3341333671}],
        "textures": [{"name": "customReflectionMap"}, {"name": "normalMap01"}, {"name": "normalMap00"}],
    })
    assert [c.get("name") or c["nameFragment"] for c in payload["constants"]] == [
        "waterHiNormalScroll", "waterNormalScrollSpeed", "waterLoNormalScroll", "waterNormalP"]
    assert [t["name"] for t in payload["textures"]] == ["normalMap01", "normalMap00", "customReflectionMap"]
