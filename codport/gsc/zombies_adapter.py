"""
What a Black Ops zombies map script must add to run under Black Ops II's zombie mode.

Translation keeps a map's own logic. It cannot supply what Black Ops II expects every
zombies *map* to provide and Black Ops provided globally, or not at all. Each gap below was
measured on zombie_coast, in game or in Black Ops II's own scripts, before it was fixed:

* **No gamemode.** The engine binds `gamemode_callback_setup` from the map script by name.
  Without it `_zm_gametype::rungametypemain()` returns on its first line and the round logic
  never starts: a walkable map with no rounds, no zombies and nothing to buy. The key is
  the `ui_gametype` value, and Plutonium launches a usermap as `zclassic`, so both survival
  modes are registered, plus whatever the dvar says. `level.default_game_mode` and
  `level.default_start_location` are what the runner falls back to on a `devmap` load.
* **No common effects.** Every stock map's `main()` runs `_zm::init_fx()` and
  `zm_death::precache_gib_fx()` right after its own effects. Black Ops has neither; without
  them the first gibbed zombie plays an effect that was never loaded and the game faults.
* **No weapon table.** `_zm_weapons::init_weapons()` calls `level._zombie_custom_add_weapons`
  and does nothing else, and every cost, hint and upgrade pairing is read back from what that
  hook registers. The table is stock zm_nuked's own rows for the weapons this zone carries;
  the map's own hook still runs afterwards, so its values win where both register a weapon.
  The map's registrations of weapons the zone does not carry are removed: the box would roll
  them and fail to give them.
* **No starting loadout.** `giveloadoutlevelspecific()` gives what `level.givecustomloadout`
  gives. zm_nuked's hook is the knife and `give_start_weapon( 1 )`.
* **Water risers.** The water rise plays `fx_zombie_body_wtr_falling`, which no Black Ops II
  zone a usermap loads contains; playing a missing effect is a fault. `_no_water_risers` is
  what zm_nuked sets, and client and server must agree, because each registers the
  `zombie_riser_fx_water` client field only when it is unset.
* **No player body.** Without view hands the engine never builds the first-person view
  object and drawing the held weapon faults. Stock zm_nuked's CIA character is used, from
  the weapon donor, until the source map's own characters are ported.

The box's spin is drawn on the client from the list the client script includes with
`display_in_box`, so the client's `include_weapons()` is rewritten to mirror the server's
box exactly.

**Client fields must match.** Server and client each register their client fields at init, and
a client whose set differs from the server's is dropped on connect (`EXE_CLIENT_FIELD_MISMATCH`;
the engine prints both sets and the difference). The stock scripts decide what to register from
map settings each side reads in its own VM (`CLIENTFIELD_FLAGS`, `CLIENTFIELD_INCLUDES`, read off
patch_zm's `_zm*` scripts, client and server halves). zombie_coast v45 was dropped on
`powerup_bon_fire` and `powerup_instant_kill_ug`: the client's `_zm_powerups::add_zombie_powerup`
registers every powerup when `level.zombie_include_powerups` is unset, and Black Ops' client
script never included any, while the server included nine. So the client now includes exactly
the server's powerups, and `clientfield_gate_mismatches` compares every gate in the two finished
scripts.

Every edit is anchored on a statement the translator is known to emit. An anchor that is not
found is reported, never guessed at.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from codport.bo2.zombies_weapons import STOCK_OUT_OF_BOX, STOCK_REGISTRATIONS, WeaponRegistration

#: The Black Ops II survival modes a usermap can launch as.
SURVIVAL_MODES: tuple[str, ...] = ("zclassic", "zstandard")

#: Stock zm_nuked's CIA character: body, then first-person arms.
DEFAULT_CHARACTER: tuple[str, str] = ("c_zom_player_cia_fb", "c_zom_suit_viewhands")

MARKER = "codport_zombies_adapter"

#: Map settings the stock scripts read, on each side, before registering client fields
#: (patch_zm: `_zm` init/init_client_flags, `_zm_perks::perks_register_clientfield`, `_zm_equipment`,
#: `_zm_gump`, `_zm_weapons`, `_zm_powerups`). Each side must set them the same way.
CLIENTFIELD_FLAGS: tuple[str, ...] = (
    "_no_navcards", "_foliage_risers", "_no_water_risers", "risers_use_low_gravity_fx",
    "disable_deadshot_clientfield", "_no_equipment_activated_clientfield", "disable_blackscreen_clientfield",
    "uses_gumps", "_wallbuy_override_num_bits", "using_zombie_powerups",
    "zombiemode_using_additionalprimaryweapon_perk", "zombiemode_using_chugabud_perk",
    "zombiemode_using_deadshot_perk", "zombiemode_using_doubletap_perk", "zombiemode_using_juggernaut_perk",
    "zombiemode_using_marathon_perk", "zombiemode_using_revive_perk", "zombiemode_using_sleightofhand_perk",
    "zombiemode_using_perk_intro_fx",
)

#: Include calls both sides have (`_zm_utility`), whose lists gate client fields.
CLIENTFIELD_INCLUDES: tuple[str, ...] = ("include_powerup", "include_buildable")

_INCLUDE = re.compile(r'^\s*include_weapon\(\s*"([^"]+)"\s*(?:,\s*([^,)\s]+))?[^;]*\);', re.M)
_ADD_WEAPON = re.compile(
    r'^(?P<indent>[ \t]*)(?:maps\\mp\\zombies\\_zm_weapons::)?add_zombie_weapon\(\s*"(?P<name>[^"]+)"[^;]*\);[ \t]*$',
    re.M,
)


def location_name(map_name: str) -> str:
    """The location key a map registers under: `zombie_coast` -> `coast`."""
    name = map_name.lower()
    for prefix in ("zombie_", "zm_"):
        if name.startswith(prefix) and len(name) > len(prefix):
            return name[len(prefix):]
    return name


def map_includes(text: str) -> dict[str, bool]:
    """Weapon -> in the box, for every `include_weapon` call in a script."""
    out: dict[str, bool] = {}
    for match in _INCLUDE.finditer(text):
        flag = match.group(2)
        out[match.group(1)] = flag is None or flag.strip().lower() in ("true", "1")
    return out


@dataclass
class WeaponTable:
    """What the map registers, and what goes in the box."""

    registrations: list[WeaponRegistration] = field(default_factory=list)
    includes: list[tuple[str, bool]] = field(default_factory=list)
    """Includes the adapter adds for registered weapons the map did not include."""
    box: list[str] = field(default_factory=list)
    """Every weapon the box can give, in registration order."""
    out_of_box: list[str] = field(default_factory=list)


def weapon_table(zone_weapons: Iterable[str], included: dict[str, bool],
                 extra_registered: Iterable[str] = (), source_rows: Any = None) -> WeaponTable:
    """
    The stock rows this zone can serve, with the map's own box choices where it made them.

    `extra_registered` are weapons the map's own hook still registers after the stock rows.

    `source_rows` are the source game's own `add_zombie_weapon` rows (a Black Ops map's weapons are
    its own, codport.convert.t5_weapons): then the map's includes are registered from them -- Black
    Ops' costs, hint strings and voice-over keys -- and a stock row only for an included weapon they
    lack. Stock weapons the map never included are left out, so the box gives the map's arsenal.
    """
    have = set(zone_weapons)
    table = WeaponTable()
    registered: list[str] = []
    if source_rows:
        for name in included:
            row = source_rows.get(name)
            if row is None or name not in have:
                continue
            upgrade = row.upgrade if row.upgrade and row.upgrade in have else None
            table.registrations.append(WeaponRegistration(
                row.name, upgrade, row.hint, row.cost, row.vox, row.vox_response, row.ammo_cost))
            registered.append(name)
    for row in STOCK_REGISTRATIONS:
        if row.name not in have or (row.upgrade and row.upgrade not in have):
            continue
        if source_rows and (row.name in registered or row.name not in included):
            continue
        table.registrations.append(row)
        registered.append(row.name)
        if row.name not in included:
            table.includes.append((row.name, row.name not in STOCK_OUT_OF_BOX))
    for name in extra_registered:
        if name in have and name not in registered:
            registered.append(name)
    in_box = dict(included)
    in_box.update(dict(table.includes))
    for name in registered:
        (table.box if in_box.get(name, True) else table.out_of_box).append(name)
    return table


@dataclass
class ZombiesFacts:
    map_name: str
    zone_weapons: frozenset[str]
    character: tuple[str, str] | None = DEFAULT_CHARACTER
    perks: Any = None
    """A `codport.bo2.zombies_perks.PerkPlan`, or None to leave perks as translated."""
    perk_collision_model: str | None = None
    perk_own_collision: tuple[str, ...] = ()
    """The stock model spawned at each machine to make it solid, when a runtime zone has it."""
    source_registrations: Any = None
    """The source game's own `add_zombie_weapon` rows, when its weapons are carried (weapon -> row)."""
    weapon_init_scripts: tuple[str, ...] = ()
    """Carried weapon behaviour scripts Black Ops' own `_zombiemode::main()` started (`_zombiemode_weap_crossbow`)."""
    alt_arsenal: Any = None
    """A `codport.bo2.alt_arsenal.AltArsenal`: Black Ops II's guns, picked at the start of a game."""
    player_vox: tuple = ()
    """(category, type, alias suffix): the map's own player lines (`codport.gsc.player_vox`)."""

    @property
    def location(self) -> str:
        return location_name(self.map_name)


