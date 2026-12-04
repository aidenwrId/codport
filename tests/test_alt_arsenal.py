import json

from codport.bo2.alt_arsenal import plan_alt_arsenal, renamed, write_alt_arsenal
from codport.bo2.weapon_camo import body_materials, camo_asset, gun_token
from codport.gsc.arsenal_choice import choice_script


def _weapon(folder, name, **fields):
    body = "\\".join(f"{k}\\{v}" for k, v in fields.items())
    (folder / "weapons").mkdir(parents=True, exist_ok=True)
    (folder / "weapons" / name).write_text("WEAPONFILE\\" + body, encoding="latin-1")


def test_clashing_black_ops_ii_guns_are_renamed_with_their_references(tmp_path):
    donor = tmp_path / "donor"
    _weapon(donor, "m16_zm", displayName="WEAPON_M16", altWeapon="")
    _weapon(donor, "m16_gl_upgraded_zm", displayName="WEAPON_M16", altWeapon="gl_m16_upgraded_zm")
    _weapon(donor, "gl_m16_upgraded_zm", displayName="WEAPON_M16", altWeapon="m16_gl_upgraded_zm")
    _weapon(donor, "hamr_zm", displayName="WEAPON_HAMR")
    _weapon(donor, "hamr_upgraded_zm", displayName="WEAPON_HAMR")
    plan = plan_alt_arsenal({"m16_zm", "m16_gl_upgraded_zm", "gl_m16_upgraded_zm"}, [donor], ["m16_zm"])
    assert plan.renames["m16_zm"] == "m16_t6_zm"
    assert plan.renames["gl_m16_upgraded_zm"] == "gl_m16_t6_upgraded_zm"
    assert "hamr_zm" in plan.weapons and "hamr_zm" in plan.box  # no clash, no rename
    assert plan.walls == {"m16_zm": "m16_t6_zm"}
    raw = tmp_path / "raw"
    write_alt_arsenal(plan, raw)
    text = (raw / "weapons" / "m16_gl_t6_upgraded_zm").read_text(encoding="latin-1")
    assert "altWeapon\\gl_m16_t6_upgraded_zm" in text
    assert renamed("ak74u_upgraded_zm") == "ak74u_t6_upgraded_zm"


def test_pack_a_punch_camo_covers_the_gun_body_only():
    assert gun_token("t5_weapon_l96a1_viewmodel") == "l96a1"
    mats = ["mc/mtl_t5_weapon_l96a1", "mc/mtl_t5_weapon_l96a1_plastic", "mc/mtl_weapon_scope_acog_lens",
            "mc/mtl_clan_tag", "mc/mtl_t5_weapon_longscope_lens"]
    assert body_materials(mats, "l96a1") == ["mc/mtl_t5_weapon_l96a1", "mc/mtl_t5_weapon_l96a1_plastic"]
    # A dual-wield half's materials use the plain gun name.
    assert body_materials(["mc/mtl_t5_weapon_cz75"], "cz75_dw_rh") == ["mc/mtl_t5_weapon_cz75"]
    template = {"_type": "weaponCamo", "camoSets": [{"x": 1}], "camoMaterials": [{"materials": []}] * 4}
    camo = camo_asset(["mc/mtl_t5_weapon_l96a1"], template)
    # The zombies camo is group 3, as in every stock camo; the template's pattern sets are kept.
    assert camo["camoMaterials"][3]["materials"][0]["materialOverrides"][0]["camoMaterial"] == "mc/mtl_weapon_camo_zombies"
    assert camo["camoSets"] == [{"x": 1}]
    json.dumps(camo)


