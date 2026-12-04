"""Documented per-map fixes apply once at their exact anchors, and say so when an anchor is gone."""

from codport.codir.common import Transform, Vec3
from codport.codir.entity import CodirEntity
from codport.gsc.map_patches import MARKER, apply_script_patches, coast_zipline_paths

NL = chr(10)

SERVER = """coast_custom_third_person_override(entity_num)
{
}

main()
{
\tmaps\\mp\\zombie_coast_ai_director::init();
\tmaps\\mp\\zombie_coast_flinger::init_flinger();
\t// codport: removed maps\\mp\\_zombiemode_player_zipline::main() -- no script 'maps/mp/_zombiemode_player_zipline' is available to a custom map -- it is not in Black Ops II's common or patch fastfiles
\t// Black Ops II has no such function; calling it aborts the map load.
\tmaps\\mp\\zombies\\_zm::init();
}

coast_spawn_init_delay(director)
{
\tflag_wait("begin_spawning");
\tflag_clear("spawn_zombies");
\tdirector_zomb = undefined;
\twhile ( !IsDefined(director_zomb) )
\t{
\t\twait_network_frame();
\t}
}

coast_director_should_drop_special_powerup()
{
\treturn maps\\mp\\zombies\\_zm::is_sidequest_previously_completed("COTD");
}
"""


def test_coast_server_patches_apply_once_and_only_once():
    result = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER)
    assert result.missing == []
    text = result.text
    assert text.startswith(f"// {MARKER}")
    assert "level thread maps\\mp\\zombie_coast_flinger::init_flinger();" in text
    assert "level thread codport_ziplines();" in text and "\ncodport_do_zipline( path, trig )" in text
    assert 'GetEnt( "boss_zombie_spawner", "targetname" )' in text
    # George is started, found by the director wait, and the wait gives up after 20 seconds.
    assert "\tcodport_george_init();\n" in text and "\ncodport_george_init()\n{" in text
    assert "codport_until = GetTime() + 20000;" in text and "director_zomb = level.zombie_director;" in text
    assert apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", text).text == text


def test_george_keeps_the_zombie_capsule_and_his_legs():
    # A 20-unit radius froze him where he leaves the sea, swinging and deaf to damage: the Panzer's 20 x 80
    # (v64) and Brutus's 20 x 60 (v159): his width stays a zombie's 15. His height is his own 96, so close
    # shots reach his head (v170 trial).
    text = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    setup = text[text.index(NL + "codport_george_setup()"):text.index(NL + "codport_george_no_instakill(")]
    assert "self setphysparams( 15, 0, 96 );" in setup
    assert "self.no_gib = 1;" in setup


def test_george_rises_onto_his_spawn_point_not_above_it():
    # v74: "George randomly floating after spawning in". The emerge moves him 82 up and 295 forward
    # (Black Ops' coast_director_water_rise started it that far back in the sea); played from the spawn
    # point it ended in the air. It now starts where its own motion ends on the point, he is put on
    # the ground under him after it, and a re-entry stands him at the water point spawn_zombie ignores.
    text = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    rise = text[text.index("\ncodport_george_rise()"):text.index("\ncodport_george_damage()")]
    assert rise.index('self codport_george_back_off( "zm_boss_emerge" );') \
        < rise.index('self codport_george_setpiece( "zm_boss_emerge" );') \
        < rise.index("self codport_george_to_ground();") < rise.index('self notify( "risen", "find_flesh" );')
    back_off = text[text.index("\ncodport_george_back_off( state )"):text.index("\ncodport_george_to_ground( up_only )")]
    assert "self localtoworldcoords( getmovedelta( emerge, 0, 1 ) ) - self.origin" in back_off
    assert 'self codport_george_tp( self.origin - offset, "rise back-off" );' in back_off
    manager = text[text.index("\ncodport_george_manager()"):text.index("\ncodport_george_setup()")]
    assert manager.index("george forceteleport( point.origin, point.angles + ( 0, 180, 0 ) );") \
        < manager.index("george codport_george_setup();")


