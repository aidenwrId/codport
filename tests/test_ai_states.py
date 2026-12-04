"""
A Black Ops map's AI animations as Black Ops II state-machine states (codport/bo2/ai_states.py).

Regression for zombie_coast (2026-09-25): every call using `generic_human` was deleted -- the cave
slide, the egg-quest dancers, the slide deaths, George surfacing and submerging.
"""

from __future__ import annotations

from codport.bo2.ai_states import add_states, state_name
from codport.bo2.script_index import ScriptIndex
from codport.gsc.translator import GscTranslator

SLIDE = r"""
#using_animtree( "generic_human" );
init()
{
	level.scr_anim["zombie"]["fast_pull_4"] = %ai_zombie_caveslide_traverse;
	level.scr_anim["zombie"]["gone"] = %ai_zombie_not_in_the_zone;
}

emerge()
{
	self animscripted( "emerge_anim", self.origin, self.angles, %ai_zombie_boss_emerge_from_water, "normal", %body, 1, 0.1 );
	self waittillmatch( "emerge_anim", "end" );
}

dance( dance_anim )
{
	self UseAnimTree( #animtree );
	self SetFlaggedAnimKnobAllRestart( "dance_anim", dance_anim, %body, 1, .1, 1 );
	who thread dance( %ai_zombie_flinger_flail );
	x = getanimlength( %ai_zombie_flinger_flail );
}

react()
{
	react_anim = random( level._zombie_humangun_react[ self.animname ] );
	self animscripted( "zombie_react", self.origin, self.angles, react_anim, "normal", undefined, 1, 0.4 );
	waittill_notify_or_timeout( "death", getanimlength( react_anim ) );
	self.animname = "human_zombie";
}

rise( angles, origin )
{
	emerge_anim = %ai_zombie_boss_emerge_from_water;
	time = getAnimLength( emerge_anim );
	self animscripted( "emerge_anim", self.origin, self.angles, emerge_anim );
	wait time;
}
"""

ANIMS = {"ai_zombie_caveslide_traverse", "ai_zombie_boss_emerge_from_water", "ai_zombie_flinger_flail"}


def _translate() -> tuple[str, object]:
    index = ScriptIndex(exports={"maps/mp/_utility": {"main"}}, animtrees={"fxanim_props"},
                        builtins={"server": {"getanimlength", "useanimtree", "waittillmatch", "random",
                                           "waittill_notify_or_timeout"}, "client": set()})
    result = GscTranslator(script_index=index, ai_trees={"generic_human"}, ai_animations=ANIMS) \
        .translate(SLIDE, "maps/zombie_coast_cave_slide.gsc")
    code = "\n".join(line for line in result.output.splitlines() if not line.strip().startswith("//"))
    return code, result


def test_carried_animations_become_state_names_and_the_rest_are_removed():
    code, result = _translate()
    assert 'level.scr_anim["zombie"]["fast_pull_4"] = "codport_ai_zombie_caveslide_traverse";' in code
    assert 'level.scr_anim["zombie"]["gone"] = undefined;' in code
    assert sorted(result.ai_states) == sorted(ANIMS)
    assert "generic_human" not in code


def test_animation_calls_become_the_helpers_and_script_calls_keep_their_states():
    code, _ = _translate()
    assert ('self codport_animscripted("emerge_anim", self.origin, self.angles, '
            '"codport_ai_zombie_boss_emerge_from_water");') in code
    assert 'self codport_animflagged("dance_anim", dance_anim);' in code
    assert 'who thread dance("codport_ai_zombie_flinger_flail");' in code
    assert "UseAnimTree" not in code                                      # no state form: removed
    assert 'x = self codport_anim_length("codport_ai_zombie_flinger_flail");' in code
    assert code.count("codport_animscripted( notify_name, origin, angles, state )") == 1


def test_animations_held_in_variables_are_states_too():
    # zombie_coast v74: left in Black Ops' shape, these read the notify as the origin and a state as an
    # xanim, and the thread ended -- the V-R11's human never ran for the lighthouse (the egg's last
    # step), George's surfacing stopped before it began.
    code, _ = _translate()
    assert 'self codport_animscripted("zombie_react", self.origin, self.angles, react_anim);' in code
    assert 'waittill_notify_or_timeout("death", self codport_anim_length(react_anim));' in code
    assert 'self.animname = "human_zombie";' in code
    assert 'emerge_anim = "codport_ai_zombie_boss_emerge_from_water";' in code
    assert "time = self codport_anim_length(emerge_anim);" in code
    assert 'self codport_animscripted("emerge_anim", self.origin, self.angles, emerge_anim);' in code
    assert "getAnimLength(" not in code and "self animscripted(\"" not in code
    assert code.count("\ncodport_anim_length( state )\n") == 1


