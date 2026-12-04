"""
Tests for the GSC subsystem.

The parser is verified against real shipped Treyarch script in
`tests/test_regression.py`; these cover the constructs individually so a
failure points at the rule that broke.
"""

from __future__ import annotations

import pytest

from codport.gsc import ast
from codport.gsc.api import Availability, lookup
from codport.gsc.lexer import TokenType, tokenize
from codport.gsc.parser import parse
from codport.gsc.translator import GscTranslator

# ---------------------------------------------------------------------------
# lexer
# ---------------------------------------------------------------------------


def test_backslash_is_a_path_separator_not_an_escape():
    tokens = tokenize(r"#include maps\_utility;")
    paths = [t for t in tokens if t.type is TokenType.PATH]
    assert paths and paths[0].value == r"maps\_utility"


def test_backslash_inside_a_string_is_an_escape():
    tokens = tokenize(r'x = "a\"b";')
    strings = [t for t in tokens if t.type is TokenType.STRING]
    assert strings[0].value == 'a"b'


def test_developer_blocks_are_marked():
    tokens = tokenize("a(); /# b(); #/ c();")
    inside = [t.value for t in tokens if t.in_dev_block and t.type is TokenType.IDENT]
    assert "b" in inside
    assert "a" not in inside and "c" not in inside


def test_comments_are_dropped_by_default():
    tokens = tokenize("a(); // playFx here\n/* block */ b();")
    idents = [t.value for t in tokens if t.type is TokenType.IDENT]
    assert idents == ["a", "b"]


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------


def test_parses_a_function_and_its_calls():
    result = parse("main()\n{\n\tself setModel( \"x\" );\n}\n")
    assert result.ok
    assert len(result.script.functions) == 1

    calls = list(result.script.all_calls())
    assert len(calls) == 1
    assert calls[0].name == "setModel"
    assert calls[0].is_method


def test_namespaced_call():
    result = parse("f(){ maps\\_utility::doThing( 1, 2 ); }")
    call = next(result.script.all_calls())
    assert call.namespace == r"maps\_utility"
    assert call.name == "doThing"
    assert call.arg_count if False else len(call.args) == 2


def test_threaded_call():
    result = parse("f(){ thread worker(); level thread other(); }")
    calls = list(result.script.all_calls())
    assert all(c.threaded for c in calls)


def test_animref_is_not_modulo():
    """`%name` names an animation; `a % b` is arithmetic."""
    result = parse('f(){ level.scr_anim["g"] = %o_gate_open; x = a % b; }')
    assert result.ok

    anims = [n for n in result.script.walk() if isinstance(n, ast.AnimRef)]
    assert [a.name for a in anims] == ["o_gate_open"]

    binops = [n for n in result.script.walk()
              if isinstance(n, ast.BinaryOp) and n.op == "%"]
    assert len(binops) == 1


@pytest.mark.parametrize("method", ["waittill", "notify", "endon", "waittillmatch"])
def test_keyword_methods_stay_attached_to_their_receiver(method):
    """
    `ent waittill("x")` is one statement, not two.

    These names are keywords *and* methods. Treating them as unusable method
    names split the receiver off into a bare statement, producing GSC that does
    not compile -- which is exactly what happened on Der Riese.
    """
    result = parse(f'f() {{ bridge {method}( "rotatedone" ); }}')
    assert result.ok and result.raw_nodes == 0

    calls = list(result.script.all_calls())
    assert len(calls) == 1
    assert calls[0].name == method
    assert calls[0].is_method

    rendered = result.script.render()
    assert f'bridge {method}("rotatedone")' in rendered
    assert "bridge;" not in rendered


def test_control_flow_keywords_do_not_become_methods():
    """The narrower blocker set must still stop `x if (...)` being a call."""
    result = parse("f(){ x = 1; if ( x ) { y(); } }")
    assert result.ok
    assert {c.name for c in result.script.all_calls()} == {"y"}


def test_function_pointer_call():
    result = parse("f(){ [[ level.func ]]( 1 ); }")
    call = next(result.script.all_calls())
    assert call.is_pointer


def test_vector_literal():
    result = parse("f(){ x = ( 1, 2, 3 ); }")
    vectors = [n for n in result.script.walk() if isinstance(n, ast.Vector)]
    assert len(vectors) == 1 and len(vectors[0].components) == 3