@dataclass
class AdapterResult:
    text: str
    applied: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    """Edits whose anchor was not found."""
    removed_registrations: list[str] = field(default_factory=list)
    table: WeaponTable | None = None
    powerups: list[str] = field(default_factory=list)
    """The powerups the server script includes, which the client must include too."""


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _function_span(text: str, name: str) -> tuple[int, int] | None:
    """(start of the opening brace, index after the closing brace) of a top-level function."""
    match = re.search(rf"^{re.escape(name)}\s*\([^)]*\)\s*\n?\{{", text, re.M)
    if match is None:
        return None
    start = match.end() - 1
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return start, i + 1
    return None


def _statement(body: str, pattern: str) -> re.Match[str] | None:
    return re.search(rf"^([ \t]*){pattern}[ \t]*;[ \t]*$", body, re.M)


def _included(text: str, function: str) -> list[str]:
    """First literal argument of every `function( "name" )` call, qualified or not, in order."""
    pattern = rf'(?:[\w\\]+::)?\b{re.escape(function)}\(\s*"([^"]+)"'
    seen: list[str] = []
    for line in text.splitlines():
        if line.lstrip().startswith("//"):
            continue
        for name in re.findall(pattern, line):
            if name not in seen:
                seen.append(name)
    return seen


def clientfield_gates(text: str) -> dict[str, str]:
    """What a finished map script sets that decides which client fields its side registers."""
    gates: dict[str, str] = {}
    for flag in CLIENTFIELD_FLAGS:
        values = re.findall(rf"^[ \t]*level\.{re.escape(flag)}\s*=\s*([^;]+);", text, re.M)
        if values:
            value = values[-1].strip().lower()
            gates[flag] = {"true": "1", "false": "0"}.get(value, value)
    for function in CLIENTFIELD_INCLUDES:
        names = _included(text, function)
        if names:
            gates[function] = ", ".join(sorted(names))
    return gates


def clientfield_gate_mismatches(server_text: str, client_text: str) -> list[str]:
    """Every gate the two scripts set differently, described; empty when they agree."""
    server, client = clientfield_gates(server_text), clientfield_gates(client_text)
    out = []
    for gate in sorted(set(server) | set(client)):
        if server.get(gate) != client.get(gate):
            out.append(f"{gate}: server {server.get(gate, '(unset)')}, client {client.get(gate, '(unset)')}")
    return out


def _insert_after_includes(text: str, block: str) -> str:
    includes = list(re.finditer(r"^#include[^\n]*\n", text, re.M))
    at = includes[-1].end() if includes else 0
    return text[:at] + "\n" + block.strip("\n") + "\n" + text[at:]


# ---------------------------------------------------------------------------
# server
# ---------------------------------------------------------------------------


#: Carried weapon scripts whose damage Black Ops' own `_zombiemode_spawner::zombie_damage()` handed
#: over by name (`if ( self is_tesla_damage( mod ) ) { self tesla_damage_init( ... ); return; }`).
#: Black Ops II's `_zm_spawner` has no Wunderwaffe, so without this a bolt only did its weapon file's
#: own damage and never arced; its hook for the same thing is `register_zombie_damage_callback`,
#: called with (mod, hit_location, hit_origin, player, amount), true when handled (t6
#: `check_zombie_damage_callbacks`). script -> (the check, the handler).
SPAWNER_DAMAGE_HOOKS: dict[str, tuple[str, str]] = {
    "_zombiemode_weap_tesla": ("is_tesla_damage", "tesla_damage_init"),
}


#: Black Ops' announcer on Black Ops II's. Black Ops II's `_zm_audio_announcer` plays
#: `game["zmbdialog"]["prefix"] + "_" + game["zmbdialog"][<event>]`, adding a variant only when `<alias>_0`
#: exists, and the donor's banks carry its own lines (`vox_zmba_*`: Nuketown's Richtofen; zombie_coast v160
#: "Announcer is Richtofen"). Black Ops played `_zombiemode_audio`'s devil_vox, `zmb_vox_ann_<line>`, which
#: the map's banks carry: each of Black Ops II's events is pointed at its line, where the map has it.
#: Black Ops II sets its table up in `_zm::init()` (`_zm_audio::init`), so this runs right after.
#: No `soundexists` guard: it is false for a streamed alias, so the guarded switch never happened and
#: Black Ops II's donor announcer (Richtofen, vox_zmba_*) kept talking on zombie_coast v163.
BO1_ANNOUNCER = f"""
// {MARKER}: Black Ops' announcer (_zombiemode_audio's devil_vox lines) on Black Ops II's.
codport_bo1_announcer()
{{
	if ( !isdefined( game["zmbdialog"] ) )
		return;
	lines = [];
	lines["carpenter"] = "carpenter";
	lines["insta_kill"] = "instakill";
	lines["double_points"] = "doublepoints";
	lines["nuke"] = "nuke";
	lines["full_ammo"] = "maxammo";
	lines["fire_sale"] = "firesale";
	lines["minigun"] = "death_machine";
	lines["bonfire_sale"] = "bonfiresale";
	lines["tesla"] = "tesla";
	lines["random_weapon"] = "random_weapon";
	lines["bonus_points_player"] = "points_positive";
	lines["bonus_points_team"] = "points_positive";
	lines["lose_points_team"] = "points_negative";
	lines["lose_perk"] = "powerup_negative";
	lines["empty_clip"] = "powerup_negative";
	lines["boxmove"] = "magicbox";
	lines["dogstart"] = "dogstart";
	game["zmbdialog"]["prefix"] = "zmb_vox_ann";
	keys = getarraykeys( lines );
	for ( i = 0; i < keys.size; i++ )
		game["zmbdialog"][keys[i]] = lines[keys[i]];
}}
"""