def test_states_are_added_once_with_a_death_notify_for_deaths():
    asd = "zm_idle : restart notify idle_anim\n{\n\tai_zombie_idle_v1_delta\n}\n"
    out = add_states(asd, ["ai_zombie_caveslide_traverse", "ai_zombie_blackhole_death_preburst_v1"])
    assert "codport_ai_zombie_caveslide_traverse : restart notify codport_anim\n{\n\tai_zombie_caveslide_traverse\n}" in out
    assert "codport_ai_zombie_blackhole_death_preburst_v1 : restart notify death_anim" in out
    assert add_states(out, ["ai_zombie_caveslide_traverse"]).count(state_name("ai_zombie_caveslide_traverse") + " :") == 1


CROSSBOW = r"""
monkey_bolt_taunt( taunt_anim )
{
	self animscripted( "zombie_taunt", self.origin, self.angles, taunt_anim, "normal", undefined, 1, 0.4 );
	wait 1;
}
"""


def test_black_ops_actor_form_outside_an_ai_tree_function_is_the_helper_too():
    # zombie_coast v75's audit: the crossbow bolt's taunt, in a function no AI tree governs, kept
    # Black Ops' eight-argument form, which Black Ops II reads with the notify as the origin.
    index = ScriptIndex(exports={}, animtrees=set(), builtins={"server": {"wait"}, "client": set()})
    result = GscTranslator(script_index=index, ai_trees={"generic_human"}, ai_animations=ANIMS) \
        .translate(CROSSBOW, "maps/_zombiemode_weap_crossbow.gsc")
    code = "\n".join(line for line in result.output.splitlines() if not line.strip().startswith("//"))
    assert 'self codport_animscripted("zombie_taunt", self.origin, self.angles, taunt_anim);' in code
    assert code.count("codport_animscripted( notify_name, origin, angles, state )") == 1


DANCER = r"""
#using_animtree( "generic_human" );
beat_break( str_anim )
{
	self endon( "death" );
	while ( IsDefined( self ) && IsAlive( self ) )
	{
		dance_anim = str_anim;
		self SetFlaggedAnimKnobAllRestart( "dance_anim", dance_anim, %body, 1, .1, 1 );
		animscripts\traverse\zombie_shared::wait_anim_length( dance_anim, .02 );
	}
}

spin()
{
	while ( 1 )
	{
		self UseAnimTree( #animtree );
	}
}

spin_with_helper()
{
	while ( 1 )
	{
		self UseAnimTree( #animtree );
		waits_inside();
	}
}

spin_dance()
{
	while ( 1 )
	{
		self SetFlaggedAnimKnobAllRestart( "dance_anim", %ai_zombie_flinger_flail, %body, 1, .1, 1 );
		self UseAnimTree( #animtree );
	}
}

waits_inside()
{
	wait 1;
}
"""


def test_the_egg_dancer_waits_out_its_animation_and_no_loop_is_left_without_a_wait():
    # zombie_coast v77: beat_break lost its only wait (zombie_shared::wait_anim_length, unresolvable),
    # leaving `while ( alive ) { play; }` -- an infinite loop the moment the V-R11's human reached the light.
    index = ScriptIndex(exports={"maps/mp/_utility": {"main"}}, animtrees={"fxanim_props"},
                        builtins={"server": {"isdefined", "isalive", "wait", "endon"}, "client": set()})
    result = GscTranslator(script_index=index, ai_trees={"generic_human"}, ai_animations=ANIMS) \
        .translate(DANCER, "maps/zombie_coast_eggs.gsc")
    code = "\n".join(line for line in result.output.splitlines() if not line.strip().startswith("//"))
    beat = code[code.index("beat_break("):code.index("\nspin(")]
    assert "self codport_wait_anim_length(dance_anim, .02);" in beat
    assert code.count("codport_wait_anim_length( state, blend )") == 1
    spin = code[code.index("\nspin("):code.index("\nspin_with_helper(")]
    assert "wait 0.05;" in spin                       # the removed call was all the loop did
    helper = code[code.index("\nspin_with_helper("):code.index("\nspin_dance(")]
    assert "wait 0.05;" not in helper                 # a script call that may wait: left as it is
    dance = code[code.index("\nspin_dance("):code.index("\nwaits_inside(")]
    assert "codport_animflagged(" in dance and "wait 0.05;" in dance  # playing a state does not wait