def test_george_buffs_the_zombies_around_him():
    # Black Ops' director_zombie_check_for_buff / groundhit_watcher, not carried before v77: his scream
    # sends zombies in front of him to a sprint, his slam electrifies those around him (the map client
    # script's electrified look), a melee on one shocks the player, and one can drop a Max Ammo.
    text = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    setup = text[text.index("\ncodport_george_setup()"):text.index("\ncodport_george_no_instakill(")]
    assert "self thread codport_george_buffs();" in setup
    init = text[text.index("\ncodport_george_init()"):text.index("\ncodport_george_manager()")]
    assert 'precacheshellshock( "electrocution" );' in init
    assert "level thread codport_george_max_ammo_watcher();" in init
    buffs = text[text.index("\ncodport_george_buffs()"):text.index("\ncodport_george_choose_buff()")]
    assert "zombies[i] thread codport_zombie_speed_buff();" in buffs
    assert 'self set_zombie_run_cycle( "super_sprint" );' in buffs
    assert "self codport_george_slam()" in buffs
    hit = text[text.index("\ncodport_george_groundhit()"):text.index("\ncodport_george_buffs()")]
    assert "self codport_george_slam()" in hit and "self.codport_next_groundhit = GetTime() + level.codport_george_groundhit_delay;" in hit
    # Black Ops' groundhit_watcher: the burst on the wrench_hit note, and no direct damage.
    assert 'self waittillmatch( "boss_anim", "wrench_hit" );' in hit
    assert "self codport_george_electrify_area();" in hit and "dodamage" not in hit
    electrify = text[text.index("\ncodport_zombie_electrify()"):text.index("\ncodport_zombie_electric_death()")]
    assert "self setclientflag( level._ZOMBIE_ACTOR_FLAG_ELECTRIFIED );" in electrify
    assert 'maps\\mp\\zombies\\_zm_powerups::specific_powerup_drop( "full_ammo", origin );' in text


CLIENT = """register_clientflag_callbacks()
{
\tregister_clientflag_callback("actor", level._ZOMBIE_ACTOR_FLAG_ELECTRIFIED, ::coast_zombie_electrified);
\t// codport: removed register_clientflag_callback() -- it passes clientscripts\\mp\\_zombiemode_ai_director::zombie_director_light_update, which Black Ops II cannot resolve
\t// Black Ops II has no such function; calling it aborts the map load.
\tregister_clientflag_callback("actor", level._ZOMBIE_ACTOR_FLAG_DIRECTORS_STEPS, ::director_footsteps);
}
"""


def test_george_carries_his_stage_light_and_its_lamp():
    # v71 in game: "no light". Black Ops' director_add_weapon attaches the club, whose tag_light the
    # client lamp plays on; the translation had dropped the lamp callback with Black Ops' director csc.
    server = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    setup = server[server.index("\ncodport_george_setup()"):server.index("\ncodport_george_no_instakill(")]
    assert 'self Attach( "t5_weapon_engineer_club", "tag_weapon_right" );' in setup
    assert 'PrecacheModel( "t5_weapon_engineer_club" );' in server
    assert "self thread codport_george_light( 0 );" in setup
    # Black Ops' director_watch_damage: the lamp follows his damage, not his mood.
    assert "self thread codport_george_light( 1 + state );" in server
    # v163: "orange eyes but no blue light" -- the actor-flag lamp never reached the client, so the server
    # plays it on a tag_origin linked to the club's tag_light, after loading the effects itself.
    assert 'ent LinkTo( self, "tag_light" );' in server
    assert 'PlayFXOnTag( level._effect[ names[target] ], ent, "tag_origin" );' in server
    assert 'level._effect[ "director_weapon_light_big" ] = loadfx( "maps/zombie/fx_zombie_boss_weapon_light_big" );' in server
    assert "setclientflag( level._ZOMBIE_ACTOR_FLAG_DIRECTOR_LIGHT )" not in server

    client = apply_script_patches("zombie_coast", "clientscripts/mp/zombie_coast.csc", CLIENT)
    assert "George's lamp callback and effects" in client.applied
    text = client.text
    assert "_zombiemode_ai_director::zombie_director_light_update" not in text
    assert ('register_clientflag_callback("actor", level._ZOMBIE_ACTOR_FLAG_DIRECTOR_LIGHT, '
            "::codport_director_light_update);") in text
    assert 'loadfx("maps/zombie/fx_zombie_boss_weapon_light_blink")' in text
    assert "\ncodport_director_light_update( localClientNum, set, newEnt )\n{" in text
    assert 'PlayFXOnTag( i, level._effect[ self.health_fx ], self, "tag_light" );' in text