#: Mule Kick, which Black Ops' update added to every map, came on with the map's power (`flag_wait(
#: "power_on" )`, at once on Nacht der Untoten and Shi No Numa) three seconds after the switch -- its
#: `waittill( "additionalprimaryweapon_on" )` is commented out in `_zombiemode_perks`. Black Ops II's
#: `turn_additionalprimaryweapon_on` still waits for that notify, which no Black Ops map sends: the machine
#: stayed off and could not be bought (zombie_coast v160).
BO1_MULE_KICK_POWER = f"""
// {MARKER}: Mule Kick on the map's power, as Black Ops' turn_additionalprimaryweapon_on.
codport_bo1_mule_kick_power()
{{
	if ( level.script != "zombie_cod5_prototype" && level.script != "zombie_cod5_sumpf" )
		flag_wait( "power_on" );
	wait 3;
	level notify( "additionalprimaryweapon_on" );
}}
"""


#: The revive icon over a downed player. Black Ops II's engine draws `waypoint_revive` (cg media, or
#: `waypoint_revive_zm` after `useAlternateReviveIcon`) over a teammate in last stand, but it did not on a port
#: (zombie_coast v174 co-op: no icon over the downed bot, "Hold F to revive" only). The icon is drawn from script
#: instead: a team waypoint on the downed player while they are down, Black Ops' own `waypoint_revive` art, which
#: Black Ops II's `_zm::init` precaches.
BO1_REVIVE_ICON = f"""
// {MARKER}: the revive icon over a downed player.
codport_revive_icons()
{{
	for ( ;; )
	{{
		level waittill( "connected", player );
		player thread codport_on_spawn_revive_icon();
	}}
}}

codport_on_spawn_revive_icon()
{{
	self endon( "disconnect" );
	self notify( "codport_revive_icon" );
	self endon( "codport_revive_icon" );
	for ( ;; )
	{{
		self waittill( "player_downed" );
		icon = newteamhudelem( self.team );
		icon.alpha = 1;
		icon.z = 30;
		icon setshader( "waypoint_revive", 8, 8 );
		icon setwaypoint( 1 );
		icon settargetent( self );
		self thread codport_revive_icon_clear( icon );
		self waittill_any( "player_revived", "bled_out", "death", "spawned_spectator" );
		if ( isdefined( icon ) )
			icon destroy();
	}}
}}

codport_revive_icon_clear( icon )
{{
	icon endon( "death" );
	self waittill( "disconnect" );
	if ( isdefined( icon ) )
		icon destroy();
}}
"""


#: The players' footsteps, from script. Black Ops II plays a player's steps from the notetracks of their body's
#: animations (CG_ProcessFootstepNote) when the player's footstep flag is set; on a port, with the flag set
#: (useplayerfootsteptable), the footstep tables, the aliases and their loaded audio all in place, no step ever
#: played, and the game reported nothing (zombie_coast v176: "footsteps are still non existent on everything").
#: So each stride plays the step itself: the surface under the player by a trace, Black Ops II's own
#: `fly_step_<walk|run|sprint>_plr_<surface>` to the player and `fly_step_<run|sprint>_npc_<surface>` to the
#: others, `default` where a surface has none.
AI_STUCK_WATCH = f"""
// {MARKER}: zombies and George put back on their path when they stand still where they should walk.
// Black Ops' actors kept to its path network; Black Ops II's leave it (George chases directly, both are
// shoved and carried by animations) and some stood still on open ground for good ("george still gets
// stuck", "zombies run on the spot", v175-v187). Four seconds without moving 16 units, away from every
// player and outside anything that holds them on purpose, and each is moved to the nearby path node
// closest to its enemy -- only one that is closer than where it stands. Every move is logged
// ("codport stuck: ..." in console_zm.log) so the places can be fixed for good.
codport_ai_stuck_watch()
{{
	self notify( "codport_ai_stuck_watch" );
	self endon( "codport_ai_stuck_watch" );
	self endon( "death" );
	while ( !is_true( self.is_director ) && !is_true( self.completed_emerging_into_playable_area ) )
		wait 0.5;
	// Where a zombie came in outside every opened zone, logged for the tester list's "zombies spawn in unopened
	// areas of the map" (console_zm.log), so the spawn points can be named and fixed.
	if ( !is_true( self.is_director ) && IsDefined( level.zones )
		&& !maps\\mp\\zombies\\_zm_utility::check_point_in_enabled_zone( self.origin ) )
		println( "codport spawn: zombie entered at " + self.origin + " outside every opened zone" );
	last = self.origin;
	still = 0;
	traversing = 0;
	for ( ;; )
	{{
		wait 1;
		// A traversal takes one to three seconds; one past ten has hung in its animation (George on the
		// jump down to the second ship), and only moving him ends it.
		if ( is_true( self.is_traversing ) )
			traversing++;
		else
			traversing = 0;
		if ( traversing > 10 )
		{{
			traversing = 0;
			codport_ai_log( "codport stuck: traversal hung at " + self.origin );
			self codport_ai_unstick();
			last = self.origin;
			continue;
		}}
		if ( !IsAlive( self ) || self codport_ai_held() )
		{{
			still = 0;
			last = self.origin;
			continue;
		}}
		if ( DistanceSquared( self.origin, last ) > 256 )
		{{
			still = 0;
			last = self.origin;
			continue;
		}}
		still++;
		if ( still < 4 )
			continue;
		still = 0;
		self codport_ai_unstick();
		last = self.origin;
	}}
}}

// To console_zm.log (println, as the client's "codport fog" lines reach it; IPrintLn only reaches the screen)
// and to the screen.
codport_ai_log( text )
{{
	println( text );
	IPrintLn( text );
}}

// Black Ops' 72-unit height until he has walked 96 units on with headroom above him, then his own 96 again.
codport_george_short_until_clear( from )
{{
	self endon( "death" );
	self.codport_short = 1;
	self setphysparams( 15, 0, 72 );
	for ( ;; )
	{{
		wait 0.5;
		if ( DistanceSquared( self.origin, from ) > 96 * 96
			&& BulletTracePassed( self.origin + ( 0, 0, 70 ), self.origin + ( 0, 0, 100 ), 0, self ) )
			break;
	}}
	self setphysparams( 15, 0, 96 );
	self.codport_short = undefined;
}}

codport_ai_enemy()
{{
	if ( IsDefined( self.favoriteenemy ) && IsAlive( self.favoriteenemy ) )
		return self.favoriteenemy;
	if ( IsDefined( self.enemy ) && IsAlive( self.enemy ) )
		return self.enemy;
	return undefined;
}}

// Standing still on purpose: traversing, attacking a player, between rounds with no one to chase,
// George in a set piece, the sea, rising or leaving, or everyone waiting out a solo Quick Revive at the exit
// points Black Ops II sends them to (_zm::default_find_exit_point). Moved "closer to their enemy" there, the
// watchdog walked them back at the downed player (tester list: "zombies and George continue targeting downed
// solo players").
codport_ai_held()
{{
	if ( is_true( self.is_traversing ) || is_true( self.codport_in_setpiece ) || is_true( self.codport_in_water )
		|| is_true( self.codport_rising ) || is_true( self.codport_leaving ) || is_true( self.codport_submerging )
		|| flag( "wait_and_revive" ) )
		return true;
	enemy = self codport_ai_enemy();
	if ( !IsDefined( enemy ) )
		return true;
	return Distance2DSquared( self.origin, enemy.origin ) < 96 * 96;
}}

codport_ai_unstick()
{{
	enemy = self codport_ai_enemy();
	who = "zombie";
	if ( is_true( self.is_director ) )
		who = "george";
	here = self.origin;
	if ( !IsDefined( enemy ) )
		return;
	// George first gets Black Ops' height back. He stands 96 units tall for head shots (v170), Black Ops left him
	// at a zombie's 72, and the extra 24 caught low ceilings and beams in the generator room and on the lower
	// ship, where nothing else held him (v190 log). Shrunk, he walks out on his own.
	if ( is_true( self.is_director ) && !is_true( self.codport_short ) )
	{{
		codport_ai_log( "codport stuck: george at " + here + ", lowered to 72" );
		self thread codport_george_short_until_clear( here );
		return;
	}}
	nodes = GetNodesInRadiusSorted( here, 192, 24, 96 );
	best = undefined;
	best_d = DistanceSquared( here, enemy.origin );
	for ( i = 0; i < nodes.size && i < 12; i++ )
	{{
		d = DistanceSquared( nodes[i].origin, enemy.origin );
		if ( d < best_d )
		{{
			best = nodes[i];
			best_d = d;
		}}
	}}
	if ( !IsDefined( best ) )
	{{
		codport_ai_log( "codport stuck: " + who + " at " + here + ", no node closer to " + enemy.origin );
		return;
	}}
	codport_ai_log( "codport stuck: " + who + " at " + here + " -> " + best.origin );
	self.codport_guard_resync = 1;
	self forceteleport( best.origin, self.angles );
}}
"""