def test_parenthesised_expression_is_not_a_vector():
    result = parse("f(){ x = ( 1 + 2 ); }")
    assert not [n for n in result.script.walk() if isinstance(n, ast.Vector)]


def test_switch_with_shared_case_labels():
    result = parse("f(){ switch(x) { case 1: case 2: y(); break; default: z(); } }")
    switches = [n for n in result.script.walk() if isinstance(n, ast.Switch)]
    assert len(switches) == 1
    assert len(switches[0].cases) == 2
    assert switches[0].cases[0].values and len(switches[0].cases[0].values) == 2
    assert not switches[0].cases[1].values  # default


def test_foreach_with_key_and_value():
    result = parse("f(){ foreach ( k, v in arr ) { use(v); } }")
    loops = [n for n in result.script.walk() if isinstance(n, ast.Foreach)]
    assert loops[0].key_var == "k" and loops[0].value_var == "v"


def test_unparseable_statement_is_contained_not_fatal():
    """One bad line must not lose the rest of the file."""
    result = parse("f(){ good(); @@@ ; alsoGood(); }")
    assert result.raw_nodes >= 1
    names = {c.name for c in result.script.all_calls()}
    assert "good" in names and "alsoGood" in names


@pytest.mark.parametrize(
    "literal",
    [r'"line one\nline two"', r'"tab\there"', r'"quote \" inside"', r'"back \\ slash"'],
)
def test_string_escapes_survive_a_round_trip(literal):
    """
    The lexer decodes escapes into real characters, so rendering must put them
    back. Emitting a raw newline inside a literal produces an unterminated
    string and the whole script fails to compile.
    """
    first = parse(f"f(){{ println({literal}); }}")
    rendered = first.script.render()

    assert "\n" not in rendered.split("println(")[1].split(");")[0]

    second = parse(rendered)
    assert second.ok and second.raw_nodes == 0

    original = next(first.script.all_calls()).args[0]
    reparsed = next(second.script.all_calls()).args[0]
    assert original.value == reparsed.value


def test_render_round_trips():
    source = """
main()
{
\tlevel.x = 1;
\tif ( isDefined( level.x ) )
\t{
\t\tthread worker( level.x );
\t}
\telse
\t{
\t\twait 0.05;
\t}
}
"""
    first = parse(source)
    second = parse(first.script.render())
    assert second.ok
    assert len(second.script.functions) == len(first.script.functions)
    assert len(list(second.script.all_calls())) == len(list(first.script.all_calls()))


# ---------------------------------------------------------------------------
# api + translator
# ---------------------------------------------------------------------------


def test_absent_builtins_are_marked():
    entry = lookup("buttonPressed")
    assert entry is not None and entry.availability is Availability.ABSENT
    assert entry.evidence


def test_developer_only_builtins_are_marked():
    entry = lookup("openFile")
    assert entry is not None and entry.availability is Availability.DEVELOPER_ONLY


def test_include_is_remapped():
    translator = GscTranslator(include_map={r"maps\_zombiemode": r"maps\mp\zombies\_zm"})
    result = translator.translate("#include maps\\_zombiemode;\nmain(){}", "t.gsc")
    assert result.includes_rewritten[r"maps\_zombiemode"] == r"maps\mp\zombies\_zm"
    assert r"maps\mp\zombies\_zm" in result.output


def test_sibling_references_follow_the_scripts_into_the_bo2_tree():
    """
    The map script moves to `maps\\mp\\`, so its calls have to move with it.

    A Black Ops zombie map calls its own siblings as `maps\\<map>_fx::main()`.
    Once those files are written to `maps\\mp\\` and the reference is not, it
    names a path no fastfile contains -- and because the gates judge a
    namespace by whether it resolves, such a call is not merely broken, it is
    deleted as unresolvable.
    """
    from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES

    translator = GscTranslator(path_rules=TREYARCH_SCRIPT_PATH_RULES)
    result = translator.translate(
        "#include maps\\zombie_coast_fx;\n"
        "main(){ maps\\zombie_coast_fx::main(); "
        "level.f = maps\\zombie_coast::anim_override_func; }",
        "maps/zombie_coast.gsc",
    )

    assert r"maps\mp\zombie_coast_fx::main()" in result.output
    assert r"maps\mp\zombie_coast::anim_override_func" in result.output
    assert r"#include maps\mp\zombie_coast_fx" in result.output
    assert result.namespaces_moved[r"maps\zombie_coast_fx"] == r"maps\mp\zombie_coast_fx"


