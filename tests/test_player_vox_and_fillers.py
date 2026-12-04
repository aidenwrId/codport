from codport.convert.texture_closure import _is_additive, nearest_sibling_image
from codport.gsc.player_vox import dialog_calls, suffix_for, vox_function


def test_dialog_calls_map_to_the_banks_own_suffixes():
    calls = dialog_calls(['x maps\\mp\\zombies\\_zm_audio::create_and_play_dialog("general", "water_frozen");',
                          'self create_and_play_dialog( "weapon_pickup", "sickle" );'])
    assert calls == {("general", "water_frozen"), ("weapon_pickup", "sickle")}
    bank = {"damage_frozen", "wpck_sickle", "nomoney", "egg_response", "kill_tesla"}
    assert suffix_for("general", "water_frozen", bank) == "damage_frozen"
    assert suffix_for("weapon_pickup", "sickle", bank) == "wpck_sickle"
    assert suffix_for("general", "no_money", bank) == "nomoney"
    assert suffix_for("eggs", "coast_response", bank) == "egg_response"
    assert suffix_for("kill", "tesla", bank) == "kill_tesla"
    assert suffix_for("eggs", "meteors", bank) is None


def test_vox_function_registers_each_line_once():
    text = vox_function([("general", "water_frozen", "damage_frozen")])
    assert "if ( isdefined( level.codport_player_vox ) || !isdefined( level.vox ) )" in text
    assert 'zmbvoxadd( "player", "general", "water_frozen", "damage_frozen" );' in text


def test_an_unconvertible_image_takes_its_closest_family_member():
    built = ["fxt_light_ray_ribbon", "fxt_light_ray_ribbon_spread", "fxt_light_ray_solid",
             "fxt_light_ray_spread_2", "mtl_other"]
    assert nearest_sibling_image("fxt_light_ray_spread", built) == "fxt_light_ray_spread_2"
    assert nearest_sibling_image("mtl_foo", built) is None


def test_additive_materials_are_recognised():
    assert _is_additive({"stateBits": [{"blendOpRgb": "add", "dstBlendRgb": "one"}]})
    assert not _is_additive({"stateBits": [{"blendOpRgb": "add", "dstBlendRgb": "invsrcalpha"}]})


def test_a_chalk_takes_the_nearest_walls_gun_and_nothing_far_away(tmp_path):
    from codport.bo2.wall_chalk import plan_wall_chalk

    resolve = plan_wall_chalk([((0.0, 0.0, 0.0), "m16_zm")], {"m16_zm": "m16_zm"}, [tmp_path], tmp_path)
    # No donor dump and no template here: nothing is built, and a far chalk is not matched at all.
    assert resolve((10.0, 0.0, 0.0), "wc/chalk_weapon_m16") is None
    assert resolve((500.0, 0.0, 0.0), "wc/chalk_weapon_m16") is None
    assert resolve.built == []


def test_a_missing_weapon_buy_prompt_is_written_from_the_guns_name(tmp_path):
    from types import SimpleNamespace

    from codport.convert.strings import weapon_hint_texts

    weapons = tmp_path / "weapons"
    weapons.mkdir()
    (weapons / "dsr50_zm").write_text("WEAPONFILE\displayName\WEAPON_DSR50\\", encoding="latin-1")
    context = SimpleNamespace(workspace=SimpleNamespace(zone_raw=tmp_path), scratch={})
    script = 'add_zombie_weapon( "dsr50_zm", "dsr50_upgraded_zm", &"ZOMBIE_WEAPON_DR50", 50 );'
    out = dict(weapon_hint_texts(["ZOMBIE_WEAPON_DR50", "ZOMBIE_WEAPON_CZ75", "OTHER_KEY"], context,
                                 [script], [{"WEAPON_DSR50": '"DSR 50"'}]))
    assert out["ZOMBIE_WEAPON_DR50"] == '"Hold ^3[{+activate}]^7 for DSR 50 [Cost: &&1]"'
    assert out["ZOMBIE_WEAPON_CZ75"] == '"Hold ^3[{+activate}]^7 for Cz75 [Cost: &&1]"'
    assert "OTHER_KEY" not in out


def test_a_source_technique_takes_the_one_black_ops_ii_gave_its_kept_materials():
    from types import SimpleNamespace

    from codport.convert.materials import MaterialConverter

    hero = "mc_l_sm_r0c0n0s0_wpn_clrdtl_hero"
    mats = {
        "mc/mtl_ray_gun": SimpleNamespace(source_techset=hero),
        "mc/mtl_weapon_bowie_knife": SimpleNamespace(source_techset=hero),
        "mc/mtl_t5_weapon_m1911_mp": SimpleNamespace(name="mc/mtl_t5_weapon_m1911_mp", source_techset=hero),
    }
    conv = MaterialConverter.__new__(MaterialConverter)
    conv.matcher = SimpleNamespace(db=SimpleNamespace(stock_materials={
        "mc/mtl_ray_gun": "mc_lit_sm_r0c0n0s0_7426e277", "mc/mtl_weapon_bowie_knife": "mc_lit_sm_r0c0n0s0_7426e277"}))
    context = SimpleNamespace(package=SimpleNamespace(materials=mats))
    assert conv._learned_techset(mats["mc/mtl_t5_weapon_m1911_mp"], context) == "mc_lit_sm_r0c0n0s0_7426e277"