BO1_FOOTSTEPS = f"""
// {MARKER}: the players' footsteps, from script.
codport_scripted_footsteps()
{{
	for ( ;; )
	{{
		level waittill( "connected", player );
		player thread codport_on_spawn_scripted_footsteps();
	}}
}}

codport_on_spawn_scripted_footsteps()
{{
	self endon( "disconnect" );
	self notify( "codport_scripted_footsteps" );
	self endon( "codport_scripted_footsteps" );
	travelled = 0;
	last = self.origin;
	for ( ;; )
	{{
		wait 0.05;
		here = self.origin;
		moved = Distance2D( here, last );
		last = here;
		if ( !IsAlive( self ) || self.sessionstate != "playing" || !self IsOnGround() || self IsOnLadder()
			|| self IsMantling() || self GetStance() == "prone" || moved > 64 )
		{{
			travelled = 0;
			continue;
		}}
		travelled += moved;
		move = "run";
		stride = 70;
		if ( self IsSprinting() )
		{{
			move = "sprint";
			stride = 90;
		}}
		else if ( self GetStance() == "crouch" || moved < 6 )
		{{
			move = "walk";
			stride = 56;
		}}
		if ( travelled < stride )
			continue;
		travelled = 0;
		self codport_play_footstep( move );
	}}
}}

codport_play_footstep( move )
{{
	trace = BulletTrace( self.origin + ( 0, 0, 8 ), self.origin - ( 0, 0, 24 ), 0, self );
	surface = "default";
	if ( IsDefined( trace["surfacetype"] ) && trace["surfacetype"] != "none" )
		surface = trace["surfacetype"];
	own = "fly_step_" + move + "_plr_" + surface;
	if ( !SoundExists( own ) )
		own = "fly_step_" + move + "_plr_default";
	self PlaySoundToPlayer( own, self );
	others_move = "run";
	if ( move == "sprint" )
		others_move = "sprint";
	heard = "fly_step_" + others_move + "_npc_" + surface;
	if ( !SoundExists( heard ) )
		heard = "fly_step_" + others_move + "_npc_default";
	players = GetPlayers();
	for ( i = 0; i < players.size; i++ )
	{{
		if ( players[i] != self )
			self PlaySoundToPlayer( heard, players[i] );
	}}
}}
"""


def _damage_hook(script: str) -> str:
    check, handler = SPAWNER_DAMAGE_HOOKS[script]
    return (
        f"\ncodport_{script}_damage( mod, hit_location, hit_origin, player, amount )\n{{\n"
        f"\t// {MARKER}: Black Ops' _zombiemode_spawner::zombie_damage() for {script}.\n"
        f"\tif ( !isdefined( player ) || !self maps\\mp\\{script}::{check}( mod ) )\n"
        "\t\treturn false;\n"
        f"\tself maps\\mp\\{script}::{handler}( hit_location, hit_origin, player );\n"
        "\treturn true;\n}\n"
    )