def test_a_zipline_ride_always_gives_the_rider_back():
    # v73: "you just fall and lose your gun and no prompt to get on one".
    text = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    ride = text[text.index("\ncodport_do_zipline( path, trig )"):text.index("\ncodport_zipline_release( mover )")]
    assert "self thread codport_zipline_failsafe( mover );" in ride
    assert ride.index("codport_zipline_failsafe") < ride.index("self disableweapons();")
    assert "self setclientflag( level._CF_PLAYER_ZIPLINE_RUMBLE_QUAKE );" in ride and "self hide();" in ride
    start = text.index("\ncodport_zipline_release( mover )")
    release = text[start:text.index("\n}\n", start)]
    # The notify that ends the failsafe comes last, or the failsafe would end itself mid-release.
    assert release.rstrip().endswith('self notify( "codport_zipline_done" );')
    assert "self enableweapons();" in release and "self show();" in release
    assert 'hint sethintstring( &"ZOMBIE_COAST_ZIPLINE_NO_ACCESS" );' in text and "hint delete();" in text


def test_the_zipline_takes_a_standing_jump_as_black_ops_did():
    # Black Ops' is_ok_to_zipline: standing, jump held or pressed in the last 0.8 s. v108 also rode on
    # Use and on the 160-unit reach alone, from the boat's bottom deck under the line.
    text = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    assert "who jumpbuttonpressed()" in text and "gettime() - who.codport_jumptime > 800" in text
    assert "usebuttonpressed" not in text and 'who getstance() != "stand"' in text
    assert "who.origin[2] >= path[0].origin[2] - 48" in text
    assert "Jump or press Use to ride the zipline" not in text
    assert 'if ( getdvar( "codport_zipline_debug" ) == "1" )' in text


def test_a_missing_anchor_is_reported_and_other_maps_are_untouched():
    result = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", "main()\n{\n}\n")
    assert "zombies spawn without waiting for a director that never appears" in result.missing
    assert apply_script_patches("zombie_theater", "maps/mp/zombie_theater.gsc", SERVER).text == SERVER


def _e(classname, origin, **keys):
    return CodirEntity(classname=classname, keys=dict(keys, classname=classname),
                       transform=Transform(origin=Vec3(*origin), angles=Vec3()))


def test_zipline_paths_follow_the_vehicle_nodes_at_their_speeds():
    ents = [
        _e("trigger_multiple", (0, 0, 0), targetname="player_zipline", target="n0"),
        _e("info_vehicle_node_rotate", (0, 0, 0), targetname="n0", target="n1", speed="10"),
        _e("info_vehicle_node_rotate", (176, 0, 0), targetname="n1", target="n2", speed="20"),
        _e("info_vehicle_node_rotate", (176, 352, 0), targetname="n2"),
    ]
    out, note = coast_zipline_paths(ents)
    path = sorted((int(e.keys["script_int"]), int(e.keys["script_noteworthy"]))
                  for e in out if e.targetname == "n0_codport_path")
    # 176 units at 10 mph (176 u/s) = 1 s; 352 units at 20 mph = 1 s
    assert path == [(0, 0), (1, 1000), (2, 1000)] and note
    again, _ = coast_zipline_paths(out)
    assert sum(e.targetname == "n0_codport_path" for e in again) == 3