def test_a_renamed_library_is_renamed_at_the_call_site_too():
    """
    `maps\\_zombiemode` became `maps\\mp\\zombies\\_zm`, not `maps\\mp\\_zombiemode`.

    Two ways this went wrong. The rename was applied to `#include` and nowhere
    else, so `maps\\_zombiemode::foo()` reached the gate still spelled the Black
    Ops way and was deleted as unresolvable -- with Black Ops II's own
    replacement present under the new name. And the structural move must not
    pre-empt the rename, or the call lands on a path that does not exist.
    """
    from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES

    translator = GscTranslator(
        include_map={r"maps\_zombiemode": r"maps\mp\zombies\_zm"},
        path_rules=TREYARCH_SCRIPT_PATH_RULES,
    )
    result = translator.translate(
        "#include maps\\_zombiemode;\nmain(){ maps\\_zombiemode::foo(); }",
        "maps/zombie_coast.gsc",
    )

    assert r"maps\mp\_zombiemode" not in result.output
    assert r"maps\mp\zombies\_zm::foo()" in result.output


class _FakeIndex:
    """A stand-in for the index built from the user's Black Ops II install."""

    def __init__(self, exports):
        self.exports = {k: {f.lower() for f in v} for k, v in exports.items()}
        self.animtrees = set()

    def has_namespace(self, namespace):
        return namespace.replace("\\", "/").lower() in self.exports

    def has_function(self, namespace, name):
        return name.lower() in self.exports.get(namespace.replace("\\", "/").lower(), ())

    def has_animtree(self, name):
        return False

    def resolve(self, namespace, name):
        key = namespace.replace("\\", "/").lower()
        if key not in self.exports:
            return f"no script {key!r}"
        if name.lower() not in self.exports[key]:
            return f"{key!r} exports no {name!r}"
        return ""

    def declared_parameters(self, namespace, name):
        return None

    def is_builtin(self, name, instance="server"):
        return True

    def providers_of(self, name, instance="server"):
        return []

    def __bool__(self):
        return True


def test_a_renamed_zombie_library_is_recovered_when_the_game_confirms_it():
    """
    `maps\\_laststand` is `maps\\mp\\zombies\\_zm_laststand` in Black Ops II.

    Treyarch moved the zombie libraries under `maps\\mp\\zombies\\` and renamed
    `_zombiemode` to `_zm`. Without the convention these calls were deleted as
    unresolvable, with the game's own replacement sitting right there.

    The convention only proposes. The call is taken across because the index
    built from the install confirms both the script and the function.
    """
    from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES

    index = _FakeIndex({"maps/mp/zombies/_zm_laststand": {"revive_player"}})
    translator = GscTranslator(script_index=index, path_rules=TREYARCH_SCRIPT_PATH_RULES)
    result = translator.translate(
        "main(){ maps\\_laststand::revive_player(); }", "maps/zombie_coast.gsc"
    )

    assert r"maps\mp\zombies\_zm_laststand::revive_player()" in result.output
    assert not result.calls_unresolved


def test_an_ambiguous_rename_is_refused_rather_than_guessed():
    """
    `maps\\_utility` matches `maps\\mp\\_utility` *and*
    `maps\\mp\\zombies\\_zm_utility`, and they are different libraries.

    Picking one by candidate ordering would be a guess dressed as a
    verification: if it went the wrong way the call would silently run someone
    else's function. Two survivors has to mean no answer.
    """
    from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES

    index = _FakeIndex(
        {
            "maps/mp/_utility": {"flag_wait"},
            "maps/mp/zombies/_zm_utility": {"flag_wait"},
        }
    )
    translator = GscTranslator(script_index=index, path_rules=TREYARCH_SCRIPT_PATH_RULES)
    result = translator.translate(
        "main(){ maps\\_utility::flag_wait(); }", "maps/zombie_coast.gsc"
    )

    assert r"maps\mp\zombies\_zm_utility" not in result.output