def _server_functions(facts: ZombiesFacts, table: WeaponTable, has_gamemode: bool) -> str:
    loc = facts.location
    parts: list[str] = []
    if not has_gamemode:
        parts.append(f"""
gamemode_callback_setup()
{{
	// {MARKER}: Black Ops II runs a zombies map as a gamemode plus a location, and binds this
	// function by name. Without it rungametypemain() returns at once and no round ever starts.
	// Plutonium launches a usermap as zclassic; both survival modes are registered, plus
	// whatever ui_gametype actually says.
	codport_register_gamemode( "zclassic" );
	codport_register_gamemode( "zstandard" );
	mode = getdvar( #"ui_gametype" );
	if ( mode != "" && mode != "zclassic" && mode != "zstandard" )
		codport_register_gamemode( mode );
}}

codport_register_gamemode( mode )
{{
	maps\\mp\\gametypes_zm\\_zm_gametype::add_map_gamemode( mode, undefined, undefined, undefined );
	maps\\mp\\gametypes_zm\\_zm_gametype::add_map_location_gamemode( mode, "{loc}", undefined, undefined );
}}""")

    lines = [
        "",
        "codport_add_weapons()",
        "{",
        f"\t// {MARKER}: _zm_weapons::init_weapons() builds level.zombie_weapons from this hook",
        "\t// and nothing else. Stock zm_nuked's own registrations for the weapons this zone carries;",
        "\t// the map's own hook runs last, so its values win where both register a weapon.",
    ]
    lines += [f'\tinclude_weapon( "{name}", {"true" if box else "false"} );' for name, box in table.includes]
    lines += [f"\tcodport_add_weapon( {row.call_args()} );" for row in table.registrations]
    alt = facts.alt_arsenal
    if alt is not None and alt.enabled:
        lines.append("\t// codport: Black Ops II's arsenal, out of the box until the host picks it (codport_arsenal_choice).")
        for row in alt.registrations:
            lines.append(f'\tinclude_weapon( "{row.name}", false );')
            if row.upgrade:
                lines.append(f'\tinclude_weapon( "{row.upgrade}", false );')
            lines.append(f"\tcodport_add_weapon( {row.call_args()} );")
    # Ballistic knives are picked back up through a watcher Black Ops II builds on connect for each
    # name in level.retrievable_knife_init_names (_zm_weapons::weaponobjects_on_player_connect_
    # override_internal). Black Ops made its own in _weaponobjects, which no map carries, so thrown
    # blades (the ballistic knife, Coast's sickle knife) could not be retrieved.
    knives = sorted({name[: -len("_zm")] for name, _ in table.includes
                     if name.startswith("knife_ballistic") and name.endswith("_zm")}
                    | {weapon[: -len("_zm")] for row in table.registrations if row.name.startswith("knife_ballistic")
                       for weapon in (row.name, row.upgrade) if weapon and weapon.endswith("_zm")})
    if knives:
        lines.append("\t// codport: the ballistic knives' pick-up watchers (Black Ops II builds one per name on connect).")
        lines += [f'\tmaps\\mp\\zombies\\_zm_weapons::add_retrievable_knife_init_name( "{k}" );' for k in knives]
    lines += [
        "\tif ( isdefined( level.codport_map_add_weapons ) )",
        "\t\t[[ level.codport_map_add_weapons ]]();",
        "}",
        "",
        "codport_add_weapon( name, upgrade, hint, cost, vox, vox_response, ammo_cost, create_vox )",
        "{",
        "\t// add_zombie_weapon ignores a weapon the map has not included.",
        "\tif ( !isdefined( level.zombie_include_weapons ) || !isdefined( level.zombie_include_weapons[name] ) )",
        "\t\tinclude_weapon( name, true );",
        "\tif ( isdefined( upgrade ) && !isdefined( level.zombie_include_weapons[upgrade] ) )",
        "\t\tinclude_weapon( upgrade, false );",
        "\tmaps\\mp\\zombies\\_zm_weapons::add_zombie_weapon( name, upgrade, hint, cost, vox, vox_response, ammo_cost, create_vox );",
        "}",
        "",
        "codport_give_custom_loadout()",
        "{",
        f"\t// {MARKER}: giveloadoutlevelspecific() gives what this hook gives, and nothing without it.",
        "\t// zm_nuked's own: the knife and the start weapon.",
        '\tself giveweapon( "knife_zm" );',
        "\tself give_start_weapon( 1 );",
        "}",
    ]
    parts.append("\n".join(lines))

    if facts.perks is not None and facts.perks.enabled:
        parts.append(_perk_functions(facts))

    if facts.character:
        body, hands = facts.character
        parts.append(f"""
codport_precache_player_character()
{{
	precachemodel( "{body}" );
	precachemodel( "{hands}" );
	// The map's own characters (Black Ops' _zombiemode precache hook), when it has them.
	if ( isdefined( level.zombiemode_precache_player_model_override ) )
		[[ level.zombiemode_precache_player_model_override ]]();
}}

codport_give_player_character()
{{
	// {MARKER}: stock zm_nuked's give_team_characters(), CIA branch. Without view hands the
	// engine never builds the first-person view object and drawing the weapon faults.
	self detachall();
	self set_player_is_female( 0 );
	self setmodel( "{body}" );
	self setviewmodel( "{hands}" );
	self.characterindex = 0;
	self setmovespeedscale( 1 );
	self setsprintduration( 4 );
	self setsprintcooldown( 0 );
	// {MARKER}: footsteps. The client plays a player's steps only for an entity whose footstep flag is set
	// (CG_ProcessFootstepNote); useplayerfootsteptable() sets it (GScr_UsePlayerFootstepTable, 0x900).
	// zombie_coast through v172: no walking footsteps at all, with the tables and sounds in place.
	self useplayerfootsteptable();
	// {MARKER}: the map's own characters over the stand-in, through Black Ops' _zombiemode hooks
	// (zombie_coast: Gellar, Englund, Trejo and Rooker by entity number; v83 "player models for cotd
	// bo1 aren't in game yet"). Black Ops II calls neither hook itself.
	self.entity_num = self getentitynumber();
	// {MARKER}: Black Ops' solo player is a random one of the four (_zombiemode_load: zm_random_char =
	// RandomInt( 4 ) when alone), picked once; body, hands and voice all follow it. Without it a solo player was
	// always entity 0 (zombie_coast: "players spawn in with Sarah every time in solo").
	if ( get_players().size == 1 && getdvarint( "zombiefive_norandomchar" ) != 1 )
	{{
		if ( !isdefined( self.zm_random_char ) )
			self.zm_random_char = randomint( 4 );
		self.entity_num = self.zm_random_char;
	}}
	if ( isdefined( level.zombiemode_give_player_model_override ) )
	{{
		self detachall();
		self [[ level.zombiemode_give_player_model_override ]]( self.entity_num );
	}}
	if ( isdefined( level.zombiemode_player_set_viewmodel_override ) )
		self [[ level.zombiemode_player_set_viewmodel_override ]]( self.entity_num );
	// {MARKER}: the voice. Black Ops II speaks only for a registered speaker (every stock map's
	// character setup registers it), as vox_plr_<characterindex>_<line>; Black Ops chose the
	// line by entity number (v86: "not the voice lines").
	self.characterindex = self.entity_num % 4;
	if ( isdefined( level.vox ) )
	{{
		level codport_register_player_vox();
		level.vox maps\\mp\\zombies\\_zm_audio::zmbvoxinitspeaker( "player", "vox_plr_", self );
	}}
}}""")
    from codport.gsc.player_vox import vox_function
    parts.append(vox_function(facts.player_vox))
    return "\n".join(p.strip("\n") + "\n" for p in parts)


def _perk_flag_lines(facts: ZombiesFacts) -> list[str]:
    """The perk flags, on or off, exactly as both sides must set them."""
    plan = facts.perks
    if plan is None:
        return []
    lines = [f"// {MARKER}: perks Black Ops ran by default are flagged; ones this port cannot equip are not."]
    lines += [f"level.zombiemode_using_{flag} = 1;" for flag in plan.flags_on]
    lines += [f"level.zombiemode_using_{flag} = 0;" for flag in sorted(plan.disabled)]
    return lines


def _doubletap1_uses_slot(facts: ZombiesFacts) -> bool:
    alt = facts.alt_arsenal
    tombstone = facts.perks is not None and "tombstone_perk" in (facts.perks.flags_on or ())
    return alt is not None and alt.enabled and bool(alt.doubletap1_icon) and not tombstone


def _doubletap1_slot_lines(facts: ZombiesFacts, client: bool) -> list[str]:
    """The perk row slot Double Tap 1.0 is drawn in (codport.bo2.alt_arsenal.DOUBLETAP1_SLOT_FIELD),
    registered alike on both sides: the fields are sorted and hashed, and a mismatch refuses the join."""
    if not _doubletap1_uses_slot(facts):
        return []
    from codport.bo2.alt_arsenal import DOUBLETAP1_SLOT_FIELD as field
    if client:
        return [f"// {MARKER}: Double Tap 1.0's slot in the perk row.",
                f'registerclientfield( "toplayer", "{field}", 1, 2, "int", ::codport_perk_slot_field, 0, 1 );',
                f'setupclientfieldcodecallbacks( "toplayer", 1, "{field}" );']
    return [f"// {MARKER}: Double Tap 1.0's slot in the perk row.",
            f'registerclientfield( "toplayer", "{field}", 1, 2, "int" );']


