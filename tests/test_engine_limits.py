"""Black Ops II's hard limits on a built project (codport/validate/engine_limits.py)."""

from __future__ import annotations

import json

from codport.formats.iwi import IMAGE_NAME_LIMIT, fit_image_name
from codport.validate import engine_limits as el


def test_a_name_too_long_to_open_is_shortened_stably():
    """Image_LoadFromFile formats "images/<name>.iwi" into 64 bytes: 52 characters is the most that opens."""
    short = "specialty_juggernaut_zombies"
    assert fit_image_name(short) == short
    long = "codport_classic_specialty_additionalprimaryweapon_zombies"      # 57: never loaded (v134)
    fitted = fit_image_name(long)
    assert len(fitted) == IMAGE_NAME_LIMIT and fitted == fit_image_name(long)
    assert fitted != fit_image_name(long.replace("classic", "mixed_x"))
    assert len("images/" + fitted + ".iwi") + 1 <= 64


def test_the_generated_names_fit():
    from codport.convert.gloss import gloss_image_name
    from codport.convert.metal_spec import baked_names

    base = "~t5_weapon_ithaca_sc-r&t5_wea~ae199e6b"                    # a Black Ops packed name, 38 characters
    for name in baked_names(base, base) + (gloss_image_name(base + "_long_suffix_here"),):
        assert len(name) <= IMAGE_NAME_LIMIT


def test_long_images_and_materials_binding_them_block(tmp_path):
    long = "x" * 56
    (tmp_path / "materials").mkdir()
    (tmp_path / "materials" / "m.json").write_text(json.dumps({"textures": [{"image": long}]}))
    zone = f"image,{long}\nimage,,{'y' * 60}\nmaterial,m\n"
    report = el.audit_engine_limits(zone, tmp_path)
    assert report["image_names"]["long_images"] == [long] and report["image_names"]["long_bound"] == [long]
    assert report["blocking"] and "52 characters" in report["blocking"][0]
    assert not el.audit_engine_limits("image,short\n", tmp_path)["blocking"]


def test_the_spawn_trap_and_volume_cap_warn():
    ents = '{\n"classname" "info_player_start"\n"targetname" "initial_spawn_points"\n"script_int" "1"\n}\n'
    ents += "".join('{\n"classname" "info_volume"\n}\n' for _ in range(el.MAP_ENTITY_LIMIT + 1))
    ents += "".join('{\n"classname" "node_pathnode"\n}\n' for _ in range(3000))      # not the limit
    report = el.check_map_entities(ents)
    assert report["trapped_count"] == 1 and report["volumes"] == el.MAP_ENTITY_LIMIT + 1
    assert el.check_map_entities('{\n"classname" "node_pathnode"\n}\n' * 5000)["ok"]


def test_script_fx_are_counted_once(tmp_path):
    (tmp_path / "a.gsc").write_text('level._effect["x"] = loadfx( "maps/zombie/fx_a" );\nloadfx("maps/zombie/fx_a");')
    (tmp_path / "b.csc").write_text('loadFX( "maps/zombie/fx_b" );')
    assert el.check_script_fx(tmp_path)["count"] == 2


def test_only_placed_models_are_checked_for_surface_size(tmp_path):
    assert el.check_static_model_surfaces("xmodel,big\n", tmp_path, placed=set())["ok"]


def test_a_derived_map_with_black_patches_its_source_lacks_blocks(tmp_path):
    """v136: the MP5K's bare metal baked to no colour -- the average fine, patches of it black."""
    from PIL import Image

    from codport.formats.iwi_image import write_iwi_image

    (tmp_path / "images").mkdir()
    (tmp_path / "materials").mkdir()
    source = Image.new("RGBA", (64, 64), (60, 60, 60, 255))
    write_iwi_image(source, tmp_path / "images" / "gun_c.iwi")
    patched = source.copy()
    patched.paste((0, 0, 0, 255), (0, 0, 64, 16))                      # a quarter gone black
    write_iwi_image(patched, tmp_path / "images" / "gun_c_bo1metal_1234abcd.iwi")
    halved = Image.new("RGBA", (64, 64), (30, 30, 30, 255))            # dark steel: half, not black
    write_iwi_image(halved, tmp_path / "images" / "ok_c_bo1metal_1234abcd.iwi")
    write_iwi_image(source, tmp_path / "images" / "ok_c.iwi")
    for name, image in (("gun", "gun_c_bo1metal_1234abcd"), ("ok", "ok_c_bo1metal_1234abcd")):
        (tmp_path / "materials" / f"{name}.json").write_text(json.dumps({"textures": [{"name": "colorMap", "image": image}]}))
    report = el.check_black_textures("material,gun\nmaterial,ok\n", tmp_path)
    assert report["darker_count"] == 1 and "gun_c_bo1metal" in report["darker_than_source"][0]
