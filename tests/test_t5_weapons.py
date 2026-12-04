"""
Black Ops' own weapons in a Black Ops zombies port (codport/convert/t5_weapons.py).

Until 2026-09-26 every weapon Call of the Dead names was Black Ops II's of the same name, and the
eight Black Ops II lacks (CZ75, Spectre, China Lake, crossbow, V-R11, Scavenger, sickle, dolls) were
dropped; the box gave Black Ops II's own guns.
"""

from __future__ import annotations

import json
import struct

from codport.convert.t5_weapons import (
    included_weapons,
    merge_weapons,
    read_weapon_file,
    registrations,
    weapon_references,
    write_weapon_file,
)
from codport.gsc.zombies_adapter import weapon_table

SCRIPT = """
// Copy all include_weapon lines over /* to the csc
include_weapons()
{
	include_weapon( "m1911_zm", false );
	include_weapon( "cz75_zm" );
//	include_weapon( "tesla_gun_zm" );
	include_weapon( "humangun_zm", true, false );
}
init_weapons()
{
	add_zombie_weapon( "m1911_zm",	"m1911_upgraded_zm",	&"ZOMBIE_WEAPON_M1911",	50,	"pistol",	"",	undefined );
	add_zombie_weapon( "cz75_zm",	"cz75_upgraded_zm",	&"ZOMBIE_WEAPON_CZ75",	50,	"pistol",	"",	undefined );
	add_zombie_weapon( "claymore_zm", undefined, &"ZOMBIE_WEAPON_CLAYMORE", 1000, "grenade", "", undefined );
}
"""


def test_includes_survive_a_block_opener_inside_a_line_comment(tmp_path):
    # Coast's own script: "// Copy all include_weapon lines over ..." followed much later by a "*/".
    (tmp_path / "maps").mkdir()
    (tmp_path / "maps" / "zombie_test.gsc").write_text(SCRIPT + "\n/* a real block */\n", encoding="utf-8")
    assert included_weapons(tmp_path) == ["m1911_zm", "cz75_zm", "humangun_zm"]


def test_black_ops_registrations_are_read(tmp_path):
    path = tmp_path / "_zombiemode_weapons.gsc"
    path.write_text(SCRIPT, encoding="utf-8")
    rows = registrations([path])
    assert rows["cz75_zm"].upgrade == "cz75_upgraded_zm" and rows["cz75_zm"].cost == 50
    assert rows["claymore_zm"].upgrade is None and rows["claymore_zm"].hint == "ZOMBIE_WEAPON_CLAYMORE"


def _glb(path, material):
    data = json.dumps({"asset": {"version": "2.0"}, "materials": [{"name": material}]}).encode()
    data += b" " * (-len(data) % 4)
    path.write_bytes(struct.pack("<III", 0x46546C67, 2, 20 + len(data)) + struct.pack("<II", len(data), 0x4E4F534A) + data)


