"""
No sound alias ships 3d with a range of 0 (codport/validate/output_audit.py).

zombie_coast v73: the Black Ops sound dumper wrote every alias 3d; Black Ops' 2d sounds carry no
distance, so 1,164 alias rows -- the player's own shots and reloads, the blizzard, power-on -- could
never be heard. Stock zm_nuked has none of its 10,550.
"""

from __future__ import annotations

from codport.validate.output_audit import check_inaudible_aliases

HEADER = "Name,FileSource,PanType,DistMin,DistMaxDry\n"


def test_a_3d_alias_with_no_range_blocks(tmp_path):
    bank = tmp_path / "soundbank"
    bank.mkdir()
    (bank / "zmb_coast.all.aliases.csv").write_text(
        HEADER
        + "wpn_cz75_fire_plr,sound/a.wav,3d,0,0\n"
        + "wpn_cz75_fire_npc,sound/b.wav,3d,0,3000\n"
        + "ui_select,sound/c.wav,2d,0,0\n",
        encoding="utf-8")
    result = check_inaudible_aliases(tmp_path)
    assert not result["ok"] and result["examples"] == ["wpn_cz75_fire_plr"] and result["rows"] == 3


def test_2d_sounds_without_a_range_are_fine(tmp_path):
    bank = tmp_path / "soundbank"
    bank.mkdir()
    (bank / "zmb_coast.all.aliases.csv").write_text(HEADER + "wpn_cz75_fire_plr,sound/a.wav,2d,0,0\n", encoding="utf-8")
    assert check_inaudible_aliases(tmp_path)["ok"]
