"""A script function named like a Black Ops II builtin (WaW dlc3_code's spawnFX) is renamed, not shadowed."""

from codport.gsc.builtin_shadow import rename, shadowing

SRC = "init()\n{\n\tspawnFX();\n\tlevel thread spawnfx_helper();\n}\n\nspawnFX()\n{\n\tfx = spawnfx( level._effect[\"x\"], (0,0,0) );\n}\n"


def test_own_function_is_renamed_and_the_builtin_call_inside_is_not():
    found = shadowing([("maps/dlc3_code.gsc", SRC)], {"spawnfx", "playfx"})
    assert found == {"maps/dlc3_code.gsc": {"spawnFX"}}
    out, n = rename(SRC, {"spawnFX"}, {"spawnFX"})
    assert "codport_spawnFX();" in out and "\ncodport_spawnFX()\n" in out
    # World at War resolved a script's own function before the builtin (dlc3_code's `spawnFX();` with no
    # arguments compiled and ran there), so every unqualified call in the defining file is the map's own.
    assert "spawnfx_helper" in out


def test_qualified_references_elsewhere_follow():
    out, n = rename("x()\n{\n\tthread maps\dlc3_code::spawnFX();\n\tspawnfx( a, b );\n}\n", set(), {"spawnFX"})
    assert "maps\dlc3_code::codport_spawnFX();" in out and "\tspawnfx( a, b );" in out


def test_a_statement_at_column_zero_is_not_a_definition():
    src = 'init()\n{\nprintln( "x" );\n}\n'
    assert shadowing([("clientscripts/dlc3_code.csc", src)], {"println"}) == {}


def test_weapon_name_from_key():
    from codport.convert.strings import weapon_name_from_key

    assert weapon_name_from_key("ZOMBIE_CYMBAL_MONKEY") == "Cymbal Monkey"