def test_a_weapon_brings_what_it_names_and_its_upgrade(tmp_path):
    dump = tmp_path / "common_zombie"
    for folder in ("weapons", "xmodel", "model_export", "materials/mc", "techniquesets", "images", "xanim"):
        (dump / folder).mkdir(parents=True)
    write_weapon_file(dump / "weapons" / "cz75_zm", {
        "displayName": "WEAPON_CZ75", "gunModel": "t5_weapon_cz75_viewmodel", "idleAnim": "viewmodel_cz75_idle",
        "hudIcon": "hud_cz75", "fireSound": "wpn_cz75_fire_plr", "viewFlashEffect": "weapon/muzzleflashes/fx_pistol",
        "altWeapon": ""})
    write_weapon_file(dump / "weapons" / "cz75_upgraded_zm", {"displayName": "WEAPON_CZ75_UPGRADED"})
    (dump / "xmodel" / "t5_weapon_cz75_viewmodel.json").write_text(json.dumps(
        {"lods": [{"file": "model_export/t5_weapon_cz75_viewmodel_lod0.glb"}]}), encoding="utf-8")
    _glb(dump / "model_export" / "t5_weapon_cz75_viewmodel_lod0.glb", "mc/mtl_t5_weapon_cz75")
    (dump / "materials" / "mc" / "mtl_t5_weapon_cz75.json").write_text(json.dumps(
        {"techniqueSet": "mc_l_sm_r0c0n0s0", "textures": [{"image": "t5_cz75_c"}]}), encoding="utf-8")
    (dump / "techniquesets" / "mc_l_sm_r0c0n0s0.json").write_text("{}", encoding="utf-8")
    (dump / "images" / "t5_cz75_c.dds").write_bytes(b"DDS ")
    (dump / "xanim" / "viewmodel_cz75_idle.cpxa").write_bytes(b"anim")

    extracted = tmp_path / "extracted"
    extracted.mkdir()
    rows = registrations([])
    from codport.convert.t5_weapons import Registration

    rows["cz75_zm"] = Registration("cz75_zm", "cz75_upgraded_zm", "ZOMBIE_WEAPON_CZ75", 50, "pistol", "", None)
    report = merge_weapons(extracted, ["cz75_zm", "tesla_gun_zm"], [extracted, dump], rows)
    assert set(report.weapons) == {"cz75_zm", "cz75_upgraded_zm"} and report.missing == ["tesla_gun_zm"]
    for rel in ("weapons/cz75_zm", "xmodel/t5_weapon_cz75_viewmodel.json",
                "model_export/t5_weapon_cz75_viewmodel_lod0.glb", "materials/mc/mtl_t5_weapon_cz75.json",
                "techniquesets/mc_l_sm_r0c0n0s0.json", "images/t5_cz75_c.dds", "xanim/viewmodel_cz75_idle.cpxa"):
        assert (extracted / rel).is_file(), rel
    assert "wpn_cz75_fire_plr" in report.sounds and "weapon/muzzleflashes/fx_pistol" in report.fx
    refs = weapon_references(read_weapon_file(extracted / "weapons" / "cz75_zm"))
    assert refs["material"] == {"hud_cz75"} and refs["anim"] == {"viewmodel_cz75_idle"}


def test_common_weapon_scripts_are_carried_and_started_after_zombie_mode(tmp_path):
    from codport.convert.t5_weapons import merge_weapon_scripts
    from codport.gsc.zombies_adapter import ZombiesFacts, adapt_server
    from tests.test_zombies_adapter import SERVER, ZONE

    dump = tmp_path / "common_zombie"
    (dump / "maps").mkdir(parents=True)
    (dump / "maps" / "_zombiemode_weap_crossbow.gsc").write_text("init()\n{\n}\n", encoding="utf-8")
    extracted = tmp_path / "extracted"
    started = merge_weapon_scripts(extracted, ["crossbow_explosive_zm", "m14_zm"], [dump])
    assert started == ["_zombiemode_weap_crossbow"]
    assert (extracted / "maps" / "_zombiemode_weap_crossbow.gsc").is_file()

    text = adapt_server(SERVER, ZombiesFacts("zombie_test", ZONE, weapon_init_scripts=tuple(started))).text
    main = text[text.index("\nmain()"):]
    assert main.index("maps\\mp\\zombies\\_zm::init();") < main.index("maps\\mp\\_zombiemode_weap_crossbow::init();")


def test_the_patch_zones_copy_is_the_one_carried(tmp_path):
    # v68 carried common_zombie's tesla script, which starts only for an included Wunderwaffe; the
    # game runs common_zombie_patch's, which also starts for Call of the Dead's powerup.
    from codport.convert.t5_weapons import COMMON_ZONES, merge_weapon_scripts

    assert COMMON_ZONES["t5"][0] == "common_zombie_patch"
    patch, base, extracted = tmp_path / "common_zombie_patch", tmp_path / "common_zombie", tmp_path / "extracted"
    for dump, body in ((patch, "uses_tesla_powerup"), (base, "included only")):
        (dump / "maps").mkdir(parents=True)
        (dump / "maps" / "_zombiemode_weap_tesla.gsc").write_text(f"init()\n{{\n\t// {body}\n}}\n", encoding="utf-8")
    # An earlier run's copy of the base file is replaced; the map's own copy would be kept.
    (extracted / "maps").mkdir(parents=True)
    (extracted / "maps" / "_zombiemode_weap_tesla.gsc").write_bytes((base / "maps" / "_zombiemode_weap_tesla.gsc").read_bytes())
    assert merge_weapon_scripts(extracted, ["tesla_gun_zm"], [patch, base]) == ["_zombiemode_weap_tesla"]
    assert "uses_tesla_powerup" in (extracted / "maps" / "_zombiemode_weap_tesla.gsc").read_text(encoding="utf-8")


