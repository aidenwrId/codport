"""
The start-of-game choice between the map's own weapons and Black Ops II's, and Double Tap 1.0 or 2.0.

Generated into the map's server script beside the second arsenal (`codport.bo2.alt_arsenal`):

* once the black screen has passed, the host picks with Use / Melee (20 seconds each, then the
  defaults: the map's own weapons, Double Tap 1.0); everyone is frozen and invulnerable meanwhile;
* the box: the map's box guns and the second arsenal's swap `is_in_box` (the map's wonder weapons
  stay in both);
* the walls: each map wall trigger whose gun has an equivalent sells it instead, at the map's own
  price, with its prompt and wall model redrawn (`weapon_spawn_think` reads the gun and its cost on
  every purchase);
* Double Tap: Black Ops II's `specialty_rof` is the faster fire *and*, in zombies, a second bullet
  per shot (the engine doubles `shotCount` for perk 52: bullet.cpp, cg_weapons.cpp). 1.0 is Black
  Ops' -- the faster fire only -- so bullet damage from a player with the perk is halved: two half
  bullets are the one bullet Black Ops fired. `level.callbackactordamage` is wrapped for it.
"""

from __future__ import annotations

from typing import Iterable

#: The map's own weapons kept in the box whichever arsenal is chosen.
WONDER_WEAPONS: frozenset[str] = frozenset({
    # The Ray Gun is not among them: each arsenal boxes its own (codport.bo2.alt_arsenal.SHARED_ITEMS).
    "tesla_gun_zm", "humangun_zm", "sniper_explosive_zm", "zombie_nesting_dolls",
    "crossbow_explosive_zm", "knife_ballistic_zm", "minigun_zm", "thundergun_zm", "freezegun_zm",
    "microwavegundw_zm", "zombie_black_hole_bomb", "zombie_quantum_bomb", "shrink_ray_zm",
})

MARKER = "codport_arsenal_choice"


def _array(name: str, values: Iterable[str]) -> list[str]:
    lines = [f"\tlevel.{name} = [];"]
    lines += [f'\tlevel.{name}[level.{name}.size] = "{v}";' for v in values]
    return lines


