// codport debug menu -- a Plutonium loose script for testing ported zombies maps.
//
// Install: copy to %LOCALAPPDATA%\Plutonium\storage\t6\scripts\zm\codport_debug.gsc
// (Plutonium compiles it on every zombies load; delete the file to remove it).
//
//   Crouch + Melee      open
//   ADS / Fire          up / down
//   Grenade / Tactical  next / previous page (or the page rows at the bottom)
//   Use                 run the highlighted row
//   Melee               close
//
//   Noclip: move with the stick / WASD, Jump up, Crouch down, Sprint fast.
//
// Rows are static text set when a page opens, and state shows as colour, so the menu makes few HUD
// strings (Black Ops II has a small table of them). Feedback goes to iprintlnbold.
// Every function called here is a Black Ops II builtin or a stock zombies script function
// (tools/debug_menu/check_calls.py). The George page talks to the map's George by notify, so it does
// nothing on maps without him.

#include common_scripts\utility;
#include maps\mp\_utility;
#include maps\mp\zombies\_zm_utility;

init()
{
	level thread codport_debug_connect();
}

codport_debug_connect()
{
	for ( ;; )
	{
		level waittill( "connected", player );
		player thread codport_debug_watch();
	}
}

codport_debug_page_names()
{
	names = [];
	names[ names.size ] = "Player";
	names[ names.size ] = "Game";
	names[ names.size ] = "George";
	names[ names.size ] = "Visual";
	names[ names.size ] = "Tools";
	return names;
}

// Each row: "label|command".
codport_debug_page( page )
{
	rows = [];
	switch ( page )
	{
		case 0:
			rows[ rows.size ] = "+50,000 points|points";
			rows[ rows.size ] = "God mode|god";
			rows[ rows.size ] = "Zombies ignore me|ignoreme";
			rows[ rows.size ] = "Noclip (fly)|noclip";
			rows[ rows.size ] = "Noclip speed: slow / normal / fast|flyspeed";
			rows[ rows.size ] = "Death barriers off|barriers";
			rows[ rows.size ] = "Infinite ammo|infammo";
			rows[ rows.size ] = "All perks|perks";
			rows[ rows.size ] = "Max ammo|maxammo";
			rows[ rows.size ] = "Next weapon|weapon";
			rows[ rows.size ] = "Pack-a-Punch weapon|pap";
			rows[ rows.size ] = "Save position|savepos";
			rows[ rows.size ] = "Load position|loadpos";
			rows[ rows.size ] = "Print my position|printpos";
			break;
		case 1:
			rows[ rows.size ] = "Turn on power|power";
			rows[ rows.size ] = "Open all doors|doors";
			rows[ rows.size ] = "Kill all zombies|killall";
			rows[ rows.size ] = "End round|endround";
			rows[ rows.size ] = "Skip 5 rounds|skip5";
			rows[ rows.size ] = "Zombie spawning|spawning";
			rows[ rows.size ] = "Freeze zombies|freezezombies";
			rows[ rows.size ] = "Go to next zipline|zipline";
			rows[ rows.size ] = "Easter egg: where am I|eggwhere";
			rows[ rows.size ] = "Easter egg: skip this step|eggskip";
			break;
		case 2:
			rows[ rows.size ] = "Go to George|togeorge";
			rows[ rows.size ] = "Bring George to me|bringgeorge";
			rows[ rows.size ] = "George: return now (if gone)|georgenow";
			rows[ rows.size ] = "George: anger|g:anger";
			rows[ rows.size ] = "George: calm|g:calm";
			rows[ rows.size ] = "George: ground slam|g:slam";
			rows[ rows.size ] = "George: stumble|g:stumble";
			rows[ rows.size ] = "George: idle (lamp slap, random of 2)|g:idle";
			rows[ rows.size ] = "George: leave to the water|g:leave";
			rows[ rows.size ] = "George: defeat|g:defeat";
			rows[ rows.size ] = "George: next lamp state|g:light";
			rows[ rows.size ] = "George: freeze in place|g:freeze";
			rows[ rows.size ] = "George: wall guard|guard";
			rows[ rows.size ] = "George: messages + log|georgelog";
			rows[ rows.size ] = "George: info on screen|georgehud";
			rows[ rows.size ] = "George: print state|georgestate";
			rows[ rows.size ] = "George: teleport counts|georgetp";
			rows[ rows.size ] = "George: speed walk|g:cycle_walk";
			rows[ rows.size ] = "George: speed run|g:cycle_run";
			rows[ rows.size ] = "George: speed sprint|g:cycle_sprint";
			rows[ rows.size ] = "George: tall hitbox (96)|g:phys_tall";
			rows[ rows.size ] = "George: normal hitbox (72)|g:phys15";
			break;
		case 3:
			rows[ rows.size ] = "Fog|fog";
			rows[ rows.size ] = "Fullbright|fullbright";
			rows[ rows.size ] = "Field of view: 65 / 80 / 90 / 110|fov";
			rows[ rows.size ] = "FPS counter|fps";
			rows[ rows.size ] = "Hide HUD (10 seconds)|hidehud";
			rows[ rows.size ] = "Third person|thirdperson";
			rows[ rows.size ] = "Hide frost screen (ice block stays)|frosthide";
			rows[ rows.size ] = "Fire next exploder|exploder";
			break;
		case 4:
			rows[ rows.size ] = "Next character|character";
			rows[ rows.size ] = "Stock body (CIA)|stockbody";
			rows[ rows.size ] = "Test player: add / bring here|testplayer";
			rows[ rows.size ] = "Surface under me|surface";
			rows[ rows.size ] = "Test footstep sound|footsound";
			rows[ rows.size ] = "Test landing sound|landsound";
			rows[ rows.size ] = "Report boats and hooks|props";
			break;
	}
	rows[ rows.size ] = ">> Next page|nextpage";
	rows[ rows.size ] = "<< Previous page|prevpage";
	return rows;
}

