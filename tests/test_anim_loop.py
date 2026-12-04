"""
Black Ops' `_anim::anim_loop` on a prop becomes a helper (codport/gsc/anim_loop.py).

zombie_coast v68 removed it, so Call of the Dead's crane hook and lifeboats hung still.
"""

from __future__ import annotations

from codport.gsc.translator import GscTranslator

ENV = """
#using_animtree( "fxanim_props_dlc3" );
animate_environmental_object(animname, animation)
{
	self.animname = animname;
	self UseAnimTree( #animtree );
	self thread anim_loop( self, animation, "stop_looping" );
}
"""


def test_the_prop_loop_is_played_with_setanim():
    out = GscTranslator().translate(ENV, "maps/zombie_coast_environmental.gsc").output
    assert 'self thread codport_anim_loop(self, animation, "stop_looping");' in out
    assert out.count("codport_anim_loop( guys, anime, ender )") == 1
    assert "self setanim( a, 1, 0, 1 );" in out and "removed anim_loop" not in out


def test_a_scripts_own_anim_loop_is_left_alone():
    src = ENV + "\nanim_loop( guy, anime, ender )\n{\n}\n"
    out = GscTranslator().translate(src, "maps/x.gsc").output
    assert "codport_anim_loop" not in out


def test_the_client_is_not_given_the_server_helper():
    out = GscTranslator().translate(ENV, "clientscripts/x.csc").output
    assert "codport_anim_loop" not in out
