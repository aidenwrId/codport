"""
Sounds a map plays from the source game's shared banks, and sounds it never had
(codport/convert/source_audio.py, codport/convert/sound.py).

Regression for zombie_coast (2026-09-25): the box, the power switch and zombies spawning were silent
-- `zmb_box_move`, `zmb_switch_flip`, `zmb_turn_on`, `zmb_zombie_spawn` live in Black Ops'
`zmb_common` (common_zombie.ff), not the map's bank -- while `door_deny`, which no Black Ops bank
defines, was given a helicopter door.
"""

from __future__ import annotations

from types import SimpleNamespace

from codport.convert.source_audio import pick_common_aliases
from codport.convert.sound import convert_sounds
from codport.core.errors import FindingLog
from codport.gsc import ast
from codport.gsc.parser import parse
from codport.gsc.translator import sound_alias_arg

ROWS = [
    {"Name": "zmb_box_move", "Secondary": ""},
    {"Name": "zmb_turn_on", "Secondary": "zmb_turn_on_sweetener"},
    {"Name": "zmb_turn_on_sweetener", "Secondary": ""},
    {"Name": "zmb_turn_on_sweetener", "Secondary": ""},   # a second variant row of the same alias
    {"Name": "zmb_laugh", "Secondary": ""},
    {"Name": "zmb_unused", "Secondary": ""},
]


def test_the_shared_aliases_the_scripts_name_are_picked_with_their_secondaries():
    picked = pick_common_aliases(ROWS, {"zmb_box_move", "ZMB_TURN_ON", "zmb_laugh", "not_an_alias"},
                                 defined={"zmb_laugh"})
    assert picked == ["zmb_box_move", "zmb_turn_on", "zmb_turn_on_sweetener"]


def _calls(source: str, path: str) -> list[ast.Call]:
    return [n for n in parse(source, path).script.walk() if isinstance(n, ast.Call)]


def test_a_client_script_names_its_alias_after_the_local_client():
    calls = _calls('f( localClientNum ) { playsound( 0, "a", o ); playsound( localClientNum, "b" ); '
                   'self playsound( "c", "done" ); self playsound( alias, "notify_name" ); }', "t.csc")
    assert [getattr(sound_alias_arg(c), "value", None) for c in calls] == ["a", "b", "c", None]


class _Db:
    stock_sounds = {"veh_heli_door", "cac_slide_nav_down", "zmb_laugh_child", "wpn_a10_shot_loop_npc"}
    sound_ubiquity: dict[str, int] = {}


def test_an_alias_no_source_bank_defines_stays_silent_unless_black_ops_ii_has_the_same_name():
    findings = FindingLog()
    summary = convert_sounds({"door_deny", "door_slide_open", "zmb_laugh_child", "zmb_humangun_effect_loop"},
                             SimpleNamespace(bo2db=_Db()), findings, source_defined={"zmb_humangun_effect_loop"})
    assert summary.rewrites.get("zmb_laugh_child") == "zmb_laugh_child"
    assert "door_deny" not in summary.rewrites and "door_slide_open" not in summary.rewrites
    silent = next(f for f in findings if f.code == "SND_SILENT_IN_SOURCE")
    assert silent.detail["aliases"] == ["door_deny", "door_slide_open"]