codport_debug_watch()
{
	self endon( "disconnect" );
	if ( isdefined( self.codport_debug_watching ) )
		return;
	self.codport_debug_watching = 1;
	self.codport_debug_open = 0;
	self.codport_debug_sel = 0;
	self.codport_debug_page = 0;
	self.codport_debug_weapon = -1;
	self.codport_debug_zipline = -1;
	self.codport_fly_speed = 1;

	for ( ;; )
	{
		wait 0.05;
		if ( !self.codport_debug_open )
		{
			if ( self getstance() == "crouch" && self meleebuttonpressed() && self codport_debug_can_open() )
			{
				self codport_debug_show();
				self codport_debug_release();
			}
			continue;
		}
		if ( !self codport_debug_can_open() )
		{
			self codport_debug_hide();
			continue;
		}
		if ( self adsbuttonpressed() )
		{
			self codport_debug_move( -1 );
			wait 0.12;
		}
		else if ( self attackbuttonpressed() )
		{
			self codport_debug_move( 1 );
			wait 0.12;
		}
		else if ( self fragbuttonpressed() )
		{
			self codport_debug_turn_page( 1 );
			wait 0.25;
		}
		else if ( self secondaryoffhandbuttonpressed() )
		{
			self codport_debug_turn_page( -1 );
			wait 0.25;
		}
		else if ( self usebuttonpressed() )
		{
			rows = codport_debug_page( self.codport_debug_page );
			parts = strtok( rows[ self.codport_debug_sel ], "|" );
			self codport_debug_run( parts[ 1 ] );
			self codport_debug_colours();
			self codport_debug_release();
		}
		else if ( self meleebuttonpressed() )
		{
			self codport_debug_hide();
			self codport_debug_release();
		}
	}
}

codport_debug_can_open()
{
	return isalive( self ) && self.sessionstate == "playing" && !self maps\mp\zombies\_zm_laststand::player_is_in_laststand();
}

codport_debug_release()
{
	self endon( "disconnect" );
	while ( self meleebuttonpressed() || self usebuttonpressed() )
		wait 0.05;
}

codport_debug_text( x, y, scale )
{
	h = newclienthudelem( self );
	h.horzalign = "left";
	h.vertalign = "top";
	h.alignx = "left";
	h.aligny = "top";
	h.x = x;
	h.y = y;
	h.font = "default";
	h.fontscale = scale;
	h.sort = 3;
	h.alpha = 1;
	h.color = ( 1, 1, 1 );
	h.hidewheninmenu = 1;
	return h;
}

codport_debug_box( x, y, w, h, colour, alpha, sort )
{
	e = newclienthudelem( self );
	e.horzalign = "left";
	e.vertalign = "top";
	e.alignx = "left";
	e.aligny = "top";
	e.x = x;
	e.y = y;
	e.sort = sort;
	e.alpha = alpha;
	e.color = colour;
	e.hidewheninmenu = 1;
	e setshader( "white", w, h );
	return e;
}

codport_debug_show()
{
	x = 16;
	y = 60;
	step = 15;
	self.codport_debug_x = x;
	self.codport_debug_y = y;
	self.codport_debug_step = step;
	self.codport_debug_open = 1;
	self disableweapons();
	self codport_debug_build();
}

// The page's HUD: built when the menu opens and again on every page turn.
codport_debug_build()
{
	self codport_debug_destroy();
	rows = codport_debug_page( self.codport_debug_page );
	names = codport_debug_page_names();
	x = self.codport_debug_x;
	y = self.codport_debug_y;
	step = self.codport_debug_step;
	self.codport_debug_hud = [];
	self.codport_debug_hud[ "bg" ] = self codport_debug_box( x - 6, y - 26, 230, 34 + rows.size * step, ( 0, 0, 0 ), 0.72, 1 );
	self.codport_debug_hud[ "bar" ] = self codport_debug_box( x - 4, y, 226, step, ( 0.1, 0.45, 0.85 ), 0.85, 2 );
	title = self codport_debug_text( x, y - 22, 1.3 );
	title settext( "codport debug: " + names[ self.codport_debug_page ] + " (" + ( self.codport_debug_page + 1 ) + "/" + names.size + ")" );
	title.color = ( 1, 0.8, 0.2 );
	self.codport_debug_hud[ "title" ] = title;
	self.codport_debug_rows = [];
	for ( i = 0; i < rows.size; i++ )
	{
		parts = strtok( rows[ i ], "|" );
		self.codport_debug_rows[ i ] = self codport_debug_text( x, y + i * step + 1, 1.1 );
		self.codport_debug_rows[ i ] settext( parts[ 0 ] );
	}
	if ( self.codport_debug_sel >= rows.size )
		self.codport_debug_sel = 0;
	self codport_debug_move( 0 );
	self codport_debug_colours();
}

