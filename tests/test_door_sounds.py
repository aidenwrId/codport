"""
Every door piece names the sound alias Black Ops II plays (codport/validate/output_audit.py).

Black Ops II's `_zm_blockers::door_activate` plays a door piece's `script_sound` as the alias itself;
Black Ops looked it up in the map's `add_sound( key, alias )` table. zombie_coast through v160 kept the
keys (`ship_door`, `lighthouse_double_door`, `ship_container_door`), and nine door pieces opened silently.
"""

from __future__ import annotations

from codport.validate.output_audit import check_door_sounds

SCRIPT = (
    "init_sounds()\n{\n"
    '\tmaps\\mp\\zombies\\_zm_utility::add_sound("ship_door", "zmb_ship_door");\n'
    '\tmaps\\mp\\zombies\\_zm_utility::add_sound("zmb_ship_door", "zmb_ship_door");\n}\n'
)


def _ents(sound: str) -> str:
    return (
        '{\n"classname" "trigger_use"\n"targetname" "zombie_door"\n"target" "door1"\n}\n'
        f'{{\n"classname" "script_brushmodel"\n"targetname" "door1"\n"script_sound" "{sound}"\n}}\n'
        '{\n"classname" "script_model"\n"targetname" "not_a_door"\n"script_sound" "ship_door"\n}\n'
    )


def _project(tmp_path):
    maps = tmp_path / "scripts_src" / "maps" / "mp"
    maps.mkdir(parents=True)
    (maps / "zombie_coast_sounds.gsc").write_text(SCRIPT, encoding="utf-8")
    bank = tmp_path / "zone_raw" / "soundbank"
    bank.mkdir(parents=True)
    (bank / "zmb_coast.all.aliases.csv").write_text("Name,FileSource\nzmb_ship_door,sound/door.wav\n",
                                                   encoding="utf-8")
    return tmp_path / "scripts_src" / "maps", tmp_path / "zone_raw"


def test_a_door_still_naming_an_add_sound_key_blocks(tmp_path):
    scripts, zone_raw = _project(tmp_path)
    result = check_door_sounds(_ents("ship_door"), scripts, zone_raw)
    assert not result["ok"] and result["checked"] == 1
    assert result["keys"] == {"door1: ship_door": "zmb_ship_door"}


def test_a_door_naming_the_alias_passes(tmp_path):
    scripts, zone_raw = _project(tmp_path)
    result = check_door_sounds(_ents("zmb_ship_door"), scripts, zone_raw)
    assert result["ok"] and result["checked"] == 1 and result["not_in_map_banks"] == []


def test_an_alias_outside_the_map_banks_is_reported_not_blocked(tmp_path):
    # It may be one of Black Ops II's own, loaded with its common sounds.
    scripts, zone_raw = _project(tmp_path)
    result = check_door_sounds(_ents("zmb_door_slide_open"), scripts, zone_raw)
    assert result["ok"] and result["not_in_map_banks"] == ["zmb_door_slide_open"]


def test_a_spawned_use_trigger_without_a_team_blocks(tmp_path):
    # Black Ops II's use list skips a trigger with no team: v160's Mule Kick could not be bought.
    from codport.validate.output_audit import check_spawned_use_triggers

    maps = tmp_path / "maps" / "mp"
    maps.mkdir(parents=True)
    (maps / "a.gsc").write_bytes(
        b'f()\r\r\n{\r\r\n\ttrig = spawn( "trigger_radius_use", o, 0, 40, 70 );\r\r\n\ttrig.targetname = "x";\r\r\n}\r\r\n')
    (maps / "b.gsc").write_text(
        'g()\n{\n\tt = spawn( "trigger_radius_use", o, 0, 40, 70 );\n\tt triggerignoreteam();\n}\n', encoding="utf-8")
    result = check_spawned_use_triggers(tmp_path / "maps")
    assert result["spawned"] == 2 and result["unusable"] == ["a.gsc:3 trig"] and not result["ok"]
