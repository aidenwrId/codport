"""
The audit's gate on animation calls left in Black Ops' shape (codport.validate.output_audit).

zombie_coast v74: the V-R11's `animscripted( "zombie_react", ... )` read the notify as an origin and
ended the thread before the human ran for the lighthouse -- the easter egg's last step -- and George's
surfacing took `getAnimLength` of a state name.
"""

from __future__ import annotations

from pathlib import Path

from codport.validate.output_audit import check_animation_call_shapes

BLACK_OPS_SHAPES = """
react()
{
	react_anim = random( level._zombie_humangun_react[ self.animname ] );
	self animscripted("zombie_react", self.origin, self.angles, react_anim, "normal", undefined, 1, 0.4);
}

rise()
{
	emerge_anim = "codport_ai_zombie_boss_emerge_from_water";
	time = getAnimLength(emerge_anim);
	wait getanimlength( "codport_ai_zombie_boss_return_to_water" );
}
"""

BLACK_OPS_II_SHAPES = """
react()
{
	// self animscripted("zombie_react", self.origin, self.angles, react_anim);
	self codport_animscripted("zombie_react", self.origin, self.angles, react_anim);
	self animscripted( self.origin, self.angles, "zm_rise", 0 );
	self stopanimscripted();
}

props()
{
	a = anims[ randomint( anims.size ) ];
	wait getanimlength( a );
	x = getanimlength( %fxanim_gp_seagull_circle_01 );
}

other()
{
	a = "not an animation";
}
"""


def _scripts(tmp_path: Path, text: str) -> Path:
    root = tmp_path / "maps"
    (root / "mp").mkdir(parents=True)
    (root / "mp" / "a.gsc").write_text(text, encoding="utf-8")
    return root


def test_black_ops_shapes_are_found(tmp_path):
    result = check_animation_call_shapes(_scripts(tmp_path, BLACK_OPS_SHAPES))
    assert result["animscripted"] == ["mp/a.gsc:5"]
    assert result["getanimlength"] == ["mp/a.gsc:11", "mp/a.gsc:12"]
    assert not result["ok"]


def test_black_ops_ii_shapes_pass(tmp_path):
    # A variable set to a string in another function is not the one getanimlength reads.
    result = check_animation_call_shapes(_scripts(tmp_path, BLACK_OPS_II_SHAPES))
    assert result == {"animscripted": [], "getanimlength": [], "ok": True}