codport_debug_destroy()
{
	if ( isdefined( self.codport_debug_hud ) )
	{
		keys = getarraykeys( self.codport_debug_hud );
		for ( i = 0; i < keys.size; i++ )
			self.codport_debug_hud[ keys[ i ] ] destroy();
	}
	if ( isdefined( self.codport_debug_rows ) )
	{
		for ( i = 0; i < self.codport_debug_rows.size; i++ )
			self.codport_debug_rows[ i ] destroy();
	}
	self.codport_debug_hud = undefined;
	self.codport_debug_rows = undefined;
}

codport_debug_hide()
{
	self codport_debug_destroy();
	if ( self.codport_debug_open )
		self enableweapons();
	self.codport_debug_open = 0;
}

codport_debug_turn_page( dir )
{
	count = codport_debug_page_names().size;
	self.codport_debug_page = ( self.codport_debug_page + dir + count ) % count;
	self.codport_debug_sel = 0;
	self codport_debug_build();
}

codport_debug_move( dir )
{
	count = self.codport_debug_rows.size;
	self.codport_debug_sel = ( self.codport_debug_sel + dir + count ) % count;
	self.codport_debug_hud[ "bar" ].y = self.codport_debug_y + self.codport_debug_sel * self.codport_debug_step;
}

// Green: a toggle that is on.
codport_debug_is_on( cmd )
{
	george = level.zombie_director;
	switch ( cmd )
	{
		case "god":
			return is_true( self.codport_god );
		case "ignoreme":
			return is_true( self.ignoreme );
		case "frosthide":
			return getdvarint( "codport_frost_hide" ) != 0;
		case "noclip":
			return is_true( self.codport_fly );
		case "barriers":
			return is_true( level.codport_barriers_off );
		case "infammo":
			return is_true( self.codport_infammo );
		case "spawning":
			return level flag_exists( "spawn_zombies" ) && flag( "spawn_zombies" );
		case "freezezombies":
			return is_true( level.codport_freeze_zombies );
		case "g:freeze":
			return isdefined( george ) && is_true( george.codport_debug_frozen );
		case "guard":
			return !is_true( level.codport_george_guard_off );
		case "georgelog":
			return getdvarint( "codport_debug_george" ) > 0;
		case "georgehud":
			return is_true( self.codport_george_hud_on );
		case "fog":
			return !is_true( self.codport_fog_off );
		case "fullbright":
			return is_true( self.codport_fullbright );
		case "fps":
			return is_true( self.codport_fps );
		case "thirdperson":
			return is_true( self.codport_debug_thirdperson );
		case "stockbody":
			return is_true( self.codport_debug_stock_body );
	}
	return 0;
}

codport_debug_colours()
{
	if ( !isdefined( self.codport_debug_rows ) )
		return;
	rows = codport_debug_page( self.codport_debug_page );
	for ( i = 0; i < self.codport_debug_rows.size; i++ )
	{
		parts = strtok( rows[ i ], "|" );
		if ( self codport_debug_is_on( parts[ 1 ] ) )
			self.codport_debug_rows[ i ].color = ( 0.4, 1, 0.4 );
		else
			self.codport_debug_rows[ i ].color = ( 1, 1, 1 );
	}
}

codport_debug_say( text )
{
	self iprintlnbold( "^3codport:^7 " + text );
}