def test_a_library_black_ops_ii_does_not_have_is_still_removed():
    """
    The convention must not manufacture an answer where there is none.

    `maps\\_zombiemode_zone_manager` has no Black Ops II counterpart under any
    candidate spelling, and inventing one would ship a call that aborts the
    map load.
    """
    from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES

    index = _FakeIndex({"maps/mp/zombies/_zm_zonemgr": {"manage_zones"}})
    translator = GscTranslator(script_index=index, path_rules=TREYARCH_SCRIPT_PATH_RULES)
    result = translator.translate(
        "main(){ maps\\_zombiemode_zone_manager::zone_init(); }",
        "maps/zombie_coast.gsc",
    )

    assert "_zm_zonemgr" not in result.output
    assert any(f.code == "SCR_UNRESOLVED_EXTERNAL" for f in result.findings)


def test_the_zombie_bootstrap_is_substituted_not_deleted():
    """
    `maps\\_zombiemode::main()` is how Black Ops starts zombie mode.

    Black Ops II split the same job in two, so the call resolved against
    nothing and was removed as unavailable. The map then loaded with no
    framework running at all, and the first thing to notice was the client:

        Couldn't find animtree 'fxanim_props' on the server.

    `maps\\mp\\zombies\\_load::main()` is the only thing in the game that threads
    `maps\\mp\\_fxanim::init()`, and the client's `_fxanim.csc` always loads and
    always expects the server to have that tree.
    """
    from codport.gsc.bootstrap import TREYARCH_BOOTSTRAPS
    from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES

    index = _FakeIndex(
        {
            "maps/mp/zombies/_load": {"main"},
            "maps/mp/zombies/_zm": {"init"},
            "maps/mp/gametypes_zm/_spawning": {"level_use_unified_spawning"},
        }
    )
    translator = GscTranslator(
        script_index=index,
        path_rules=TREYARCH_SCRIPT_PATH_RULES,
        bootstraps=TREYARCH_BOOTSTRAPS["zm"],
    )
    result = translator.translate(
        "main(){\n"
        "    level.riser_type = \"snow\";\n"
        "    maps\\_zombiemode::main();\n"
        "    level.zombie_ai_limit = 24;\n"
        "}",
        "maps/zombie_coast.gsc",
    )

    assert "_zombiemode" not in result.output
    assert r"maps\mp\zombies\_load::main()" in result.output
    assert r"maps\mp\zombies\_zm::init()" in result.output

    lines = [line.strip() for line in result.output.splitlines() if line.strip()]
    riser = next(i for i, l in enumerate(lines) if "riser_type" in l)
    loader = next(i for i, l in enumerate(lines) if "_load::main()" in l)
    init = next(i for i, l in enumerate(lines) if "_zm::init()" in l)
    config = next(i for i, l in enumerate(lines) if "zombie_ai_limit" in l)

    # Everything happens where the source call was: Black Ops maps configure
    # zombie mode before that call, and what follows it expects zombie mode
    # running. zm_nuked.gsc sets zombie_ai_limit after _zm::init() as well.
    assert riser < loader < init < config


def test_zombie_mode_starts_before_the_zone_manager():
    r"""
    `_zm::init()` resets `level.zones`, so it must run before `manage_zones()` builds them.

    Appended to the end of main, it ran after the zone manager had built zombie_coast's
    twenty zones and emptied the table; the manager's loop then read zones that no longer
    existed and the server froze as the player spawned ("potential infinite loop in
    script", measured 2026-09-17).
    """
    from codport.gsc.bootstrap import TREYARCH_BOOTSTRAPS
    from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES
    from codport.plugins.treyarch import TREYARCH_INCLUDE_MAP

    index = _FakeIndex(
        {
            "maps/mp/zombies/_load": {"main"},
            "maps/mp/zombies/_zm": {"init"},
            "maps/mp/gametypes_zm/_spawning": {"level_use_unified_spawning"},
            "maps/mp/zombies/_zm_zonemgr": {"manage_zones"},
        }
    )
    translator = GscTranslator(
        script_index=index,
        path_rules=TREYARCH_SCRIPT_PATH_RULES,
        include_map=TREYARCH_INCLUDE_MAP,
        bootstraps=TREYARCH_BOOTSTRAPS["zm"],
    )
    result = translator.translate(
        "main(){\n"
        "    maps\\_zombiemode::main();\n"
        '    init_zones[0] = "beach_zone";\n'
        "    level thread maps\\_zombiemode_zone_manager::manage_zones( init_zones );\n"
        "    level thread electric_switch();\n"
        "}\n"
        "electric_switch(){ wait 1; }",
        "maps/zombie_coast.gsc",
    )

    lines = [l.strip() for l in result.output.splitlines()
             if l.strip() and not l.strip().startswith("//")]
    init = next(i for i, l in enumerate(lines) if r"maps\mp\zombies\_zm::init()" in l)
    zones = next(i for i, l in enumerate(lines) if "manage_zones" in l)
    assert init < zones
    assert not any("_zm::init()" in l for l in lines[zones:])