def test_weapons_the_map_gives_by_script_are_carried(tmp_path):
    # Call of the Dead never includes the Wunderwaffe or the Death Machine; George's powerups give them.
    from codport.convert.t5_weapons import weapons_given_by_map_scripts

    extracted, dump = tmp_path / "extracted", tmp_path / "common_zombie"
    (extracted / "maps").mkdir(parents=True)
    (dump / "weapons").mkdir(parents=True)
    for name in ("minigun_zm", "tesla_gun_zm", "ray_gun_zm"):
        (dump / "weapons" / name).write_text("WEAPONFILE", encoding="utf-8")
    (extracted / "maps" / "zombie_test.gsc").write_text(
        'include_powerups()\n{\n\tPreCacheItem( "minigun_zm" );\n\tPreCacheItem( "tesla_gun_zm" );\n'
        '//\tPreCacheItem( "ray_gun_zm" );\n\tPreCacheItem( "not_a_weapon" );\n}\n', encoding="utf-8")
    assert weapons_given_by_map_scripts(extracted, [extracted, dump]) == ["minigun_zm", "tesla_gun_zm"]


def test_the_wunderwaffe_arcs_through_black_ops_iis_damage_hook():
    # Black Ops' own spawner called tesla_damage_init; Black Ops II's has no Wunderwaffe.
    from codport.gsc.zombies_adapter import ZombiesFacts, adapt_server
    from tests.test_zombies_adapter import SERVER, ZONE

    facts = ZombiesFacts("zombie_test", ZONE, weapon_init_scripts=("_zombiemode_weap_crossbow", "_zombiemode_weap_tesla"))
    text = adapt_server(SERVER, facts).text
    main = text[text.index("\nmain()"):]
    assert main.index("maps\\mp\\_zombiemode_weap_tesla::init();") < main.index(
        "maps\\mp\\zombies\\_zm_spawner::register_zombie_damage_callback( ::codport__zombiemode_weap_tesla_damage );")
    assert "codport__zombiemode_weap_crossbow_damage" not in text
    hook = text[text.index("\ncodport__zombiemode_weap_tesla_damage("):]
    assert "self maps\\mp\\_zombiemode_weap_tesla::is_tesla_damage( mod )" in hook
    assert "self maps\\mp\\_zombiemode_weap_tesla::tesla_damage_init( hit_location, hit_origin, player );" in hook
    assert text.count("\nmain()") == 1


def test_the_wunderwaffe_gets_the_death_animations_black_ops_zombie_mode_set():
    from codport.convert.t5_weapons import with_zombiemode_setup

    src = "#using_animtree( \"generic_human\" );\ninit()\n{\n\tif ( x )\n\t\treturn;\n}\n"
    out = with_zombiemode_setup("maps/_zombiemode_weap_tesla.gsc", src)
    body = out[out.index("init()"):]
    assert body.index('level._zombie_tesla_death["zombie"][4] = %ai_zombie_tesla_death_e;') < body.index("if ( x )")
    assert with_zombiemode_setup("maps/_zombiemode_weap_tesla.gsc", out) == out
    assert with_zombiemode_setup("maps/_zombiemode_weap_crossbow.gsc", src) == src
    # v70: the client half shares the name and has no animtree; it failed to compile.
    assert with_zombiemode_setup("clientscripts/_zombiemode_weap_tesla.csc", src) == src


