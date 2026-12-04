"""
Every powerup a zombies port includes ships its model (codport/bo2/zombies_powerups.py).

zombie_coast v68 included nine powerups and shipped none of their models: Black Ops II's own
`_zm_powerups` precaches them by name, and no zone a usermap loads holds them.
"""

from __future__ import annotations

from codport.bo2.zombies_powerups import included_powerups, powerup_models
from codport.validate.output_audit import check_powerup_models

SCRIPT = """
include_powerups()
{
	include_powerup( "nuke" );
	include_powerup( "full_ammo" );
//	include_powerup( "bonfire_sale" );
	PreCacheItem( "tesla_gun_zm" );
	include_powerup( "tesla" );
	include_powerup( "minigun" );
	include_powerup( "free_perk" );
}
"""


def test_the_included_powerups_name_black_ops_iis_models(tmp_path):
    (tmp_path / "zombie_test.gsc").write_text(SCRIPT, encoding="utf-8")
    powerups = included_powerups([tmp_path / "zombie_test.gsc"])
    assert powerups == ["nuke", "full_ammo", "tesla", "minigun", "free_perk"]
    # The Wunderwaffe and the Death Machine share a model.
    assert powerup_models(powerups) == ["zombie_bomb", "zombie_ammocan", "zombie_pickup_minigun",
                                        "zombie_pickup_perk_bottle"]


def test_the_audit_blocks_a_powerup_without_its_model(tmp_path):
    scripts = tmp_path / "scripts_src" / "maps" / "mp"
    scripts.mkdir(parents=True)
    (scripts / "zombie_test.gsc").write_text(SCRIPT, encoding="utf-8")
    zone = "xmodel,zombie_bomb\nxmodel,zombie_ammocan  // powerup\nxmodel,zombie_pickup_minigun\n"
    result = check_powerup_models(zone, tmp_path / "scripts_src")
    # v71: the Death Machine's HUD icon drew a checkerboard -- common_zm does not have it.
    assert result["missing"] == ["zombie_pickup_perk_bottle", "zom_icon_minigun"] and not result["ok"]
    zone += "material,zom_icon_minigun\n"
    loaded = check_powerup_models(zone, tmp_path / "scripts_src", lambda name: name == "zombie_pickup_perk_bottle")
    assert loaded["ok"]
