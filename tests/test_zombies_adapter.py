"""A translated Black Ops zombies map gets what Black Ops II's zombie mode needs from a map."""

import re

from codport.gsc.zombies_adapter import (
    MARKER,
    ZombiesFacts,
    adapt_client,
    adapt_server,
    location_name,
    map_includes,
    weapon_table,
)

SERVER = """#include common_scripts\\utility;
#include maps\\mp\\zombies\\_zm_utility;

main()
{
\tlevel.riser_type = "snow";
\tmaps\\mp\\zombie_test_fx::main();
\tinit_fx_anims();
\tlevel._zombie_custom_add_weapons = ::custom_add_weapons;
\tinclude_weapons();
\tmaps\\mp\\zombies\\_load::main();
\tmaps\\mp\\gametypes_zm\\_spawning::level_use_unified_spawning(1);
\tmaps\\mp\\zombies\\_zm::init();
\tlevel thread maps\\mp\\zombies\\_zm_zonemgr::manage_zones(init_zones);
}

include_weapons()
{
\tinclude_weapon("m1911_zm", false);
\tinclude_weapon("python_zm");
\tinclude_weapon("cz75_zm");
\tinclude_weapon("m14_zm", false, true);
}

custom_add_weapons()
{
\tmaps\\mp\\zombies\\_zm_weapons::add_zombie_weapon("humangun_zm", "humangun_upgraded_zm", &"ZOMBIE_WEAPON_HUMANGUN", 10, "human", "", undefined);
\tmaps\\mp\\zombies\\_zm_weapons::add_zombie_weapon("python_zm", "python_upgraded_zm", &"ZOMBIE_WEAPON_PYTHON", 950, "", "", undefined);
}
"""

CLIENT = """#include clientscripts\\mp\\_utility;

main()
{
\tinclude_weapons();
\tclientscripts\\mp\\zombies\\_zm::init();
\tthread waitforclient(0);
}

include_weapons()
{
\tinclude_weapon("cz75_zm");
\tinclude_weapon("python_zm");
}
"""

ZONE = frozenset({
    "m1911_zm", "m1911_upgraded_zm", "python_zm", "python_upgraded_zm", "m14_zm", "m14_upgraded_zm",
    "ray_gun_zm", "ray_gun_upgraded_zm", "tazer_knuckles_zm", "frag_grenade_zm",
})


def _facts(**kw):
    return ZombiesFacts("zombie_test", ZONE, **kw)


def _main(text):
    return text[text.index("\nmain()"):].split("\n}\n", 1)[0]


def test_location_follows_stock_naming():
    assert location_name("zombie_coast") == "coast"
    assert location_name("zm_nuked") == "nuked"
    assert location_name("mymap") == "mymap"


def test_the_box_keeps_the_map_choices_and_stock_fills_the_rest():
    included = map_includes(SERVER)
    assert included == {"m1911_zm": False, "python_zm": True, "cz75_zm": True, "m14_zm": False}
    table = weapon_table(ZONE, included)
    assert [r.name for r in table.registrations] == [
        "m1911_zm", "python_zm", "m14_zm", "frag_grenade_zm", "ray_gun_zm", "tazer_knuckles_zm"]
    # ray gun: stock puts it in the box; tazer knuckles and the frag grenade stock keeps out
    assert table.includes == [("frag_grenade_zm", False), ("ray_gun_zm", True), ("tazer_knuckles_zm", False)]
    assert table.box == ["python_zm", "ray_gun_zm"]


def test_server_gets_gamemode_hooks_effects_and_weapons_in_stock_order():
    result = adapt_server(SERVER, _facts())
    assert result.missing == []
    assert result.removed_registrations == ["humangun_zm"]
    text = result.text
    main = _main(text)
    order = [main.index(s) for s in (
        'level.default_game_mode = "zclassic";',
        "maps\\mp\\zombie_test_fx::main();",
        "maps\\mp\\zombies\\_zm::init_fx();",
        "maps\\mp\\animscripts\\zm_death::precache_gib_fx();",
        "init_fx_anims();",
        "maps\\mp\\zombies\\_load::main();",
        "level._zombie_custom_add_weapons = ::codport_add_weapons;",
        "level._no_water_risers = 1;",
        "level.givecustomcharacters = ::codport_give_player_character;",
        "maps\\mp\\zombies\\_zm::init();",
        "manage_zones",
    )]
    assert order == sorted(order)
    assert 'add_map_location_gamemode( mode, "test"' in text
    assert re.search(r"^gamemode_callback_setup\(\)", text, re.M)
    # the map's own hook still runs, after stock's rows
    assert "[[ level.codport_map_add_weapons ]]();" in text
    assert '// maps\\mp\\zombies\\_zm_weapons::add_zombie_weapon("humangun_zm"' in text
    assert 'add_zombie_weapon("python_zm", "python_upgraded_zm", &"ZOMBIE_WEAPON_PYTHON", 950' in text
    # idempotent
    assert adapt_server(text, _facts()).text == text


def test_without_the_donor_character_no_body_is_forced():
    text = adapt_server(SERVER, _facts(character=None)).text
    assert "givecustomcharacters" not in text and "c_zom_player_cia_fb" not in text


def test_a_map_that_already_registers_a_gamemode_keeps_its_own():
    own = SERVER + "\ngamemode_callback_setup()\n{\n}\n"
    text = adapt_server(own, _facts()).text
    assert len(re.findall(r"^gamemode_callback_setup\(\)", text, re.M)) == 1
    assert "codport_register_gamemode" not in text


