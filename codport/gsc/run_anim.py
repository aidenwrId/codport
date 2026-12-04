"""
Black Ops' `set_run_anim`, on Black Ops II's zombie move states.

A Black Ops script picks a zombie's move animation by its `level.scr_anim` name:

    self set_run_anim( "walk" + var );      // zombie_coast_water: one speed slower in the water

and leaves `zombie_move_speed` alone, so the matching restore can read the zombie's real speed back.
Black Ops II's zombies do not play animations by name; `maps\\mp\\animscripts\\zm_run` plays the
animation-state-machine state `zm_move_<zombie_move_speed>`, and calls the zombie's
`setanimstatefromspeed` hook straight after. The translator deleted all 11 calls, so zombies waded
through Coast's water at full speed.

The helper reads the speed out of the name (`walk`, `run`, `sprint`, `super_sprint`), plays that
state through the hook, and asks zm_run for an update; `zombie_move_speed` stays as the script set
it. A name for the zombie's own speed ends the override. A name the map stored as a state of its own
(`level.scr_anim[ animname ][ "fast_pull_4" ]`, the cave slide -- `codport.bo2.ai_states`) plays that
state. Any other name (a crawler's `crawl4` after the slide) ends the override.
"""

from __future__ import annotations

#: The Black Ops call, lower-cased, and the helper it becomes.
HELPERS: dict[str, str] = {"set_run_anim": "codport_set_run_anim"}

HELPER_SOURCE = r"""
// codport: Black Ops' set_run_anim( name ) (see codport/gsc/run_anim.py). Black Ops II's zombies
// play the zm_move_<speed> state (maps\mp\animscripts\zm_run); the speed in the name is played
// through zm_run's setanimstatefromspeed hook, and zombie_move_speed stays as the script set it.
codport_set_run_anim( anim_name, always_run_forward )
{
	// A name the map stored as a state of its own (codport/bo2/ai_states.py): the cave slide.
	if ( isdefined( self.animname ) && isdefined( level.scr_anim ) && isdefined( level.scr_anim[ self.animname ] ) )
	{
		state = level.scr_anim[ self.animname ][ anim_name ];
		if ( isdefined( state ) && isstring( state ) && self hasanimstatefromasd( state ) )
		{
			self.codport_move_state = state;
			self.setanimstatefromspeed = ::codport_move_state_override;
			self maps\mp\animscripts\zm_run::needsupdate();
			return;
		}
	}
	speed = undefined;
	if ( issubstr( anim_name, "super_sprint" ) )
		speed = "super_sprint";
	else if ( issubstr( anim_name, "sprint" ) )
		speed = "sprint";
	else if ( issubstr( anim_name, "run" ) )
		speed = "run";
	else if ( issubstr( anim_name, "walk" ) )
		speed = "walk";
	if ( !isdefined( speed ) || ( isdefined( self.zombie_move_speed ) && speed == self.zombie_move_speed ) )
		self.codport_move_state = undefined;
	else
		self.codport_move_state = "zm_move_" + speed;
	self.setanimstatefromspeed = ::codport_move_state_override;
	self maps\mp\animscripts\zm_run::needsupdate();
}

codport_move_state_override( animstate, substate )
{
	if ( !isdefined( self.codport_move_state ) || animstate == "zm_move_stumpy" )
		return;
	state = self maps\mp\animscripts\zm_utility::append_missing_legs_suffix( self.codport_move_state );
	if ( state != animstate && self hasanimstatefromasd( state ) )
		self setanimstatefromasd( state );
}
"""