def test_a_bootstrap_the_install_cannot_confirm_is_not_written():
    """
    Half a bootstrap is worse than none.

    Emitting `_load::main()` without `_zm::init()` would start building a level
    for a game mode that never starts. If any step is unverified, none are
    written, and the omission is reported as an error rather than buried.
    """
    from codport.gsc.bootstrap import TREYARCH_BOOTSTRAPS
    from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES

    index = _FakeIndex({"maps/mp/zombies/_load": {"main"}})  # no _zm, no _spawning
    translator = GscTranslator(
        script_index=index,
        path_rules=TREYARCH_SCRIPT_PATH_RULES,
        bootstraps=TREYARCH_BOOTSTRAPS["zm"],
    )
    result = translator.translate(
        "main(){ maps\\_zombiemode::main(); }", "maps/zombie_coast.gsc"
    )

    assert "_load::main()" not in result.output
    assert any(f.code == "SCR_BOOTSTRAP_UNVERIFIED" for f in result.findings)


def test_multiplayer_namespaces_are_left_alone():
    """Black Ops multiplayer already uses `maps\\mp\\`; moving it again breaks it."""
    from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES

    translator = GscTranslator(path_rules=TREYARCH_SCRIPT_PATH_RULES)
    result = translator.translate(
        "main(){ maps\\mp\\mp_area51_fx::main(); }", "maps/mp/mp_area51.gsc"
    )

    assert r"maps\mp\mp_area51_fx::main()" in result.output
    assert "maps\\mp\\mp\\" not in result.output
    assert not result.namespaces_moved


def test_unsupported_call_is_flagged_not_replaced():
    translator = GscTranslator()
    result = translator.translate("main(){ x = buttonPressed( \"F1\" ); }", "t.gsc")

    assert "buttonPressed" in result.calls_unsupported
    # It must still be present in the output: silently removing gameplay is
    # worse than a clear failure.
    assert "buttonPressed" in result.output
    assert any(f.code == "SCR_UNSUPPORTED_CALL" for f in result.findings)
    assert result.confidence < 1.0


def test_asset_references_are_collected():
    translator = GscTranslator()
    result = translator.translate(
        'main(){ precacheModel( "prop_box" ); playSound( "zmb_laugh" ); '
        'e = getEnt( "door_01", "targetname" ); }',
        "t.gsc",
    )
    assert "prop_box" in result.referenced_models
    assert "zmb_laugh" in result.referenced_sounds
    assert "door_01" in result.referenced_targetnames


def test_local_functions_are_not_reported_as_unverified():
    translator = GscTranslator(known_bo2_symbols={"isdefined"})
    result = translator.translate("main(){ my_helper(); }\nmy_helper(){}", "t.gsc")
    assert "my_helper" not in result.calls_unverified


def test_developer_only_call_inside_dev_block_is_not_flagged():
    translator = GscTranslator()
    inside = translator.translate("main(){ /# openFile( \"a\" ); #/ }", "t.gsc")
    outside = translator.translate("main(){ openFile( \"a\" ); }", "t.gsc")
    assert not inside.calls_developer_only
    assert outside.calls_developer_only


@pytest.mark.parametrize(
    "source,expected",
    [
        ("f(){ x = GetDvarInt(#xblive_wagermatch); }", '#"xblive_wagermatch"'),
        ("f(){ self notify(#hash_name); }", '#"hash_name"'),
    ],
)
def test_hashed_names_are_quoted_for_bo2(source, expected):
    """
    Black Ops writes `#name`; Black Ops II requires `#"name"`.

    Verified with gsc-tool: the bare form is a syntax error for T6. This broke
    the mp_area51 port at line 10.
    """
    rendered = parse(source).script.render()
    assert expected in rendered


def test_animtree_directive_is_not_quoted():
    """`#animtree` is a directive used as a value and compiles unquoted."""
    rendered = parse("f(){ self useAnimTree(#animtree); }").script.render()
    assert "#animtree" in rendered
    assert '#"animtree"' not in rendered