def test_missing_zombie_mode_start_is_reported_not_guessed():
    result = adapt_server(SERVER.replace("\tmaps\\mp\\zombies\\_zm::init();\n", ""), _facts())
    assert result.missing == ["maps\\mp\\zombies\\_zm::init()"]
    assert MARKER not in result.text


def test_client_mirrors_the_server_box_and_sets_the_same_riser_flag():
    server = adapt_server(SERVER, _facts())
    client = adapt_client(CLIENT, _facts(), server.table)
    assert client.missing == []
    main = _main(client.text)
    assert main.index("level._no_water_risers = 1;") < main.index("clientscripts\\mp\\zombies\\_zm::init();")
    body = client.text[client.text.index("\ninclude_weapons()"):]
    assert re.findall(r'include_weapon\( "([^"]+)", true \)', body) == ["python_zm", "ray_gun_zm"]
    assert "cz75_zm" not in body  # not a weapon this map carries: its model cannot be drawn


POWERUPS = SERVER.replace(
    "\tinclude_weapons();\n\tmaps\\mp\\zombies\\_load::main();",
    "\tinclude_weapons();\n\tinclude_powerups();\n\tmaps\\mp\\zombies\\_load::main();",
) + """
include_powerups()
{
\tinclude_powerup("nuke");
\tinclude_powerup("insta_kill");
\tinclude_powerup("double_points");
\t// include_powerup("bonfire_sale");
\tinclude_powerup("tesla");
}
"""


def test_the_client_includes_exactly_the_servers_powerups():
    """
    zombie_coast v45 was dropped on connect with EXE_CLIENT_FIELD_MISMATCH: the client registered
    powerup_bon_fire and powerup_instant_kill_ug, which the server did not. The client's
    add_zombie_powerup registers every powerup when the client script includes none.
    """
    from codport.gsc.zombies_adapter import clientfield_gate_mismatches

    assert "include_powerups();" in POWERUPS
    server = adapt_server(POWERUPS, _facts())
    assert server.powerups == ["nuke", "insta_kill", "double_points", "tesla"]
    # Before the fix: the client included nothing, so every gate but the powerups agreed.
    before = adapt_client(CLIENT, _facts(), server.table)
    assert clientfield_gate_mismatches(server.text, before.text) == [
        "include_powerup: server double_points, insta_kill, nuke, tesla, client (unset)"
    ]
    client = adapt_client(CLIENT, _facts(), server.table, server.powerups)
    main = _main(client.text)
    include = r'clientscripts\mp\zombies\_zm_utility::include_powerup( "insta_kill" );'
    assert main.index(include) < main.index(r"clientscripts\mp\zombies\_zm::init();")
    assert clientfield_gate_mismatches(server.text, client.text) == []


def test_a_flag_set_on_one_side_only_is_a_mismatch():
    from codport.gsc.zombies_adapter import clientfield_gate_mismatches

    server = "main()\n{\n\tlevel._no_navcards = true;\n\tlevel.zombiemode_using_juggernaut_perk = 1;\n}\n"
    client = "main()\n{\n\tlevel.zombiemode_using_juggernaut_perk = true;\n}\n"
    assert clientfield_gate_mismatches(server, client) == ["_no_navcards: server 1, client (unset)"]


def test_black_ops_announcer_replaces_the_donors_right_after_zombie_mode_starts():
    # v160: Black Ops II's announcer (Nuketown's Richtofen, vox_zmba_*) instead of Black Ops' zmb_vox_ann_*.
    result = adapt_server(SERVER, _facts())
    assert "Black Ops' announcer" in result.applied
    main = _main(result.text)
    assert main.index("maps\\mp\\zombies\\_zm::init();") < main.index("codport_bo1_announcer();") < main.index("manage_zones")
    body = result.text[result.text.index("\ncodport_bo1_announcer()"):]
    assert 'game["zmbdialog"]["prefix"] = "zmb_vox_ann";' in body
    assert 'lines["full_ammo"] = "maxammo";' in body and 'lines["minigun"] = "death_machine";' in body
    # soundexists is false for streamed aliases: a guard kept Richtofen talking (v163).
    assert "soundexists" not in body
    assert 'game["zmbdialog"][keys[i]] = lines[keys[i]];' in body
    assert result.text.count("\ncodport_bo1_announcer()") == 1


def test_mule_kick_comes_on_with_the_maps_power_as_in_black_ops():
    # Black Ops II's turn_additionalprimaryweapon_on waits for a notify no Black Ops map sends (v160).
    result = adapt_server(SERVER, _facts())
    assert "Mule Kick on the map's power" in result.applied
    main = _main(result.text)
    assert main.index("maps\\mp\\zombies\\_zm::init();") < main.index("level thread codport_bo1_mule_kick_power();")
    body = result.text[result.text.index("\ncodport_bo1_mule_kick_power()"):]
    assert 'flag_wait( "power_on" );' in body and 'level notify( "additionalprimaryweapon_on" );' in body


def test_the_melee_weapon_list_exists_before_zombie_mode_starts():
    """
    Black Ops II's spectator respawn loops over `level._melee_weapons`, which only its own maps' melee
    registrations create; undefined, `i < undefined.size` never ended and the server hung as a bled-out player
    respawned (zombie_coast, 2026-10-06).
    """
    main = _main(adapt_server(SERVER, _facts()).text)
    assert main.index("level._melee_weapons = [];") < main.index("maps\mp\zombies\_zm::init();")
    assert "if ( !isdefined( level._melee_weapons ) )" in main