codport_debug_run( cmd )
{
	if ( getsubstr( cmd, 0, 2 ) == "g:" )
	{
		self codport_debug_george_cmd( getsubstr( cmd, 2, cmd.size ) );
		return;
	}
	switch ( cmd )
	{
		case "nextpage":
			self codport_debug_turn_page( 1 );
			break;
		case "prevpage":
			self codport_debug_turn_page( -1 );
			break;
		case "points":
			self maps\mp\zombies\_zm_score::add_to_player_score( 50000 );
			break;
		case "god":
			self.codport_god = !is_true( self.codport_god );
			if ( self.codport_god )
				self enableinvulnerability();
			else
				self disableinvulnerability();
			break;
		case "ignoreme":
			self.ignoreme = !is_true( self.ignoreme );
			break;
		case "frosthide":
			// Only the frost over the view (the map's frost filter and overlay read it); the ice block stays.
			// The host's setting: the client script reads the same dvar on the host's machine.
			if ( getdvarint( "codport_frost_hide" ) )
				setdvar( "codport_frost_hide", "0" );
			else
				setdvar( "codport_frost_hide", "1" );
			break;
		case "noclip":
			self codport_debug_noclip();
			break;
		case "flyspeed":
			self.codport_fly_speed++;
			if ( self.codport_fly_speed > 2 )
				self.codport_fly_speed = 0;
			speeds = strtok( "slow normal fast", " " );
			self codport_debug_say( "noclip speed " + speeds[ self.codport_fly_speed ] );
			break;
		case "barriers":
			codport_debug_barriers( !is_true( level.codport_barriers_off ) );
			if ( level.codport_barriers_off )
				self codport_debug_say( "death barriers off: hurt triggers and out-of-map kill" );
			else
				self codport_debug_say( "death barriers back on" );
			break;
		case "infammo":
			self.codport_infammo = !is_true( self.codport_infammo );
			if ( self.codport_infammo )
				self thread codport_debug_infinite_ammo();
			break;
		case "perks":
			self codport_debug_perks();
			break;
		case "maxammo":
			weapons = self getweaponslist();
			for ( i = 0; i < weapons.size; i++ )
				self givemaxammo( weapons[ i ] );
			self codport_debug_say( "max ammo" );
			break;
		case "weapon":
			self codport_debug_next_weapon();
			break;
		case "pap":
			self codport_debug_pack_a_punch();
			break;
		case "savepos":
			self.codport_saved_origin = self.origin;
			self.codport_saved_angles = self getplayerangles();
			self codport_debug_say( "position saved " + self.origin );
			break;
		case "loadpos":
			if ( !isdefined( self.codport_saved_origin ) )
			{
				self codport_debug_say( "no saved position" );
				break;
			}
			self codport_debug_teleport( self.codport_saved_origin );
			self setplayerangles( self.codport_saved_angles );
			break;
		case "printpos":
			self codport_debug_say( "origin " + self.origin + "  angles " + self getplayerangles() );
			break;
		case "power":
			self codport_debug_power();
			break;
		case "doors":
			level thread codport_debug_open_doors( self );
			break;
		case "killall":
			self codport_debug_say( codport_debug_kill_zombies() + " zombies killed" );
			break;
		case "endround":
			level.zombie_total = 0;
			codport_debug_kill_zombies();
			self codport_debug_say( "round ends" );
			break;
		case "skip5":
			level.round_number = level.round_number + 4;
			level.zombie_total = 0;
			codport_debug_kill_zombies();
			self codport_debug_say( "next round is " + ( level.round_number + 1 ) );
			break;
		case "spawning":
			if ( !level flag_exists( "spawn_zombies" ) )
				break;
			if ( flag( "spawn_zombies" ) )
				flag_clear( "spawn_zombies" );
			else
				flag_set( "spawn_zombies" );
			break;
		case "freezezombies":
			level.codport_freeze_zombies = !is_true( level.codport_freeze_zombies );
			if ( level.codport_freeze_zombies )
				level thread codport_debug_freeze_zombies();
			break;
		case "zipline":
			self codport_debug_to_zipline();
			break;
		case "eggwhere":
			self codport_debug_egg_step( 0 );
			break;
		case "eggskip":
			self codport_debug_egg_step( 1 );
			break;
		case "togeorge":
			self codport_debug_to_george();
			break;
		case "bringgeorge":
			self codport_debug_bring_george();
			break;
		case "georgenow":
			level notify( "codport_debug_george_now" );
			self codport_debug_say( "George returns now if he is gone" );
			break;
		case "guard":
			level.codport_george_guard_off = !is_true( level.codport_george_guard_off );
			if ( level.codport_george_guard_off )
				self codport_debug_say( "wall guard OFF (comparison only)" );
			else
				self codport_debug_say( "wall guard on" );
			break;
		case "georgelog":
			if ( getdvarint( "codport_debug_george" ) > 0 )
				setdvar( "codport_debug_george", 0 );
			else
				setdvar( "codport_debug_george", 1 );
			break;
		case "georgehud":
			self.codport_george_hud_on = !is_true( self.codport_george_hud_on );
			if ( self.codport_george_hud_on )
				self thread codport_debug_george_hud();
			break;
		case "georgestate":
			self codport_debug_george_state();
			break;
		case "georgetp":
			self codport_debug_george_tp();
			break;
		case "fog":
			self.codport_fog_off = !is_true( self.codport_fog_off );
			setdvar( "r_fog", !self.codport_fog_off );
			break;
		case "fullbright":
			self.codport_fullbright = !is_true( self.codport_fullbright );
			setdvar( "r_fullbright", self.codport_fullbright );
			break;
		case "fov":
			fovs = strtok( "65 80 90 110", " " );
			if ( !isdefined( self.codport_fov ) )
				self.codport_fov = 0;
			self.codport_fov++;
			if ( self.codport_fov >= fovs.size )
				self.codport_fov = 0;
			setdvar( "cg_fov", fovs[ self.codport_fov ] );
			self codport_debug_say( "field of view " + fovs[ self.codport_fov ] );
			break;
		case "fps":
			self.codport_fps = !is_true( self.codport_fps );
			setdvar( "cg_drawFPS", self.codport_fps );
			break;
		case "hidehud":
			self thread codport_debug_hide_hud();
			break;
		case "thirdperson":
			self.codport_debug_thirdperson = !is_true( self.codport_debug_thirdperson );
			self setclientthirdperson( self.codport_debug_thirdperson );
			break;
		case "exploder":
			self codport_debug_next_exploder();
			break;
		case "character":
			self codport_debug_next_character();
			break;
		case "stockbody":
			self codport_debug_stock_body();
			break;
		case "testplayer":
			self codport_debug_test_player();
			break;
		case "surface":
			self codport_debug_surface();
			break;
		case "footsound":
			// The alias the stock footstep table names for running on concrete (footsteptable default_1st_person).
			self playlocalsound( "fly_step_run_plr_concrete" );
			self codport_debug_say( "played fly_step_run_plr_concrete" );
			break;
		case "landsound":
			// A landing, which plays in game: tells a footstep problem from a test that cannot play sounds.
			self playlocalsound( "fly_land_plr_asphalt" );
			self codport_debug_say( "played fly_land_plr_asphalt" );
			break;
		case "props":
			self codport_debug_props();
			break;
	}
}

// ---------------------------------------------------------------- player

codport_debug_teleport( pos )
{
	if ( is_true( self.codport_fly ) && isdefined( self.codport_fly_ent ) )
		self.codport_fly_ent.origin = pos;
	else
		self setorigin( pos );
}

