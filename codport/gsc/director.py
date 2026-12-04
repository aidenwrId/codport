"""
Black Ops' director AI -- zombie_coast's George Romero -- on Black Ops II's zombie AI.

Black Ops drives George from `maps/_zombiemode_ai_director` (2,945 lines) and the map's
`zombie_coast_ai_director` (754), on its own animtree: 126 `animscripted`/`setanim` calls on
`%ai_zombie_boss_*` animations Black Ops II does not have. Black Ops II runs zombies on an
animation state machine, and George's body carries all 73 bones of stock zm_nuked's zombie
skeleton by name (plus 27 face and ponytail bones), so he runs here on the same tree and state
machine as the map's other zombies (`codport.bo2.zombies_ai`, bosses). What is carried is his
behaviour, from Black Ops' own script and values:

* he rises out of the sea at his spawner (`start_boss_spawner`), 6 seconds after spawning begins
  (`coast_director_start`), calm, walking;
* shot, or close enough to strike a player, he is angered (`director_zombie_check_for_activation`):
  `vox_director_angered`, `zmb_director_light_start`, sprint;
* angered, he slams the ground at a player within 256 units he can see and who is not prone, for
  90 damage, at most every 5 seconds (`director_zombie_ground_hit_think`);
* the sea calms him (`coast_director_entered_water`);
* damage beyond 250,000 per player (`director_max_damage_taken`; a third and two thirds are his
  weakened states) defeats him: `vox_director_die`, a free perk and a second power-up where he stood
  (Black Ops dropped the Wunder Waffe or the Death Machine, weapons this port does not carry, so
  Max Ammo), and he walks to the nearest open water exit and sinks (`coast_director_exit_level`);
* he never dies: Insta-Kill, Nuke and the round count ignore him (`ignore_enemy_count`,
  `ignore_nuke`, `instakill_func`), and he gives no damage points or power-ups;
* his collision is a zombie's 15 x 72 capsule, as in Black Ops. v62 tried the Panzer Soldat's
  (`_zm_ai_mechz`: `setphysparams( 20, 0, 80 )`) for his 94-unit body; in game (v64) he stuck in
  place swinging, so it was taken back out. He cannot lose his legs (`no_gib`);
* he returns out of the water at an open re-entry point (`level.water[i].target`): after the next
  round when defeated, else after 60 to 300 seconds (`director_reenter_map`).

* he carries his stage light (`director_add_weapon`: `t5_weapon_engineer_club` on
  `tag_weapon_right`), whose lamp the client plays on the club's `tag_light` from
  `_ZOMBIE_ACTOR_FLAG_DIRECTOR_LIGHT`: docile when calm, full when angry, damaged and blinking at a
  third and two thirds of his damage (`director_flip_light_flag`; the client side is
  `codport.gsc.map_patches`; v71 in game: "no light");
* the V-R11 calms him (`director_humangun_hit_response`).

* he rises out of the sea from where his emerge animation's own motion ends on the spawn point (Black
  Ops' 82 up and 295 forward); played from the point itself it left him in the air (v74);
* his buffs (`director_zombie_check_for_buff`, `groundhit_watcher`, from v77): a scream sends up to
  two zombies in front of him to a super sprint (from round 6); angry, his slam electrifies the
  zombies within 256 units (the map client's electrified look and loop) and shocks players within
  1024 on his level; a melee on an electrified zombie, or its hit, shocks the player, and its death
  can drop a Max Ammo a few rounds after the power is on (`director_max_ammo_watcher`).

Not carried: his own animations (enrage, slam, stumble, water rise and sink) where the boss tree
lacks them.
"""

from __future__ import annotations

#: The map client script's registration of Black Ops' lamp callback, which the translation removes
#: because it names `clientscripts\_zombiemode_ai_director`, a script Black Ops II does not have.
GEORGE_LIGHT_ANCHOR = (
    "\t// codport: removed register_clientflag_callback() -- it passes "
    "clientscripts\\mp\\_zombiemode_ai_director::zombie_director_light_update, which Black Ops II cannot resolve\n"
    "\t// Black Ops II has no such function; calling it aborts the map load.\n"
)

#: ... put back onto the map's own copy of the callback (GEORGE_CLIENT), with the effects Black Ops'
#: director client init loaded for it.
GEORGE_LIGHT_REGISTER = r"""	// codport: Black Ops' director lamp (codport/gsc/director.py), on the map's own copy of its callback.
	level._effect["director_weapon_light"] = loadfx("maps/zombie/fx_zombie_boss_weapon_light");
	level._effect["director_weapon_light_big"] = loadfx("maps/zombie/fx_zombie_boss_weapon_light_big");
	level._effect["director_weapon_light_blink"] = loadfx("maps/zombie/fx_zombie_boss_weapon_light_blink");
	level._effect["director_weapon_docile"] = loadfx("maps/zombie/fx_zombie_boss_weapon_docile");
	register_clientflag_callback("actor", level._ZOMBIE_ACTOR_FLAG_DIRECTOR_LIGHT, ::codport_director_light_update);
"""

#: Appended to the map's client script: Black Ops' `clientscripts\_zombiemode_ai_director::
#: zombie_director_light_update`, which steps the lamp on each change of the flag.
GEORGE_CLIENT = r"""
// codport: Black Ops' zombie_director_light_update -- each change of George's light flag steps his
// lamp: docile, full, damaged, blinking, then an unlit step (the effect stays) and round again
// (codport/gsc/director.py).
codport_director_light_update( localClientNum, set, newEnt )
{
	self endon( "death" );
	self endon( "entityshutdown" );
	if ( localClientNum != 0 )
	{
		return;
	}
	if ( !IsDefined( self._zombie_director_light_fx ) )
	{
		self._zombie_director_light_fx = [];
	}
	if ( !IsDefined( self.health_state ) )
	{
		self.health_state = "pristine";
		self.health_fx = "director_weapon_docile";
	}
	else if ( self.health_state == "pristine" )
	{
		self.health_state = "health_full";
		self.health_fx = "director_weapon_light_big";
	}
	else if ( self.health_state == "health_full" )
	{
		self.health_state = "health_damage_one";
		self.health_fx = "director_weapon_light";
	}
	else if ( self.health_state == "health_damage_one" )
	{
		self.health_state = "health_damage_two";
		self.health_fx = "director_weapon_light_blink";
	}
	else if ( self.health_state == "health_damage_two" )
	{
		self.health_state = undefined;
	}
	players = GetLocalPlayers();
	for ( i = 0; i < players.size; i++ )
	{
		if ( IsDefined( self._zombie_director_light_fx[i] ) )
		{
			DeleteFx( i, self._zombie_director_light_fx[i] );
			self._zombie_director_light_fx[i] = undefined;
		}
		self._zombie_director_light_fx[i] = PlayFXOnTag( i, level._effect[ self.health_fx ], self, "tag_light" );
	}
}
"""