def test_george_wave_sheets_the_screens_of_players_in_the_sea():
    # Black Ops' SetWaterSheeting is a client function on Black Ops II (startwatersheetingfx).
    director = (
        "coast_director_water_on_screen()\n{\n\t\tif ( is_true(players[i]._in_coast_water) )\n\t\t{\n"
        "\t\t\t// codport: removed SetWaterSheeting() -- no script or builtin named 'SetWaterSheeting' exists in "
        "Black Ops II\n\t\t\t// Black Ops II has no such function; calling it aborts the map load.\n\t\t}\n}\n"
    )
    server = apply_script_patches("zombie_coast", "maps/mp/zombie_coast_ai_director.gsc", director)
    assert server.missing == []
    assert 'clientnotify( "codport_sheet_" + players[i] getentitynumber() );' in server.text
    client = apply_script_patches("zombie_coast", "clientscripts/mp/zombie_coast.csc",
                                  "main()\n{\n\tregister_clientflag_callbacks();\n}\n").text
    assert "\tlevel thread codport_water_sheeting();\n" in client
    assert "startwatersheetingfx( localclientnum, 7.0 );" in client


def test_the_zipline_narrows_the_riders_own_view_and_gives_it_back():
    # v160 set the view from the server: the host's cg_fov for every rider, and resetfov left a
    # 120-degree player at 65 after landing. The rider's client scales its own view instead.
    text = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    assert "setclientfov" not in text and "resetfov" not in text and "codport_zipline_fov" not in text
    client = (
        "zipline_rumble_and_quake(localClientNum, set, newEnt)\n{\n"
        "\tself thread lerp_fov(.75, level.default_fov, level.zipline_fov);\n}\n\n"
        "lerp_fov(time, basefov, destfov)\n{\n\tlevel endon(\"stop_lerping_thread\");\n"
        "\tincs = int(time / .05);\n}\n"
    )
    result = apply_script_patches("zombie_coast", "clientscripts/mp/zombie_coast_player_zipline.csc", client)
    assert result.applied == ["the zipline's narrowed view, on the rider's client"]
    lerp = result.text[result.text.index("\nlerp_fov( time, basefov, destfov )"):]
    assert 'setdvarfloat( "cg_fovScale", from + ( to - from ) * i / incs );' in lerp
    assert "to = level.codport_fov_scale * destfov / level.default_fov;" in lerp
    assert "\ncodport_black_ops_lerp_fov(time, basefov, destfov)\n{\n" in result.text
    assert result.text.count("lerp_fov(time, basefov, destfov)") == 1


def test_zombies_chase_a_v_r11_human_as_in_black_ops():
    """Black Ops II's get_closest_valid_player drops non-players before its override runs (v129: no chase)."""
    from codport.gsc.map_patches import apply_script_patches

    text = "init()\n{\n\tlevel._zombie_using_humangun = true;\n\tlevel._zombie_human_array = [];\n}\n"
    out = apply_script_patches("any_map", "maps/mp/_zombiemode_weap_humangun.gsc", text)
    assert "level.closest_player_override = ::codport_humangun_closest;" in out.text
    assert "codport_humangun_closest( origin, players )" in out.text
    assert not out.missing


def test_george_drops_where_he_is_defeated_before_anything_moves_him():
    """Black Ops' water bug: killed in the sea, he re-entered elsewhere and dropped the perk and Wunderwaffe there."""
    from codport.gsc.director import GEORGE_SERVER

    body = GEORGE_SERVER[GEORGE_SERVER.index("codport_george_defeated()\n{"):]
    body = body[:body.index("\n}\n")]
    drops = [body.index('specific_powerup_drop( "tesla"'), body.index('specific_powerup_drop( "minigun"'),
             body.index('specific_powerup_drop( "free_perk"')]
    assert max(drops) < body.index("codport_george_leave( 1 )")
    assert "forceteleport" not in body and "wait" not in body[:max(drops)]


def test_a_damaged_zombie_far_away_respawns_but_george_never_does():
    from codport.gsc.map_patches import apply_script_patches

    text = ("delete_zombie_noone_looking(how_close)\n{\n\tif ( self.inview == 0 && self.player_close == 0 )\n\t{\n"
            "\t\tif ( self.health != level.zombie_health )\n\t\t{\n\t\t\treturn;\n\t\t}\n\t\telse\n\t\t{\n\t\t}\n\t}\n}\n")
    out = apply_script_patches("zombie_coast", "maps/mp/zombie_coast_distance_tracking.gsc", text)
    assert "self.health != level.zombie_health" not in out.text
    assert "is_true( self.is_director )" in out.text
    assert not out.missing