// Script noclip: the player rides an invisible entity steered by their own movement keys, so walls,
// clip and the map's edge stop nothing.
codport_debug_noclip()
{
	self.codport_fly = !is_true( self.codport_fly );
	if ( !self.codport_fly )
	{
		self notify( "codport_fly_stop" );
		self unlink();
		if ( isdefined( self.codport_fly_ent ) )
			self.codport_fly_ent delete();
		self.codport_fly_ent = undefined;
		self codport_debug_say( "noclip off" );
		return;
	}
	self thread codport_debug_fly();
	self codport_debug_say( "noclip on: Jump up, Crouch down, Sprint fast" );
}

codport_debug_fly()
{
	self endon( "disconnect" );
	self endon( "death" );
	self endon( "codport_fly_stop" );
	ent = spawn( "script_origin", self.origin );
	ent.angles = self.angles;
	self.codport_fly_ent = ent;
	self playerlinkto( ent );
	speeds = [];
	speeds[ 0 ] = 8;
	speeds[ 1 ] = 25;
	speeds[ 2 ] = 70;
	for ( ;; )
	{
		wait 0.05;
		if ( self.codport_debug_open )
			continue;
		move = self getnormalizedmovement();
		angles = self getplayerangles();
		dir = anglestoforward( angles ) * move[ 0 ] + anglestoright( angles ) * move[ 1 ];
		if ( self jumpbuttonpressed() )
			dir = dir + ( 0, 0, 1 );
		if ( self stancebuttonpressed() )
			dir = dir - ( 0, 0, 1 );
		speed = speeds[ self.codport_fly_speed ];
		if ( self sprintbuttonpressed() )
			speed = speed * 3;
		if ( lengthsquared( dir ) > 0 )
			ent.origin = ent.origin + vectornormalize( dir ) * speed;
	}
}

// Every trigger_hurt (kill volumes, the sea's deep water, falls) moved far under the map, and stock's
// out-of-playable-area kill stopped, for every player; back on restores both.
codport_debug_barriers( off )
{
	level.codport_barriers_off = off;
	hurts = getentarray( "trigger_hurt", "classname" );
	for ( i = 0; i < hurts.size; i++ )
	{
		if ( off && !isdefined( hurts[ i ].codport_home ) )
		{
			hurts[ i ].codport_home = hurts[ i ].origin;
			hurts[ i ].origin = hurts[ i ].origin - ( 0, 0, 100000 );
		}
		else if ( !off && isdefined( hurts[ i ].codport_home ) )
		{
			hurts[ i ].origin = hurts[ i ].codport_home;
			hurts[ i ].codport_home = undefined;
		}
	}
	players = getplayers();
	for ( i = 0; i < players.size; i++ )
	{
		if ( off )
			players[ i ] notify( "stop_player_out_of_playable_area_monitor" );
		else
			players[ i ] thread maps\mp\zombies\_zm::player_out_of_playable_area_monitor();
	}
}

codport_debug_infinite_ammo()
{
	self endon( "disconnect" );
	while ( is_true( self.codport_infammo ) )
	{
		weapon = self getcurrentweapon();
		if ( weapon != "none" )
		{
			self setweaponammoclip( weapon, weaponclipsize( weapon ) );
			self givemaxammo( weapon );
		}
		wait 0.1;
	}
}

codport_debug_hide_hud()
{
	self endon( "disconnect" );
	self codport_debug_hide();
	setdvar( "cg_draw2D", 0 );
	wait 10;
	setdvar( "cg_draw2D", 1 );
}

// ---------------------------------------------------------------- game

// Every zombie but George held where it stands until switched off.
codport_debug_freeze_zombies()
{
	while ( is_true( level.codport_freeze_zombies ) )
	{
		zombies = getaispeciesarray( level.zombie_team, "all" );
		for ( i = 0; i < zombies.size; i++ )
		{
			z = zombies[ i ];
			if ( !isdefined( z ) || !isalive( z ) || is_true( z.is_director ) )
				continue;
			if ( !isdefined( z.codport_frozen_at ) )
				z.codport_frozen_at = z.origin;
			z setgoalpos( z.codport_frozen_at );
		}
		wait 0.1;
	}
	zombies = getaispeciesarray( level.zombie_team, "all" );
	for ( i = 0; i < zombies.size; i++ )
	{
		if ( isdefined( zombies[ i ] ) )
			zombies[ i ].codport_frozen_at = undefined;
	}
}

// ---------------------------------------------------------------- George

codport_debug_george()
{
	george = level.zombie_director;
	if ( !isdefined( george ) || !isalive( george ) )
	{
		self codport_debug_say( "George is not in the map" );
		return undefined;
	}
	return george;
}

codport_debug_george_cmd( cmd )
{
	george = self codport_debug_george();
	if ( !isdefined( george ) )
		return;
	george notify( "codport_debug", cmd );
	self codport_debug_say( "George: " + cmd );
}

codport_debug_to_george()
{
	george = self codport_debug_george();
	if ( !isdefined( george ) )
		return;
	self codport_debug_teleport( george.origin + anglestoforward( george.angles ) * 160 + ( 0, 0, 8 ) );
	self codport_debug_say( "George at " + george.origin );
}

codport_debug_bring_george()
{
	george = self codport_debug_george();
	if ( !isdefined( george ) )
		return;
	forward = anglestoforward( ( 0, self.angles[ 1 ], 0 ) );
	trace = bullettrace( self.origin + forward * 160 + ( 0, 0, 64 ), self.origin + forward * 160 - ( 0, 0, 256 ), 0, self );
	george forceteleport( trace[ "position" ], ( 0, self.angles[ 1 ] + 180, 0 ) );
	self codport_debug_say( "George brought to " + trace[ "position" ] );
}

