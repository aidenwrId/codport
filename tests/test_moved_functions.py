"""
A function Black Ops II moved to a sibling script is called there, not dropped (codport/gsc/translator.py).

zombie_coast v68: `maps\\_zombiemode_spawner` maps to `_zm_spawner`, but Black Ops II keeps `find_flesh` in
`_zm_ai_basic` and `set_zombie_run_cycle` in `_zm_utility`. Both calls were removed, and a zombie that
came down the cave slide never restarted its hunt.
"""

from __future__ import annotations

from codport.bo2.script_index import ScriptIndex
from codport.gsc.translator import GscTranslator
from codport.plugins.treyarch import TREYARCH_INCLUDE_MAP

INDEX = ScriptIndex(
    exports={
        "maps/mp/zombies/_zm_spawner": {"zombie_spawn_init"},
        "maps/mp/zombies/_zm_ai_basic": {"find_flesh"},
        "maps/mp/zombies/_zm_utility": {"set_zombie_run_cycle", "pick_up"},
        "maps/mp/_ballistic_knife": {"pick_up"},
        "maps/mp/zombies/_zm_weapons": {"pick_up"},
    },
    arity={
        "maps/mp/zombies/_zm_ai_basic": {"find_flesh": 0},
        "maps/mp/zombies/_zm_utility": {"set_zombie_run_cycle": 1, "pick_up": 3},
        "maps/mp/zombies/_zm_weapons": {"pick_up": 0},
    },
)

SLIDE = """
slide()
{
	self notify( "stop_find_flesh" );
	self thread maps\\_zombiemode_spawner::find_flesh();
	maps\\_zombiemode_spawner::set_zombie_run_cycle( "sprint" );
	maps\\_zombiemode_spawner::set_zombie_run_cycle( "sprint", 1 );
	maps\\_zombiemode_spawner::pick_up();
	level.cb = maps\\_zombiemode_spawner::find_flesh;
}
"""


def _translate():
    return GscTranslator(include_map=TREYARCH_INCLUDE_MAP, script_index=INDEX).translate(SLIDE, "maps/zombie_coast_cave_slide.gsc")


def test_a_moved_function_is_called_where_black_ops_ii_keeps_it():
    result = _translate()
    out = result.output
    assert "self thread maps\\mp\\zombies\\_zm_ai_basic::find_flesh();" in out
    assert 'maps\\mp\\zombies\\_zm_utility::set_zombie_run_cycle("sprint");' in out
    assert "level.cb = maps\\mp\\zombies\\_zm_ai_basic::find_flesh;" in out
    moved = [f for f in result.findings if f.code == "SCR_CALL_MOVED"]
    assert len(moved) == 3


def test_it_is_not_a_guess():
    out = _translate().output
    # More arguments than the new home declares would not link, so the call is still dropped.
    assert 'set_zombie_run_cycle("sprint", 1)' not in out
    # Two sibling scripts export the name: which one Black Ops meant is unknowable.
    assert "_zm_utility::pick_up" not in out and "_zm_weapons::pick_up" not in out