def test_choice_script_keeps_wonder_weapons_in_both_boxes():
    text = choice_script(["m14_zm", "ray_gun_zm", "humangun_zm"], ["hamr_zm"], {"mp40_zm": "qcw05_zm"})
    # The Ray Gun swaps with the arsenal: Black Ops II's own is carried as ray_gun_t6_zm.
    assert '"m14_zm"' in text and '"ray_gun_zm"' in text and '"humangun_zm"' not in text
    from codport.bo2.alt_arsenal import SHARED_ITEMS, renamed
    assert "ray_gun_zm" not in SHARED_ITEMS and renamed("ray_gun_zm") == "ray_gun_t6_zm"
    assert 'level.codport_wall_to[level.codport_wall_to.size] = "qcw05_zm";' in text
    assert "attacker hasperk( \"specialty_rof\" )" in text


def test_second_arsenal_guns_are_brought_into_line_with_the_maps_own(tmp_path):
    """v132: the upgraded Mark II took 250k of George's health in 15-19 s; it may not pass Black Ops' Ray Gun."""
    from codport.bo2.alt_arsenal import AltArsenal, balance_alt_arsenal, read_weapon, weapon_dps, weapon_fields

    folder = tmp_path / "weapons"
    folder.mkdir()
    sep = chr(92)

    def write(name, **fields):
        (folder / name).write_text("WEAPONFILE" + "".join(f"{sep}{k}{sep}{v}" for k, v in fields.items()), encoding="latin-1")

    write("ray_gun_upgraded_zm", weaponClass="pistol", damage=1000, explosionInnerDamage=2000, fireTime=0.33)
    write("spas_upgraded_zm", weaponClass="spread", damage=300, shotCount=8, fireTime=0.192)
    write("raygun_mark2_upgraded_zm", weaponClass="pistol", damage=3500, fireTime=0.12)
    write("srm1216_upgraded_zm", weaponClass="spread", damage=975, shotCount=4, fireTime=0.128)
    write("galil_upgraded_zm", weaponClass="rifle", damage=220, fireTime=0.08)
    plan = AltArsenal(weapons={n: folder / n for n in ("raygun_mark2_upgraded_zm", "srm1216_upgraded_zm", "galil_upgraded_zm")})
    scaled = balance_alt_arsenal(plan, tmp_path)
    assert set(scaled) == {"raygun_mark2_upgraded_zm", "srm1216_upgraded_zm"}   # the rifle has no map gun to answer to
    ray = weapon_dps(weapon_fields(read_weapon(folder / "ray_gun_upgraded_zm")))
    mk2 = weapon_dps(weapon_fields(read_weapon(folder / "raygun_mark2_upgraded_zm")))
    assert mk2 <= ray * 1.1 + 1


def test_the_mark2_stays_a_tad_above_the_ray_gun(tmp_path):
    """v134: paper DPS (blast only, burst fired nonstop) scaled the Mark II to 600 a bullet, under the Ray Gun."""
    from codport.bo2.alt_arsenal import AltArsenal, balance_alt_arsenal, read_weapon, weapon_dps, weapon_fields

    folder = tmp_path / "weapons"
    folder.mkdir()
    sep = chr(92)

    def write(name, **fields):
        (folder / name).write_text("WEAPONFILE" + "".join(f"{sep}{k}{sep}{v}" for k, v in fields.items()), encoding="latin-1")

    write("ray_gun_zm", weaponClass="pistol", fireType="Full Auto", damage=1000, explosionInnerDamage=1500, fireTime=0.33)
    write("raygun_mark2_zm", weaponClass="pistol", fireType="3-Round Burst", damage=2000, fireTime=0.12)
    # The pipeline excludes wonder weapons (the Ray Gun among them) from the per-kind measure.
    balance_alt_arsenal(AltArsenal(weapons={"raygun_mark2_zm": folder / "raygun_mark2_zm"}), tmp_path,
                        exclude={"ray_gun_zm"})
    ray = weapon_fields(read_weapon(folder / "ray_gun_zm"))
    mk2 = weapon_fields(read_weapon(folder / "raygun_mark2_zm"))
    assert weapon_dps(ray) < weapon_dps(mk2) <= weapon_dps(ray) * 1.101
    assert 3 * int(mk2["damage"]) > 1000 + 1500                   # a burst outhits a Ray Gun shot
