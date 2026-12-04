"""
World at War weapon files and weapon table in Black Ops II's terms (codport/convert/t4_weapons.py).
"""

from __future__ import annotations

from codport.convert import t4_weapons
from codport.convert.t4_weapons import normalise_weapon_text, parse_infostring


def _file(**pairs):
    return "WEAPONFILE" + "".join(f"\\{k}\\{v}" for k, v in pairs.items())


def test_anim_types_fold_into_black_ops_ii_names():
    for waw in ("smg", "pistol", "autorifle", "rocketlauncher", "grenade"):
        text, changes = normalise_weapon_text(_file(playerAnimType=waw, gunModel="viewmodel_ak47"))
        assert dict(parse_infostring(text)[1])["playerAnimType"] == "default" and changes
    text, changes = normalise_weapon_text(_file(playerAnimType="sniper"))
    assert dict(parse_infostring(text)[1])["playerAnimType"] == "sniper" and not changes


def test_keys_black_ops_ii_lacks_are_dropped_or_renamed():
    text, _ = normalise_weapon_text(_file(knifeModel="k", worldKnifeModel="w", enhanced="0", adsZoomFov="30",
                                          fireTime="0.1"))
    pairs = dict(parse_infostring(text)[1])
    assert "knifeModel" not in pairs and "worldKnifeModel" not in pairs and "enhanced" not in pairs
    assert pairs["adsZoomFov1"] == pairs["adsZoomFov2"] == pairs["adsZoomFov3"] == "30"
    assert pairs["fireTime"] == "0.1"


def test_multiline_values_survive(tmp_path):
    raw = _file(notetrackSoundMap="a a\nb b", playerAnimType="smg")
    (tmp_path / "weapons").mkdir()
    (tmp_path / "weapons" / "ak47").write_text(raw, encoding="latin-1", newline="")
    report = t4_weapons.normalise_folder(tmp_path)
    assert "ak47" in report.weapons
    pairs = dict(parse_infostring((tmp_path / "weapons" / "ak47").read_text(encoding="latin-1"))[1])
    assert pairs["notetrackSoundMap"] == "a a\nb b"


def test_world_at_war_weapon_table(tmp_path):
    (tmp_path / "weapons").mkdir()
    (tmp_path / "weapons" / "zombie_colt_upgraded").write_text("WEAPONFILE")
    script = tmp_path / "w.gsc"
    script.write_text('add_zombie_weapon( "zombie_colt", &"ZOMBIE_WEAPON_ZOMBIECOLT_25", 25, "vox_crappy", 8 );\n'
                      'add_zombie_weapon( "ray_gun", &"ZOMBIE_WEAPON_RAYGUN_10000", 10000, "vox_raygun", 6, 2500 );')
    rows = t4_weapons.registrations([script], [tmp_path])
    assert rows["zombie_colt"].upgrade == "zombie_colt_upgraded" and rows["zombie_colt"].cost == 25
    assert rows["ray_gun"].upgrade is None and rows["ray_gun"].ammo_cost == 2500
    assert rows["ray_gun"].hint == "ZOMBIE_WEAPON_RAYGUN_10000" and rows["ray_gun"].vox == "vox_raygun"
