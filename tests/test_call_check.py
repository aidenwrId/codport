"""
Unqualified script calls nothing in Black Ops II resolves fail only at load (`Unresolved external`).

v173's hot-patch scaled the player's ice with `SetScale`, which compiled and stopped the map:
codport.gsc.call_check finds such a call before a script ships.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from codport.gsc.call_check import defined_functions, unknown_calls

SCRIPT = """
codport_ice_hold( on )
{
	// SetScale( 2 ) in a comment is not a call
	block = Spawn( "script_model", self.origin );
	block SetModel( "p_zom_freeze_effect_ice" );
	block SetScale( 1.6 );
	if ( GetDvarInt( "x" ) )
		helper();
	maps\\mp\\other::elsewhere();
	thread waittill_any( "death" );
}

helper()
{
}
"""


def test_a_call_no_builtin_or_script_answers_is_found():
    builtins = {"spawn", "setmodel"}
    missing = unknown_calls(SCRIPT, {"waittill_any"}, lambda n: n in builtins)
    assert missing == ["setscale"]


def test_the_script_s_own_functions_answer_its_calls():
    assert defined_functions(SCRIPT) == {"codport_ice_hold", "helper"}


def test_the_coast_patches_call_only_what_black_ops_ii_has():
    """Every function the coast patches add or change, against the installed game's own tables."""
    import sys

    from codport.bo2.exe_builtins import game_executable, read_builtin_tables
    from codport.bo2.script_index import ScriptIndex

    storage = Path.home() / "AppData" / "Local" / "Plutonium" / "storage" / "t6"
    project = Path.home() / "Documents" / "codport" / "zombie_coast_bo2_v66"
    exe = game_executable(storage, "zm")
    tables = read_builtin_tables(exe) if exe else None
    index = ScriptIndex.load(project.parent / "bo2_script_index_zm.json")
    if not tables or not index or not (project / "scripts_src").is_dir():
        pytest.skip("needs the installed game and the zombie_coast project")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "dev"))
    import hotpatch

    text = "\n\n".join(hotpatch.candidate_functions("zombie_coast").values())
    builtins = {name for key, table in tables.items() if key.startswith("server|") for name in table}
    known = {name for names in index.exports.values() for name in names}
    for path in (project / "scripts_src").rglob("*.gsc"):
        known |= defined_functions(path.read_bytes().decode("utf-8", "replace"))
    assert unknown_calls(text, known, lambda n: n in builtins or index.is_builtin(n)) == []
