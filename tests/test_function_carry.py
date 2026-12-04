r"""
A source library helper Black Ops II lacks travels with the script instead of being deleted.

Regression for zombie_coast (2026-09-25): `array_remove`, `array_add`, `array_remove_nokeys` and
`array_removeUndefined` (Black Ops' common_scripts\utility) were deleted from 20 call sites, so
`zones = array_remove( zones, zone );` stopped shrinking `zones`.
"""

from __future__ import annotations

from codport.gsc.source_library import SourceLibrary, functions_in
from codport.gsc.translator import GscTranslator

UTILITY = r"""
array_remove( ents, remover, keepArrayKeys )
{
	newents = [];
	keys = getArrayKeys( ents );
	for( i = keys.size - 1; i >= 0; i-- )
	{
		if( ents[ keys[ i ] ] != remover )
			newents[ newents.size ] = ents[ keys[ i ] ];
	}
	return newents;
}

array_add( array, item )
{
	array[ array.size ] = item;
	return array;
}

array_add_twice( array, item )
{
	array = array_add( array, item );
	return array_add( array, item );
}

uses_an_anim()
{
	self setanim( %some_anim );
}

uses_a_missing_builtin()
{
	self totally_gone_builtin();
}
"""

MAP = r"""#include common_scripts\utility;

main()
{
	zones = [];
	zones = array_add_twice( zones, "a" );
	zones = array_remove( zones, "a" );
	uses_an_anim();
	uses_a_missing_builtin();
}
"""


class _Index:
    builtins = {"getarraykeys", "setanim"}

    def is_builtin(self, name, instance="server"):
        return name in self.builtins

    def has_function(self, namespace, name):
        return False

    def providers_of(self, name, instance="server"):
        return []

    def has_animtree(self, name):
        return False

    def has_namespace(self, name):
        return True

    def resolve(self, namespace, name):
        return ""

    def declared_parameters(self, namespace, name):
        return None

    def __bool__(self):
        return True


def _library():
    lib = SourceLibrary()
    from codport.gsc.source_library import Definition

    for name, text in functions_in(UTILITY).items():
        lib.by_name.setdefault((name, False), {})["common_scripts/utility"] = Definition(
            name, "common_scripts/utility", False, text)
    return lib


def test_functions_are_read_whole_and_nested_braces_do_not_end_them():
    functions = functions_in(UTILITY)
    assert set(functions) == {"array_remove", "array_add", "array_add_twice", "uses_an_anim", "uses_a_missing_builtin"}
    assert functions["array_remove"].rstrip().endswith("return newents;\n}")


def test_helpers_are_carried_with_what_they_call_and_the_rest_is_still_removed():
    result = GscTranslator(script_index=_Index(), source_library=_library()).translate(MAP, "maps/mp/m.gsc")
    out = result.output
    # Carried, renamed, and so are their own library calls.
    assert "zones = codport_array_add_twice( zones, \"a\" );" in out or "codport_array_add_twice(" in out
    assert "codport_array_remove(" in out
    carried = functions_in(out)
    assert {"codport_array_remove", "codport_array_add", "codport_array_add_twice"} <= set(carried)
    assert "codport_array_add(" in carried["codport_array_add_twice"]
    assert sorted(result.functions_carried) == ["common_scripts/utility::array_add",
                                                "common_scripts/utility::array_add_twice",
                                                "common_scripts/utility::array_remove"]
    # An animation or a call Black Ops II lacks inside the definition: not carried, removed as before.
    assert "uses_an_anim" in result.calls_unresolved and "uses_a_missing_builtin" in result.calls_unresolved
    assert "codport_uses_an_anim" not in out and "codport_uses_a_missing_builtin" not in out


def test_without_a_library_calls_are_removed_as_before():
    result = GscTranslator(script_index=_Index()).translate(MAP, "maps/mp/m.gsc")
    assert "array_remove" in result.calls_unresolved and "codport_" not in result.output


class _IndexWithProviders(_Index):
    """get_players() is a script function of common_scripts/utility in Black Ops II, not a builtin."""

    def providers_of(self, name, instance="server"):
        return ["common_scripts/utility"] if name == "get_players" else []


FOG = r"""
set_splitscreen_fog( dist )
{
	level thread default_fog_print();
}

default_fog_print()
{
	wait_for_first_player();
}

wait_for_first_player()
{
	players = get_players( "all" );
}
"""


def test_an_include_a_nested_carry_needs_reaches_the_host_script():
    """zombie_coast v53: the map failed to load on an unresolved get_players in its createart script."""
    lib = SourceLibrary()
    from codport.gsc.source_library import Definition

    for name, text in functions_in(FOG).items():
        lib.by_name.setdefault((name, False), {})["maps/_utility"] = Definition(name, "maps/_utility", False, text)
    host = "main()\n{\n\tset_splitscreen_fog( 1 );\n}\n"
    result = GscTranslator(script_index=_IndexWithProviders(), source_library=lib).translate(host, "maps/mp/createart/m_art.gsc")
    assert "codport_wait_for_first_player" in functions_in(result.output)
    assert r"#include common_scripts\utility;" in result.output


def test_a_namespaced_call_is_carried_only_from_its_own_script():
    """zombie_coast v53: mptype/player_t5_zm_coast::precache() became maps/_utility::precache( model )."""
    lib = SourceLibrary()
    from codport.gsc.source_library import Definition

    text = "precache( model )\n{\n\tent = spawn( \"script_model\", ( 0, 0, 0 ) );\n}\n"
    lib.by_name.setdefault(("precache", False), {})["maps/_utility"] = Definition("precache", "maps/_utility", False, text)
    lib.by_name.setdefault(("spawn_helper", False), {})["mptype/player_t5_zm_coast"] = Definition(
        "spawn_helper", "mptype/player_t5_zm_coast", False, "spawn_helper()\n{\n}\n")

    class _NoMptype(_Index):
        builtins = {"spawn"}

        def resolve(self, namespace, name):
            return "no such script" if namespace.startswith("mptype/") else ""

    host = "main()\n{\n\tmptype" + chr(92) + "player_t5_zm_coast::precache();\n}\n"
    result = GscTranslator(script_index=_NoMptype(), source_library=lib).translate(host, "maps/mp/zombie_coast.gsc")
    assert "codport_precache" not in result.output
    assert not result.functions_carried
    assert "precache" in " ".join(result.calls_unresolved)


def test_indented_top_level_functions_are_read():
    # Black Ops' clientscripts/_filter.csc defines every filter one tab in; unread, the frost filter
    # (init_filter_frost, ...) could not be carried and was removed from zombie_coast.csc.
    text = ("init_filter_indices()\n{\n\tlevel.filter_matcount = 4;\n}\n\n"
            "\tinit_filter_frost( player )\n\t{\n\t\tinit_filter_indices();\n\t\tif ( 1 )\n\t\t{\n\t\t}\n\t}\n")
    found = functions_in(text)
    assert set(found) == {"init_filter_indices", "init_filter_frost"}
    assert found["init_filter_frost"].startswith("init_filter_frost( player )")
    assert "if" not in found