def test_animtree_value_goes_with_the_declaration_that_backed_it():
    """
    `level.x = #animtree;` cannot outlive the `#using_animtree` above it.

    Coast stashes its tree this way for a later `UseAnimTree`. Dropping the
    declaration -- correct, Black Ops II has no `zombie_coast` tree -- and
    leaving the value behind made gsc-tool reject the file with `trying to use
    animtree without specified using animtree`. A script that will not compile
    is left out of the fastfile, so the flinger silently did nothing.
    """

    class _Index:
        animtrees: set = set()

        def has_animtree(self, name):
            return False

        def has_namespace(self, name):
            return True

        def resolve(self, namespace, name):
            return ""

        def declared_parameters(self, namespace, name):
            return None

        def is_builtin(self, name, instance="server"):
            return True

        def __bool__(self):
            return True

    translator = GscTranslator(script_index=_Index())
    result = translator.translate(
        '#using_animtree("zombie_coast");\n'
        "main(){ level.flinger_animtree = #animtree; }",
        "maps/zombie_coast_flinger.gsc",
    )

    assert "#animtree" not in result.output
    assert "level.flinger_animtree = undefined" in result.output
    assert "zombie_coast" in result.animtrees_removed


def test_quoted_hash_form_survives_a_round_trip():
    """
    `#"name"` is the form Black Ops *and* Black Ops II both use.

    The lexer emits it as PUNCT '#' plus a STRING, and rebuilding it as a bare
    `#name` dropped the quotes -- turning valid source into GSC that will not
    compile. That broke mp_area51 at line 14.
    """
    result = parse('f(){ x = GetDvarInt(#"xblive_wagermatch"); }')
    assert result.ok and result.raw_nodes == 0

    rendered = result.script.render()
    assert '#"xblive_wagermatch"' in rendered

    assert parse(rendered).ok


def test_the_client_zombie_bootstrap_is_substituted_too():
    """
    `clientscripts\\_zombiemode::main()` is the client half of the same loader.

    Without it the client registers no client fields at all while the server
    registers about forty, and Black Ops II ends the join with
    `EXE_CLIENT_FIELD_MISMATCH`. Measured on zombie_coast, whose server script
    got the substitution and whose client script did not.
    """
    from codport.gsc.bootstrap import TREYARCH_BOOTSTRAPS
    from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES

    index = _FakeIndex({"clientscripts/mp/zombies/_zm": {"init"}})
    translator = GscTranslator(
        script_index=index,
        path_rules=TREYARCH_SCRIPT_PATH_RULES,
        bootstraps=TREYARCH_BOOTSTRAPS["zm"],
    )
    result = translator.translate(
        "main(){\n"
        "    level.riser_type = \"snow\";\n"
        "    clientscripts\\_zombiemode::main();\n"
        "}",
        "clientscripts/zombie_coast.csc",
    )

    assert "_zombiemode" not in result.output
    assert r"clientscripts\mp\zombies\_zm::init()" in result.output
    assert "clientscripts/mp/zombies/_zm::init" in result.bootstrap.applied


def test_the_zone_manager_is_renamed_not_removed():
    r"""
    `maps\_zombiemode_zone_manager::manage_zones( init_zones )` starts Black Ops' zone manager.

    Black Ops II makes the identical call as `maps\mp\zombies\_zm_zonemgr::manage_zones`
    (stock zm_nuked). Without the rename the call was removed as unavailable and zombie_coast
    ran its first round with zones 0 and spawners 0.
    """
    from codport.plugins.treyarch import TREYARCH_INCLUDE_MAP
    from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES

    index = _FakeIndex({"maps/mp/zombies/_zm_zonemgr": {"manage_zones"}})
    translator = GscTranslator(
        script_index=index,
        path_rules=TREYARCH_SCRIPT_PATH_RULES,
        include_map=TREYARCH_INCLUDE_MAP,
    )
    source = (
        "main(){\n"
        '    init_zones[0] = "start_zone";\n'
        r"    level thread maps\_zombiemode_zone_manager::manage_zones( init_zones );" "\n"
        "}"
    )
    result = translator.translate(source, "maps/zombie_coast.gsc")

    code = "\n".join(l for l in result.output.splitlines() if not l.strip().startswith("//"))
    assert r"maps\mp\zombies\_zm_zonemgr::manage_zones" in code
    assert "_zombiemode_zone_manager" not in code
