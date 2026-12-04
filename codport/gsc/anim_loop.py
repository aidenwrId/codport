"""
Black Ops' `maps\\_anim::anim_loop`, for the props a map animates with it.

    self thread anim_loop( self, "boat_anim", "stop_looping" );   // zombie_coast_environmental

`anim_loop( guys, anime, ender )` plays `level.scr_anim[ guy.animname ][ anime ]` on each guy, a
random variant per cycle, until `ender` is notified on the caller. Black Ops II multiplayer has no
`_anim` library, so the translator removed the call and Call of the Dead's crane hook and lifeboats
hung still. Black Ops II's own scripts animate a script model with `useanimtree` and `setanim`
(server methods, t6zm builtin table: `setanim` 1-4 arguments, `clearanim` 2); the map's script
already does the `useanimtree`. There is no server `setanimrestart`, so each cycle clears the
animation and sets it again with no blend, which restarts it whether or not the animation loops.
"""

from __future__ import annotations

#: The Black Ops call, lower-cased, and the helper it becomes.
HELPERS: dict[str, str] = {"anim_loop": "codport_anim_loop"}

HELPER_SOURCE = r"""
// codport: Black Ops' maps\_anim::anim_loop( guys, anime, ender ) (see codport/gsc/anim_loop.py):
// each guy plays level.scr_anim[ guy.animname ][ anime ], a random variant per cycle, until ender
// is notified on self.
codport_anim_loop( guys, anime, ender )
{
	if ( !isarray( guys ) )
	{
		guy = guys;
		guys = [];
		guys[0] = guy;
	}
	for ( i = 0; i < guys.size; i++ )
		guys[i] thread codport_anim_loop_one( self, anime, ender );
}

codport_anim_loop_one( node, anime, ender )
{
	self endon( "death" );
	if ( isdefined( ender ) )
		node endon( ender );
	if ( !isdefined( self.animname ) || !isdefined( level.scr_anim[ self.animname ] ) )
		return;
	anims = level.scr_anim[ self.animname ][ anime ];
	if ( !isdefined( anims ) || !anims.size )
		return;
	for ( ;; )
	{
		a = anims[ randomint( anims.size ) ];
		self clearanim( a, 0 );
		self setanim( a, 1, 0, 1 );
		wait getanimlength( a );
	}
}
"""
