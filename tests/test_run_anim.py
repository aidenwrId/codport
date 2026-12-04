"""
Black Ops' set_run_anim on Black Ops II's zm_move_<speed> states (codport/gsc/run_anim.py).

Regression for zombie_coast (2026-09-25): the water's one-speed-slower wading (zombie_coast_water.gsc)
was deleted with every set_run_anim call, so zombies crossed the water at full speed.
"""

from __future__ import annotations

from codport.bo2.script_index import ScriptIndex
from codport.gsc.translator import GscTranslator

WATER = (
    "zombie_water_move_slow()\n{\n"
    "\tvar = randomintrange( 1, 9 );\n"
    '\tself set_run_anim( "walk" + var );\n'
    '\tself.run_combatanim = level.scr_anim[ self.animname ][ "walk" + var ];\n'
    "}\n"
)


def test_the_call_keeps_its_arguments_and_the_helper_is_written_once():
    out = GscTranslator(script_index=ScriptIndex(exports={"x": {"y"}})).translate(WATER, "maps/zombie_coast_water.gsc").output
    assert 'self codport_set_run_anim("walk" + var);' in out
    assert out.count("codport_set_run_anim( anim_name, always_run_forward )") == 1
    assert 'self.codport_move_state = "zm_move_" + speed;' in out
    assert "self.setanimstatefromspeed = ::codport_move_state_override;" in out
    assert "maps\\mp\\animscripts\\zm_run::needsupdate();" in out


def test_a_client_script_is_not_given_the_server_helper():
    out = GscTranslator(script_index=ScriptIndex(exports={"x": {"y"}})).translate(WATER, "clientscripts/w.csc").output
    assert "codport_set_run_anim" not in out