#: Appended to the map's server script (codport.gsc.map_patches).
GEORGE_SERVER = r"""
// codport: George Romero, Black Ops' director AI, on Black Ops II's zombie AI (codport/gsc/director.py).
codport_george_init()
{
	level.codport_george_max_damage = 250000;
	level.codport_george_groundhit_damage = 90;
	level.codport_george_groundhit_radius = 256;
	level.codport_george_groundhit_delay = 5000;
	level.codport_george_strike_range = 72;
	// Black Ops' director buffs (director_zombie_check_for_buff): the speed buff's range and cap, the
	// electric buff's range, how far his slam shocks players, and the Max Ammo an electrified zombie
	// can drop (director_max_ammo_watcher: 10%, 5% more each miss).
	level.codport_george_speed_buff_range = 300;
	level.codport_george_max_speed_buff = 2;
	level.codport_george_electric_buff_range = 256;
	level.codport_george_electrify_range = 1024;
	level.codport_george_max_ammo_chance_default = 10;
	level.codport_george_max_ammo_chance_inc = 5;
	// Black Ops' director init: the slam's electric burst, and the stage light he carries.
	level._effect[ "director_groundhit" ] = loadfx( "maps/zombie/fx_zombie_boss_grnd_hit" );
	level._effect[ "director_weapon_docile" ] = loadfx( "maps/zombie/fx_zombie_boss_weapon_docile" );
	level._effect[ "director_weapon_light_big" ] = loadfx( "maps/zombie/fx_zombie_boss_weapon_light_big" );
	level._effect[ "director_weapon_light" ] = loadfx( "maps/zombie/fx_zombie_boss_weapon_light" );
	level._effect[ "director_weapon_light_blink" ] = loadfx( "maps/zombie/fx_zombie_boss_weapon_light_blink" );
	// Black Ops' zombie_director_death (client): blue lightning on his neck and spine, his lamp's defeat glow.
	level._effect[ "director_death_head" ] = loadfx( "maps/zombie/fx_zombie_boss_death_head" );
	level._effect[ "director_death_torso" ] = loadfx( "maps/zombie/fx_zombie_boss_death_torso" );
	level._effect[ "director_death_weapon" ] = loadfx( "maps/zombie/fx_zombie_boss_weapon_defeat" );
	PrecacheModel( "t5_weapon_engineer_club" );
	// Black Ops' director_zombified_watcher: angry, he turns into his zombified body.
	PrecacheModel( "c_zom_george_romero_light_fb" );
	PrecacheModel( "c_zom_george_romero_zombiefied_fb" );
	precacheshellshock( "electrocution" );
	level thread codport_george_manager();
	level thread codport_george_max_ammo_watcher();
	level thread codport_electric_player_watch();
}

codport_george_manager()
{
	spawner = GetEnt( "start_boss_spawner", "script_noteworthy" );
	if ( !IsDefined( spawner ) )
	{
		return;
	}
	level thread codport_george_intro_clock();
	flag_wait( "begin_spawning" );
	// His first entrance bubbles in the sea for most of this wait (codport_george_rise): the burst
	// comes about 8.5 seconds after the round shows, as in Black Ops (v112: "he should take 8-9 sec
	// from ... the round showing up to spawn in from the water").
	wait 1;
	level.codport_george_first_rise = 1;
	point = undefined;
	while ( 1 )
	{
		george = undefined;
		for ( tries = 0; tries < 20 && !IsDefined( george ); tries++ )
		{
			george = spawn_zombie( spawner, undefined, point );
			if ( !IsDefined( george ) )
			{
				wait 1;
			}
		}
		if ( !IsDefined( george ) )
		{
			return;
		}
		// Stock spawn_zombie takes a spawn point but always stands the actor at its spawner: Black Ops'
		// director_reenter_map brought him back out of the water at the open re-entry point.
		if ( IsDefined( point ) )
		{
			// Black Ops' coast_director_reenter_level rises facing away from the exit (point.angles + 180): the
			// exits face into the sea. The converted structs keep Black Ops' angles (auto2229: 87.4 in both), so
			// the turn is applied once, here. Facing the exit, the emerge carried him inland through the slope
			// (v170: "he rose up over here and walked thru the floor").
			if ( IsDefined( point.angles ) )
			{
				george forceteleport( point.origin, point.angles + ( 0, 180, 0 ) );
			}
			else
			{
				george forceteleport( point.origin );
			}
		}
		george codport_george_setup();
		level waittill( "codport_george_gone", defeated );
		level codport_george_return_wait( defeated );
		point = codport_george_water_point( undefined );
	}
}

codport_george_setup()
{
	self endon( "death" );
	self.custom_location = ::codport_george_rise;
	self maps\mp\zombies\_zm_spawner::zombie_spawn_init();
	// He keeps zombie_spawn_init's 15 x 72 capsule, as Black Ops did (its setPhysParams( 15, 0, 72 ) is
	// commented out). Any 20-unit radius freezes him where he comes out of the sea, holding his swing and
	// deaf to damage: the Panzer's 20 x 80 (v64) and Brutus's 20 x 60 (v159) alike. Brutus spawns on open
	// floor; George walks out of the water between the rocks.
	self.no_gib = 1;
	// Black Ops' director meleeDamage; zombie_spawn_init gives every zombie 60.
	self.meleedamage = 50;
	// A zombie's width (any wider froze him between the shore rocks, v64 and v159) but his own height: his body
	// stands about 94 units, and a zombie's 72-unit box let close shots pass over it to his head (v170: head
	// hits only from far away; 96 tested in game).
	self setphysparams( 15, 0, 96 );
	// Black Ops' director_melee_miss: calm, he swings from 96 units, beyond the engine's melee reach, so a
	// swing that misses still lands on an enemy inside his reach on the same floor (v174: "he just keeps
	// trying to swing and it does nothing to me so he never gets angry").
	self.melee_miss_func = ::codport_george_melee_miss;
	self.is_director = 1;
	level.zombie_director = self;
	self.ignore_enemy_count = 1;
	self.ignore_nuke = 1;
	self.no_powerups = 1;
	self.no_damage_points = 1;
	self.ignore_all_poi = 1;
	self.instakill_func = ::codport_george_no_instakill;
	// Black Ops' director_tesla_damage and ignore_water_damage: a Wunder Waffe arc angers him instead
	// of its DoDamage( health + 666 ), and the water's freeze leaves him alone (v85: "George dies
	// instantly", once the Wunder Waffe fired more than once).
	self.tesla_damage_func = ::codport_george_tesla;
	self.ignore_water_damage = 1;
	// Nothing kills him: he only ever leaves, by walking into the sea (codport_george_leave). Black
	// Ops II runs every hit on an actor -- a script's DoDamage( health + 666 ) included -- through
	// actor_damage_override, which takes the damage from self.actor_damage_func when it is set
	// (v87: "wonderwaffe still 1 tap kills him").
	self.actor_damage_func = ::codport_george_damage_cap;
	// The V-R11 calms him instead of turning him human (Black Ops' director_humangun_hit_response).
	self.humangun_hit_response = ::codport_george_humangun;
	self.maxhealth = 2000000;
	self.health = self.maxhealth;
	self.zombie_entered_water = ::codport_george_entered_water;
	self.zombie_exited_water = ::codport_george_exited_water;
	self thread maps\mp\zombie_coast_water::zombie_water_out();
	self thread codport_george_reach();
	self thread codport_george_wall_guard();
	self thread codport_george_debug_listen();
	// On a zombie's traversal (the gate's sandbag mantles) he is raised by how much taller he stands: his
	// pelvis 49.6 units up, a zombie's 37.2 (codport/bo2/traversals.py; v152: "he still phases through walls").
	self.codport_traverse_lift = 12.4;
	if ( IsDefined( level._ZOMBIE_ACTOR_FLAG_DIRECTORS_STEPS ) )
	{
		self setclientflag( level._ZOMBIE_ACTOR_FLAG_DIRECTORS_STEPS );
	}
	// Black Ops' director_add_weapon: the stage light in his right hand. The club carries tag_light,
	// where the lamp burns (codport_george_light).
	self Attach( "t5_weapon_engineer_club", "tag_weapon_right" );
	self.codport_damage_state = 0;
	// Black Ops II's play_ambient_zombie_vocals voices every spawner zombie by its sndname (else its
	// animname, "zombie"): George moaned like a zombie (v163). A name with no level.zmb_vox table is
	// silent; his own voice is the director vox above.
	self.sndname = "director_zombie";
	self thread codport_george_light( 0 );
	self set_zombie_run_cycle( "walk" );
	self thread codport_george_run_keeper();
	self thread codport_george_damage();
	self thread codport_george_anger();
	self thread codport_george_hit_watch();
	self thread codport_george_groundhit();
	self thread codport_george_buffs();
	self thread codport_george_footsteps();
	// A dying zombie's body stood solid under him, and he walked up onto it and floated (v181).
	if ( !is_true( level.codport_corpses_not_solid ) )
	{
		level.codport_corpses_not_solid = 1;
		maps\mp\zombies\_zm_spawner::register_zombie_death_event_callback( ::codport_corpse_not_solid );
	}
}

codport_corpse_not_solid()
{
	if ( IsDefined( self ) )
	{
		self notsolid();
	}
}

// His footsteps. Black Ops' client script set his footstep prefix to fly_step_director_ on an actor flag
// (zombie_coast.csc director_footsteps) and the engine played them on his footstep notetracks; Black Ops II
// has no such prefix, and he walked silently (master list: "George has no footsteps sounds"). Played from
// the distance he covers, on the surface under him, his stride longer when he sprints.
codport_george_footsteps()
{
	self endon( "death" );
	travelled = 0;
	last = self.origin;
	for ( ;; )
	{
		wait 0.05;
		here = self.origin;
		moved = Distance2D( here, last );
		last = here;
		if ( is_true( self.codport_in_water ) || is_true( self.codport_rising ) || is_true( self.codport_submerging )
			|| is_true( self.is_traversing ) || moved > 64 )
		{
			travelled = 0;
			continue;
		}
		travelled += moved;
		stride = 64;
		if ( is_true( self.codport_angry ) )
		{
			stride = 96;
		}
		if ( travelled < stride )
		{
			continue;
		}
		travelled = 0;
		trace = BulletTrace( self.origin + ( 0, 0, 8 ), self.origin - ( 0, 0, 24 ), 0, self );
		alias = "fly_step_director_default";
		if ( IsDefined( trace["surfacetype"] ) && trace["surfacetype"] != "none"
			&& SoundExists( "fly_step_director_" + trace["surfacetype"] ) )
		{
			alias = "fly_step_director_" + trace["surfacetype"];
		}
		self playsound( alias );
	}
}

// One line at a time. His lines are voice-limited, so a new one stopped the one he was saying: the
// rage's yell and slam cut his talking off (v182). Black Ops' do_director_playvox shares
// level.director_is_speaking with his ambient lines; a yell while he speaks is left out.
codport_george_say( alias )
{
	self endon( "death" );
	if ( is_true( level.director_is_speaking ) )
	{
		return;
	}
	level.director_is_speaking = 1;
	// Cleared from the level as well: a death or departure mid-line would otherwise leave him mute for good.
	level thread codport_george_said_timeout();
	// playsound takes no notify on Black Ops II (the build audit: "playsound called with 2 arguments"): the line's
	// end never came and every line held his voice for the full six seconds.
	self playsoundwithnotify( alias, "codport_said_" + alias );
	self waittill_any_timeout( 6, "codport_said_" + alias );
	level notify( "codport_george_said" );
	level.director_is_speaking = 0;
}

codport_george_said_timeout()
{
	level endon( "codport_george_said" );
	wait 6;
	level.director_is_speaking = 0;
}

codport_george_no_instakill( player, mod, hit_location )
{
	return true;
}

codport_george_damage_cap( inflictor, attacker, damage, flags, meansofdeath, weapon, vpoint, vdir, shitloc, psoffsettime, boneindex )
{
	// A quarter of what he has left at most: actor_damage_override still multiplies it after this
	// (headshot and persistent-upgrade bonuses). codport_george_damage refills him on every hit.
	// Where the game says a shot landed, for the debug menu's "messages" (v169: "no hitbox in his head" while calm).
	if ( GetDvarInt( "codport_debug_george" ) )
	{
		IPrintLn( "george hit " + shitloc + " " + damage + " angry " + is_true( self.codport_angry ) );
	}
	most = int( self.health / 4 );
	if ( damage > most )
	{
		damage = most;
	}
	return damage;
}

codport_george_tesla( origin, player )
{
	self.zombie_tesla_hit = 0;
	if ( is_true( self.codport_leaving ) )
	{
		return;
	}
	// As a hit: codport_george_damage angers him.
	self notify( "damage", 1, player );
}

// Black Ops' director_humangun_hit_response: the V-R11 calms him -- ten seconds, for good when
// upgraded -- and an upgraded shot while he is in the water sends him away. Without it the V-R11's
// damage callback turned him into a human (zombie_coast v71).
codport_george_humangun( upgraded )
{
	self endon( "death" );
	if ( is_true( self.codport_leaving ) || is_true( self.codport_rising ) )
	{
		return;
	}
	if ( is_true( upgraded ) )
	{
		// Upgraded, in a stretch of water with an exit: he leaves through that water's own exit.
		trigger = self.codport_water_trigger;
		if ( IsDefined( trigger ) && IsDefined( trigger.target ) )
		{
			self.codport_forced_exit = getstruct( trigger.target, "targetname" );
			self.codport_leaving = 1;
			// Black Ops sets the same DIRECTOR_DEATH flag here as on a defeat.
			self thread codport_george_defeat_fx();
			self codport_george_request_calm();
			self thread codport_george_leave( 0 );
			return;
		}
		// Otherwise calm, with no timer and no lasting immunity: a later hit can anger him again. The second
		// keeps the same shot's damage from doing so.
		self codport_george_request_calm();
		if ( !IsDefined( self.codport_reactivate_at ) )
		{
			self.codport_humangun_calm = 1;
			wait 1;
			if ( !IsDefined( self.codport_reactivate_at ) )
			{
				self.codport_humangun_calm = undefined;
			}
		}
		return;
	}
	if ( is_true( self.codport_in_water ) )
	{
		return;
	}
	// Normal: calm, and angry again ten seconds later; each further hit adds ten seconds. Black Ops' half-second
	// idle flinch (director_humangun_react) is left out: played here it lifted him off the ground (v181: "it
	// makes him float").
	self codport_george_request_calm();
	self.codport_humangun_calm = 1;
	if ( IsDefined( self.codport_reactivate_at ) )
	{
		self.codport_reactivate_at = self.codport_reactivate_at + 10000;
		return;
	}
	self.codport_reactivate_at = GetTime() + 10000;
	self thread codport_george_reactivate();
}

codport_george_reactivate()
{
	self endon( "death" );
	while ( GetTime() < self.codport_reactivate_at )
	{
		wait 0.05;
	}
	self.codport_reactivate_at = undefined;
	self.codport_humangun_calm = undefined;
	if ( !is_true( self.codport_angry ) && self codport_george_can_be_angry() )
	{
		self.codport_aggro_pending = 1;
			self notify( "codport_george_aggro" );
	}
}

// One of his own animations, from his own state machine (codport/bo2/boss_tree.py). His aitype
// marks him when it runs on that tree; on the stock tree these states do not exist, so nothing plays.
// One of his idles (zm_idle: 0 idle_a, 1 idle_b, the lamp slapped into his hand), played once. Black Ops II plays
// a state's first animation unless asked for another, so the second never showed (v179: "never").
codport_george_idle( sub )
{
	if ( !IsDefined( self.codport_boss_tree ) || !self hasanimstatefromasd( "zm_idle" ) )
		return;
	if ( sub >= self getanimsubstatecountfromasd( "zm_idle" ) )
		sub = 0;
	self.codport_custom_substate = sub;
	self codport_george_setpiece( "zm_idle" );
	self.codport_custom_substate = undefined;
}

codport_george_setpiece( state )
{
	if ( !IsDefined( self.codport_boss_tree ) || !self hasanimstatefromasd( state ) )
	{
		return 0;
	}
	self endon( "death" );
	// One action at a time: damage, rage, slam, buffs, the water scream and departure all start animations,
	// and two at once fought over his body and his hold. Rising out of and sinking into the sea must happen,
	// so they wait their turn; any other action is refused when another plays, and its caller then applies
	// none of its effects. Never over a traversal: Black Ops' director held his buffs and enrage while
	// is_traversing, and Black Ops II's traversal script alone ends one (v155: a setpiece that cut one short
	// left him walking through walls for good). A refused action does not pretend the traversal ended.
	mandatory = state == "zm_boss_emerge" || state == "zm_boss_submerge";
	for ( i = 0; is_true( self.is_traversing ) || is_true( self.codport_action_busy ); i++ )
	{
		if ( !mandatory && ( is_true( self.codport_action_busy ) || i >= 60 ) )
		{
			return 0;
		}
		wait 0.05;
	}
	if ( is_true( self.codport_rising ) && state != "zm_boss_emerge" )
	{
		return 0;
	}
	if ( is_true( self.codport_leaving ) && state != "zm_boss_submerge" )
	{
		return 0;
	}
	self.codport_action_busy = 1;
	self.codport_in_setpiece = 1;
	if ( state == "zm_boss_submerge" )
	{
		self.codport_submerging = 1;
	}
	// Rising out of and sinking into the sea travel through the shore on purpose: scripted, outside collision.
	// Everything else plays as Black Ops played it (director_zombie_ground_hit: SetFlaggedAnimKnobAllRestart under
	// his own movement), through the actor's own physics: the animation still carries him, and walls, rocks and
	// the AI-only prop brushes stop him as they stop his walk. animscripted's root motion ignored collision, so the
	// slam carried him through rocks and a hold and an end snap pulled him back out (v170 trials: "he goes thru
	// the rock when he slams it", no other correction counted).
	// codport_george_scripted_anims 1 brings the old scripted way back. In game (v170) this crashed once, on a script
	// error reported in codport_george_slam, and not again over a long session; cause not yet known.
	if ( state == "zm_boss_emerge" || state == "zm_boss_submerge" || GetDvarInt( "codport_george_scripted_anims" ) )
	{
		self codport_george_scripted_setpiece( state );
	}
	else
	{
		self.codport_custom_state = state;
		self animcustom( ::codport_george_custom_anim );
		self waittill_any( "codport_custom_done", "killanimscript" );
		self animmode( "normal" );
		self traversemode( "gravity" );
		// codport_george_custom_anim faces him "face current" for the animation and back to "face default" at its
		// end; an animation cut off (killanimscript) never reached that line and left him facing wherever he
		// faced, so he walked at players sideways or backwards (tester list: "George sometimes walks backward
		// toward players when they're close to him").
		self orientmode( "face default" );
	}
	self.codport_in_setpiece = undefined;
	self.codport_submerging = undefined;
	self.codport_action_busy = undefined;
	if ( state == "zm_boss_submerge" )
	{
		self codport_george_to_ground( 1 );
	}
	return 1;
}

// The old way, kept for the rise, the sink and comparison: animscripted, which ignores collision.
codport_george_scripted_setpiece( state )
{
	self endon( "death" );
	self animscripted( self.origin, self.angles, state );
	// Played where he stands, as Black Ops II's own boss plays his: every one of Brutus's animscripted
	// moves (taunt, tear gas, locks, smashes; _zm_ai_brutus) stays in place, and his charge is his sprint.
	// animscripted's root motion ignores collision, and nothing held it out of walls: not "gravity",
	// not a look ahead, not a per-frame body trace (v130 to v158: "he can run thru rocks and stairs when
	// he charges and goes to smack his light down"). zonly_physics keeps him on the ground and moves him
	// nowhere. Rising out of and sinking into the sea travel on purpose, out of and into the water.
	in_place = state != "zm_boss_emerge" && state != "zm_boss_submerge";
	anchor = self.origin;
	if ( in_place )
	{
		self animmode( "zonly_physics" );
		self thread codport_george_hold( anchor );
	}
	self maps\mp\animscripts\zm_shared::donotetracks( "boss_anim" );
	if ( in_place )
	{
		// The animation's end still carried him its whole root motion in one step: 110 units off the lighthouse
		// walkway and down the cliff (v172 log: a slam at -1306 1483 ending at -1196 1471, then a 170-unit fall).
		// He ends where he began.
		if ( Distance2DSquared( self.origin, anchor ) > 16 * 16 )
		{
			self codport_george_tp( anchor, "anim end" );
		}
		// zonly_physics stops all motion across the ground; left on after the slam he stood pinned where it
		// played ("when he slams the ground he gets stuck sometimes").
		self animmode( "normal" );
		// Solid again, whatever the animation's start interrupted (a traversal's noclip above all).
		self traversemode( "gravity" );
		// The jump lands a frame after the switch back to normal movement (v173 log: still 110 to 144 units after
		// the check above), so he is held and checked again once it has.
		for ( i = 0; i < 3; i++ )
		{
			wait 0.05;
			if ( Distance2DSquared( self.origin, anchor ) > 16 * 16 )
			{
				self codport_george_tp( anchor, "anim end late" );
			}
		}
	}
}

// One of his actions under his own movement (animcustom): the state machine plays it and the actor's physics moves
// him by it, against collision.
codport_george_custom_anim()
{
	self endon( "death" );
	self animmode( "normal" );
	self orientmode( "face current" );
	if ( IsDefined( self.codport_custom_substate ) )
	{
		// One chosen animation of the state, for its own length: an idle loops and never sends the notetrack
		// donotetracks waits for, and the debug idle held him there for good (v179).
		sub = self.codport_custom_substate;
		self.codport_custom_substate = undefined;
		self setanimstatefromasd( self.codport_custom_state, sub );
		wait self getanimlengthfromasd( self.codport_custom_state, sub );
	}
	else
	{
		self setanimstatefromasd( self.codport_custom_state );
		self maps\mp\animscripts\zm_shared::donotetracks( "boss_anim" );
	}
	self orientmode( "face default" );
	self notify( "codport_custom_done" );
}

// Black Ops' director_zombie_think / director_zombie_update_goal_radius: calm, on his target's level
// and off the residence roof, he swings from 96 units and stops 90 short of his goal; otherwise 48 and 32.
// Black Ops II's zombie defaults left him walking into the player he hit ("he goes through things",
// v151 video: the camera inside his body). Black Ops II's find_flesh sets the goal radius again on every
// pass, from custom_goalradius_override where an actor has one (v153 video: still on top of the player).
codport_george_reach()
{
	self endon( "death" );
	while ( 1 )
	{
		// Frozen from the debug menu: his reach stays at nothing.
		if ( is_true( self.codport_debug_frozen ) )
		{
			wait 0.5;
			continue;
		}
		near = 0;
		// Black Ops' coast_director_water_rise makes him solid to players (SetPlayerCollision( 1 )); its exit
		// code turns that off and the port's own rise never turned it back on, so he walked through players and
		// into the walls behind them (v166 video, ship corridor). Held on while he is on land.
		if ( !is_true( self.codport_leaving ) && !is_true( self.codport_in_water ) )
		{
			self SetPlayerCollision( 1 );
			// Black Ops II's traversal script turns him noclip and back only at its own end; one cut short left
			// him walking through rocks, walls and players (v167 screenshot: half inside a rock).
			if ( !is_true( self.is_traversing ) && !is_true( self.codport_in_setpiece ) )
			{
				self traversemode( "gravity" );
			}
		}
		if ( flag( "wait_and_revive" ) )
		{
			wait 0.5;
			continue;
		}
		if ( !is_true( self.codport_leaving ) && IsDefined( self.favoriteenemy ) )
		{
			height = abs( self.favoriteenemy.origin[2] - self.origin[2] );
			roof = self maps\mp\zombies\_zm_zonemgr::entity_in_zone( "residence_roof_zone" );
			near = height < 24 && !is_true( self.codport_angry ) && !roof;
		}
		if ( near )
		{
			self.pathenemyfightdist = 96;
			self.meleeattackdist = 96;
			self.goalradius = 90;
			self.custom_goalradius_override = 90;
		}
		else
		{
			self.pathenemyfightdist = 48;
			self.meleeattackdist = 48;
			self.goalradius = 32;
			self.custom_goalradius_override = 32;
		}
		wait 0.5;
	}
}

// Where a state's own motion has to start for it to end here: stock zm_move's getanimendpos, run
// backwards.
codport_george_back_off( state )
{
	emerge = self getanimfromasd( state, 0 );
	if ( !IsDefined( emerge ) )
	{
		return;
	}
	offset = self localtoworldcoords( getmovedelta( emerge, 0, 1 ) ) - self.origin;
	if ( LengthSquared( offset ) < 1 )
	{
		return;
	}
	self codport_george_tp( self.origin - offset, "rise back-off" );
}

// A setpiece can end off the floor -- or in it; he walks from the ground at his feet, as a stock
// riser does. Sunk into a slope (v107: "george can randomly go out of bounds or like under the
// map", only his head above the snow) the trace from his knees starts inside the ground, so the
// ground is looked for again from above his head.
codport_george_to_ground( up_only )
{
	trace = groundtrace( self.origin + ( 0, 0, 16 ), self.origin - ( 0, 0, 512 ), 0, self );
	if ( trace[ "fraction" ] > 0 && trace[ "fraction" ] < 1 )
	{
		// Down only where it was always done, after he rises: a ground trace passes through the walkways'
		// models, and pulling him down to what lies below put him under the map (v108).
		if ( !is_true( up_only ) && self.origin[2] - trace[ "position" ][2] > 8 )
		{
			self codport_george_tp( trace[ "position" ], "ground down" );
		}
		return;
	}
	// Only from inside the ground: with nothing under him the trace ends at 1 and he is left alone.
	if ( trace[ "fraction" ] > 0 )
	{
		return;
	}
	above = groundtrace( self.origin + ( 0, 0, 80 ), self.origin - ( 0, 0, 16 ), 0, self );
	if ( above[ "fraction" ] > 0 && above[ "fraction" ] < 1 && above[ "position" ][2] - self.origin[2] > 8 )
	{
		self codport_george_tp( above[ "position" ], "ground up" );
	}
}

// While he chases, he is kept out of the ground; not in the sea, where he sinks on purpose, nor
// while he leaves or plays a setpiece.
codport_george_ground_watch()
{
	self endon( "death" );
	for ( ;; )
	{
		wait 0.5;
		// Nothing while something else moves him: a climb (its own script owns his height), the rise, the sink,
		// the water, his departure or an animation.
		if ( is_true( self.codport_in_water ) || is_true( self.codport_leaving ) || is_true( self.codport_in_setpiece )
			|| is_true( self.is_traversing ) || is_true( self.codport_rising ) || is_true( self.codport_submerging ) )
		{
			continue;
		}
		self traversemode( "gravity" );
		self codport_george_to_ground( 1 );
	}
}

// When the black screen lifts: the moment the map's coast_director_fx fires his intro exploder (900).
codport_george_intro_clock()
{
	flag_wait( "initial_blackscreen_passed" );
	level.codport_intro_time = GetTime();
}

codport_george_rise()
{
	self endon( "death" );
	// Held off the wall guard from the back-off under the water until the emerge has ended.
	self.codport_rising = 1;
	surface = self.origin;
	// Black Ops' coast_director_water_rise: the emerge carries him up out of the sea and forward onto
	// his spawn point (82 and 295 units), so it starts that far back under the water. Played from
	// the spawn point itself it left him standing in the air above it (zombie_coast v74: "George
	// randomly floating after spawning in").
	if ( IsDefined( self.codport_boss_tree ) )
	{
		self codport_george_back_off( "zm_boss_emerge" );
	}
	// Black Ops' coast_director_water_rise: his glow in the sea where he will surface, the bubbling
	// (zmb_director_bubble_effect), and only then the burst, with him hidden until it. His first
	// entrance bubbles about 7.5 seconds (the round's 8.5 in all); a return, Black Ops' one second.
	water = ( self.origin[0], self.origin[1], surface[2] );
	bubble = 1;
	if ( is_true( level.codport_george_first_rise ) )
	{
		level.codport_george_first_rise = undefined;
		// The map's intro lightning (exploder 900: fx_zombie_boss_water_intro, with its electrical crack,
		// 8.5 and 11 seconds after the black screen lifts, at his water and his spawn point) is what he
		// rises in. Timed from the spawn it drifted with how late he spawned and he came up after it; so the
		// burst is set by the black screen, as the exploder is: 8.5 seconds after it.
		bubble = 7.5;
		if ( IsDefined( level.codport_intro_time ) )
		{
			bubble = 8.5 - ( GetTime() - level.codport_intro_time ) / 1000;
			if ( bubble < 1 )
			{
				bubble = 1;
			}
		}
	}
	self hide();
	playsoundatposition( "zmb_director_bubble_effect", water );
	for ( t = 0; t < bubble; t += 0.5 )
	{
		if ( IsDefined( level._effect[ "director_glow_docile" ] ) && t == 0 )
		{
			PlayFX( level._effect[ "director_glow_docile" ], water );
		}
		if ( IsDefined( level._effect[ "fx_zombie_boss_water_boil" ] ) && t - Int( t ) == 0 )
		{
			PlayFX( level._effect[ "fx_zombie_boss_water_boil" ], water );
		}
		wait 0.5;
	}
	self show();
	// The burst and the wake start where he actually is once the emerge has placed him, at the water
	// line: from the predicted start point they came up beside him (v115: "he don't spawn in the smoke").
	self thread codport_george_burst( surface[2] );
	self playsound( "zmb_director_exit_water" );
	if ( IsDefined( self.codport_boss_tree ) )
	{
		self codport_george_setpiece( "zm_boss_emerge" );
	}
	else
	{
		wait 1;
	}
	self codport_george_to_ground();
	self thread codport_george_ground_watch();
	// Risen from the sea he is inside the playable area, as a zombie that has climbed in or risen from the
	// ground is; without it Black Ops II's zombie logic still took him for one outside and sent him at the
	// windows' barriers, walking through their frames (v153 videos).
	self maps\mp\zombies\_zm_spawner::zombie_complete_emerging_into_playable_area();
	// The rise ends here, on both paths, once he stands placed and inside the playable area. Black Ops' rise
	// starts zombie_water_out, which takes him out of the water once ashore; the port's water flag stayed set
	// from the volume he rose in (v170 log: in_water for good), which kept him calm and the wall guard off.
	self.codport_in_water = undefined;
	self.codport_rising = undefined;
	self thread codport_george_eyes();
	self notify( "risen", "find_flesh" );
	// His voice: Black Ops' director AI ran the map's level.director_init_done (coast_director_init), which starts
	// level._audio_director_vox -- the intro lines on the notify below, the ambient laughs, "behind you". The
	// port's George never ran it, and in the port he never spoke or laughed (v178: "in bo1 i can clearly hear
	// george's voice lines and laughs"). Started once per George, before the notify it waits for.
	if ( IsDefined( level._audio_director_vox ) && !is_true( self.codport_vox_started ) )
	{
		self.codport_vox_started = 1;
		self [[ level._audio_director_vox ]]();
	}
	// Black Ops' director_zombie_enter_level: zombie_coast_amb starts his vocal loop on it.
	level notify( "audio_begin_director_vox" );
}

codport_george_burst( water_z )
{
	self endon( "death" );
	wait 0.1;
	// His body, not the animation's anchor: the emerge's first frames hold him away from the origin
	// it plays from, and the burst at the origin came up beside him (v117).
	body = self.origin;
	tag = self gettagorigin( "j_spinelower" );
	if ( IsDefined( tag ) )
	{
		body = tag;
	}
	water = ( body[0], body[1], water_z );
	if ( IsDefined( level._effect[ "director_water_burst" ] ) )
	{
		PlayFX( level._effect[ "director_water_burst" ], water );
	}
	self thread codport_george_water_trail( water );
}

// Black Ops' coast_director_water_rise_fx: the wake runs from the burst 295 units forward while he
// emerges.
codport_george_water_trail( water )
{
	if ( !IsDefined( level._effect[ "director_water_trail" ] ) )
	{
		return;
	}
	trail = Spawn( "script_model", water );
	trail.angles = self.angles;
	trail SetModel( "tag_origin" );
	wait 0.05;
	PlayFXOnTag( level._effect[ "director_water_trail" ], trail, "tag_origin" );
	forward = VectorNormalize( AnglesToForward( self.angles ) );
	trail MoveTo( water + ( forward[0] * 295, forward[1] * 295, 0 ), 3 );
	trail waittill( "movedone" );
	trail Delete();
}

codport_george_damage()
{
	self endon( "death" );
	self.codport_damage = 0;
	players = get_players();
	most = level.codport_george_max_damage * players.size;
	if ( most < level.codport_george_max_damage )
	{
		most = level.codport_george_max_damage;
	}
	state = 0;
	while ( 1 )
	{
		self waittill( "damage", amount, attacker );
		self.health = self.maxhealth;
		if ( is_true( self.codport_leaving ) )
		{
			continue;
		}
		if ( !is_true( self.codport_zombies_released ) )
		{
			self.codport_zombies_released = 1;
			self notify( "director_spawn_zombies" );
		}
		if ( !is_true( self.codport_angry ) && !is_true( self.codport_in_water ) && !is_true( self.codport_humangun_calm ) )
		{
			self.codport_aggro_pending = 1;
			self notify( "codport_george_aggro" );
		}
		self.codport_damage = self.codport_damage + amount;
		if ( is_true( self.codport_in_water ) )
		{
			self thread codport_george_scream_in_water();
		}
		// Black Ops' director_watch_damage: the lamp follows his damage alone, calm or angry -- docile until his first
		// hit, then full, damaged at a third and blinking at two thirds -- and never goes back while he is on the map.
		// The port lit it only while he was angry and put it back to docile whenever he calmed, so the colour seemed
		// never to change with his health (tester list: "stage light doesn't change color as his health decreases").
		if ( !is_true( self.codport_lit ) )
		{
			self.codport_lit = 1;
			self thread codport_george_light( 1 + state );
		}
		if ( state < 1 && self.codport_damage >= most * 0.33 )
		{
			state = 1;
			self.codport_damage_state = state;
			self thread codport_george_say( "vox_director_pain_yell" );
			self thread codport_george_setpiece( "zm_boss_stumble" );
			self thread codport_george_light( 1 + state );
		}
		else if ( state < 2 && self.codport_damage >= most * 0.66 )
		{
			state = 2;
			self.codport_damage_state = state;
			self thread codport_george_say( "vox_director_pain_yell" );
			self thread codport_george_setpiece( "zm_boss_stumble" );
			self thread codport_george_light( 1 + state );
		}
		if ( self.codport_damage >= most )
		{
			self thread codport_george_defeated();
			return;
		}
	}
}

codport_george_anger()
{
	self endon( "death" );
	while ( 1 )
	{
		// A shot during his calm-down animation came while nothing listened, and was lost.
		if ( !is_true( self.codport_aggro_pending ) )
			self waittill( "codport_george_aggro" );
		self.codport_aggro_pending = undefined;
		if ( !self codport_george_can_be_angry() )
		{
			continue;
		}
		self.codport_angry = 1;
		self notify( "director_spawn_zombies" );
		self playsound( "zmb_director_light_start" );
		self thread codport_george_say( "vox_director_angered" );
		// The lamp is left alone: Black Ops changes it on damage only (codport_george_damage).
		// The rage animation is owed: refused while another action plays, it is tried again as long as he is
		// still angry.
		while ( is_true( self.codport_angry ) && self codport_george_can_be_angry() )
		{
			// The slamming rage (enrage_start_slamground) lands its wrench like a slam: Black Ops' activation
			// installs groundhit_watcher on it (v174: "when he jumps and slams nothing happens"). The other rage
			// variants have no wrench_hit, so the watcher simply ends with the animation.
			self.codport_slam_landed = undefined;
			self thread codport_george_slam_marker();
			self thread codport_george_zombify_marker();
			self thread codport_george_scream_marker();
			// A slamming rage only: the state also holds the scream (enrage_start_scream, substate 1), which has no
			// wrench_hit, and he ran off without slamming (v180 list). Black Ops' activation plays enrage_start or
			// enrage_start_a (both slam); substates 0, 2 and 3 are the slams (codport/bo2/boss_tree.py).
			slams = [];
			count = self getanimsubstatecountfromasd( "zm_boss_enrage" );
			for ( n = 0; n < count; n++ )
			{
				if ( n != 1 )
					slams[slams.size] = n;
			}
			if ( slams.size > 0 )
				self.codport_custom_substate = slams[RandomInt( slams.size )];
			self.codport_screamed = undefined;
			played = self codport_george_setpiece( "zm_boss_enrage" );
			self.codport_custom_substate = undefined;
			self notify( "codport_slam_done" );
			if ( played )
			{
				// The scream's note never came: the stun lands at the rage's end instead of not at all.
				if ( !is_true( self.codport_screamed ) && is_true( self.codport_angry ) && self codport_george_can_be_angry() )
				{
					codport_george_blur();
				}
				self.codport_screamed = undefined;
				break;
			}
			wait 0.25;
		}
		// A calm that came during the rage stands (it was only an event, missed while the animation played,
		// and a later sprint could overrule his departure).
		if ( is_true( self.codport_angry ) && self codport_george_can_be_angry() )
		{
			// The scream note never came (a rage variant without it): zombified anyway once the rage is over.
			self codport_george_body( 1 );
			self codport_george_setpiece( "zm_boss_walk_to_sprint" );
			// A calm or a departure during the transition stands.
			if ( is_true( self.codport_angry ) && self codport_george_can_be_angry() )
			{
				self set_zombie_run_cycle( "sprint" );
				self.codport_sprint_ready = 1;
			}
		}
		while ( is_true( self.codport_angry ) && self codport_george_can_be_angry() )
		{
			wait 0.05;
		}
		self.codport_angry = undefined;
		self.codport_sprint_ready = undefined;
		// Black Ops' director_transition( "walk" ): the sprint-to-walk animation, his body swapped back on its
		// swap_fx note under a water burst (director_sprint2walk_watcher); without it, at once.
		if ( !is_true( self.codport_leaving ) && !is_true( self.codport_in_water ) )
		{
			self thread codport_george_swap_marker();
			self codport_george_setpiece( "zm_boss_sprint_to_walk" );
			self notify( "codport_swap_done" );
		}
		self codport_george_body( 0 );
		if ( !is_true( self.codport_leaving ) )
		{
			self set_zombie_run_cycle( "walk" );
		}
	}
}

// Black Ops' delayed_zombie_eye_glow, again: stock's glow is set half a second after he spawns, while the rise
// still hides him under the water, and a new body loses what was played on the old one (v163: "the light in
// his eyes is gone entirely"). Off, a network frame, on: the client plays the eyes afresh on the body he has.
codport_george_eyes()
{
	self endon( "death" );
	self notify( "codport_george_eyes" );
	self endon( "codport_george_eyes" );
	self maps\mp\zombies\_zm_spawner::zombie_eye_glow_stop();
	wait_network_frame();
	self maps\mp\zombies\_zm_spawner::zombie_eye_glow();
}

// His body's model, calm or zombified.
codport_george_model( zombified )
{
	name = "c_zom_george_romero_light_fb";
	if ( zombified )
	{
		name = "c_zom_george_romero_zombiefied_fb";
	}
	return name;
}

// Black Ops' director_zombified_watcher: his body turns zombified on the rage's scream_a note.
codport_george_zombify_marker()
{
	self endon( "death" );
	self endon( "codport_slam_done" );
	self waittillmatch( "boss_anim", "scream_a" );
	if ( is_true( self.codport_angry ) && self codport_george_can_be_angry() )
	{
		self codport_george_body( 1 );
	}
}

// Black Ops' scream_a_watcher: the rage's scream (its scream_a note) stuns every player -- the client's "ZDA"
// earthquake and director_blur's electrocution shell shock, 1.7 seconds, wherever they are. The port only swapped
// his body on the note (tester list: "George doesn't apply the screen stun effect when shot").
codport_george_scream_marker()
{
	self endon( "death" );
	self endon( "codport_slam_done" );
	self waittillmatch( "boss_anim", "scream_a" );
	if ( is_true( self.codport_angry ) && self codport_george_can_be_angry() )
	{
		self.codport_screamed = 1;
		codport_george_blur();
		// Black Ops' director_zombie_sprint_watcher, on the same note: from round 6 the scream also sends the
		// zombies in front of him to the fast sprint, up to the usual two.
		if ( level.round_number >= 6 )
		{
			self codport_george_activation_buff();
		}
	}
}

codport_george_activation_buff()
{
	saved = self.codport_buff;
	self.codport_buff = "speed";
	zombies = self codport_george_buff_targets();
	self.codport_buff = saved;
	count = level.codport_george_max_speed_buff - codport_george_speed_buffed();
	for ( i = 0; i < zombies.size && i < count; i++ )
	{
		if ( IsDefined( zombies[i] ) && IsAlive( zombies[i] ) )
		{
			zombies[i] thread codport_zombie_speed_buff();
		}
	}
	if ( zombies.size > 0 && count > 0 )
	{
		self thread codport_george_say( "vox_director_speed_buff" );
	}
}

// Black Ops' director_blur, with the earthquake and rumble its "ZDA" client notify played.
codport_george_blur()
{
	players = get_players();
	for ( i = 0; i < players.size; i++ )
	{
		players[i] ShellShock( "electrocution", 1.7, true );
		players[i] playrumbleonentity( "explosion_generic" );
		Earthquake( 0.4, 1.7, players[i].origin, 1000 );
	}
}

// Black Ops' director_zombie_choose_run keeps his walk while calm and his sprint while angry, every frame. The
// port set them once, at each change, and anything else that set his run cycle afterwards stood: Black Ops II's
// spawn function (zombie_spawn_init, the round's speed) or the water's slow and restore. Back from the sea in a
// later round he ran for good, through water and the V-R11 alike (tester list). Not during his own animations,
// his departure, a traversal or the water, which choose his movement themselves.
codport_george_run_keeper()
{
	self endon( "death" );
	for ( ;; )
	{
		wait 0.5;
		if ( is_true( self.codport_leaving ) || is_true( self.codport_in_setpiece ) || is_true( self.is_traversing )
			|| is_true( self.codport_rising ) || is_true( self.codport_submerging ) || is_true( self.codport_debug_frozen )
			|| is_true( self.codport_debug_cycle ) )
		{
			continue;
		}
		want = "walk";
		if ( is_true( self.codport_angry ) && self codport_george_can_be_angry() && is_true( self.codport_sprint_ready ) )
		{
			want = "sprint";
		}
		if ( !IsDefined( self.zombie_move_speed ) || self.zombie_move_speed != want )
		{
			self set_zombie_run_cycle( want );
		}
	}
}

codport_george_swap_marker()
{
	self endon( "death" );
	self endon( "codport_swap_done" );
	self waittillmatch( "boss_anim", "swap_fx" );
	self codport_george_body( 0 );
}

// 1: zombified (angry), 0: his normal lit body. Calming, Black Ops' director_sprint2walk_watcher swaps back
// with a small water burst at swap_fx; the sprint-to-walk animation is not carried, so the swap is at once.
codport_george_body( zombified )
{
	if ( is_true( self.codport_zombified ) == zombified )
	{
		return;
	}
	self.codport_zombified = zombified;
	self setmodel( codport_george_model( zombified ) );
	self thread codport_george_eyes();
	if ( zombified )
	{
		return;
	}
	if ( IsDefined( level._effect[ "director_water_burst_sm" ] ) )
	{
		PlayFX( level._effect[ "director_water_burst_sm" ], self.origin );
	}
}

codport_george_can_be_angry()
{
	return !is_true( self.codport_leaving ) && !is_true( self.codport_in_water ) && !is_true( self.codport_humangun_calm )
		&& !is_true( self.codport_rising );
}

// Calm is a state the anger loop reads, and the event only wakes it.
codport_george_request_calm()
{
	self.codport_angry = undefined;
	self.codport_aggro_pending = undefined;
	self notify( "codport_george_calm" );
}

// Black Ops' director lamp (zombie_director_light_update): docile while calm; angry it burns full, then
// damaged at a third of his damage and blinking at two thirds. Black Ops played it on the client from an
// actor client flag; Black Ops II zombies registers no actor flags of its own and the lamp never lit
// (zombie_coast v163: "orange eyes but no blue light"), so the server plays it, on a tag_origin linked to
// the club's tag_light, swapped for the next state's effect at each change.
codport_george_light( target )
{
	self endon( "death" );
	names = [];
	names[0] = "director_weapon_docile";
	names[1] = "director_weapon_light_big";
	names[2] = "director_weapon_light";
	names[3] = "director_weapon_light_blink";
	if ( target < 0 || target >= names.size || !IsDefined( level._effect[ names[target] ] ) )
	{
		return;
	}
	// The same state asked for again is left alone, before anything is cancelled: cancelling first killed a
	// request still waiting its network frame, and this check then returned with a lamp and no light.
	if ( IsDefined( self.codport_light_state ) && self.codport_light_state == target && IsDefined( self.codport_light_ent ) )
	{
		return;
	}
	self notify( "codport_george_light" );
	self endon( "codport_george_light" );
	self.codport_light_state = target;
	if ( IsDefined( self.codport_light_ent ) )
	{
		self.codport_light_ent Delete();
	}
	else
	{
		self thread codport_george_light_cleanup();
	}
	ent = Spawn( "script_model", self GetTagOrigin( "tag_light" ) );
	ent.angles = self GetTagAngles( "tag_light" );
	ent SetModel( "tag_origin" );
	ent LinkTo( self, "tag_light" );
	self.codport_light_ent = ent;
	// Black Ops' director_add_weapon: the lamp hums (zmb_director_light_docile_loop) until it starts to blink.
	if ( target < 3 )
	{
		ent PlayLoopSound( "zmb_director_light_docile_loop", 2 );
	}
	wait_network_frame();
	if ( IsDefined( ent ) )
	{
		PlayFXOnTag( level._effect[ names[target] ], ent, "tag_origin" );
	}
}

// An in-place setpiece held where it began: zonly_physics did not stop animscripted's root motion, and the
// light slam still carried him through the player and the wall behind ("smack his light down and run through
// the player and whatever is behind the player", v164). Only his height follows the animation.
codport_george_hold( start )
{
	self endon( "death" );
	while ( is_true( self.codport_in_setpiece ) )
	{
		if ( Distance2DSquared( self.origin, start ) > 1 )
		{
			self codport_george_tp( ( start[0], start[1], self.origin[2] ), "anim hold" );
		}
		wait 0.05;
	}
}

// Players can shove him (an actor has no "unpushable" in Black Ops II; its own boss Brutus is only a wider
// capsule), and a shove can carry him through a wall (v167: "it'll push him around me and then he can still
// phase through the wall"). Ten times a second: if the straight line from where he last stood clear to where
// he is now passes through world geometry, he was pushed through it and goes back.
codport_george_wall_guard()
{
	self endon( "death" );
	last = self.origin;
	resync = 1;
	messaged = 0;
	while ( 1 )
	{
		wait 0.05;
		// Deliberate motion is not checked, and its end is a new baseline, not a breach: the rise and the sink
		// carry him through the shore, and a traversal belongs to Black Ops II's traversal script, which alone
		// clears is_traversing and restores his collision.
		if ( is_true( self.codport_leaving ) || is_true( self.codport_in_water ) || is_true( self.codport_rising )
			|| is_true( self.codport_submerging ) || is_true( self.is_traversing ) )
		{
			resync = 1;
			continue;
		}
		if ( is_true( level.codport_george_guard_off ) )
		{
			resync = 1;
			continue;
		}
		// A move made on purpose elsewhere (the stuck watchdog, codport_ai_unstick) is a new baseline: taken
		// for a breach, the guard put him straight back where he was stuck (v188 log: three rescues in a row
		// from (1148, -2113)).
		if ( is_true( self.codport_guard_resync ) )
		{
			self.codport_guard_resync = undefined;
			resync = 1;
			continue;
		}
		// Nor at a traversal's ends: the steps onto and off one cross its rail or ledge before Black Ops II's
		// script sets is_traversing, and the guard took them for a wall (zombie_coast's gangway, (-324, -1367, 398):
		// "george is stuck here").
		if ( self codport_george_near_traversal() )
		{
			resync = 1;
			continue;
		}
		here = self.origin;
		if ( resync )
		{
			resync = 0;
			last = here;
			continue;
		}
		if ( DistanceSquared( here, last ) < 1 )
		{
			continue;
		}
		// A wall stops both knee and chest height; stairs pass both. Knee height alone was low debris and snowy
		// props his path runs over, and snapping him back off them held him in place on open ground ("george
		// gets randomly stuck while just walking on land", v181).
		if ( codport_george_clear( last, here, 30 ) || codport_george_clear( last, here, 55 ) )
		{
			last = here;
			continue;
		}
		self codport_george_tp( last, "wall guard" );
	}
}

codport_george_near_traversal()
{
	// A traversal's start node names its animscript; its end node is "End" by type.
	nodes = GetNodesInRadius( self.origin, 96, 0, 128 );
	for ( i = 0; i < nodes.size; i++ )
	{
		if ( IsDefined( nodes[i].animscript ) || nodes[i].type == "Begin" || nodes[i].type == "End" )
			return true;
	}
	return false;
}

codport_george_clear( from, to, height )
{
	// A thin line, not a box: the player's 30-unit box caught door frames and the lighthouse stair's centre
	// column (v172 log: 108 snaps in one doorway, 130 on the spiral stairs). A bullet line skips him and every
	// character and stops on walls, rocks, railings and banisters (the ported props stop bullets, as in
	// Black Ops).
	return BulletTracePassed( from + ( 0, 0, height ), to + ( 0, 0, height ), 0, self );
}

// Black Ops' return: after a defeat or by chance two rounds' ends, otherwise one to five minutes. The debug
// menu's "George: return now" (level notify codport_debug_george_now) cuts it short.
codport_george_return_wait( defeated )
{
	level endon( "codport_debug_george_now" );
	if ( is_true( defeated ) || RandomInt( 100 ) > 50 )
	{
		level waittill( "between_round_over" );
		wait 1;
		level waittill( "between_round_over" );
	}
	else
	{
		wait RandomIntRange( 60, 300 );
	}
}

// The debug menu's George page (scripts/zm/codport_debug.gsc) sends him notify( "codport_debug", command ).
codport_george_debug_listen()
{
	self endon( "death" );
	while ( 1 )
	{
		self waittill( "codport_debug", cmd );
		switch ( cmd )
		{
			case "anger":
				self.codport_aggro_pending = 1;
			self notify( "codport_george_aggro" );
				break;
			case "calm":
				self codport_george_request_calm();
				break;
			case "slam":
				self thread codport_george_slam();
				break;
			case "stumble":
				self thread codport_george_setpiece( "zm_boss_stumble" );
				break;
			case "idle":
				// His idle state: one of his two idles at random, the second his lamp slapped into his hand.
				self thread codport_george_idle( RandomInt( 2 ) );
				break;
			case "leave":
				if ( !is_true( self.codport_leaving ) )
				{
					self thread codport_george_leave( 0 );
				}
				break;
			case "defeat":
				if ( !is_true( self.codport_leaving ) )
				{
					self thread codport_george_defeated();
				}
				break;
			case "light":
				next = 0;
				if ( IsDefined( self.codport_light_state ) )
				{
					next = self.codport_light_state + 1;
				}
				if ( next > 3 )
				{
					next = 0;
				}
				self thread codport_george_light( next );
				break;
			// Collision width trials from the debug menu (v170: he gets inside rocks a zombie is stopped by).
			// Speed trials: does he get into rocks only at his sprint?
			// A trial cycle holds until the next one; walk hands him back to his own choice (codport_george_run_keeper).
			case "cycle_walk":
				self.codport_debug_cycle = undefined;
				self set_zombie_run_cycle( "walk" );
				break;
			case "cycle_run":
				self.codport_debug_cycle = 1;
				self set_zombie_run_cycle( "run" );
				break;
			case "cycle_sprint":
				self.codport_debug_cycle = 1;
				self set_zombie_run_cycle( "sprint" );
				break;
			// His body is about 94 units tall; a zombie's 72-unit box let close shots pass over it to his head.
			case "phys_tall":
				self setphysparams( 15, 0, 96 );
				break;
			case "phys15":
				self setphysparams( 15, 0, 72 );
				break;
			case "phys20":
				self setphysparams( 20, 0, 72 );
				break;
			case "phys25":
				self setphysparams( 25, 0, 72 );
				break;
			case "freeze":
				self.codport_debug_frozen = !is_true( self.codport_debug_frozen );
				if ( self.codport_debug_frozen )
				{
					self thread codport_george_debug_freeze();
				}
				break;
		}
	}
}

codport_george_debug_freeze()
{
	self endon( "death" );
	// Fully frozen, for looking at him: held on the spot in his idle, blind to players, no swing, and every
	// action of his refused (they all take the action lock first).
	spot = self.origin;
	self.codport_action_busy = 1;
	self.ignoreall = 1;
	self.meleeattackdist = 0;
	self.pathenemyfightdist = 0;
	self animmode( "zonly_physics" );
	next_idle = 0;
	while ( is_true( self.codport_debug_frozen ) )
	{
		self setgoalpos( spot );
		if ( DistanceSquared( self.origin, spot ) > 4 )
		{
			self codport_george_tp( spot, "debug freeze" );
		}
		if ( GetTime() >= next_idle && self hasanimstatefromasd( "zm_idle" ) )
		{
			self animscripted( spot, self.angles, "zm_idle" );
			next_idle = GetTime() + 1500;
		}
		wait 0.05;
	}
	self stopanimscripted();
	self animmode( "normal" );
	self.ignoreall = 0;
	self.codport_action_busy = undefined;
}

// Black Ops' DIRECTOR_DEATH client flag (zombie_director_death): from his defeat until he is gone, blue lightning
// on j_neck and J_SpineLower; the lamp takes the defeat glow. Never played in the port (v163: "no blue light or
// blue lightning"). On the server, as his lamp is; deleting him ends it.
codport_george_defeat_fx()
{
	self endon( "death" );
	if ( is_true( self.codport_defeat_fx ) )
	{
		return;
	}
	self.codport_defeat_fx = 1;
	if ( IsDefined( level._effect[ "director_death_head" ] ) )
	{
		PlayFXOnTag( level._effect[ "director_death_head" ], self, "j_neck" );
	}
	if ( IsDefined( level._effect[ "director_death_torso" ] ) )
	{
		PlayFXOnTag( level._effect[ "director_death_torso" ], self, "J_SpineLower" );
	}
	if ( IsDefined( self.codport_light_ent ) && IsDefined( level._effect[ "director_death_weapon" ] ) )
	{
		self notify( "codport_george_light" );
		PlayFXOnTag( level._effect[ "director_death_weapon" ], self.codport_light_ent, "tag_origin" );
	}
}

// Every position correction goes through here, tagged with its reason, so a visible snap names its own cause
// (codport_debug_george: one line a second per reason, with how far he was moved; level.codport_george_tp counts all).
codport_george_tp( pos, reason )
{
	moved = Distance( self.origin, pos );
	self forceteleport( pos, self.angles );
	if ( !IsDefined( level.codport_george_tp ) )
	{
		level.codport_george_tp = [];
	}
	if ( !IsDefined( level.codport_george_tp[ reason ] ) )
	{
		level.codport_george_tp[ reason ] = 0;
	}
	level.codport_george_tp[ reason ]++;
	if ( !GetDvarInt( "codport_debug_george" ) )
	{
		return;
	}
	if ( !IsDefined( self.codport_tp_said ) )
	{
		self.codport_tp_said = [];
	}
	if ( IsDefined( self.codport_tp_said[ reason ] ) && GetTime() - self.codport_tp_said[ reason ] < 1000 )
	{
		return;
	}
	self.codport_tp_said[ reason ] = GetTime();
	IPrintLn( "george moved back (" + reason + ") " + int( moved ) + " units, total " + level.codport_george_tp[ reason ] );
}

// Black Ops' director_scream_in_water: shot while he stands in the sea he yells and rears up (the nuke
// react), and 2.6 seconds in every player's screen shakes (the client's "ZDA" earthquake and rumble).
codport_george_scream_in_water()
{
	self endon( "death" );
	if ( is_true( self.codport_water_scream ) || is_true( self.codport_leaving ) )
	{
		return;
	}
	self.codport_water_scream = 1;
	self thread codport_george_say( "vox_director_pain_yell" );
	self thread codport_george_scream_shake();
	self codport_george_setpiece( "zm_boss_nuke_react" );
	wait 3;
	self.codport_water_scream = undefined;
}

codport_george_scream_shake()
{
	self endon( "death" );
	// Black Ops' director_scream_delay: 2.6 seconds in, "ZDA" and director_blur's shell shock for every player.
	wait 2.6;
	codport_george_blur();
}

codport_george_light_cleanup()
{
	self waittill( "death" );
	if ( IsDefined( self.codport_light_ent ) )
	{
		self.codport_light_ent Delete();
	}
}

// Black Ops' director_activation_hit_player: a swing that lands angers him (Black Ops II's player damage
// sends the attacker "hit_player"). Standing near him no longer does: the 72-unit stand-in angered him
// through walls.
// Black Ops' director_melee_miss, for Black Ops II's zm_melee melee_miss_func.
codport_george_melee_miss()
{
	self endon( "death" );
	if ( !IsDefined( self.enemy ) || !IsPlayer( self.enemy ) || !IsAlive( self.enemy ) )
	{
		return;
	}
	d = Distance( self.origin, self.enemy.origin );
	height = abs( self.enemy.origin[2] - self.origin[2] );
	if ( d <= self.meleeattackdist && height < 96 )
	{
		// Logged for the tester list's "George can hit players from an unreasonable distance" (console_zm.log).
		println( "codport george: swing missed, hit by reach at " + int( d ) + " units (reach " + self.meleeattackdist
			+ ", angry " + is_true( self.codport_angry ) + ")" );
		self.enemy DoDamage( self.meleedamage, self.origin, self, self, "none", "MOD_MELEE" );
		self notify( "hit_player" );
	}
}

codport_george_hit_watch()
{
	self endon( "death" );
	while ( 1 )
	{
		self waittill( "hit_player" );
		if ( !is_true( self.codport_angry ) && self codport_george_can_be_angry() )
		{
			self.codport_aggro_pending = 1;
			self notify( "codport_george_aggro" );
		}
	}
}

codport_george_strike_watch()
{
	self endon( "death" );
	while ( 1 )
	{
		wait 0.5;
		if ( is_true( self.codport_angry ) || is_true( self.codport_leaving ) || is_true( self.codport_in_water ) || is_true( self.codport_humangun_calm ) )
		{
			continue;
		}
		players = get_players();
		for ( i = 0; i < players.size; i++ )
		{
			if ( is_player_valid( players[i] ) && DistanceSquared( self.origin, players[i].origin ) < level.codport_george_strike_range * level.codport_george_strike_range )
			{
				self.codport_aggro_pending = 1;
			self notify( "codport_george_aggro" );
				break;
			}
		}
	}
}

codport_george_groundhit()
{
	self endon( "death" );
	// One cooldown for both slams, this one and the electric buff's (each kept its own and they could slam
	// back to back).
	self.codport_next_groundhit = GetTime() + level.codport_george_groundhit_delay;
	radius = level.codport_george_groundhit_radius;
	while ( 1 )
	{
		wait 0.25;
		if ( !is_true( self.codport_angry ) || is_true( self.codport_leaving ) || is_true( self.codport_in_water )
			|| is_true( self.codport_action_busy ) || flag( "wait_and_revive" ) || GetTime() < self.codport_next_groundhit )
		{
			continue;
		}
		players = get_players();
		struck = [];
		for ( i = 0; i < players.size; i++ )
		{
			p = players[i];
			if ( !is_player_valid( p ) || p getstance() == "prone" )
			{
				continue;
			}
			if ( DistanceSquared( self geteye(), p geteye() ) > radius * radius )
			{
				continue;
			}
			if ( !BulletTracePassed( self geteye(), p geteye(), 0, undefined ) )
			{
				continue;
			}
			struck[ struck.size ] = p;
		}
		if ( struck.size == 0 )
		{
			continue;
		}
		// The players in reach only decide whether he slams; what the slam does is worked out where the wrench
		// lands (codport_george_slam). Black Ops' groundhit_watcher hurts nobody directly: its RadiusDamage and
		// DoDamage are commented out, and the burst electrifies.
		if ( !self codport_george_slam() )
		{
			continue;
		}
		self.codport_next_groundhit = GetTime() + level.codport_george_groundhit_delay;
	}
}

// One ground slam: the animation, and on its wrench_hit (Black Ops' groundhit_watcher) the sound, the shake and
// the electric burst, worked out for whoever is in reach at that moment rather than when he wound up. If the
// note never arrives the burst comes at the animation's end. 0 if the slam was refused.
codport_george_slam()
{
	if ( is_true( self.codport_action_busy ) )
	{
		return 0;
	}
	self thread codport_george_say( "vox_director_slam" );
	self.codport_slam_landed = undefined;
	self thread codport_george_slam_marker();
	played = self codport_george_setpiece( "zm_boss_groundhit" );
	self notify( "codport_slam_done" );
	if ( played && !is_true( self.codport_slam_landed ) )
	{
		self codport_george_slam_impact();
	}
	return played;
}

codport_george_slam_marker()
{
	self endon( "death" );
	self endon( "codport_slam_done" );
	self waittillmatch( "boss_anim", "wrench_hit" );
	if ( is_true( self.codport_action_busy ) && !is_true( self.codport_leaving ) && !is_true( self.codport_in_water ) )
	{
		self.codport_slam_landed = 1;
		self codport_george_slam_impact();
	}
}

codport_george_slam_impact()
{
	self playsound( "zmb_director_ground_hit" );
	Earthquake( 0.5, 1.0, self.origin, level.codport_george_groundhit_radius * 2 );
	self codport_george_electrify_area();
}

// Black Ops' director_zombie_check_for_buff: every few seconds he either screams the zombies in front
// of him into a sprint (from round 6, two at a time), or -- angry, his slam ready, half the time --
// slams the ground and electrifies the zombies around him. Five seconds' rest per zombie buffed.
codport_george_buffs()
{
	self endon( "death" );
	wait 5;
	self codport_george_choose_buff();
	while ( 1 )
	{
		wait 1;
		// Not while everyone waits out a solo Quick Revive away from the player (Black Ops' coast_director_find_exit_point:
		// disable_buff).
		if ( is_true( self.codport_leaving ) || is_true( self.codport_in_water ) || is_true( self.codport_humangun_calm )
			|| flag( "wait_and_revive" ) )
		{
			continue;
		}
		if ( self.codport_buff == "speed" && ( level.round_number < 6 || codport_george_speed_buffed() >= level.codport_george_max_speed_buff ) )
		{
			self codport_george_choose_buff();
			wait 2;
			continue;
		}
		zombies = self codport_george_buff_targets();
		if ( zombies.size == 0 )
		{
			continue;
		}
		if ( self.codport_buff == "electric" )
		{
			if ( GetTime() < self.codport_next_groundhit || !self codport_george_slam() )
			{
				continue;
			}
			self.codport_next_groundhit = GetTime() + level.codport_george_groundhit_delay;
		}
		else
		{
			// Black Ops' speed buff screams (ai_zombie_boss_enrage_start_scream_coast): the rage state's second
			// animation. Without a substate the state's first, a slam, played: he smashed the ground with no
			// player near (tester list: "George randomly attacks the ground without a clear target").
			if ( self getanimsubstatecountfromasd( "zm_boss_enrage" ) > 1 )
			{
				self.codport_custom_substate = 1;
			}
			played = self codport_george_setpiece( "zm_boss_enrage" );
			self.codport_custom_substate = undefined;
			if ( !played )
			{
				continue;
			}
			self thread codport_george_say( "vox_director_speed_buff" );
			count = level.codport_george_max_speed_buff - codport_george_speed_buffed();
			for ( i = 0; i < zombies.size && i < count; i++ )
			{
				if ( IsDefined( zombies[i] ) && IsAlive( zombies[i] ) )
				{
					zombies[i] thread codport_zombie_speed_buff();
				}
			}
		}
		self codport_george_choose_buff();
		wait zombies.size * 5;
	}
}

// Black Ops' zombie_speed_buff: the fast sprint for good -- in the sea the map's water script holds it to a
// sprint by its speed_buff, and back on land gives the fast sprint again. The port marked only its own flag, so
// the water script took a buffed zombie for an ordinary one, and Black Ops II's last-zombie speed-up
// (zombie_speed_up: "sprint" for whatever is not exactly "sprint") put it back to a plain sprint (tester list:
// "super sprinters sometimes revert to regular sprinters"). Kept to the fast sprint on land, whatever set it.
codport_zombie_speed_buff()
{
	self endon( "death" );
	// Logged for the tester list's "super sprinters spawn naturally": every super sprinter is George's (console_zm.log).
	println( "codport george: speed buff on a zombie at " + self.origin + ", round " + level.round_number );
	self.codport_speed_buff = 1;
	self.speed_buff = 1;
	self.codport_move_state = undefined;
	self set_zombie_run_cycle( "super_sprint" );
	for ( ;; )
	{
		wait 0.5;
		if ( is_true( self.in_water ) || !is_true( self.has_legs ) || is_true( self.is_traversing ) || flag( "wait_and_revive" ) )
		{
			continue;
		}
		if ( !IsDefined( self.zombie_move_speed ) || self.zombie_move_speed != "super_sprint" || IsDefined( self.codport_move_state ) )
		{
			self.codport_move_state = undefined;
			self set_zombie_run_cycle( "super_sprint" );
		}
	}
}

codport_george_choose_buff()
{
	self.codport_buff = "speed";
	if ( is_true( self.codport_angry ) && ( !IsDefined( self.codport_next_groundhit ) || GetTime() >= self.codport_next_groundhit ) && RandomInt( 100 ) < 50 )
	{
		self.codport_buff = "electric";
	}
}

codport_george_speed_buffed()
{
	num = 0;
	zombies = GetAiSpeciesArray( level.zombie_team, "all" );
	for ( i = 0; i < zombies.size; i++ )
	{
		if ( is_true( zombies[i].codport_speed_buff ) )
		{
			num++;
		}
	}
	return num;
}

// Black Ops' director_zombie_can_buff: in front of him, on his level, in range, not already buffed.
codport_george_buff_targets()
{
	targets = [];
	range = level.codport_george_speed_buff_range;
	if ( self.codport_buff == "electric" )
	{
		range = level.codport_george_electric_buff_range;
	}
	forward = VectorNormalize( AnglesToForward( self.angles ) );
	zombies = GetAiSpeciesArray( level.zombie_team, "all" );
	for ( i = 0; i < zombies.size; i++ )
	{
		z = zombies[i];
		if ( z == self || is_true( z.is_director ) || is_true( z.ignoreme ) || !IsAlive( z ) )
		{
			continue;
		}
		if ( self.codport_buff == "electric" && is_true( z.electrified ) )
		{
			continue;
		}
		if ( self.codport_buff == "speed" && ( is_true( z.codport_speed_buff ) || is_true( z.in_water ) || is_true( z.ignore_speed_buff ) ) )
		{
			continue;
		}
		if ( abs( self.origin[2] - z.origin[2] ) > 72 || DistanceSquared( self.origin, z.origin ) > range * range )
		{
			continue;
		}
		if ( VectorDot( forward, VectorNormalize( z.origin - self.origin ) ) < 0.5 )
		{
			continue;
		}
		targets[ targets.size ] = z;
	}
	return targets;
}

// Black Ops' groundhit_watcher: zombies within 256 units he can see are electrified; players within
// 1024 on his level, in sight and on the ground, get a short shock.
codport_george_electrify_area()
{
	// Black Ops' groundhit_watcher: the slam's electric burst, on his origin (v78: "George doesn't
	// have his electricity when smacking down on you").
	if ( IsDefined( level._effect[ "director_groundhit" ] ) )
	{
		PlayFXOnTag( level._effect[ "director_groundhit" ], self, "tag_origin" );
	}
	origin = self geteye();
	zombies = GetAiSpeciesArray( level.zombie_team, "all" );
	for ( i = 0; i < zombies.size; i++ )
	{
		z = zombies[i];
		if ( z == self || is_true( z.is_director ) || is_true( z.electrified ) || !IsAlive( z ) )
		{
			continue;
		}
		if ( DistanceSquared( origin, z geteye() ) > level.codport_george_electric_buff_range * level.codport_george_electric_buff_range )
		{
			continue;
		}
		if ( !BulletTracePassed( origin, z geteye(), 0, undefined ) )
		{
			continue;
		}
		z thread codport_zombie_electrify();
	}
	players = get_players();
	for ( i = 0; i < players.size; i++ )
	{
		p = players[i];
		eye = p geteye();
		if ( DistanceSquared( origin, eye ) > level.codport_george_electrify_range * level.codport_george_electrify_range )
		{
			continue;
		}
		if ( abs( origin[2] - eye[2] ) > 96 || !p isonground() || !BulletTracePassed( origin, eye, 0, undefined ) )
		{
			continue;
		}
		// Logged for the tester list's "George can electrify a player's screen even when he's nowhere near them".
		println( "codport george: slam shocked a player at " + int( Distance( origin, eye ) ) + " units" );
		p thread codport_player_electrify();
	}
}

// Black Ops' zombie_set_electric_buff: the map client script's electrified look and loop, a melee on
// it shocks the player, and its death (zombie_clear_electric_buff) can drop the Max Ammo.
codport_zombie_electrify()
{
	self endon( "death" );
	self.electrified = 1;
	if ( IsDefined( level._ZOMBIE_ACTOR_FLAG_ELECTRIFIED ) )
	{
		self setclientflag( level._ZOMBIE_ACTOR_FLAG_ELECTRIFIED );
	}
	self playloopsound( "zmb_electric_zombie_loop" );
	self thread codport_zombie_electric_death();
	while ( 1 )
	{
		self waittill( "damage", amount, attacker, direction, point, method );
		if ( IsDefined( attacker ) && IsPlayer( attacker ) && IsDefined( method ) && method == "MOD_MELEE" )
		{
			attacker thread codport_player_electrify();
		}
	}
}

codport_zombie_electric_death()
{
	origin = self.origin;
	self waittill( "death", attacker, method );
	if ( IsDefined( self ) )
	{
		origin = self.origin;
		self stoploopsound( 3 );
	}
	if ( IsDefined( attacker ) && IsPlayer( attacker ) && IsDefined( method ) && method == "MOD_MELEE" )
	{
		attacker thread codport_player_electrify();
	}
	if ( !is_true( level.codport_george_max_ammo_available ) )
	{
		return;
	}
	if ( RandomInt( 100 ) < level.codport_george_max_ammo_chance )
	{
		level.codport_george_max_ammo_available = 0;
		level.codport_george_max_ammo_chance = level.codport_george_max_ammo_chance_default;
		level thread maps\mp\zombies\_zm_powerups::specific_powerup_drop( "full_ammo", origin );
		level notify( "codport_george_max_ammo_drop" );
	}
	else
	{
		level.codport_george_max_ammo_chance = level.codport_george_max_ammo_chance + level.codport_george_max_ammo_chance_inc;
	}
}

// Black Ops' player_electrify: a quarter second of shock, the zort, and the map client's flash.
codport_player_electrify()
{
	self endon( "death" );
	self endon( "disconnect" );
	if ( is_true( self.codport_electrified ) )
	{
		return;
	}
	self.codport_electrified = 1;
	self setelectrified( 0.25 );
	self shellshock( "electrocution", 0.5 );
	self playsound( "zmb_director_damage_zort" );
	if ( IsDefined( level._CF_PLAYER_ELECTRIFIED ) )
	{
		self setclientflag( level._CF_PLAYER_ELECTRIFIED );
	}
	wait 0.25;
	if ( IsDefined( level._CF_PLAYER_ELECTRIFIED ) )
	{
		self clearclientflag( level._CF_PLAYER_ELECTRIFIED );
	}
	self.codport_electrified = undefined;
}

// Black Ops' player_damage_watcher: a player an electrified zombie hits is shocked too.
codport_electric_player_watch()
{
	flag_wait( "initial_blackscreen_passed" );
	players = get_players();
	for ( i = 0; i < players.size; i++ )
	{
		players[i] thread codport_electric_player_damage();
	}
	while ( 1 )
	{
		level waittill( "connected", player );
		player thread codport_electric_player_damage();
	}
}

codport_electric_player_damage()
{
	self endon( "disconnect" );
	if ( is_true( self.codport_electric_watching ) )
	{
		return;
	}
	self.codport_electric_watching = 1;
	while ( 1 )
	{
		self waittill( "damage", amount, attacker );
		if ( IsDefined( attacker ) && !IsPlayer( attacker ) && is_true( attacker.electrified ) )
		{
			self thread codport_player_electrify();
		}
	}
}

// Black Ops' director_max_ammo_watcher: once the power is on, one to three rounds later an
// electrified zombie's death can drop a Max Ammo; after it does, four or five rounds more.
codport_george_max_ammo_watcher()
{
	level.codport_george_max_ammo_available = 0;
	level.codport_george_max_ammo_chance = level.codport_george_max_ammo_chance_default;
	flag_wait( "power_on" );
	next_round = level.round_number + RandomIntRange( 1, 4 );
	while ( 1 )
	{
		level waittill( "between_round_over" );
		if ( level.round_number >= next_round )
		{
			level.codport_george_max_ammo_available = 1;
			level waittill( "codport_george_max_ammo_drop" );
			next_round = level.round_number + RandomIntRange( 4, 6 );
		}
	}
}

codport_george_entered_water( trigger )
{
	self.codport_in_water = 1;
	self.codport_water_trigger = trigger;
	if ( is_true( self.codport_angry ) )
	{
		self codport_george_request_calm();
	}
}

codport_george_exited_water()
{
	self.codport_in_water = undefined;
	self.codport_water_trigger = undefined;
}

codport_george_water_point( near )
{
	best = undefined;
	best_dist = undefined;
	if ( !IsDefined( level.water ) )
	{
		return undefined;
	}
	points = [];
	for ( i = 0; i < level.water.size; i++ )
	{
		if ( !IsDefined( level.water[i].target ) )
		{
			continue;
		}
		point = getstruct( level.water[i].target, "targetname" );
		if ( IsDefined( point ) && check_point_in_enabled_zone( point.origin ) )
		{
			points[ points.size ] = point;
		}
	}
	if ( points.size == 0 )
	{
		return undefined;
	}
	if ( !IsDefined( near ) )
	{
		return points[ RandomInt( points.size ) ];
	}
	for ( i = 0; i < points.size; i++ )
	{
		d = DistanceSquared( near, points[i].origin );
		if ( !IsDefined( best_dist ) || d < best_dist )
		{
			best = points[i];
			best_dist = d;
		}
	}
	return best;
}

codport_george_defeated()
{
	self endon( "death" );
	self.codport_leaving = 1;
	self codport_george_request_calm();
	self thread codport_george_defeat_fx();
	// Black Ops' director_calmed: the ambience ends his vocal loop, the achievement script counts it.
	level notify( "director_submerging_audio" );
	level notify( "quiet_on_the_set_achieved" );
	self playsound( "vox_director_die" );
	self playsound( "zmb_director_die_2d" );
	forward = AnglesToForward( self.angles );
	// Black Ops' director_calmed(): the Wunderwaffe once the easter egg has been done before, the
	// Death Machine otherwise, and a free perk behind him. Black Ops II's powerup script gives the
	// same weapons (tesla_gun_zm, minigun_zm), which the port carries from Black Ops.
	if ( IsDefined( level.director_should_drop_special_powerup ) && [[ level.director_should_drop_special_powerup ]]() )
		level thread maps\mp\zombies\_zm_powerups::specific_powerup_drop( "tesla", self.origin );
	else
		level thread maps\mp\zombies\_zm_powerups::specific_powerup_drop( "minigun", self.origin );
	level thread maps\mp\zombies\_zm_powerups::specific_powerup_drop( "free_perk", self.origin - ( forward * 32 ) );
	self codport_george_leave( 1 );
}

codport_george_leave( defeated )
{
	self endon( "death" );
	self.codport_leaving = 1;
	self set_zombie_run_cycle( "walk" );
	exit = codport_george_water_point( self.origin );
	if ( IsDefined( self.codport_forced_exit ) )
	{
		exit = self.codport_forced_exit;
	}
	// No water exit open: he must not sink into dry land. He keeps walking until one opens, and if none does in
	// three minutes he is taken out unseen.
	for ( i = 0; i < 18 && !IsDefined( exit ); i++ )
	{
		wait 10;
		exit = codport_george_water_point( self.origin );
	}
	if ( !IsDefined( exit ) )
	{
		while ( codport_george_seen() )
		{
			wait 1;
		}
		self codport_george_remove_light();
		level.zombie_director = undefined;
		level notify( "codport_george_gone", defeated );
		self delete();
		return;
	}
	if ( IsDefined( exit ) )
	{
		self notify( "stop_find_flesh" );
		self notify( "zombie_acquire_enemy" );
		self.ignoreall = 1;
		self.goalradius = 32;
		// Black Ops' coast_director_exit_level walks him to the water however long it takes (v170: "he was too far
		// and just despawned" after 30 seconds). The goal is set again every ten seconds, for three minutes.
		for ( i = 0; i < 18 && DistanceSquared( self.origin, exit.origin ) > 96 * 96; i++ )
		{
			self setgoalpos( exit.origin );
			self waittill_notify_or_timeout( "goal", 10 );
		}
		if ( DistanceSquared( self.origin, exit.origin ) > 96 * 96 )
		{
			// Still not there: sinking here went through the floor (zombie_coast v71, "he falls thru the
			// ground"). He is taken out once no player can see him.
			while ( codport_george_seen() )
			{
				wait 1;
			}
			self codport_george_remove_light();
			level.zombie_director = undefined;
			level notify( "codport_george_gone", defeated );
			self delete();
			return;
		}
		// Black Ops turns him to the exit's angle (up to a second) before the return animation.
		self orientmode( "face angle", exit.angles[1] );
		for ( t = 0; t < 1; t += 0.1 )
		{
			if ( abs( AngleClamp180( exit.angles[1] - self.angles[1] ) ) < 5 )
			{
				break;
			}
			wait 0.1;
		}
	}
	playsoundatposition( "zmb_director_bubble_effect", self.origin );
	self playsound( "zmb_director_enter_water" );
	if ( IsDefined( level._effect[ "director_water_burst" ] ) )
	{
		PlayFX( level._effect[ "director_water_burst" ], self.origin );
	}
	if ( IsDefined( self.codport_boss_tree ) )
	{
		self codport_george_setpiece( "zm_boss_submerge" );
	}
	else
	{
		wait 1;
	}
	self orientmode( "face default" );
	self codport_george_remove_light();
	level.zombie_director = undefined;
	level notify( "codport_george_gone", defeated );
	self delete();
}

// Whether any player has him in view: on screen and in line of sight.
codport_george_seen()
{
	players = get_players();
	for ( i = 0; i < players.size; i++ )
	{
		if ( players[i] is_player_looking_at( self.origin + ( 0, 0, 40 ), 0.5, 1 ) )
		{
			return 1;
		}
	}
	return 0;
}

// The lamp's entity, sound and effect go with him: deleting him sends no death, which its cleanup waits for.
codport_george_remove_light()
{
	self notify( "codport_george_light" );
	if ( IsDefined( self.codport_light_ent ) )
	{
		self.codport_light_ent StopLoopSound();
		self.codport_light_ent Delete();
		self.codport_light_ent = undefined;
	}
	self.codport_light_state = undefined;
}
"""
