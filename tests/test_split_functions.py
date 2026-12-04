from codport.gsc.splitter import split_by_functions

SCRIPT = """#include maps\\mp\\_utility;

main()
{
	level thread helper_a();
	level.cb = ::helper_b;
	x = "helper_a( not a call )";
}

#using_animtree( "zombie" );

helper_a()
{
	helper_b();
	keep_me();
}

keep_me()
{
}

helper_b()
{
	// helper_a() in a comment stays as it is
	self thread helper_a();
}
"""


def test_whole_functions_move_and_every_cross_reference_is_qualified():
    result = split_by_functions(SCRIPT, "maps/mp/test_map.gsc", keep_fraction=0.3)
    assert result.ok
    part, root = result.parts[0], result.parts[1]
    assert part.name == "maps/mp/test_map_part1.gsc" and root.is_root
    assert "main()" in root.source and "main()" not in part.source
    moved = [n for n in ("helper_a", "keep_me", "helper_b") if f"\n{n}()" in part.source]
    assert moved
    for name in moved:
        # root -> part: calls and pointers are qualified; strings are not touched
        if f"{name}(" in SCRIPT.split("main()")[1].split("}")[0]:
            assert f"maps\\mp\\test_map_part1::{name}" in root.source
    assert '"helper_a( not a call )"' in root.source
    # the animtree directive in force travels with the moved functions
    assert '#using_animtree( "zombie" );' in part.source
    assert "#include maps\\mp\\_utility;" in part.source