def _hud_icon_field_lines(facts: ZombiesFacts, client: bool) -> list[str]:
    """The per-player field telling the HUD which icon set the choice picked (codport.bo2.hud_icons),
    registered alike on both sides whenever the map has the choice."""
    alt = facts.alt_arsenal
    if alt is None or not alt.enabled:
        return []
    from codport.bo2.hud_icons import ICON_SET_FIELD as field
    if client:
        # The HUD hears a field only through setupclientfieldcodecallbacks, and only once every field is
        # registered: _zm_perks.csc waits 0.1 s first (perk_init_code_callbacks). Called at once, v134's
        # HUD never heard the set and drew Black Ops II's icons in every mode.
        return [f"// {MARKER}: the HUD's icon set, from the weapons and Double Tap choice.",
                f'registerclientfield( "toplayer", "{field}", 1, 2, "int", ::codport_perk_slot_field, 0, 1 );',
                "level thread codport_hud_icon_callbacks();"]
    return [f"// {MARKER}: the HUD's icon set, from the weapons and Double Tap choice.",
            f'registerclientfield( "toplayer", "{field}", 1, 2, "int" );']


def _celshade_lines(client: bool) -> list[str]:
    """The world field carrying the host's MAP SETTINGS cel shading (codport.mods.celshade), on every
    ported zombies map, registered alike on both sides."""
    from codport.mods.celshade import MAP_FIELD as field
    if client:
        return [f"// {MARKER}: cel shading, from the host's lobby MAP SETTINGS.",
                f'registerclientfield( "world", "{field}", 1, 1, "int", ::codport_celshade_field, 0 );']
    return [f"// {MARKER}: cel shading, from the host's lobby MAP SETTINGS.",
            f'registerclientfield( "world", "{field}", 1, 1, "int" );',
            "level thread codport_celshade_send();"]


def _gsc_string(value: str | None) -> str:
    return f'"{value}"' if value else "undefined"


def _perk_functions(facts: ZombiesFacts) -> str:
    plan = facts.perks
    lines = [
        "codport_machine( key, weapon, off_model, on_model, shader, fx_key, fx_name )",
        "{",
        "\tprecacheitem( weapon );",
        "\tif ( isdefined( shader ) )",
        "\t\tprecacheshader( shader );",
        "\tprecachemodel( off_model );",
        "\tprecachemodel( on_model );",
        "\tif ( isdefined( fx_key ) && isdefined( fx_name ) )",
        "\t\tlevel._effect[fx_key] = loadfx( fx_name );",
        "\tlevel.machine_assets[key] = spawnstruct();",
        "\tlevel.machine_assets[key].weapon = weapon;",
        "\tlevel.machine_assets[key].off_model = off_model;",
        "\tlevel.machine_assets[key].on_model = on_model;",
        "}",
        "",
        "codport_vending_precaching()",
        "{",
        f"\t// {MARKER}: stock default_vending_precaching(), with this map's own machines.",
    ]
    if facts.perk_collision_model:
        lines += [f'\tprecachemodel( "{facts.perk_collision_model}" );',
                  "\tlevel thread codport_perk_machine_collision();"]
    for m in plan.enabled:
        lines.append(f'\tprecachestring( &"{m.spec.string}" );')
        if m.spec.key == "packapunch":
            lines.append('\tprecachestring( &"ZOMBIE_PERK_PACKAPUNCH_ATT" );')
        args = [f'"{m.spec.key}"', f'"{m.spec.bottle}"', f'"{m.off_model}"', f'"{m.on_model}"',
                _gsc_string(m.shader), _gsc_string(m.spec.fx_key if m.fx else None), _gsc_string(m.fx)]
        lines.append(f"\tcodport_machine( {', '.join(args)} );")
        if m.spec.key == "revive" and getattr(m, "flicker_fx", None):
            # Black Ops' own solo flicker (_zombiemode_perks: fx_zmb_cola_revive_flicker).
            lines.append(f'\tlevel._effect["revive_light_flicker"] = loadfx( "{m.flicker_fx}" );')
        elif m.spec.key == "revive":
            lines.append('\tif ( isdefined( level._effect["revive_light"] ) )')
            lines.append('\t\tlevel._effect["revive_light_flicker"] = level._effect["revive_light"];')
    lines += [
        "\t// Stock ends by running each custom perk's precache; this replaces it, so it does too.",
        "\tif ( isdefined( level._custom_perks ) )",
        "\t{",
        "\t\ta_keys = getarraykeys( level._custom_perks );",
        "\t\tfor ( i = 0; i < a_keys.size; i++ )",
        "\t\t{",
        "\t\t\tif ( isdefined( level._custom_perks[a_keys[i]].precache_func ) )",
        "\t\t\t\tlevel [[ level._custom_perks[a_keys[i]].precache_func ]]();",
        "\t\t}",
        "\t}",
        "}",
    ]
    if facts.perk_collision_model:
        lines += [
            "",
            "codport_perk_machine_collision()",
            "{",
            f"\t// {MARKER}: stock perk_machine_spawn_init() spawns this model at each machine and",
            "\t// disconnects paths; the machine model itself stays trace-free so its trigger can be used.",
            "\twait 0.05;",
            '\ttriggers = getentarray( "zombie_vending", "targetname" );',
            '\tupgrades = getentarray( "zombie_vending_upgrade", "targetname" );',
            "\tfor ( i = 0; i < upgrades.size; i++ )",
            "\t\ttriggers[triggers.size] = upgrades[i];",
            "\tfor ( i = 0; i < triggers.size; i++ )",
            "\t{",
            "\t\tif ( !isdefined( triggers[i].target ) )",
            "\t\t\tcontinue;",
            "\t\t// Stock's own lookup: a machine's target also names its clip brush (Quick Revive's",
            "\t\t// `*108`), and getent on a shared name is a script error that ended this loop.",
            '\t\tparts = getentarray( triggers[i].target, "targetname" );',
            "\t\tmachine = undefined;",
            "\t\town_clip = undefined;",
            "\t\tfor ( j = 0; j < parts.size; j++ )",
            "\t\t{",
            '\t\t\tif ( isdefined( parts[j].classname ) && parts[j].classname == "script_model" )',
            "\t\t\t\tmachine = parts[j];",
            '\t\t\tif ( isdefined( parts[j].classname ) && parts[j].classname == "script_brushmodel" )',
            "\t\t\t\town_clip = parts[j];",
            "\t\t}",
            "\t\tif ( !isdefined( machine ) )",
            "\t\t\tcontinue;",
            "\t\t// The map's own clip fits its own machine: the stock collision beside it, sized for Black Ops II's",
            "\t\t// machines, stuck out of Black Ops' PHD Flopper above the floor (zombie_coast v175 testers).",
            "\t\tif ( isdefined( own_clip ) )",
            "\t\t{",
            "\t\t\town_clip disconnectpaths();",
            "\t\t\tcontinue;",
            "\t\t}",
            '\t\tcollision = spawn( "script_model", machine.origin, 1 );',
            "\t\tcollision.angles = machine.angles;",
            "\t\t// A machine that brings its own collision is held by an invisible copy of itself, exactly its",
            "\t\t// shape: Black Ops II's box, sized for its own machines, stood out of Black Ops' PHD Flopper.",
            "\t\tif ( codport_machine_has_own_collision( machine.model ) )",
            "\t\t{",
            "\t\t\tcollision setmodel( machine.model );",
            "\t\t\tcollision hide();",
            "\t\t}",
            "\t\telse",
            f'\t\t\tcollision setmodel( "{facts.perk_collision_model}" );',
            "\t\tcollision disconnectpaths();",
            "\t}",
            "}",
            "",
            "codport_machine_has_own_collision( model )",
            "{",
            f"\t// {MARKER}: the source's machine models that carry their own collision (the build reads the dump).",
        ]
        lines += [f'\tif ( model == "{m}" )\n\t\treturn true;' for m in facts.perk_own_collision]
        lines += ["\treturn false;", "}"]
    return "\n".join(lines)