def test_any_explosive_near_an_egg_power_source_counts():
    from codport.gsc.map_patches import apply_script_patches

    text = ("coast_egg_power_source_react(str_flag)\n{\n\tself._source_damaged = false;\n\twhile ( !self._source_damaged )\n\t{\n"
            "\t\tself waittill(\"damage\", i_amount, e_attacker, v_direction, vec_position, i_dmg_type, str_model_name, str_tagname);\n"
            "\t\tif ( is_player_valid(e_attacker) && ( i_dmg_type == level.trials[0] || i_dmg_type == level.trials[1] ) )\n\t\t{\n\t\t}\n\t}\n}\n")
    out = apply_script_patches("zombie_coast", "maps/mp/zombie_coast_eggs.gsc", text)
    assert "codport_is_explosive_mod(i_dmg_type)" in out.text
    assert "self thread codport_explosion_near(200);" in out.text
    # Measured from the power source the trigger targets as well (tester list: Semtex on the generator).
    assert "field = getstruct( self.target, \"targetname\" );" in out.text
    assert "codport_track_burst( owner, missile )" in out.text
    assert not [m for m in out.missing if "power source" in m]


def test_george_actions_move_under_his_own_physics():
    # v170 trials: animscripted's root motion ignored collision, so the ground slam carried him through a rock a
    # zombie is stopped by. Black Ops played it under his own movement (director_zombie_ground_hit); so does the
    # port now, through animcustom, keeping animscripted for the rise and the sink only.
    text = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    piece = text[text.index("\ncodport_george_setpiece( state )"):text.index("\ncodport_george_scripted_setpiece(")]
    assert 'state == "zm_boss_emerge" || state == "zm_boss_submerge" || GetDvarInt( "codport_george_scripted_anims" )' in piece
    assert "self animcustom( ::codport_george_custom_anim );" in piece
    custom = text[text.index("\ncodport_george_custom_anim()"):]
    custom = custom[:custom.index("\n}\n")]
    assert 'self animmode( "normal" );' in custom and "self setanimstatefromasd( self.codport_custom_state );" in custom
    assert 'donotetracks( "boss_anim" );' in custom


def test_george_keeps_black_ops_reach():
    # v151 video: George walked into the player he hit; Black Ops' director_zombie_update_goal_radius
    # has him swing from 96 units and stop 90 short while calm and on the player's level.
    text = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    setup = text[text.index("\ncodport_george_setup()"):text.index("\ncodport_george_no_instakill(")]
    assert "self thread codport_george_reach();" in setup
    reach = text[text.index("\ncodport_george_reach()"):text.index("\ncodport_george_back_off( state )")]
    for line in ("self.meleeattackdist = 96;", "self.goalradius = 90;", "self.pathenemyfightdist = 96;",
                 "self.meleeattackdist = 48;", "self.goalradius = 32;",
                 'entity_in_zone( "residence_roof_zone" )', "!is_true( self.codport_angry )",
                 "self.custom_goalradius_override = 90;", "self.custom_goalradius_override = 32;"):
        assert line in reach


def test_a_bigger_actor_is_lifted_on_a_zombies_traversal():
    # v152: George mantled the lighthouse gate's sandbags on a zombie's animation, his legs inside them.
    from codport.bo2.traversals import Traversal, traversal_script

    zombie_only = traversal_script(Traversal(name="zombie_mantle_over_40", zombie=["a", "b"], boss=[]))
    assert "self thread codport_traverse_lift( self.codport_traverse_lift );" in zombie_only
    assert zombie_only.index("codport_traverse_lift") < zombie_only.index("dosimpletraverse")
    assert "self teleport( self.origin + ( 0, 0, amount / steps ) );" in zombie_only
    own = traversal_script(Traversal(name="zombie_jump_down_96", zombie=["a"], boss=["ai_zombie_boss_jump_down_97_coast"]))
    assert "codport_traverse_lift" not in own
    text = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    setup = text[text.index("\ncodport_george_setup()"):text.index("\ncodport_george_no_instakill(")]
    assert "self.codport_traverse_lift = 12.4;" in setup