codport_debug_george_state()
{
	george = self codport_debug_george();
	if ( !isdefined( george ) )
		return;
	text = "angry " + is_true( george.codport_angry ) + " water " + is_true( george.codport_in_water )
		+ " leaving " + is_true( george.codport_leaving ) + " rising " + is_true( george.codport_rising )
		+ " anim " + is_true( george.codport_in_setpiece ) + " trav " + is_true( george.is_traversing );
	self codport_debug_say( text );
	self codport_debug_say( "at " + george.origin + " dist " + int( distance( self.origin, george.origin ) ) );
}

// Every position correction George's script has made this game, by reason (maps zombie_coast: codport_george_tp).
codport_debug_george_tp()
{
	if ( !isdefined( level.codport_george_tp ) )
	{
		self codport_debug_say( "George: no position corrections yet" );
		return;
	}
	keys = getarraykeys( level.codport_george_tp );
	for ( i = 0; i < keys.size; i++ )
		self codport_debug_say( "George moved back (" + keys[ i ] + "): " + level.codport_george_tp[ keys[ i ] ] );
}

// Live numbers, top right: static labels and setvalue, so no new HUD strings per update.
codport_debug_george_hud()
{
	self endon( "disconnect" );
	labels = strtok( "dist angry water leave rise anim trav guard", " " );
	texts = [];
	values = [];
	for ( i = 0; i < labels.size; i++ )
	{
		t = self codport_debug_text( 0, 80 + i * 13, 1.1 );
		t.horzalign = "right";
		t.alignx = "right";
		t.x = -60;
		t settext( "George " + labels[ i ] );
		texts[ i ] = t;
		v = self codport_debug_text( 0, 80 + i * 13, 1.1 );
		v.horzalign = "right";
		v.alignx = "right";
		v.x = -16;
		v.color = ( 1, 0.8, 0.2 );
		values[ i ] = v;
	}
	while ( is_true( self.codport_george_hud_on ) )
	{
		george = level.zombie_director;
		nums = [];
		if ( isdefined( george ) && isalive( george ) )
		{
			nums[ 0 ] = int( distance( self.origin, george.origin ) );
			nums[ 1 ] = is_true( george.codport_angry );
			nums[ 2 ] = is_true( george.codport_in_water );
			nums[ 3 ] = is_true( george.codport_leaving );
			nums[ 4 ] = is_true( george.codport_rising );
			nums[ 5 ] = is_true( george.codport_in_setpiece );
			nums[ 6 ] = is_true( george.is_traversing );
		}
		else
		{
			for ( i = 0; i < 7; i++ )
				nums[ i ] = -1;
		}
		nums[ 7 ] = !is_true( level.codport_george_guard_off );
		for ( i = 0; i < values.size; i++ )
			values[ i ] setvalue( nums[ i ] );
		wait 0.2;
	}
	for ( i = 0; i < labels.size; i++ )
	{
		texts[ i ] destroy();
		values[ i ] destroy();
	}
}

// ---------------------------------------------------------------- tools (unchanged from the one-page menu)

// The animated props the server runs (zombie_coast: lifeboats and crane hooks, targetname codport_fxanim).
codport_debug_props()
{
	props = getentarray( "codport_fxanim", "targetname" );
	old = getentarray( "fxanim", "targetname" );
	self codport_debug_say( props.size + " server props, " + old.size + " still client-named" );
	for ( i = 0; i < props.size && i < 6; i++ )
		self codport_debug_say( props[ i ].model + " " + props[ i ].script_noteworthy + " at " + props[ i ].origin );
}

// What the ground under the player is made of, as Black Ops II's footsteps see it (a surface with no
// footstep sound plays nothing: "missing footstep sounds on some surfaces like metal stairs").
codport_debug_surface()
{
	trace = bullettrace( self.origin + ( 0, 0, 8 ), self.origin - ( 0, 0, 64 ), 0, self );
	text = "surface " + trace[ "surfacetype" ];
	if ( isdefined( trace[ "entity" ] ) )
		text = text + " on " + trace[ "entity" ].classname;
	self codport_debug_say( text + " at " + self.origin );
}

// Black Ops II's own zombies body (the stand-in every player gets before the map's character) in
// place of the map's, and back, on you and on any test player: with Third person on, or with a test
// player in front of you, the two can be compared in solo (co-op: "my friends don't show up at all").
codport_debug_stock_body()
{
	self.codport_debug_stock_body = !is_true( self.codport_debug_stock_body );
	players = getplayers();
	for ( i = 0; i < players.size; i++ )
	{
		if ( players[ i ] == self || players[ i ] istestclient() )
			players[ i ] codport_debug_set_body( self.codport_debug_stock_body );
	}
	if ( self.codport_debug_stock_body )
		self codport_debug_say( "stock body: " + self.model );
	else
		self codport_debug_say( "map body: " + self.model );
}

codport_debug_set_body( stock )
{
	self detachall();
	if ( stock || !isdefined( level.zombiemode_give_player_model_override ) )
	{
		self setmodel( "c_zom_player_cia_fb" );
		return;
	}
	index = self getentitynumber() % 4;
	if ( isdefined( self.codport_debug_character ) )
		index = self.codport_debug_character;
	self [[ level.zombiemode_give_player_model_override ]]( index );
}