def adapt_server(text: str, facts: ZombiesFacts) -> AdapterResult:
    """Add what Black Ops II's zombie mode needs to a translated Black Ops map script."""
    result = AdapterResult(text=text)
    if MARKER in text:
        result.applied.append("already adapted")
        return result
    span = _function_span(text, "main")
    if span is None:
        result.missing.append("main()")
        return result

    # Registrations of weapons this zone does not carry: the box would roll them.
    def drop(match: re.Match[str]) -> str:
        name = match.group("name")
        if name in facts.zone_weapons:
            return match.group(0)
        result.removed_registrations.append(name)
        return (f"{match.group('indent')}// {MARKER}: removed -- {name} is not a weapon this map carries\n"
                f"{match.group('indent')}// {match.group(0).strip()}")

    text = _ADD_WEAPON.sub(drop, text)
    remaining = [m.group("name") for m in _ADD_WEAPON.finditer(text)]
    table = weapon_table(facts.zone_weapons, map_includes(text), remaining, facts.source_registrations)
    result.table = table
    result.powerups = _included(text, "include_powerup")

    span = _function_span(text, "main")
    assert span is not None
    open_brace, close_brace = span
    body = text[open_brace + 1:close_brace - 1]

    # Before zombie mode starts: the hooks it reads.
    anchor = _statement(body, r"maps\\mp\\zombies\\_zm::init\(\s*\)")
    if anchor is None:
        result.missing.append("maps\\mp\\zombies\\_zm::init()")
        return result
    indent = anchor.group(1)
    hooks = [
        f"// {MARKER}: the hooks Black Ops II's zombie mode reads from the map.",
        "level.codport_map_add_weapons = level._zombie_custom_add_weapons;",
        "level._zombie_custom_add_weapons = ::codport_add_weapons;",
        "if ( !isdefined( level.givecustomloadout ) )",
        "\tlevel.givecustomloadout = ::codport_give_custom_loadout;",
        "level._no_water_risers = 1;",
        "level.disable_fx_upgrade_aquired = 1;",
        # Black Ops II's spectator respawn walks `level._melee_weapons`, which only its own maps' melee
        # registrations create; on a port it was undefined, `i < undefined.size` never ended, and the server
        # hung as a bled-out player respawned (zombie_coast, 2026-10-06 trace: _zm_melee_weapon step).
        "if ( !isdefined( level._melee_weapons ) )",
        "\tlevel._melee_weapons = [];",
    ]
    hooks += _perk_flag_lines(facts)
    hooks += _doubletap1_slot_lines(facts, client=False)
    hooks += _hud_icon_field_lines(facts, client=False)
    hooks += _celshade_lines(client=False)
    if facts.perks is not None and facts.perks.enabled:
        hooks.append("level.custom_vending_precaching = ::codport_vending_precaching;")
    for custom in (facts.perks.custom if facts.perks is not None else ()):
        hooks.append(f"{custom.enable_server}();")
    if facts.character:
        hooks += [
            "codport_precache_player_character();",
            "level.precachecustomcharacters = ::codport_precache_player_character;",
            "level.givecustomcharacters = ::codport_give_player_character;",
        ]
    block = "".join(f"{indent}{line}\n" for line in hooks)
    body = body[:anchor.start()] + block + body[anchor.start():]
    result.applied.append("zombie mode hooks")

    # The carried weapons' behaviour scripts Black Ops' own `_zombiemode::main()` started, once
    # zombie mode is up, as it did (codport.convert.t5_weapons.COMMON_WEAPON_SCRIPTS).
    if facts.weapon_init_scripts:
        started = _statement(body, r"maps\\mp\\zombies\\_zm::init\(\s*\)")
        if started is not None:
            calls = [f"{indent}// {MARKER}: weapon scripts Black Ops' _zombiemode::main() started.\n"]
            calls += [f"{indent}maps\\mp\\{script}::init();\n" for script in facts.weapon_init_scripts]
            hooked = [s for s in facts.weapon_init_scripts if s in SPAWNER_DAMAGE_HOOKS]
            if hooked:
                calls.append(f"{indent}// {MARKER}: what Black Ops' _zombiemode_spawner::zombie_damage() did for them.\n")
                calls += [f"{indent}maps\\mp\\zombies\\_zm_spawner::register_zombie_damage_callback( "
                          f"::codport_{s}_damage );\n" for s in hooked]
                helpers = "".join(_damage_hook(s) for s in hooked)
                text = text.rstrip("\n") + "\n" + helpers
            end = body.index("\n", started.end()) + 1 if "\n" in body[started.end():] else len(body)
            body = body[:end] + "".join(calls) + body[end:]
            result.applied.append("weapon scripts")

    # Black Ops' announcer instead of the donor's (BO1_ANNOUNCER), once zombie mode set up Black Ops II's,
    # and Mule Kick powered as Black Ops' update powered it (BO1_MULE_KICK_POWER).
    started = _statement(body, r"maps\\mp\\zombies\\_zm::init\(\s*\)")
    if started is not None:
        end = body.index("\n", started.end()) + 1 if "\n" in body[started.end():] else len(body)
        body = (body[:end] + f"{indent}codport_bo1_announcer();\n"
                + f"{indent}level thread codport_bo1_mule_kick_power();\n"
                + f"{indent}codport_dynents();\n"
                + f"{indent}level thread codport_revive_icons();\n"
                + f"{indent}level thread codport_scripted_footsteps();\n"
                + f"{indent}maps\\mp\\zombies\\_zm_spawner::add_custom_zombie_spawn_logic( ::codport_ai_stuck_watch );\n" + body[end:])
        from codport.convert.dynents import DYNENT_SERVER

        text = (text.rstrip("\n") + "\n" + BO1_ANNOUNCER + BO1_MULE_KICK_POWER + DYNENT_SERVER + BO1_REVIVE_ICON + BO1_FOOTSTEPS
                + AI_STUCK_WATCH)
        result.applied.append("Black Ops' announcer")
        result.applied.append("Mule Kick on the map's power")
        result.applied.append("the map's breakable props")
        result.applied.append("the revive icon")
        result.applied.append("scripted footsteps")
        result.applied.append("stuck zombies and George put back on their path")

    # The start-of-game weapons and Double Tap choice (codport.gsc.arsenal_choice).
    if facts.alt_arsenal is not None and facts.alt_arsenal.enabled:
        from codport.gsc.arsenal_choice import choice_script

        started = _statement(body, r"maps\\mp\\zombies\\_zm::init\(\s*\)")
        if started is not None:
            end = body.index("\n", started.end()) + 1 if "\n" in body[started.end():] else len(body)
            body = body[:end] + f"{indent}level thread codport_arsenal_choice();\n" + body[end:]
            alt = facts.alt_arsenal
            text = text.rstrip("\n") + "\n" + choice_script(table.box, alt.box, alt.walls,
                                                            alt.start_weapon, alt.doubletap1_icon,
                                                            getattr(alt, "doubletap2_machine", None),
                                                            getattr(alt, "wall_shifts", None))
            result.applied.append("weapons and Double Tap choice")
        else:
            result.missing.append("maps\\mp\\zombies\\_zm::init() (for the weapons choice)")

    # Cel shading from the host's lobby MAP SETTINGS (codport.mods.celshade), on every ported map.
    from codport.mods.celshade import map_server_script

    text = text.rstrip("\n") + "\n" + map_server_script()

    # Stock effects, right after the map's own, as every stock main() does.
    fx = _statement(body, rf"maps\\mp\\{re.escape(facts.map_name)}_fx::main\(\s*\)")
    fx = fx or _statement(body, r"maps\\mp\\zombies\\_load::main\(\s*\)")
    if fx is None:
        result.missing.append("the map's effects or the zombies loader")
    else:
        fx_indent = fx.group(1)
        fx_lines = [
            f"{fx_indent}// {MARKER}: the effects every stock map's main() precaches.\n",
            f"{fx_indent}maps\\mp\\zombies\\_zm::init_fx();\n",
            f"{fx_indent}maps\\mp\\animscripts\\zm_death::precache_gib_fx();\n",
        ]
        # After the map's own effects (so its entries win, as in stock), or else before the loader.
        at = fx.start() if "_load::main" in fx.group(0) else fx.end() + 1
        body = body[:at] + "".join(fx_lines) + body[at:]
        result.applied.append("stock effects")

    prologue = [
        f"\t// {MARKER}: what rungametypemain() falls back to on a devmap load.",
        '\tlevel.default_game_mode = "zclassic";',
        f'\tlevel.default_start_location = "{facts.location}";',
        "\tif ( !isdefined( level.flag ) )",
        "\t{",
        "\t\tlevel.flag = [];",
        "\t\tlevel.flags_lock = [];",
        "\t}",
    ]
    body = "\n" + "\n".join(prologue) + body if body.startswith("\n") else "\n".join(prologue) + "\n" + body
    result.applied.append("gamemode defaults")

    text = text[:open_brace + 1] + body + text[close_brace - 1:]
    has_gamemode = re.search(r"^gamemode_callback_setup\s*\(", text, re.M) is not None
    text = _insert_after_includes(text, _server_functions(facts, table, has_gamemode))
    result.applied.append("weapon table" + ("" if has_gamemode else ", gamemode"))
    result.text = text
    return result


