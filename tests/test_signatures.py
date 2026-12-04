"""
Black Ops builtins Black Ops II has under another call shape, and the link check that finds them.

Regression for zombie_coast v44, which stopped at load on
`Unresolved external : "isspectating" with 0 parameters in "clientscripts/mp/zombie_coast_player_zipline.csc"`.
"""

from __future__ import annotations

import struct

from codport.bo2.exe_builtins import Builtin
from codport.gsc.translator import GscTranslator
from codport.validate.script_link import _resolve_import, read_imports

CSC = """
coast_water_frost(local_client_num, set, newEnt)
{
	if ( self IsSpectating() )
		return;
	players = GetLocalPlayers();
	for ( k = 0; k < players.size; k++ )
	{
		if ( !players[k] IsSpectating() )
			players[k] thread solaris_howl(k);
	}
	time = RandomFloat(10, 30);
	wait RandomFloat(level.min_wait, get_wait());
}
"""

GSC = """
play_skit(ent, b)
{
	ent PlaySound("vox_egg_skit_" + b, "sounddone_skit");
	ent waittill("sounddone_skit");
	ent PlaySound("zmb_meteor_activate");
}
"""


def test_black_ops_client_isspectating_method_becomes_the_client_function():
    result = GscTranslator().translate(CSC, "clientscripts/mp/zombie_coast.csc")
    out = result.output
    assert "isspectating(self getlocalclientnumber())" in out
    assert "!isspectating(players[k] getlocalclientnumber())" in out
    assert "IsSpectating()" not in out
    assert len([r for r in result.calls_reshaped if r.startswith("isspectating")]) == 2


def test_randomfloat_keeps_what_black_ops_read():
    out = GscTranslator().translate(CSC, "clientscripts/mp/zombie_coast_fx.csc").output
    assert "time = RandomFloat(10);" in out
    # An argument that is a call is left alone: dropping it would drop its side effects.
    assert "RandomFloat(level.min_wait, get_wait())" in out


def test_playsound_with_a_notify_becomes_playsoundwithnotify_on_the_server():
    out = GscTranslator().translate(GSC, "maps/mp/zombie_coast_amb.gsc").output
    assert 'ent playsoundwithnotify("vox_egg_skit_" + b, "sounddone_skit");' in out
    assert 'ent PlaySound("zmb_meteor_activate");' in out


def test_calcweaponoptions_never_takes_the_two_argument_class_form():
    # zombie_coast v67: the nesting dolls' `self CalcWeaponOptions( cammo )` stopped the script link;
    # v73: padded to ( cammo, 0 ) it was Black Ops II's (class, slot) form, which reads multiplayer
    # class stats and crashed taking the dolls from the box.
    src = ('give(cammo)\n{\n\tself giveweapon("zombie_nesting_dolls", 0, self CalcWeaponOptions(cammo));\n'
           '\tself CalcWeaponOptions(cammo, 1);\n\tself CalcWeaponOptions(1, 2, 3);\n}\n')
    out = GscTranslator().translate(src, "maps/mp/_zombiemode_weap_nesting_dolls.gsc").output
    assert "self CalcWeaponOptions(cammo, 0, 0, 0)" in out
    assert "self CalcWeaponOptions(cammo, 1, 0, 0)" in out
    assert "self CalcWeaponOptions(1, 2, 3)" in out


def test_black_ops_bbprint_telemetry_is_removed():
    # zombie_coast v68: the sickle's purchase logged level.team_pool, which Black Ops II never sets.
    src = ('buy(player, cost)\n{\n\tbbPrint( "zombie_uses: playername %s teamscore %d cost %d", player.playername, '
           'level.team_pool[ player.team_num ].score, cost );\n'
           '\tbbprint( "zombie_uses", "playername %s", player.name );\n\tplayer give_sickle();\n}\n')
    out = GscTranslator().translate(src, "maps/mp/_zombiemode_weap_sickle.gsc").output
    assert "team_pool[" not in out
    assert "// codport: removed bbPrint()" in out
    assert 'bbprint("zombie_uses", "playername %s", player.name);' in out
    assert "player give_sickle();" in out


def test_debug_asserts_are_removed_without_counting_as_unresolved():
    # _utility::disable_pain opens with an assertex; counted unresolved, it stopped the carry.
    src = ('disable_pain()\n{\n\tassertex( isalive( self ), "Tried to disable pain on a non ai" );\n'
           '\tassertmsg( "x" );\n\tself.a.disablepain = true;\n}\n')
    result = GscTranslator().translate(src, "maps/_utility.gsc")
    assert "assertex(" not in result.output.replace("removed assertex()", "")
    assert "self.a.disablepain = true;" in result.output
    assert not result.calls_unresolved and not result.calls_developer_only


def test_black_ops_start_up_events_become_black_ops_ii_flags():
    # zombie_coast v71: the water freeze, distance tracking and the eggs waited for good.
    src = ('check_player_freeze()\n{\n\tlevel waittill( "all_players_connected" );\n'
           '\tflag_wait( "all_players_connected" );\n\tflag_wait( "all_players_spawned" );\n'
           '\tlevel waittill( "fade_in_complete" );\n\tlevel waittill( "some_map_event" );\n'
           '\tself waittill( "all_players_connected" );\n}\n')
    out = GscTranslator().translate(src, "maps/zombie_coast_water.gsc").output
    assert out.count('flag_wait("initial_players_connected");') == 2
    assert out.count('flag_wait("initial_blackscreen_passed");') == 2
    assert 'level waittill("some_map_event");' in out and 'self waittill("all_players_connected");' in out
    assert "all_players_connected\");\n\tflag" not in out


