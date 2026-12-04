"""
The audit's gate on loops left with nothing that waits (codport.validate.output_audit.check_loops_yield).

zombie_coast v77: the egg dancer `beat_break` had lost `zombie_shared::wait_anim_length`, its only
wait, and looped forever the moment the V-R11's human reached the lighthouse light.
"""

from __future__ import annotations

from pathlib import Path

from codport.validate.output_audit import check_loops_yield

SCRIPT = """beat_break( str_anim )
{
	while ( IsDefined(self) && IsAlive(self) )
	{
		self codport_animflagged("dance_anim", str_anim);
		// codport: removed maps\\mp\\animscripts\\traverse\\zombie_shared::wait_anim_length() -- no script
	}
}

counted()
{
	for ( i = 0; i < players.size; i++ )
	{
		// codport: removed SetClientDvars() -- no script or builtin named 'SetClientDvars'
	}
}

forever()
{
	for ( ;; )
	{
		// codport: removed SetWaterSheeting() -- no script or builtin
	}
}

fixed()
{
	while ( 1 )
	{
		self codport_animflagged("dance_anim", "x");
		// codport: removed something() -- gone
		wait 0.05;
	}
}

calls_script()
{
	while ( 1 )
	{
		// codport: removed something() -- gone
		might_wait();
	}
}

might_wait()
{
	wait 1;
}
"""


def test_only_loops_that_can_never_wait_are_flagged(tmp_path: Path):
    (tmp_path / "maps").mkdir()
    (tmp_path / "maps" / "egg.gsc").write_text(SCRIPT, encoding="utf-8")
    result = check_loops_yield(tmp_path)
    assert result["loops"] == ["maps/egg.gsc:3", "maps/egg.gsc:20"]
    assert not result["ok"]