# ---------------------------------------------------------------------------
# client
# ---------------------------------------------------------------------------


def adapt_client(
    text: str, facts: ZombiesFacts, table: WeaponTable, powerups: Iterable[str] = ()
) -> AdapterResult:
    """The client half: the settings its client fields depend on, and the box list the spin draws from."""
    result = AdapterResult(text=text, table=table)
    if MARKER in text:
        result.applied.append("already adapted")
        return result
    span = _function_span(text, "main")
    if span is None:
        result.missing.append("main()")
        return result
    open_brace, close_brace = span
    body = text[open_brace + 1:close_brace - 1]
    anchor = _statement(body, r"clientscripts\\mp\\zombies\\_zm::init\(\s*\)")
    if anchor is None:
        result.missing.append("clientscripts\\mp\\zombies\\_zm::init()")
        return result
    indent = anchor.group(1)
    lines = [
        f"// {MARKER}: must match the server, which registers the water riser field only when unset.",
        "level._no_water_risers = 1;",
    ]
    lines += _perk_flag_lines(facts)
    lines += _doubletap1_slot_lines(facts, client=True)
    lines += _hud_icon_field_lines(facts, client=True)
    lines += _celshade_lines(client=True)
    for custom in (facts.perks.custom if facts.perks is not None else ()):
        lines.append(f"{custom.enable_client}();")
    powerups = list(powerups)
    if powerups:
        lines.append(f"// {MARKER}: the server's powerups; the client registers a field for every "
                     "powerup when it includes none.")
        lines += [f'clientscripts\\mp\\zombies\\_zm_utility::include_powerup( "{name}" );' for name in powerups]
    body = body[:anchor.start()] + "".join(f"{indent}{line}\n" for line in lines) + body[anchor.start():]
    text = text[:open_brace + 1] + body + text[close_brace - 1:]
    result.applied.append("water risers" + (", perk flags" if facts.perks is not None else "")
                          + (", powerups" if powerups else ""))

    lines = [
        "include_weapons()",
        "{",
        f"\t// {MARKER}: the box spin shows only weapons included with display_in_box, so this",
        "\t// mirrors the server's box exactly; weapons this map does not carry are left out.",
    ]
    lines += [f'\tinclude_weapon( "{name}", false );' for name in table.out_of_box]
    lines += [f'\tinclude_weapon( "{name}", true );' for name in table.box]
    alt = facts.alt_arsenal
    if alt is not None and alt.enabled:
        lines.append("\t// codport: the spin switches to Black Ops II's box when the host picks it.")
        lines.append("\tlevel thread codport_client_box_choice();")
    lines.append("}")
    generated = "\n".join(lines)
    if alt is not None and alt.enabled:
        from codport.gsc.arsenal_choice import client_choice_script

        generated += "\n" + client_choice_script(alt.box, table.box)
    from codport.mods.celshade import map_client_script

    generated += "\n" + map_client_script()
    inc = _function_span(text, "include_weapons")
    if inc is None:
        text = text.rstrip("\n") + "\n\n" + generated + "\n"
        # World at War's client has no weapon list of its own (Five Nights, 2026-10-04): call the
        # generated one where Black Ops' clients do, just before the zombies loader.
        call = _statement(text, r"clientscripts\\mp\\zombies\\_zm::init\(\s*\)")
        if call is not None:
            text = text[:call.start()] + f"{call.group(1)}include_weapons();\n" + text[call.start():]
            result.applied.append("box list")
        else:
            result.missing.append("client include_weapons() (added; nothing calls it)")
    else:
        head = re.search(r"^include_weapons\s*\(", text, re.M)
        assert head is not None
        text = text[:head.start()] + generated + text[inc[1]:]
        result.applied.append("box list")
    # include_weapon() lives in _zm_weapons, which Black Ops' clients include and World at War's do not.
    if not re.search(r"^#include\s+clientscripts\\mp\\zombies\\_zm_weapons\s*;", text, re.M | re.I):
        text = "#include clientscripts\\mp\\zombies\\_zm_weapons;\n" + text
    result.text = text
    return result