def test_george_counts_as_inside_the_playable_area_once_risen():
    # v153 videos: risen from the sea, he was still a zombie outside to Black Ops II's logic and went
    # at the windows' barriers, through their frames.
    text = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    rise = text[text.index("\ncodport_george_rise()"):text.index("\ncodport_george_damage()")]
    assert rise.index("zombie_complete_emerging_into_playable_area();") < rise.index('self notify( "risen", "find_flesh" );')


def test_george_is_never_left_noclip_by_a_cut_short_traversal():
    # v155: a setpiece over a traversal left him noclip -- through walls and stairs for good.
    text = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    piece = text[text.index("\ncodport_george_setpiece( state )"):text.index("\ncodport_george_reach()")]
    assert piece.index("is_true( self.is_traversing )") < piece.index("self animscripted(")
    assert 'self traversemode( "gravity" );' in piece
    watch = text[text.index("\ncodport_george_ground_watch()"):text.index("\ncodport_george_intro_clock()")]
    assert "is_true( self.is_traversing )" in watch and 'self traversemode( "gravity" );' in watch


def test_the_fake_rider_holds_its_gun_instead_of_trailing_it():
    # v162: "on the zip line the guns were traveling behind them" -- a gun model linked to a linked model.
    client = (
        "zipline_player_setup(localClientNum, set, newEnt)\r\n{\r\n"
        '\t\tfake_player.fake_weapon = spawn(localClientNum, self.origin, "script_model");\r\n'
        '\t\tfake_player.fake_weapon LinkTo(fake_player, "tag_weapon_right");\r\r\n'
        '\t\tother.fake_weapon LinkTo(fake_player, "tag_weapon_right");\r\n}\r\n'
    )
    result = apply_script_patches("zombie_coast", "clientscripts/mp/zombie_coast_flinger.csc", client)
    assert "the fake rider holds its gun, attached (x1)" in result.applied
    assert ('\t\tfake_player.fake_weapon LinkTo(fake_player, "tag_weapon_right");\n'
            '\t\tif ( self.weapon != "none" )\n\t\t{\n'
            '\t\t\tfake_player attach( getweaponmodel( self.weapon ), "tag_weapon_right" );\n'
            '\t\t\tfake_player useweaponhidetags( self.weapon );\n'
            '\t\t\tfake_player.fake_weapon hide();\n\t\t}\r\n') in result.text
    # Only a rider's own gun: another entity's link is left alone.
    assert result.text.count("attach(") == 1
    assert apply_script_patches("zombie_theater", "clientscripts/mp/x.csc", client).text == client


def test_a_spawned_use_trigger_is_usable_by_every_team():
    # Black Ops II's use list skips a trigger with no team (uselist_skip_team); a spawned one has none.
    script = (
        "place()\r\n{\r\n"
        '\tmachine_trigger = Spawn( "trigger_radius_use", origin + (0, 0, 30), 0, 20, 70 );\r\r\n'
        '\tlevel.trigs[i] = spawn("trigger_radius_use", o, 0, 40, 70);\r\n'
        '\tif ( x ) t = spawn( "trigger_radius_use", o, 0, 40, 70 );\r\n'
        '\tradius = spawn( "trigger_radius", o, 0, 40, 70 );\r\n}\r\n'
    )
    result = apply_script_patches("zombie_cosmodrome", "maps/mp/_zombiemode_perks.gsc", script)
    assert "spawned use triggers usable by every team (x2)" in result.applied
    text = result.text
    assert '0, 20, 70 );\n\tmachine_trigger triggerignoreteam();\r\n' in text
    assert "\tlevel.trigs[i] triggerignoreteam();\n" in text
    assert "radius triggerignoreteam" not in text and "t triggerignoreteam" not in text.replace("machine_t", "")


def test_mule_kick_is_bought_through_a_reachable_trigger_every_team_can_use():
    text = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc", SERVER).text
    place = text[text.index("\ncodport_place_mule_kick()"):]
    place = place[:place.index("\n}\n")]
    assert 'trig = spawn( "trigger_radius_use", origin + ( 0, 0, 30 ), 0, 40, 70 );\n\ttrig triggerignoreteam();' in place
    assert text.count(" triggerignoreteam();") >= 3  # Mule Kick and both zipline prompts