def choice_script(map_box: Iterable[str], alt_box: Iterable[str], walls: dict[str, str],
                  start_weapon: str | None = None, doubletap_icon: str | None = None,
                  doubletap2_machine: tuple[str, str] | None = None,
                  wall_shifts: dict[str, tuple[float, float, float]] | None = None) -> str:
    """The GSC functions, appended to the map's server script."""
    own = [w for w in map_box if w not in WONDER_WEAPONS]
    lines = [
        "",
        f"// {MARKER}: the start-of-game weapons and Double Tap choice (codport/gsc/arsenal_choice.py).",
        "codport_arsenal_setup()",
        "{",
    ]
    lines += _array("codport_arsenal_own", own)
    lines += _array("codport_arsenal_alt", alt_box)
    lines += _array("codport_wall_from", walls.keys())
    lines += _array("codport_wall_to", walls.values())
    # Each wall's model move for the second arsenal's gun (codport.bo2.alt_arsenal.wall_shifts), by index.
    lines += ["\tlevel.codport_wall_shift = [];"]
    for i, wall in enumerate(walls):
        shift = (wall_shifts or {}).get(wall)
        if shift:
            lines += [f"\tlevel.codport_wall_shift[{i}] = ( {shift[0]}, {shift[1]}, {shift[2]} );"]
    lines += [
        f'\tlevel.codport_alt_start_weapon = "{start_weapon}";' if start_weapon else "\tlevel.codport_alt_start_weapon = undefined;",
        f'\tlevel.codport_doubletap1_icon = "{doubletap_icon}";' if doubletap_icon else "\tlevel.codport_doubletap1_icon = undefined;",
        "\tif ( isdefined( level.codport_doubletap1_icon ) )",
        "\t\tprecacheshader( level.codport_doubletap1_icon );",
    ]
    if doubletap2_machine:
        lines += ["\tlevel.codport_doubletap2_models = [];"]
        lines += [f'\tlevel.codport_doubletap2_models[{i}] = "{m}";' for i, m in enumerate(doubletap2_machine)]
        lines += [f'\tprecachemodel( "{m}" );' for m in doubletap2_machine]
    lines += [
        "\tcodport_hide_bo2_chalk();",
        "\tlevel.codport_weapons_choice = 1;",
        "\tlevel.codport_doubletap_classic = 1;",
        "}",
    ]
    lines.append(r"""
codport_arsenal_choice()
{
	codport_arsenal_setup();
	// The lobby's options (codport/bo2/lobby_options.py: WEAPONS / DOUBLE TAP) are the
	// host's dvars. Read here, before anyone spawns, so the first weapon given is the chosen one.
	weapons = getdvarint( "codport_weapons" );
	doubletap = getdvarint( "codport_doubletap" );
	from_lobby = weapons >= 1 && weapons <= 2 && doubletap >= 1 && doubletap <= 2;
	if ( from_lobby )
	{
		level.codport_weapons_choice = weapons;
		level.codport_doubletap_classic = doubletap == 1;
		// The pistol by name at once: it needs no weapon table, and players spawn with it.
		if ( level.codport_weapons_choice == 2 )
			codport_set_start_weapon();
		codport_apply_doubletap();
		// The box and walls wait for the weapon table: at level start it is still empty, and
		// setting is_in_box on nothing left the box as it was (v88: "box doesn't show bo2 guns").
		codport_wait_weapon_table();
		codport_apply_box( level.codport_weapons_choice );
		if ( level.codport_weapons_choice == 2 )
			codport_apply_walls();
		flag_wait( "initial_blackscreen_passed" );
		// Again, over anything that registered late, and anyone who spawned before the swap.
		codport_apply_box( level.codport_weapons_choice );
		if ( level.codport_weapons_choice == 2 )
		{
			codport_apply_start_weapon();
			level thread codport_notify_bo2_guns();
		}
		return;
	}
	// The second arsenal is registered out of the box; nothing changes until the host picks.
	codport_apply_box( 1 );
	flag_wait( "initial_blackscreen_passed" );
	players = get_players();
	if ( players.size == 0 )
		return;
	host = players[0];
	for ( i = 0; i < players.size; i++ )
	{
		players[i] freezecontrols( 1 );
		players[i] enableinvulnerability();
		if ( players[i] != host )
			players[i] iprintlnbold( "The host is choosing the weapons and Double Tap" );
	}
	level.codport_weapons_choice = host codport_ask( "WEAPONS:  [Use] Black Ops 1 guns    [Melee] Black Ops 2 guns (+ Ray Gun Mark II)", 1 );
	level.codport_doubletap_classic = host codport_ask( "DOUBLE TAP:  [Use] 1.0 (Black Ops 1)    [Melee] 2.0 (Black Ops 2)", 1 );
	codport_apply_choice();
	if ( level.codport_weapons_choice == 2 )
	{
		codport_apply_walls();
		codport_apply_start_weapon();
		// The client's box spin draws from its own list (clientscripts _zm_weapons::
		// treasure_chest_chooserandomweapon); the map's client script swaps it on this notify.
		level thread codport_notify_bo2_guns();
	}
	players = get_players();
	for ( i = 0; i < players.size; i++ )
	{
		players[i] freezecontrols( 0 );
		if ( !is_true( players[i].codport_god ) )
			players[i] disableinvulnerability();
		guns = "Black Ops 1 guns";
		if ( level.codport_weapons_choice == 2 )
			guns = "Black Ops 2 guns";
		dt = "Double Tap 2.0";
		if ( level.codport_doubletap_classic )
			dt = "Double Tap 1.0";
		players[i] iprintlnbold( guns + ",  " + dt );
	}
}

// The box, the start / last-stand pistol and Double Tap for the choice made.
codport_apply_choice()
{
	codport_wait_weapon_table();
	codport_apply_box( level.codport_weapons_choice );
	if ( level.codport_weapons_choice == 2 )
		codport_apply_start_weapon();
	codport_apply_doubletap();
}

// Black Ops II's clientnotify is a client system state: of two sent in one frame only the last
// arrives, and the end of the black screen is busy (v87: "bo2 guns still don't show in cycle").
// Sent again, spaced; the client's swap does not mind hearing it twice.
codport_notify_bo2_guns()
{
	for ( i = 0; i < 3; i++ )
	{
		clientnotify( "codport_bo2_guns" );
		wait 0.5;
	}
}

// Returns 1 for Use, 0 / 2 for Melee (2 for the weapons question), the default after 20 seconds.
codport_ask( text, question_default )
{
	self endon( "disconnect" );
	hud = newclienthudelem( self );
	hud.alignx = "center";
	hud.aligny = "middle";
	hud.horzalign = "center";
	hud.vertalign = "middle";
	hud.y = -40;
	hud.fontscale = 1.6;
	hud.foreground = 1;
	hud.hidewheninmenu = 0;
	hud settext( text );
	while ( self usebuttonpressed() || self meleebuttonpressed() )
		wait 0.05;
	answer = undefined;
	until = gettime() + 20000;
	while ( !isdefined( answer ) && gettime() < until )
	{
		if ( self usebuttonpressed() )
			answer = 1;
		else if ( self meleebuttonpressed() )
			answer = 2;
		wait 0.05;
	}
	hud destroy();
	if ( !isdefined( answer ) )
		answer = 1;
	wait 0.3;
	if ( issubstr( text, "DOUBLE TAP" ) )
		return answer == 1;
	return answer;
}

codport_apply_box( choice )
{
	for ( i = 0; i < level.codport_arsenal_own.size; i++ )
	{
		w = level.codport_arsenal_own[i];
		if ( isdefined( level.zombie_weapons[w] ) )
			level.zombie_weapons[w].is_in_box = choice != 2;
	}
	for ( i = 0; i < level.codport_arsenal_alt.size; i++ )
	{
		w = level.codport_arsenal_alt[i];
		if ( isdefined( level.zombie_weapons[w] ) )
			level.zombie_weapons[w].is_in_box = choice == 2;
	}
}

codport_apply_walls()
{
	triggers = getentarray( "weapon_upgrade", "targetname" );
	for ( i = 0; i < triggers.size; i++ )
	{
		t = triggers[i];
		for ( j = 0; j < level.codport_wall_from.size; j++ )
		{
			if ( !isdefined( t.zombie_weapon_upgrade ) || t.zombie_weapon_upgrade != level.codport_wall_from[j] )
				continue;
			old = t.zombie_weapon_upgrade;
			to = level.codport_wall_to[j];
			if ( !isdefined( level.zombie_weapons[to] ) )
				break;
			// The map's own price.
			if ( isdefined( level.zombie_weapons[old] ) )
				level.zombie_weapons[to].cost = level.zombie_weapons[old].cost;
			t.zombie_weapon_upgrade = to;
			t sethintstring( maps\mp\zombies\_zm_weapons::get_weapon_hint( to ), maps\mp\zombies\_zm_weapons::get_weapon_cost( to ) );
			spot = t.origin;
			if ( isdefined( t.target ) )
			{
				model = getent( t.target, "targetname" );
				if ( isdefined( model ) )
				{
					spot = model.origin;
					model setmodel( getweaponmodel( to ) );
					model useweaponhidetags( to );
					// Its middle where the map's gun had its middle, over the chalk (the models are not
					// centred alike: v153, "all wallbuys messed up kinda in size").
					shift = level.codport_wall_shift[j];
					if ( isdefined( shift ) )
						model.origin = model.origin + anglestoforward( model.angles ) * shift[0] - anglestoright( model.angles ) * shift[1] + anglestoup( model.angles ) * shift[2];
				}
			}
			codport_hide_wall_chalk( spot );
			break;
		}
	}
}

// The wall's Black Ops chalk outline: the port moves each one out of the static world onto a
// `codport_wall_chalk` brushmodel (codport/bo2/native_world.py) so it can go with its gun.
codport_hide_wall_chalk( spot )
{
	best = codport_nearest_chalk( "codport_wall_chalk", spot );
	if ( isdefined( best ) )
		best hide();
	// Its twin on the same wall, drawing the Black Ops II gun (codport/bo2/wall_chalk.py).
	twin = codport_nearest_chalk( "codport_wall_chalk_bo2", spot );
	if ( isdefined( twin ) )
		twin show();
}

codport_nearest_chalk( name, spot )
{
	chalks = getentarray( name, "targetname" );
	best = undefined;
	best_d = 96 * 96;
	for ( i = 0; i < chalks.size; i++ )
	{
		d = distancesquared( chalks[i].origin, spot );
		if ( d < best_d )
		{
			best = chalks[i];
			best_d = d;
		}
	}
	return best;
}

// The Black Ops II guns' chalk stays out of sight until they are chosen.
codport_hide_bo2_chalk()
{
	chalks = getentarray( "codport_wall_chalk_bo2", "targetname" );
	for ( i = 0; i < chalks.size; i++ )
		chalks[i] hide();
}

// Black Ops II's M1911 in place of the map's: every player's, and whatever gives the start or
// last-stand pistol from now on.
// The start and last-stand pistol, by name.
codport_set_start_weapon()
{
	if ( !isdefined( level.codport_alt_start_weapon ) )
		return;
	// The map's own pistol, remembered on the first call: later calls catch late spawners.
	if ( !isdefined( level.codport_own_start_weapon ) )
		level.codport_own_start_weapon = level.start_weapon;
	level.start_weapon = level.codport_alt_start_weapon;
	level.laststandpistol = level.codport_alt_start_weapon;
	level.default_laststandpistol = level.codport_alt_start_weapon;
	// Downed alone, Black Ops II hands over level.default_solo_laststandpistol, the upgraded M1911 -- by name the
	// map's own Mustang & Sally: with the Black Ops II guns chosen, players went down holding Black Ops' pistols
	// (tester list). Black Ops II's own upgraded M1911 there instead, once the weapon table names it.
	w = level.codport_alt_start_weapon;
	if ( isdefined( level.zombie_weapons ) && isdefined( level.zombie_weapons[w] ) && isdefined( level.zombie_weapons[w].upgrade_name ) )
		level.default_solo_laststandpistol = level.zombie_weapons[w].upgrade_name;
}

// Until _zm_weapons has built level.zombie_weapons with the second arsenal in it.
codport_wait_weapon_table()
{
	probe = level.codport_arsenal_alt[0];
	for ( i = 0; i < 400; i++ )
	{
		if ( isdefined( level.zombie_weapons ) && isdefined( probe ) && isdefined( level.zombie_weapons[probe] ) )
			return;
		wait 0.05;
	}
}

codport_apply_start_weapon()
{
	if ( !isdefined( level.codport_alt_start_weapon ) )
		return;
	codport_set_start_weapon();
	old = level.codport_own_start_weapon;
	players = get_players();
	for ( i = 0; i < players.size; i++ )
	{
		p = players[i];
		if ( isdefined( old ) && old != level.codport_alt_start_weapon && p hasweapon( old ) )
		{
			p takeweapon( old );
			p giveweapon( level.codport_alt_start_weapon );
			p givestartammo( level.codport_alt_start_weapon );
			p switchtoweapon( level.codport_alt_start_weapon );
		}
	}
}

codport_apply_doubletap()
{
	if ( level.codport_doubletap_classic && isdefined( level.codport_doubletap1_icon ) )
		level thread codport_doubletap_icons();
	level thread codport_hud_icon_sets();
	codport_doubletap_machine();
	if ( !isdefined( level.codport_callbackactordamage ) )
	{
		level.codport_callbackactordamage = level.callbackactordamage;
		level.callbackactordamage = ::codport_actor_damage;
	}
}

// Double Tap 1.0 keeps the map's own machine, 2.0 gets Black Ops II's. _zm_perks reads
// level.machine_assets when the power turns the machine on, so both the assets and the placed
// machine change.
codport_doubletap_machine()
{
	if ( !isdefined( level.codport_doubletap2_models ) || !isdefined( level.machine_assets ) || !isdefined( level.machine_assets["doubletap"] ) )
		return;
	if ( !isdefined( level.codport_doubletap1_models ) )
	{
		level.codport_doubletap1_models = [];
		level.codport_doubletap1_models[0] = level.machine_assets["doubletap"].off_model;
		level.codport_doubletap1_models[1] = level.machine_assets["doubletap"].on_model;
	}
	models = level.codport_doubletap1_models;
	if ( !level.codport_doubletap_classic )
		models = level.codport_doubletap2_models;
	level.machine_assets["doubletap"].off_model = models[0];
	level.machine_assets["doubletap"].on_model = models[1];
	triggers = getentarray( "zombie_vending", "targetname" );
	for ( i = 0; i < triggers.size; i++ )
	{
		if ( !isdefined( triggers[i].script_noteworthy ) || triggers[i].script_noteworthy != "specialty_rof" || !isdefined( triggers[i].target ) )
			continue;
		machines = getentarray( triggers[i].target, "targetname" );
		for ( j = 0; j < machines.size; j++ )
		{
			if ( machines[j].model == level.codport_doubletap1_models[1] || machines[j].model == level.codport_doubletap2_models[1] )
				machines[j] setmodel( models[1] );
			else if ( machines[j].model == level.codport_doubletap1_models[0] || machines[j].model == level.codport_doubletap2_models[0] )
				machines[j] setmodel( models[0] );
		}
	}
}

// Double Tap 1.0 shows Black Ops' icon: Black Ops II's perk row draws Double Tap from the
// perk_double_tap client field, so it is turned off and the Tombstone slot, drawn with Black Ops' icon, on.
codport_doubletap_icons()
{
	for ( ;; )
	{
		players = get_players();
		for ( i = 0; i < players.size; i++ )
			players[i] codport_doubletap_icon_update();
		wait 0.1;
	}
}

// The perk and power-up icon set each HUD draws (codport/bo2/hud_icons.py): Black Ops II's own for its
// guns with Double Tap 2.0, Black Ops' for its guns with 1.0, the mixed set otherwise. v133 fixed one set
// for every game when the map was built. Set every pass for players who join late (an unchanged value
// sends nothing).
codport_hud_icon_sets()
{
	level notify( "codport_hud_icon_sets" );
	level endon( "codport_hud_icon_sets" );
	set = 2;
	if ( level.codport_weapons_choice == 2 && !level.codport_doubletap_classic )
		set = 1;
	else if ( level.codport_weapons_choice == 1 && level.codport_doubletap_classic )
		set = 3;
	for ( ;; )
	{
		players = get_players();
		for ( i = 0; i < players.size; i++ )
		{
			if ( !isdefined( players[i].codport_hud_icons_sent ) )
			{
				players[i].codport_hud_icons_sent = 1;
				players[i] thread codport_hud_icon_resend( set );
			}
			else if ( !is_true( players[i].codport_hud_icons_resending ) )
				players[i] setclientfieldtoplayer( "codport_hud_icons", set );
		}
		wait 0.5;
	}
}

// A field only reaches the HUD when it changes: one set before the player's HUD was made would never
// arrive. Stepped through 0 a few times early on, while the perk row is still empty.
codport_hud_icon_resend( set )
{
	self endon( "disconnect" );
	self.codport_hud_icons_resending = 1;
	// After a map restart the HUD came back later than the four nudges reached, and drew Black Ops II's set
	// with Black Ops' weapons chosen (v175 testers): nudged for ~40 s, and again after every spawn.
	for ( i = 0; i < 12; i++ )
	{
		self setclientfieldtoplayer( "codport_hud_icons", 0 );
		wait 0.25;
		self setclientfieldtoplayer( "codport_hud_icons", set );
		wait 3;
	}
	self.codport_hud_icons_resending = 0;
	self thread codport_hud_icon_on_spawn( set );
}

codport_hud_icon_on_spawn( set )
{
	self endon( "disconnect" );
	self notify( "codport_hud_icon_on_spawn" );
	self endon( "codport_hud_icon_on_spawn" );
	for ( ;; )
	{
		self waittill( "spawned_player" );
		wait 1;
		self setclientfieldtoplayer( "codport_hud_icons", 0 );
		wait 0.25;
		self setclientfieldtoplayer( "codport_hud_icons", set );
	}
}

codport_doubletap_icon_update()
{
	// Double Tap 1.0 is drawn in the perk row's own Tombstone slot, which carries Black Ops' icon
	// (codport/bo2/alt_arsenal.py): it sits in the row and hides with it, as Black Ops II's own do.
	// v88-v91 drew a hud element instead, which stayed over the scoreboard.
	// Set every pass: the perk scripts set perk_double_tap again whenever they touch the perk (a field
	// set to the value it has sends nothing).
	has = self hasperk( "specialty_rof" );
	self setclientfieldtoplayer( "perk_double_tap", 0 );
	if ( has )
		self setclientfieldtoplayer( "perk_tombstone", 1 );
	else
		self setclientfieldtoplayer( "perk_tombstone", 0 );
}

codport_actor_damage( inflictor, attacker, damage, flags, meansofdeath, weapon, vpoint, vdir, shitloc, psoffsettime, boneindex )
{
	// Double Tap 1.0: Black Ops II fires two bullets per shot with the perk; half damage each is the
	// one bullet Black Ops' Double Tap fired.
	if ( is_true( level.codport_doubletap_classic ) && isdefined( attacker ) && isplayer( attacker ) && attacker hasperk( "specialty_rof" ) )
	{
		if ( isdefined( meansofdeath ) && ( meansofdeath == "MOD_RIFLE_BULLET" || meansofdeath == "MOD_PISTOL_BULLET" ) )
		{
			damage = int( damage * 0.5 + 0.5 );
			if ( damage < 1 )
				damage = 1;
		}
	}
	self [[ level.codport_callbackactordamage ]]( inflictor, attacker, damage, flags, meansofdeath, weapon, vpoint, vdir, shitloc, psoffsettime, boneindex );
}
""")
    return "\n".join(lines) + "\n"


