r"""
A Black Ops map's AI animations, as states of Black Ops II's zombie state machine.

Black Ops scripts hand an actor an animation from its animtree (`generic_human`):

    self animscripted( "emerge_anim", self.origin, self.angles, %ai_zombie_boss_emerge_from_water );
    self SetFlaggedAnimKnobAllRestart( "dance_anim", %ai_zombie_flinger_flail, %body, 1, .1, 1 );
    level.scr_anim["zombie"]["fast_pull_4"] = %ai_zombie_caveslide_traverse;   // then set_run_anim
    self.deathanim = level.scr_anim[ self.animname ][ "attracted_death_" + rand ];

Black Ops II's AI plays none of that. It plays named states of its animation state machine
(`animstatedefs/<tree>.asd`): `animscripted( origin, angles, state )`, `self.deathanim = "zm_death"`,
the move state `zm_move_<speed>`. The tree does not exist in Black Ops II, so the translator deleted
every call that used it -- zombie_coast's cave slide, the flinger and egg-quest zombies, the slide
deaths.

So each such animation the source zone carries (codport's Unlinker fork writes Black Ops XAnims in
Black Ops II's layout) becomes a state of its own, `codport_<animation>`, on the map's zombie tree and
the boss's; the reference renders as the state's name, and the calls become helpers that play it:

* `animscripted( notify, origin, angles, anim, ... )` -> `codport_animscripted( notify, origin,
  angles, state )`: animscripted with the state, and the state's notetracks relayed on the caller's
  notify (its `waittillmatch( notify, "end" )` still returns);
* `SetFlagged*( notify, anim, ... )` -> `codport_animflagged( notify, state )`, the same in place;
* both also when the animation comes in a variable (`react_anim = random( level._zombie_humangun_react[
  ... ] )`), which holds a state now: left in Black Ops' shape, Black Ops II read the notify as the
  origin and the thread ended there (zombie_coast v74: the V-R11's human never ran for the lighthouse,
  so the egg's last step could not be done);
* `GetAnimLength( anim )` -> `self codport_anim_length( anim )`, the state's length from the state
  machine (an xanim still goes to `getanimlength`);
* `set_run_anim( name )` finds `level.scr_anim[ animname ][ name ]`, now a state, and plays it as the
  move state (`codport.gsc.run_anim`);
* `self.deathanim = state` needs nothing: Black Ops II's `zm_death` plays `self.deathanim` as a state.
  A death state notifies `death_anim`, which that script waits on; the rest `codport_anim`.
"""

from __future__ import annotations

import re
from typing import Iterable

PREFIX = "codport_"
NOTIFY = "codport_anim"
DEATH_NOTIFY = "death_anim"

#: Black Ops animation calls and the helper each becomes, with how many leading arguments it keeps.
CALLS: dict[str, tuple[str, int]] = {
    "animscripted": ("codport_animscripted", 4),
    "setflaggedanimknoballrestart": ("codport_animflagged", 2),
    "setflaggedanimknoball": ("codport_animflagged", 2),
    "setflaggedanimknobrestart": ("codport_animflagged", 2),
    "setflaggedanimknob": ("codport_animflagged", 2),
    "setflaggedanimrestart": ("codport_animflagged", 2),
    "setflaggedanim": ("codport_animflagged", 2),
}

#: Where the animation is among a call's arguments.
ANIM_ARGUMENT: dict[str, int] = {"codport_animscripted": 3, "codport_animflagged": 1}

#: `GetAnimLength( anim )` -> `self codport_anim_length( anim )`: Black Ops II's `getanimlength` takes
#: an xanim only (a state name is a script error that ends the thread), so the helper asks the actor's
#: state machine (`getanimlengthfromasd`). zombie_coast v74: George's `time = getAnimLength( emerge_anim )`
#: and the V-R11's `getanimlength( react_anim )` read states.
LENGTH_CALL = "getanimlength"
LENGTH_HELPER = "codport_anim_length"

#: Black Ops' `animscripts\traverse\zombie_shared::wait_anim_length( anim, blend )` -> `self
#: codport_wait_anim_length( anim, blend )`: the animation's length less the blend, from the state
#: machine. Removed as unresolvable, it left zombie_coast's egg dancer (`beat_break`) looping with no
#: wait at all.
WAIT_CALL = "wait_anim_length"
WAIT_HELPER = "codport_wait_anim_length"

#: The helpers HELPER_SOURCE writes into the script, which the translator's call gate leaves alone.
HELPERS = frozenset({"codport_animscripted", "codport_animflagged", LENGTH_HELPER, WAIT_HELPER})


def state_name(animation: str) -> str:
    return PREFIX + animation.lower()


def notify_for(animation: str) -> str:
    return DEATH_NOTIFY if "death" in animation.lower() else NOTIFY


def add_states(asd: str, animations: Iterable[str]) -> str:
    """The state machine with a one-animation state per animation (those it has already kept)."""
    text = asd.replace("\r\n", "\n").rstrip("\n")
    have = set(re.findall(r"^(\w+)\s*:", text, re.M))
    blocks = [
        f"{state_name(a)} : restart notify {notify_for(a)}\n{{\n\t{a}\n}}\n"
        for a in sorted(set(animations)) if state_name(a) not in have
    ]
    return text + "\n\n" + "\n".join(blocks) if blocks else text + "\n"


HELPER_SOURCE = r"""
// codport: Black Ops' AI animation calls on Black Ops II's state machine (see codport/bo2/ai_states.py).
// Each animation is the state codport_<animation> on the map's zombie tree; its notetracks are
// relayed on the notify the Black Ops call named, so waittillmatch( notify, "end" ) still returns.
codport_animscripted( notify_name, origin, angles, state )
{
	if ( !isdefined( state ) || !isstring( state ) || !self hasanimstatefromasd( state ) )
		return;
	self animscripted( origin, angles, state );
	self thread codport_anim_notetracks( notify_name, state );
}

codport_animflagged( notify_name, state )
{
	self codport_animscripted( notify_name, self.origin, self.angles, state );
}

codport_wait_anim_length( state, blend )
{
	if ( !isdefined( blend ) )
		blend = 0;
	length = self codport_anim_length( state ) - blend;
	if ( length > 0.05 )
		wait length;
	else
		wait 0.05;
}

codport_anim_length( state )
{
	if ( !isdefined( state ) )
		return 0.05;
	if ( !isstring( state ) )
		return getanimlength( state );
	if ( isdefined( self.classname ) && isai( self ) && self hasanimstatefromasd( state ) )
		return self getanimlengthfromasd( state, 0 );
	return 0.05;
}

codport_anim_notetracks( notify_name, state )
{
	self endon( "death" );
	self notify( "codport_anim_relay" );
	self endon( "codport_anim_relay" );
	state_notify = "codport_anim";
	if ( issubstr( state, "death" ) )
		state_notify = "death_anim";
	for ( ;; )
	{
		self waittill( state_notify, note );
		if ( isdefined( notify_name ) )
			self notify( notify_name, note );
		if ( note == "end" )
			return;
	}
}
"""