def test_the_client_playsound_is_not_touched():
    # The client's playsound takes 2 to 5 arguments (localclientnum, alias, ...): not the same call.
    src = 'f()\n{\n\tplaysound(0, "zmb_x", (0, 0, 0));\n}\n'
    out = GscTranslator().translate(src, "clientscripts/mp/zombie_coast_amb.csc").output
    assert 'playsound(0, "zmb_x", (0, 0, 0))' in out


def _script(imports):
    """A minimal compiled T6 script carrying `imports` [(namespace, name, params, flags)]."""
    strings = bytearray(b"\x00")
    offsets = {}

    def text(value: str) -> int:
        if value not in offsets:
            offsets[value] = 0x40 + len(strings)
            strings.extend(value.encode() + b"\x00")
        return offsets[value]

    script_name = text("test.csc")
    table = bytearray()
    for ns, name, params, flags in imports:
        table += struct.pack("<HHHBB", text(name), text(ns), 1, params, flags) + b"\x00\x00\x00\x00"
    header = bytearray(0x40)
    header[:8] = b"\x80GSC\r\n\x00\x06"
    struct.pack_into("<I", header, 0x20, 0x40 + len(strings))
    struct.pack_into("<H", header, 0x30, script_name)
    struct.pack_into("<H", header, 0x36, len(imports))
    return bytes(header + strings + table)


def test_the_import_table_is_read_as_the_linker_reads_it():
    blob = _script([("", "isspectating", 0, 4), ("clientscripts/mp/_fx", "playfx", 3, 2), ("", "print", 1, 0x12)])
    assert read_imports(blob) == [
        ["", "isspectating", 0, "method"],
        ["clientscripts/mp/_fx", "playfx", 3, "call"],
        ["", "print", 1, "call"],
    ]


TABLES = {
    "client|function": {"isspectating": Builtin("isspectating", 1, 2, False),
                        "randomfloat": Builtin("randomfloat", 1, 1, False)},
    "client|method": {"getlocalclientnumber": Builtin("getlocalclientnumber", 0, 0, False)},
    "server|function": {},
    "server|method": {"playsound": Builtin("playsound", 1, 1, False),
                      "setturretaccuracy": Builtin("setturretaccuracy", 0, -1, False)},
}


def test_imports_resolve_in_the_linkers_order():
    scope = {"solaris_howl"}
    # v44's error: a Black Ops method the game has only as a function.
    assert _resolve_import(TABLES, "client", "isspectating", 0, "method", scope) == ("call_type", "method", "isspectating")
    # Below the minimum is an Unresolved external too.
    assert _resolve_import(TABLES, "client", "isspectating", 0, "call", scope) == ("too_few", "0<1", "isspectating")
    assert _resolve_import(TABLES, "client", "isspectating", 1, "call", scope) is None
    # Above the maximum links; the extras are ignored.
    assert _resolve_import(TABLES, "server", "playsound", 2, "method", scope) == ("too_many", "2>1", "playsound")
    assert _resolve_import(TABLES, "server", "setturretaccuracy", 0, "method", scope) == ("too_many", "0>-1", "setturretaccuracy")
    # A thread never resolves to a builtin; a script function in scope does.
    assert _resolve_import(TABLES, "client", "solaris_howl", 1, "method_thread", scope) is None
    assert _resolve_import(TABLES, "client", "randomfloat", 1, "thread", scope) == ("unqualified", "", "randomfloat")
    assert _resolve_import(TABLES, "client", "nothing", 0, "call", scope) == ("unqualified", "", "nothing")


def test_the_audit_blocks_a_wait_nothing_ever_sets(tmp_path):
    from codport.validate.output_audit import check_script_flag_waits

    (tmp_path / "zombie_test.gsc").write_text(
        'main()\n{\n\tflag_init( "my_flag" );\n\tadd_adjacent_zone( "a", "b", "zone_group" );\n}\n'
        'waiter()\n{\n\tflag_wait( "my_flag" );\n\tflag_wait( "power_on" );\n\tflag_wait( "zone_group" );\n'
        '\tflag_wait( "door_flag" );\n\tflag_wait( "all_players_connected" );\n'
        '\tlevel waittill( "fade_in_complete" );\n}\n', encoding="utf-8")
    ents = '{\n"classname" "zombie_door"\n"script_flag" "door_flag"\n}\n'
    result = check_script_flag_waits(tmp_path, ents)
    assert set(result["hanging"]) == {"all_players_connected", "fade_in_complete"} and not result["ok"]


def test_black_ops_filter_pass_material_drops_its_render_targets():
    # Black Ops' _filter.csc enable_filter_frost passes three render targets Black Ops II chooses
    # itself; with six arguments the call was dropped and the frost filter could not be carried.
    src = ('enable(player, filterid)\n{\n\tplayer set_filter_pass_material(filterid, 0, level.filter_matid["f"], '
           'level.targerid_scene, level.targerid_scene, level.targetid_none);\n}\n')
    result = GscTranslator().translate(src, "clientscripts/_filter.csc")
    assert 'player set_filter_pass_material(filterid, 0, level.filter_matid["f"]);' in result.output
    assert any(r.startswith("set_filter_pass_material") for r in result.calls_reshaped)


def test_world_at_war_player_visionsetnaked_becomes_setvisionsetforplayer():
    src = 'main()\n{\n\tself VisionSetNaked( "cheat_contrast", 0.2 );\n\tVisionSetNaked( "zombie", 1 );\n}\n'
    out = GscTranslator().translate(src, "maps/mp/d2p.gsc").output
    assert 'self setvisionsetforplayer("cheat_contrast", 0.2);' in out
    assert 'VisionSetNaked("zombie", 1);' in out