// Another player to look at without a friend online: adds a test client, or brings one already in the
// game to stand in front of you. A player joining mid-round waits for the round to end (End round).
codport_debug_test_player()
{
	players = getplayers();
	for ( i = 0; i < players.size; i++ )
	{
		bot = players[ i ];
		if ( bot == self || !bot istestclient() )
			continue;
		if ( !isalive( bot ) || bot.sessionstate != "playing" )
		{
			self codport_debug_say( "the test player is waiting to spawn: use End round" );
			return;
		}
		forward = anglestoforward( ( 0, self.angles[ 1 ], 0 ) );
		bot setorigin( self.origin + forward * 96 );
		bot setplayerangles( ( 0, self.angles[ 1 ] + 180, 0 ) );
		bot freezecontrols( 1 );
		self codport_debug_say( "test player " + bot getentitynumber() + ": model " + bot.model );
		return;
	}
	bot = addtestclient();
	if ( !isdefined( bot ) )
	{
		self codport_debug_say( "no test player: the game refused one" );
		return;
	}
	self codport_debug_say( "test player added: run this row again once it spawns" );
}

// The map's four characters in turn -- model, view hands and voice -- through the same Black Ops
// hooks the map gives a joining player (zombie_coast: Gellar, Englund, Trejo, Rooker by index).
codport_debug_next_character()
{
	if ( !isdefined( level.zombiemode_give_player_model_override ) )
	{
		self codport_debug_say( "this map has no characters of its own" );
		return;
	}
	if ( !isdefined( self.codport_debug_character ) )
		self.codport_debug_character = self getentitynumber() % 4;
	self.codport_debug_character = ( self.codport_debug_character + 1 ) % 4;
	index = self.codport_debug_character;
	// Black Ops' hooks read self.entity_num, not their argument (zombie_coast's view hands did not
	// change with the body); the map's per-character lines read it too.
	self.entity_num = index;
	self detachall();
	self [[ level.zombiemode_give_player_model_override ]]( index );
	if ( isdefined( level.zombiemode_player_set_viewmodel_override ) )
		self [[ level.zombiemode_player_set_viewmodel_override ]]( index );
	self.characterindex = index;
	self codport_debug_say( "character " + ( index + 1 ) + " of 4" );
}

// Fires the map's exploders one at a time (the lights and effects its scripts switch on: easter egg
// steps, the lighthouse) and puts you on the ground under the one fired, so each can be checked.
codport_debug_next_exploder()
{
	if ( !isdefined( level.createfxexploders ) )
	{
		self codport_debug_say( "this map has no exploders" );
		return;
	}
	keys = getarraykeys( level.createfxexploders );
	if ( keys.size == 0 )
	{
		self codport_debug_say( "this map has no exploders" );
		return;
	}
	if ( !isdefined( level.codport_debug_exploder ) )
		level.codport_debug_exploder = 0;
	else
		level.codport_debug_exploder++;
	if ( level.codport_debug_exploder >= keys.size )
		level.codport_debug_exploder = 0;
	num = keys[ level.codport_debug_exploder ];
	ents = level.createfxexploders[ num ];
	exploder( num );
	org = ents[ 0 ].v[ "origin" ];
	trace = bullettrace( org + ( 0, 0, 16 ), org - ( 0, 0, 2000 ), 0, undefined );
	self codport_debug_teleport( trace[ "position" ] + ( 0, 0, 8 ) );
	self codport_debug_say( "exploder " + num + ": " + ents[ 0 ].v[ "fxid" ] + " x" + ents.size + " at " + org );
}

codport_debug_perks()
{
	machines = getentarray( "zombie_vending", "targetname" );
	given = 0;
	for ( i = 0; i < machines.size; i++ )
	{
		perk = machines[ i ].script_noteworthy;
		if ( !isdefined( perk ) || self hasperk( perk ) )
			continue;
		self maps\mp\zombies\_zm_perks::give_perk( perk, 0 );
		given++;
	}
	self codport_debug_say( given + " perks given" );
}

// The map's own weapons, one per press; primaries only (grenades and equipment have their own slots).
codport_debug_next_weapon()
{
	if ( !isdefined( level.zombie_weapons ) )
		return;
	keys = getarraykeys( level.zombie_weapons );
	for ( tries = 0; tries < keys.size; tries++ )
	{
		self.codport_debug_weapon = ( self.codport_debug_weapon + 1 ) % keys.size;
		weapon = keys[ self.codport_debug_weapon ];
		if ( weaponinventorytype( weapon ) != "primary" || self hasweapon( weapon ) )
			continue;
		// Full hands: the gun in hand goes first, as the box swaps it. Over the limit, stock's
		// player_too_many_weapons_monitor takes every gun and the points (Richtofen's laugh).
		self codport_debug_make_room();
		self maps\mp\zombies\_zm_weapons::weapon_give( weapon );
		self codport_debug_say( weapon );
		return;
	}
}

// Two primaries, three with Mule Kick: at the limit, the one in hand is taken.
codport_debug_make_room()
{
	limit = 2;
	if ( self hasperk( "specialty_additionalprimaryweapon" ) )
		limit = 3;
	primaries = self getweaponslistprimaries();
	if ( primaries.size < limit )
		return;
	current = self getcurrentweapon();
	if ( current == "none" || weaponinventorytype( current ) != "primary" )
		current = primaries[ 0 ];
	self takeweapon( current );
}