def test_each_sound_alias_is_also_its_own_add_sound_key():
    # The doors' script_sound now names the alias (zombies_entities.resolve_sound_keys); the map's own
    # play_sound_at_pos( self.script_sound ) still looks it up as a key, so the alias is one too.
    script = (
        "init_sounds()\n{\n"
        '\tmaps\\mp\\zombies\\_zm_utility::add_sound( "ship_door", "zmb_ship_door" );\n'
        '\tadd_sound("purchase", "zmb_cha_ching");\n}\n'
    )
    result = apply_script_patches("zombie_theater", "maps/mp/zombie_theater.gsc", script)
    assert "each sound alias is its own add_sound key (x2)" in result.applied
    text = result.text
    assert '\tmaps\\mp\\zombies\\_zm_utility::add_sound("ship_door", "zmb_ship_door");\n' in text
    assert '\tmaps\\mp\\zombies\\_zm_utility::add_sound("zmb_ship_door", "zmb_ship_door");\n' in text
    assert '\tadd_sound("zmb_cha_ching", "zmb_cha_ching");\n' in text
    assert apply_script_patches("zombie_theater", "maps/mp/zombie_theater.gsc", text).text == text


def test_deadshot_machine_takes_black_ops_ii_targetname():
    from codport.codir.entity import CodirEntity
    from codport.gsc.map_patches import apply_entity_patches

    machine = CodirEntity(classname="script_model", keys={"classname": "script_model", "targetname": "vending_deadshot"})
    trigger = CodirEntity(classname="trigger_use", keys={"classname": "trigger_use", "targetname": "zombie_vending",
                                                          "target": "vending_deadshot"})
    out, notes = apply_entity_patches("zombie_coast", [machine, trigger])
    assert machine.targetname == "vending_deadshot_model"
    assert trigger.target == "vending_deadshot" and trigger.targetname == "zombie_vending"
    assert any("perk machine" in n for n in notes)


def test_coast_water_kills_freeze_and_shatter():
    from codport.gsc.map_patches import COAST_WATER_FREEZE, apply_script_patches, patch_effects

    src = "init()\n{\n\tlevel thread check_water();\n\tlevel thread check_player_freeze();\n}\n"
    out = apply_script_patches("zombie_coast", "maps/mp/zombie_coast_water.gsc", src).text
    assert "\tcodport_water_freeze_init();\n\tlevel thread codport_water_players();\n\tlevel thread check_water();" in out
    assert "codport_on_spawn_water_splash()" in out and "codport_on_spawn_water_current()" in out
    assert "register_zombie_death_animscript_callback( ::codport_water_freeze_death )" in out
    assert "return false;" in COAST_WATER_FREEZE  # the stock death (points, powerups) still runs
    assert {"weapon/freeze_gun/fx_freezegun_shatter", "maps/zombie/fx_zombie_freeze_torso"} <= patch_effects("zombie_coast")


def test_sarah_gets_mistys_grunts():
    from codport.bo2 import character_exerts as c
    from codport.gsc.map_patches import apply_script_patches

    server = apply_script_patches("zombie_coast", "maps/mp/zombie_coast.gsc",
                                  "coast_custom_third_person_override(entity_num)\n{\n\tswitch ( entity_num )\n\t{\n\t}\n}\n").text
    assert "self thread codport_character_exerts();" in server
    assert 'level.exert_sounds[1]["hitmed"][0] = "vox_plr_2_exert_pain_medium_0";' in server
    assert "self.characterindex == 0" in server and "setexertvoice( 1 )" in server
    client = apply_script_patches("zombie_coast", "clientscripts/mp/zombie_coast.csc", "main()\n{\n}\n").text
    assert "level.setupcustomcharacterexerts = ::codport_client_character_exerts;" in client
    assert '"meleeswipesoundplayer"][5] = "vox_plr_2_exert_knife_swipe_5";' in client
    keep = c.alias_filter({2})
    assert keep("vox_plr_2_exert_pain_low_3") and not keep("vox_plr_3_exert_pain_low_3") and not keep("vox_plr_2_kill_crawl")
    assert c.donors("zombie_coast") == {"zm_buried": {2}} and c.donors("zm_other") == {}