def client_choice_script(alt_box: Iterable[str], map_box: Iterable[str]) -> str:
    """The client half: the box spin's list swapped to Black Ops II's box (and the wonder weapons)."""
    names = list(alt_box) + [w for w in map_box if w in WONDER_WEAPONS]
    lines = ["", f"// {MARKER}: Double Tap 1.0's perk row slot; the row reads the field itself.",
             "codport_perk_slot_field( localclientnum, oldval, newval, bnewent, binitialsnap, fieldname, bwastimejump )",
             "{", "}",
             "", f"// {MARKER}: the HUD's icon set field, handed to the HUD once every field is registered,",
             "// as _zm_perks.csc's perk_init_code_callbacks does for the perks.",
             "codport_hud_icon_callbacks()", "{", "\twait 0.1;",
             '\tsetupclientfieldcodecallbacks( "toplayer", 1, "codport_hud_icons" );', "}",
             "", f"// {MARKER}: the box spin's list for the Black Ops II guns (codport/gsc/arsenal_choice.py).",
             "codport_client_box_choice()", "{",
             "\t// The host's own lobby option is read directly (solo and the host need no message); other",
             "\t// players wait for the server's notify. It waits out the map's own include_weapon calls,",
             "\t// which would add Black Ops' guns back after the reset below.",
             "\twait 1;",
             '\tif ( getdvarint( "codport_weapons" ) != 2 )',
             '\t\tlevel waittill( "codport_bo2_guns" );',
             "\tlist = [];"]
    lines += [f'\tlist[list.size] = "{w}";' for w in names]
    # The spin is the engine's: include_weapon (_zm_weapons.csc) hands each box gun to it with
    # addzombieboxweapon; _display_box_weapons is only the script's copy. Setting that alone left the
    # box spinning Black Ops' guns while it gave Black Ops II's (v91).
    lines += ["\tresetzombieboxweapons();",
              "\tfor ( i = 0; i < list.size; i++ )",
              "\t\taddzombieboxweapon( list[i], getweaponmodel( list[i] ), "
              "clientscripts\\mp\\zombies\\_zm_weapons::weapon_is_dual_wield( list[i] ) );",
              "\tlevel._resetzombieboxweapons = 1;",
              "\tlevel._display_box_weapons = list;", "}", ""]
    return "\n".join(lines)
