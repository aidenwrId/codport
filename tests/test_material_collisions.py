"""
Source effect materials Black Ops II also has get names of their own (codport/bo2/material_collisions.py).

zombie_coast v153: the Pack-a-Punched Black Ops II guns' muzzle flash drew as a black square -- the map's
Black Ops `gfx_fxt_gas_flash` replaced Black Ops II's own for every effect loaded with it.
"""

from __future__ import annotations

import json

from codport.bo2.material_collisions import SUFFIX, rename_colliding_effect_materials


def _effect(root, name, game, visuals):
    folder = root / "fxpkg" / name
    folder.mkdir(parents=True)
    (folder / "effect.json").write_text(json.dumps({
        "sourceGame": game,
        "elements": [{"visuals": {"kind": "material", "names": visuals}}, {"visuals": {"kind": "none", "names": [""]}}],
    }), encoding="utf-8")
    return folder / "effect.json"


def test_a_colliding_source_effect_material_is_renamed_where_the_source_uses_it(tmp_path):
    (tmp_path / "materials").mkdir()
    for name in ("gfx_fxt_gas_flash", "gfx_fxt_coast_only", "wc/gfx_impact_black01"):
        path = tmp_path / "materials" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"techniqueSet": "x"}', encoding="utf-8")
    ours = _effect(tmp_path, "maps@zombie@fx_coast_flash", "T5",
                   [",gfx_fxt_gas_flash", "gfx_fxt_coast_only", "wc/gfx_impact_black01"])
    theirs = _effect(tmp_path, "weapon@muzzleflashes_zmb_ug@fx_flash", "T6", [",gfx_fxt_gas_flash"])

    result = rename_colliding_effect_materials(tmp_path, {"GFX_FXT_GAS_FLASH", "wc/gfx_impact_black01"})

    assert result.renamed == {"gfx_fxt_gas_flash": "gfx_fxt_gas_flash" + SUFFIX}
    names = json.loads(ours.read_text(encoding="utf-8"))["elements"][0]["visuals"]["names"]
    assert names == [",gfx_fxt_gas_flash" + SUFFIX, "gfx_fxt_coast_only", "wc/gfx_impact_black01"]
    assert json.loads(theirs.read_text(encoding="utf-8"))["elements"][0]["visuals"]["names"] == [",gfx_fxt_gas_flash"]
    assert (tmp_path / "materials" / f"gfx_fxt_gas_flash{SUFFIX}.json").is_file()
    assert not (tmp_path / "materials" / "gfx_fxt_gas_flash.json").exists()


def test_a_source_image_of_a_stock_name_is_renamed_where_the_source_draws_it(tmp_path):
    from codport.bo2.material_collisions import rename_colliding_images

    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "fxt_fire_gas_flash.iwi").write_bytes(b"bo1")
    (tmp_path / "materials").mkdir()
    ours = tmp_path / "materials" / "gfx_fxt_gas_flash_bo1.json"
    ours.write_text('{"textures": [{"name": "colorMap", "image": "fxt_fire_gas_flash"}]}', encoding="utf-8")
    theirs = tmp_path / "materials" / "faction_tranzit.json"
    theirs.write_text('{"textures": [{"name": "colorMap", "image": "fxt_fire_gas_flash"}]}', encoding="utf-8")

    renamed = rename_colliding_images(tmp_path, {"fxt_fire_gas_flash"}, {"FXT_FIRE_GAS_FLASH"}, set())

    assert renamed == {"fxt_fire_gas_flash": "fxt_fire_gas_flash" + SUFFIX}
    assert json.loads(ours.read_text(encoding="utf-8"))["textures"][0]["image"] == "fxt_fire_gas_flash" + SUFFIX
    assert json.loads(theirs.read_text(encoding="utf-8"))["textures"][0]["image"] == "fxt_fire_gas_flash"
    assert (tmp_path / "images" / f"fxt_fire_gas_flash{SUFFIX}.iwi").is_file()
    assert not (tmp_path / "images" / "fxt_fire_gas_flash.iwi").exists()