def test_an_akimbo_gun_brings_its_left_hand(tmp_path):
    # v73: the merge followed "dualWieldWeapon", the file says "DualWieldWeapon": no akimbo gun
    # carried its left hand, and each drew one gun on two-handed arms.
    dump = tmp_path / "common_zombie"
    (dump / "weapons").mkdir(parents=True)
    write_weapon_file(dump / "weapons" / "m1911_upgraded_zm", {"displayName": "WEAPON_M1911_UPGRADED",
                                                               "dualWield": "1", "DualWieldWeapon": "m1911lh_upgraded_zm"})
    write_weapon_file(dump / "weapons" / "m1911lh_upgraded_zm", {"displayName": "WEAPON_M1911_UPGRADED"})
    extracted = tmp_path / "extracted"
    extracted.mkdir()
    report = merge_weapons(extracted, ["m1911_upgraded_zm"], [extracted, dump])
    assert set(report.weapons) == {"m1911_upgraded_zm", "m1911lh_upgraded_zm"}

    from codport.validate.output_audit import check_weapon_files

    root = tmp_path / "zone_raw"
    (root / "weapons").mkdir(parents=True)
    write_weapon_file(root / "weapons" / "m1911_upgraded_zm", {"DualWieldWeapon": "m1911lh_upgraded_zm"})
    blocked = check_weapon_files(root)
    assert not blocked["ok"] and blocked["missing"] == ["m1911_upgraded_zm.DualWieldWeapon=m1911lh_upgraded_zm"]


def test_every_weapon_field_codport_names_is_spelt_as_the_weapon_file_does():
    # OpenAssetTools' T6 field table is the weapon file's own spelling; a field named differently
    # matches nothing and fails silently (v73: dualWieldWeapon).
    import re
    from pathlib import Path

    import codport.bo2.weapon_fields as weapon_fields
    import codport.convert.t5_weapons as t5_weapons

    table = Path(__file__).resolve().parents[1] / "vendor/oat-src/src/ObjCommon/Game/T6/Weapon/WeaponFields.h"
    if not table.is_file():
        import pytest

        pytest.skip("the OpenAssetTools checkout is not present")
    known = set(re.findall(r'\{"([^"]+)",\s*offsetof', table.read_text(encoding="utf-8")))
    for module in (weapon_fields, t5_weapons):
        for name in dir(module):
            value = getattr(module, name)
            if name.endswith("_FIELDS") and isinstance(value, (tuple, list, set, frozenset)):
                unknown = sorted(f for f in value if f not in known)
                assert not unknown, f"{module.__name__}.{name}: {unknown}"


def test_the_audit_blocks_a_weapon_that_does_not_draw(tmp_path):
    # v66: gunModel blanked on 34 primaries after their view models were refused.
    from codport.validate.output_audit import check_weapon_files

    root = tmp_path / "zone_raw"
    (root / "weapons").mkdir(parents=True)
    (root / "xmodel").mkdir()
    (root / "xanim").mkdir()
    write_weapon_file(root / "weapons" / "ak74u_zm", {"weaponType": "bullet", "inventoryType": "primary",
                                                      "gunModel": "", "idleAnim": "viewmodel_ak74u_idle"})
    report = check_weapon_files(root)
    assert not report["ok"] and report["invisible"] == ["ak74u_zm"]
    assert report["missing"] == ["ak74u_zm.idleAnim=viewmodel_ak74u_idle"]

    (root / "xmodel" / "t5_weapon_ak74u_viewmodel.json").write_text("{}", encoding="utf-8")
    (root / "xanim" / "viewmodel_ak74u_idle.cpxa").write_bytes(b"x")
    write_weapon_file(root / "weapons" / "ak74u_zm", {"weaponType": "bullet", "inventoryType": "primary",
                                                      "gunModel": "t5_weapon_ak74u_viewmodel",
                                                      "idleAnim": "viewmodel_ak74u_idle"})
    assert check_weapon_files(root)["ok"]


def test_the_box_gives_the_maps_own_arsenal_at_its_own_prices(tmp_path):
    path = tmp_path / "_zombiemode_weapons.gsc"
    path.write_text(SCRIPT, encoding="utf-8")
    rows = registrations([path])
    zone = {"m1911_zm", "m1911_upgraded_zm", "cz75_zm", "cz75_upgraded_zm", "humangun_zm", "judge_zm", "judge_upgraded_zm"}
    included = {"m1911_zm": False, "cz75_zm": True, "humangun_zm": True}
    table = weapon_table(zone, included, source_rows=rows)
    names = [r.name for r in table.registrations]
    # Black Ops' own rows for its weapons; Black Ops II's Judge, never included, is not registered.
    assert names[:2] == ["m1911_zm", "cz75_zm"] and "judge_zm" not in names
    assert next(r for r in table.registrations if r.name == "cz75_zm").hint == "ZOMBIE_WEAPON_CZ75"
    assert "cz75_zm" in table.box and "m1911_zm" in table.out_of_box