codport_debug_pack_a_punch()
{
	weapon = self getcurrentweapon();
	if ( !isdefined( level.zombie_weapons[ weapon ] ) || !maps\mp\zombies\_zm_weapons::can_upgrade_weapon( weapon ) )
	{
		self codport_debug_say( weapon + " has no Pack-a-Punch version" );
		return;
	}
	upgrade = maps\mp\zombies\_zm_weapons::get_upgrade_weapon( weapon, 0 );
	self takeweapon( weapon );
	self giveweapon( upgrade, 0, self maps\mp\zombies\_zm_weapons::get_pack_a_punch_weapon_options( upgrade ) );
	self givestartammo( upgrade );
	self switchtoweapon( upgrade );
	self codport_debug_say( upgrade );
}

// The map's own switch, so everything that waits on it runs; else the flag stock maps use.
codport_debug_power()
{
	switch_trigger = getent( "use_elec_switch", "targetname" );
	if ( isdefined( switch_trigger ) )
		switch_trigger notify( "trigger", self );
	else if ( level flag_exists( "power_on" ) )
		flag_set( "power_on" );
	self codport_debug_say( "power on" );
}

// What stock's zombie devgui does: every buyable door, airlock and debris pile triggered for free.
codport_debug_open_doors( player )
{
	setdvar( "zombie_unlock_all", 1 );
	kinds = [];
	kinds[ kinds.size ] = "zombie_door";
	kinds[ kinds.size ] = "zombie_airlock_buy";
	kinds[ kinds.size ] = "zombie_debris";
	opened = 0;
	for ( k = 0; k < kinds.size; k++ )
	{
		ents = getentarray( kinds[ k ], "targetname" );
		for ( i = 0; i < ents.size; i++ )
		{
			if ( !isdefined( ents[ i ] ) )
				continue;
			ents[ i ] notify( "trigger", player, 1 );
			opened++;
			wait 0.05;
		}
	}
	wait 1;
	setdvar( "zombie_unlock_all", 0 );
	if ( isdefined( player ) )
		player codport_debug_say( opened + " doors and debris triggered" );
}

// Every zombie but George, who never dies (a hit only angers him).
codport_debug_kill_zombies()
{
	zombies = getaispeciesarray( level.zombie_team, "all" );
	killed = 0;
	for ( i = 0; i < zombies.size; i++ )
	{
		z = zombies[ i ];
		if ( !isdefined( z ) || !isalive( z ) || is_true( z.is_director ) )
			continue;
		z dodamage( z.health + 666, z.origin );
		killed++;
	}
	return killed;
}

codport_debug_to_zipline()
{
	trigs = getentarray( "player_zipline", "targetname" );
	if ( trigs.size == 0 )
	{
		self codport_debug_say( "this map has no ziplines" );
		return;
	}
	self.codport_debug_zipline = ( self.codport_debug_zipline + 1 ) % trigs.size;
	self codport_debug_teleport( trigs[ self.codport_debug_zipline ].origin + ( 0, 0, 8 ) );
	self codport_debug_say( "zipline " + ( self.codport_debug_zipline + 1 ) + " of " + trigs.size );
}

// Call of the Dead's easter egg (maps\mp\zombie_coast_eggs), solo order: the first flag not yet set is
// the step in progress. "skip" sets it, so a stalled step can be passed and the next one tried.
codport_debug_egg_steps()
{
	steps = [];
	steps[ steps.size ] = "power_on|turn on the power";
	steps[ steps.size ] = "ffs|melee the gargoyle door (lighthouse) to wake it";
	steps[ steps.size ] = "ffd|fuse into the fuse box";
	steps[ steps.size ] = "hgs|melee the door again for the next task";
	steps[ steps.size ] = "hgd|the four power sources (hg0-hg3)";
	steps[ steps.size ] = "aca|the radio message sequence";
	steps[ steps.size ] = "shs|ship wheel and both levers to the code (ship horn)";
	steps[ steps.size ] = "sr|the submarine rises (green light)";
	steps[ steps.size ] = "ss|submarine tones done";
	steps[ steps.size ] = "re|V-R11 a zombie and lead the human into the light";
	steps[ steps.size ] = "s_s|carry the device back";
	steps[ steps.size ] = "sdm|device delivered";
	steps[ steps.size ] = "dmf|the finale";
	return steps;
}

codport_debug_egg_step( skip )
{
	if ( !level flag_exists( "shs" ) )
	{
		self codport_debug_say( "this map has no Call of the Dead easter egg" );
		return;
	}
	steps = codport_debug_egg_steps();
	for ( i = 0; i < steps.size; i++ )
	{
		parts = strtok( steps[ i ], "|" );
		if ( !level flag_exists( parts[ 0 ] ) || flag( parts[ 0 ] ) )
			continue;
		if ( !skip )
		{
			self codport_debug_say( "egg step " + ( i + 1 ) + "/" + steps.size + ": " + parts[ 1 ] + " (" + parts[ 0 ] + ")" );
			return;
		}
		if ( parts[ 0 ] == "hgd" )
		{
			flag_set( "hg0" );
			flag_set( "hg1" );
			flag_set( "hg2" );
			flag_set( "hg3" );
		}
		flag_set( parts[ 0 ] );
		self codport_debug_say( "egg step skipped: " + parts[ 1 ] );
		return;
	}
	self codport_debug_say( "egg: every step done" );
}