def test_a_source_image_no_material_draws_is_moved_off_the_stock_name(tmp_path):
    from codport.bo2.material_collisions import rename_colliding_images

    (tmp_path / "images").mkdir()
    (tmp_path / "materials").mkdir()
    (tmp_path / "images" / "ray_gun_s.iwi").write_bytes(b"bo1")

    renamed = rename_colliding_images(tmp_path, {"ray_gun_s"}, {"ray_gun_s"}, set())

    assert renamed == {"ray_gun_s": "ray_gun_s" + SUFFIX}
    assert not (tmp_path / "images" / "ray_gun_s.iwi").exists()


def test_the_audit_blocks_a_source_image_shipped_over_a_black_ops_ii_one(tmp_path):
    from codport.validate.output_audit import check_image_name_collisions

    zone, donor, source = tmp_path / "zone", tmp_path / "donor", tmp_path / "recovered"
    for folder in (zone / "images", donor / "images", source):
        folder.mkdir(parents=True)
    (zone / "images" / "fxt_fire_gas_flash.iwi").write_bytes(b"bo1")
    (donor / "images" / "fxt_fire_gas_flash.iwi").write_bytes(b"bo2")
    (source / "fxt_fire_gas_flash.iwi").write_bytes(b"bo1")
    (zone / "images" / "specialty_juggernaut_zombies.iwi").write_bytes(b"port hud icon")
    (donor / "images" / "specialty_juggernaut_zombies.iwi").write_bytes(b"bo2")

    report = check_image_name_collisions(zone, [donor], [source])

    assert not report["ok"]
    assert report["examples"] == ["fxt_fire_gas_flash"]


def test_a_black_ops_stand_in_under_a_black_ops_ii_name_is_ours(tmp_path):
    # mp_coast: wc/gfx_impact_concrete03 is Black Ops' concrete02 on the port's own shader, under Black Ops
    # II's name; its Black Ops images kept Black Ops II's names until it counted as the source's.
    from codport.bo2.material_collisions import rename_colliding_images

    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "impact_concrete02_nml.iwi").write_bytes(b"bo1")
    (tmp_path / "materials" / "wc").mkdir(parents=True)
    stand_in = tmp_path / "materials" / "wc" / "gfx_impact_concrete03.json"
    stand_in.write_text(json.dumps({"techniqueSet": "codport_wc_l_sm_b0c0n0_ab84d6df",
                                    "textures": [{"name": "normalMap", "image": "impact_concrete02_nml"}]}),
                        encoding="utf-8")

    renamed = rename_colliding_images(tmp_path, {"impact_concrete02_nml"}, {"impact_concrete02_nml"}, set())

    assert renamed == {"impact_concrete02_nml": "impact_concrete02_nml" + SUFFIX}
    assert json.loads(stand_in.read_text(encoding="utf-8"))["textures"][0]["image"] == "impact_concrete02_nml" + SUFFIX


def test_a_line_keeps_black_ops_ii_s_own_material(tmp_path):
    # The lighthouse's search beam: Black Ops' falloff shader all but vanished on Black Ops II's lines.
    (tmp_path / "materials").mkdir()
    (tmp_path / "materials" / "gfx_fxt_light_ray_search.json").write_text('{"techniqueSet": "x"}', encoding="utf-8")
    folder = tmp_path / "fxpkg" / "maps@zombie@fx_zmb_coast_spotlight_main"
    folder.mkdir(parents=True)
    spec = folder / "effect.json"
    spec.write_text(json.dumps({"sourceGame": "T5", "elements": [
        {"elemType": 4, "visuals": {"kind": "material", "names": ["gfx_fxt_light_ray_search"]}},
        {"elemType": 0, "visuals": {"kind": "material", "names": ["gfx_fxt_light_ray_search"]}},
    ]}), encoding="utf-8")
    result = rename_colliding_effect_materials(tmp_path, {"gfx_fxt_light_ray_search"})
    elements = json.loads(spec.read_text(encoding="utf-8"))["elements"]
    assert elements[0]["visuals"]["names"] == ["gfx_fxt_light_ray_search"]            # Black Ops II's
    assert elements[1]["visuals"]["names"] == ["gfx_fxt_light_ray_search" + SUFFIX]   # Black Ops' own
    assert "gfx_fxt_light_ray_search" in result.kept_stock
    assert not (tmp_path / "materials" / "gfx_fxt_light_ray_search.json").exists()
