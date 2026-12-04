"""
Tests for how scripts are classified, laid out, compiled and listed.

Every case here is a real failure that reached the game. Black Ops II stores
scripts in a fastfile as compiled bytecode under the `script` asset type; a
`.gsc` shipped as a `rawfile` links, builds and dumps correctly, and then the
map aborts at load with `Unresolved external : "main" ... at line 1`. None of
that is visible from the build output, so it is pinned down here instead.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from codport.bo2.native_world import _STUB_BODY
from codport.bo2.schema import AssetType
from codport.bo2.zone_writer import ZoneFile
from codport.codir.script import ScriptDomain, classify_script
from codport.core.errors import FindingLog, Severity
from codport.core.toolchain import Toolchain
from codport.gsc.compiler import (
    INSTANCE_FOR_SUFFIX,
    T6_SCRIPT_MAGIC,
    GscCompiler,
    is_compiled_script,
)

# ---------------------------------------------------------------------------
# classification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path,expected",
    [
        ("maps/mp/mp_area51.gsc", ScriptDomain.MAP_LOGIC),
        ("maps/mp/mp_area51_fx.gsc", ScriptDomain.MAP_FX),
        ("maps/mp/createfx/mp_area51_fx.gsc", ScriptDomain.CREATE_FX),
        ("maps/mp/createart/mp_area51_art.gsc", ScriptDomain.MAP_ART),
        ("maps/mp/_utility.gsc", ScriptDomain.GAMEMODE_LIBRARY),
        # The client tree mirrors the server tree, so the same rules apply.
        ("clientscripts/mp/mp_area51.csc", ScriptDomain.MAP_LOGIC),
        ("clientscripts/mp/mp_area51_fx.csc", ScriptDomain.MAP_FX),
        ("clientscripts/mp/createfx/mp_area51_fx.csc", ScriptDomain.CREATE_FX),
    ],
)
def test_client_scripts_are_classified_by_role(path, expected):
    assert classify_script(path) is expected


def test_client_library_is_still_a_library():
    """
    A `.csc` starting with an underscore is Black Ops II's own client library.

    Classifying every client script as CLIENT lost this distinction. Since
    SKIP_DOMAINS is the only gate on translation, that would embed a copy of
    the game's own library into the map and override it globally.
    """
    assert classify_script("clientscripts/mp/_utility.csc") is ScriptDomain.GAMEMODE_LIBRARY
    assert classify_script("clientscripts/mp/zombies/_zm.csc") is ScriptDomain.GAMEMODE_LIBRARY


# ---------------------------------------------------------------------------
# output paths
# ---------------------------------------------------------------------------


class _Cfg:
    def gamemode(self):
        return "mp"


class _Ctx:
    config = _Cfg()


class _Script:
    def __init__(self, name):
        self.name = name


class _TreyarchPlugin:
    """Stands in for the T5 plugin; only the path rules are consulted here."""

    def script_path_rules(self):
        from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES

        return TREYARCH_SCRIPT_PATH_RULES


def test_output_path_preserves_the_source_tree():
    """
    `maps/mp/x_fx.gsc` and `maps/mp/createfx/x_fx.gsc` both exist in a real map.

    Flattening to the leaf name collapsed them onto one path, so whichever was
    written second silently destroyed the other. Stock `mp_hijacked.ff` lists
    both side by side.
    """
    from codport.convert.scripts import ScriptConverter

    conv = ScriptConverter(plugin=_TreyarchPlugin())
    a = conv._output_name(_Script("maps/mp/mp_area51_fx.gsc"), _Ctx())
    b = conv._output_name(_Script("maps/mp/createfx/mp_area51_fx.gsc"), _Ctx())

    assert a == "maps/mp/mp_area51_fx.gsc"
    assert b == "maps/mp/createfx/mp_area51_fx.gsc"
    assert a != b


def test_output_path_keeps_client_scripts_out_of_maps():
    from codport.convert.scripts import ScriptConverter

    conv = ScriptConverter(plugin=_TreyarchPlugin())
    out = conv._output_name(_Script("clientscripts/mp/mp_area51.csc"), _Ctx())
    assert out == "clientscripts/mp/mp_area51.csc"


def test_black_ops_multiplayer_paths_are_not_moved_twice():
    """
    Black Ops multiplayer already uses `maps\\mp\\`.

    The zombie move exists because Black Ops keeps *zombie* scripts one
    directory higher. Applying it blindly would produce `maps/mp/mp/...`, which
    is how a working multiplayer port would have been broken by the fix for the
    zombie one.
    """
    from codport.convert.scripts import ScriptConverter

    conv = ScriptConverter(plugin=_TreyarchPlugin())
    for path in (
        "maps/mp/mp_area51.gsc",
        "maps/mp/createfx/mp_area51_fx.gsc",
        "clientscripts/mp/createfx/mp_area51_fx.csc",
    ):
        assert conv._output_name(_Script(path), _Ctx()) == path


@pytest.mark.parametrize(
    "source,expected",
    [
        # The one that mattered: written to the source path, this script is at
        # a name the engine never calls, so no zombie framework ever starts.
        ("maps/zombie_coast.gsc", "maps/mp/zombie_coast.gsc"),
        ("clientscripts/zombie_coast.csc", "clientscripts/mp/zombie_coast.csc"),
        ("maps/createfx/zombie_coast_fx.gsc", "maps/mp/createfx/zombie_coast_fx.gsc"),
        ("maps/createart/zombie_coast_art.gsc", "maps/mp/createart/zombie_coast_art.gsc"),
        (
            "clientscripts/createfx/zombie_coast_fx.csc",
            "clientscripts/mp/createfx/zombie_coast_fx.csc",
        ),
        ("animscripts/traverse/zombie_jump_down_96.gsc",
         "maps/mp/animscripts/traverse/zombie_jump_down_96.gsc"),
        # These keep their names in Black Ops II; `zm_nuked.ff` lists
        # `aitype/zm_nuked_basic_01.gsc` and
        # `character/clientscripts/c_zom_dlc0_zombie_hazmat_1.csc`.
        ("aitype/zombie_coast_zombie_soldier.gsc", "aitype/zombie_coast_zombie_soldier.gsc"),
        ("character/clientscripts/c_zom_scuba.csc", "character/clientscripts/c_zom_scuba.csc"),
        ("common_scripts/utility.gsc", "common_scripts/utility.gsc"),
    ],
)
def test_black_ops_zombie_scripts_move_into_the_bo2_tree(source, expected):
    from codport.convert.scripts import ScriptConverter

    conv = ScriptConverter(plugin=_TreyarchPlugin())
    assert conv._output_name(_Script(source), _Ctx()) == expected


# ---------------------------------------------------------------------------
# the zone entry
# ---------------------------------------------------------------------------


def test_zone_renders_scripts_as_script_not_rawfile():
    zone = ZoneFile(zone_name="mp_area51", map_type="MP")
    zone.add(AssetType.SCRIPT, "maps/mp/mp_area51.gsc")
    text = zone.render()

    assert "script,maps/mp/mp_area51.gsc" in text
    assert "rawfile,maps/mp/mp_area51.gsc" not in text


def test_script_asset_type_spells_itself_script():
    """The zone keyword is `script`; the parser is case-sensitive."""
    assert str(AssetType.SCRIPT) == "script"


# ---------------------------------------------------------------------------
# compilation
# ---------------------------------------------------------------------------


def test_magic_matches_stock_black_ops_ii():
    """Taken from the scripts dumped out of the shipped mp_hijacked.ff."""
    assert T6_SCRIPT_MAGIC == b"\x80GSC\x0d\x0a\x00\x06"
    assert is_compiled_script(T6_SCRIPT_MAGIC + b"whatever")
    assert not is_compiled_script(b"main()\n{\n}\n")


def test_csc_compiles_as_a_client_script():
    """Client scripts are a separate instance with their own builtin table."""
    assert INSTANCE_FOR_SUFFIX[".gsc"] == "server"
    assert INSTANCE_FOR_SUFFIX[".csc"] == "client"


def test_stub_body_has_no_doubled_braces():
    """
    The stub is written with `write_text`, not `format`.

    It carried `{{`/`}}` from a format-string that no longer existed, so every
    generated stub was invalid GSC. That went unnoticed while stubs shipped as
    rawfiles the engine ignored, and becomes a build failure the moment they
    are compiled.
    """
    assert "{{" not in _STUB_BODY
    assert "}}" not in _STUB_BODY
    assert "main()" in _STUB_BODY
    assert "init()" in _STUB_BODY


# ---- tests that need the real compiler ------------------------------------

_tc = Toolchain.discover()
needs_gsc = pytest.mark.skipif(
    not _tc.gsc_tool.available, reason="gsc-tool is not available"
)


class _Tc:
    def __init__(self, tc):
        self.gsc_tool = tc.gsc_tool
        self.runner = tc.runner


@needs_gsc
def test_stub_actually_compiles(tmp_path: Path):
    """The generated stub must survive the real compiler, on both instances."""
    zone_raw = tmp_path / "bo2" / "zone_raw" / "m"
    for rel in ("maps/mp/m.gsc", "clientscripts/mp/m.csc"):
        p = zone_raw / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_STUB_BODY, encoding="utf-8")

    findings = FindingLog()
    summary = GscCompiler(_Tc(_tc)).compile_tree(
        zone_raw, ["maps/mp/m.gsc", "clientscripts/mp/m.csc"], findings
    )

    assert summary.failed == {}
    assert set(summary.compiled) == {"maps/mp/m.gsc", "clientscripts/mp/m.csc"}
    assert summary.compiled["clientscripts/mp/m.csc"].instance == "client"
    for name in summary.compiled:
        assert is_compiled_script((zone_raw / name).read_bytes())


@needs_gsc
def test_same_leaf_in_two_directories_does_not_collide(tmp_path: Path):
    """
    gsc-tool flattens single-file output to the leaf name.

    Compiling `maps/mp/x_fx.gsc` and `maps/mp/createfx/x_fx.gsc` naively would
    put both at `compiled/t6/x_fx.gsc`, so the second would overwrite the first
    and one script would silently get the other's bytecode.
    """
    zone_raw = tmp_path / "bo2" / "zone_raw" / "m"
    outer, inner = "maps/mp/x_fx.gsc", "maps/mp/createfx/x_fx.gsc"

    for rel, body in ((outer, "main()\n{\n}\n"), (inner, "main()\n{\n    wait 1;\n}\n")):
        p = zone_raw / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")

    findings = FindingLog()
    summary = GscCompiler(_Tc(_tc)).compile_tree(zone_raw, [outer, inner], findings)

    assert summary.failed == {}
    assert (zone_raw / outer).read_bytes() != (zone_raw / inner).read_bytes()


@needs_gsc
def test_a_broken_script_is_fatal_and_named(tmp_path: Path):
    """
    A script that will not compile must not be listed.

    Shipping it anyway produces a fastfile that links and a map that aborts on
    load, which is strictly worse than a missing script.
    """
    zone_raw = tmp_path / "bo2" / "zone_raw" / "m"
    p = zone_raw / "maps/mp/bad.gsc"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("main()\n{\n    this is not gsc @@@\n}\n", encoding="utf-8")

    findings = FindingLog()
    summary = GscCompiler(_Tc(_tc)).compile_tree(zone_raw, ["maps/mp/bad.gsc"], findings)

    assert "maps/mp/bad.gsc" in summary.failed
    assert not summary.ok
    fatal = [f for f in findings if f.severity is Severity.FATAL]
    assert fatal and any("bad.gsc" in f.summary for f in fatal)
    # The staging directory is an implementation detail; it must not leak into
    # the message the user reads.
    assert all("codport_gsc_" not in f.summary for f in fatal)


@needs_gsc
def test_translated_source_is_kept_readable(tmp_path: Path):
    """zone_raw ends up holding bytecode, so the source is mirrored aside."""
    zone_raw = tmp_path / "bo2" / "zone_raw" / "m"
    p = zone_raw / "maps/mp/m.gsc"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(_STUB_BODY, encoding="utf-8")

    GscCompiler(_Tc(_tc)).compile_tree(
        zone_raw, ["maps/mp/m.gsc"], FindingLog(), src_mirror=tmp_path / "scripts_src"
    )

    mirrored = tmp_path / "scripts_src" / "maps/mp/m.gsc"
    assert mirrored.is_file()
    assert "main()" in mirrored.read_text(encoding="utf-8")


@needs_gsc
def test_recompiling_is_a_no_op(tmp_path: Path):
    """A second pass must not try to compile bytecode as if it were source."""
    zone_raw = tmp_path / "bo2" / "zone_raw" / "m"
    p = zone_raw / "maps/mp/m.gsc"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(_STUB_BODY, encoding="utf-8")

    compiler = GscCompiler(_Tc(_tc))
    compiler.compile_tree(zone_raw, ["maps/mp/m.gsc"], FindingLog())
    first = p.read_bytes()

    summary = compiler.compile_tree(zone_raw, ["maps/mp/m.gsc"], FindingLog())
    assert summary.ok
    assert p.read_bytes() == first


# ---------------------------------------------------------------------------
# unresolved externals
# ---------------------------------------------------------------------------


def _code(output: str) -> str:
    """The output with comment lines dropped.

    A removed call is rendered as a comment naming it, so a plain substring
    check would match the explanation and not the code.
    """
    return "\n".join(
        ln for ln in output.splitlines() if not ln.strip().startswith("//")
    )


def _index(mapping):
    from codport.bo2.script_index import ScriptIndex

    return ScriptIndex(exports={k: set(v) for k, v in mapping.items()})


def test_call_into_a_namespace_bo2_lacks_is_removed():
    """
    Black Ops' `_teamset_urbanspecops` has no Black Ops II counterpart.

    Left in place the engine reports `Unresolved external : "level_init" ... in
    "" at line 1` -- the empty filename meaning the namespace itself could not
    be resolved -- and refuses to load the map at all.
    """
    from codport.gsc.translator import GscTranslator

    src = (
        "main()\n"
        "{\n"
        "    maps\\mp\\gametypes\\_teamset_urbanspecops::level_init();\n"
        "    maps\\mp\\_load::main();\n"
        "}\n"
    )
    tr = GscTranslator(script_index=_index({"maps/mp/_load": {"main"}}))
    result = tr.translate(src, "maps/mp/m.gsc")

    assert "_teamset_urbanspecops" not in _code(result.output)
    assert "maps\\mp\\_load::main();" in result.output
    assert result.calls_unresolved == ["maps\\mp\\gametypes\\_teamset_urbanspecops::level_init"]


def test_call_to_a_renamed_function_is_removed():
    """
    The namespace can exist and the function still not.

    Black Ops II ships `clientscripts/mp/_load.csc`, but it exports `main` and
    `parse_structs` -- not the `level_init` Black Ops called. Checking only that
    the file exists would pass this and still abort the load.
    """
    from codport.gsc.translator import GscTranslator

    src = "main()\n{\n    clientscripts\\mp\\_load::level_init();\n}\n"
    tr = GscTranslator(script_index=_index({"clientscripts/mp/_load": {"main", "parse_structs"}}))
    result = tr.translate(src, "clientscripts/mp/m.csc")

    assert "level_init" not in _code(result.output)
    assert result.calls_unresolved


def test_sibling_scripts_are_not_removed():
    """A script shipping in the same fastfile resolves at runtime."""
    from codport.gsc.translator import GscTranslator

    src = "main()\n{\n    maps\\mp\\mp_area51_fx::main();\n}\n"
    tr = GscTranslator(
        script_index=_index({"maps/mp/_load": {"main"}}),
        sibling_namespaces={"maps/mp/mp_area51_fx"},
    )
    result = tr.translate(src, "maps/mp/mp_area51.gsc")

    assert "mp_area51_fx::main();" in result.output
    assert not result.calls_unresolved


def test_removed_call_in_value_position_becomes_undefined():
    """
    Commenting out a call used as a value would leave `x = ;`.

    An absent function returns undefined, so that is what it becomes -- except
    where the whole assignment can go instead, which is cleaner still.
    """
    from codport.gsc.translator import GscTranslator

    # Assigning to a field keeps the statement; the value becomes undefined.
    src = "main()\n{\n    level.thing = maps\\mp\\_gone::thing();\n}\n"
    tr = GscTranslator(script_index=_index({"maps/mp/_load": {"main"}}))
    result = tr.translate(src, "maps/mp/m.gsc")

    assert "level.thing = undefined;" in result.output


def test_assignment_to_an_unused_local_is_dropped_whole():
    """
    Nothing reads it, so `x = undefined;` would be dead weight.

    This is what clears a createfx placement: the entry that could not be
    created, and the lines that would have configured it.
    """
    from codport.gsc.translator import GscTranslator

    src = "main()\n{\n    x = maps\\mp\\_gone::thing();\n}\n"
    result = GscTranslator(script_index=_index({"maps/mp/_load": {"main"}})).translate(
        src, "maps/mp/m.gsc"
    )

    assert "x" not in _code(result.output)


def test_unrelated_statements_survive_a_dropped_assignment():
    """
    Only what uses the stranded variable goes with it.

    Skipping to the next assignment would take out code that has nothing to do
    with the removed call -- a far worse outcome than the call itself.
    """
    from codport.gsc.translator import GscTranslator

    src = (
        "main()\n"
        "{\n"
        "    ent = maps\\mp\\_gone::thing();\n"
        '    ent.v["origin"] = (1, 2, 3);\n'
        "    level.keepme = 1;\n"
        "}\n"
    )
    result = GscTranslator(script_index=_index({"maps/mp/_load": {"main"}})).translate(
        src, "maps/mp/m.gsc"
    )
    code = _code(result.output)

    assert "level.keepme = 1;" in code
    assert "ent" not in code


def test_without_an_index_nothing_is_removed():
    """No index means no evidence; guessing would be worse than not checking."""
    from codport.gsc.translator import GscTranslator

    src = "main()\n{\n    maps\\mp\\_anything::whatever();\n}\n"
    result = GscTranslator().translate(src, "maps/mp/m.gsc")

    assert "_anything::whatever();" in result.output
    assert not result.calls_unresolved


# ---------------------------------------------------------------------------
# animtrees
# ---------------------------------------------------------------------------


def _anim_index():
    from codport.bo2.script_index import ScriptIndex

    return ScriptIndex(
        exports={"maps/mp/_utility": {"main"}},
        animtrees={"fxanim_props", "multiplayer"},
    )


ANIM_SRC = (
    '#using_animtree("fxanim_props_dlc4");\n'
    "\n"
    "main()\n"
    "{\n"
    '    level._fxanims["box"] = %fxanim_mp_a51_cardboard_box_anim;\n'
    "    self UseAnimTree(#animtree);\n"
    "    self setanim(%fxanim_gp_chain02_anim);\n"
    "}\n"
)


def test_missing_animtree_is_dropped():
    """
    `fxanim_props_dlc4` is a Black Ops DLC tree with no Black Ops II version.

    Declaring it aborts the load with `unknown anim tree` before the map
    starts, so the declaration cannot simply be carried across.
    """
    from codport.gsc.translator import GscTranslator

    result = GscTranslator(script_index=_anim_index()).translate(ANIM_SRC, "maps/mp/m.gsc")

    assert result.animtrees_removed == ["fxanim_props_dlc4"]
    assert "#using_animtree" not in result.output


def test_animrefs_go_with_the_animtree():
    """
    `%anim` only compiles against a declared animtree.

    Removing the declaration and leaving the references behind would turn a
    load-time error into a compile-time one, which is not an improvement.
    """
    from codport.gsc.translator import GscTranslator

    result = GscTranslator(script_index=_anim_index()).translate(ANIM_SRC, "maps/mp/m.gsc")

    assert "%" not in _code(result.output)
    # An assignment still needs a right-hand side.
    assert 'level._fxanims["box"] = undefined;' in result.output


def test_useanimtree_call_is_dropped():
    from codport.gsc.translator import GscTranslator

    result = GscTranslator(script_index=_anim_index()).translate(ANIM_SRC, "maps/mp/m.gsc")

    code = _code(result.output)
    assert "UseAnimTree" not in code
    assert "setanim" not in code


def test_animtree_the_game_has_is_kept():
    """`fxanim_props` does exist in Black Ops II and must survive untouched."""
    from codport.gsc.translator import GscTranslator

    src = '#using_animtree("fxanim_props");\n\nmain()\n{\n    self UseAnimTree(#animtree);\n}\n'
    result = GscTranslator(script_index=_anim_index()).translate(src, "maps/mp/m.gsc")

    assert not result.animtrees_removed
    assert '#using_animtree("fxanim_props");' in result.output
    assert "UseAnimTree" in _code(result.output)


@needs_gsc
def test_gated_script_still_compiles(tmp_path: Path):
    """
    The point of the gate is a map that loads, so the result must build.

    A script that drops its animtree but keeps a dangling `%anim` would fail
    here rather than in-game, which is exactly what this guards against.
    """
    from codport.gsc.translator import GscTranslator

    out = GscTranslator(script_index=_anim_index()).translate(ANIM_SRC, "maps/mp/m.gsc").output

    zone_raw = tmp_path / "bo2" / "zone_raw" / "m"
    target = zone_raw / "maps/mp/m.gsc"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(out, encoding="utf-8")

    summary = GscCompiler(_Tc(_tc)).compile_tree(zone_raw, ["maps/mp/m.gsc"], FindingLog())
    assert summary.failed == {}


def test_missing_animation_in_a_tree_that_exists():
    """
    The finer half of the animtree problem.

    A map can declare `fxanim_props`, which Black Ops II ships, and still ask
    it for an animation that only existed in the source game's copy. The tree
    name checks out and the animation still does not resolve.
    """
    from codport.bo2.script_index import ScriptIndex
    from codport.gsc.translator import GscTranslator

    index = ScriptIndex(
        exports={"maps/mp/_utility": {"main"}},
        animtrees={"fxanim_props"},
        animations={"fxanim_props": {"fxanim_real_anim"}},
    )
    src = (
        '#using_animtree("fxanim_props");\n'
        "\n"
        "main()\n"
        "{\n"
        "    self setanim(%fxanim_real_anim);\n"
        "    self setanim(%fxanim_only_in_black_ops_anim);\n"
        "}\n"
    )
    result = GscTranslator(script_index=index).translate(src, "maps/mp/m.gsc")
    code = _code(result.output)

    assert '#using_animtree("fxanim_props");' in result.output
    assert "%fxanim_real_anim" in code
    assert "fxanim_only_in_black_ops_anim" not in code


def test_unknown_animtree_contents_are_not_second_guessed():
    """
    An animtree the index never read must not have its contents doubted.

    Absence of evidence is not evidence: reporting every animation of an
    unindexed tree as missing would strip working code.
    """
    from codport.bo2.script_index import ScriptIndex

    index = ScriptIndex(animtrees={"fxanim_props"}, animations={})
    assert index.has_animation("fxanim_props", "anything_at_all")


# ---------------------------------------------------------------------------
# the internal script name
# ---------------------------------------------------------------------------


def test_compiled_script_declares_its_own_name():
    """
    A compiled script stores its asset name; the game rejects it otherwise.

    Plutonium reports `has incorrect internal script name ''` and then takes an
    access violation, so an unnamed script is a crash, not a warning.
    """
    from codport.gsc.compiler import read_script_name, write_script_name

    blob = T6_SCRIPT_MAGIC + b"\x00" * 56 + b"\x00body"
    assert read_script_name(blob) == ""

    named = write_script_name(blob, "maps/mp/mp_area51.gsc")
    assert read_script_name(named) == "maps/mp/mp_area51.gsc"


def test_name_is_appended_not_inserted():
    """
    Everything before the name must stay exactly where it was.

    The string-table fixups hold absolute positions, so inserting the name at
    offset 64 -- where the game's own compiler puts it -- shifts them all and
    the script stops decompiling. Appending moves nothing.
    """
    from codport.gsc.compiler import write_script_name

    blob = T6_SCRIPT_MAGIC + b"\x00" * 56 + b"payload-bytes"
    named = write_script_name(blob, "maps/mp/m.gsc")

    assert named[:48] == blob[:48]
    assert named[50:len(blob)] == blob[50:]
    assert named.endswith(b"maps/mp/m.gsc\x00")


def test_name_beyond_the_16bit_pointer_is_refused():
    """
    The name pointer is 16-bit, so it cannot address past 64 KiB.

    That is also why no stock script is larger: 0 of the 315 in Black Ops II's
    shared fastfiles reach it.
    """
    import pytest as _pytest

    from codport.gsc.compiler import write_script_name

    huge = T6_SCRIPT_MAGIC + b"\x00" * 70000
    with _pytest.raises(ValueError):
        write_script_name(huge, "maps/mp/m.gsc")


# ---------------------------------------------------------------------------
# splitting oversized scripts
# ---------------------------------------------------------------------------

CREATEFX = """main()
{
    ent = createOneshotEffect( "fx_one" );
    ent.v[ "origin" ] = ( 1, 2, 3 );
    ent = createOneshotEffect( "fx_two" );
    ent.v[ "origin" ] = ( 4, 5, 6 );
    ent = createOneshotEffect( "fx_three" );
    ent.v[ "origin" ] = ( 7, 8, 9 );
    ent = createOneshotEffect( "fx_four" );
    ent.v[ "origin" ] = ( 10, 11, 12 );
}
"""


def test_createfx_splits_at_group_boundaries():
    """Each `ent = ...` group must stay whole, or it loses its variable."""
    from codport.gsc.splitter import split_script

    res = split_script(CREATEFX, "maps/mp/createfx/m_fx.gsc", parts=2)
    assert res.ok, res.reason

    parts = [p for p in res.parts if not p.is_root]
    assert len(parts) == 2
    for p in parts:
        # A group is an assignment followed by its uses; a part must not open
        # with a use of a variable it never assigned.
        body = [ln.strip() for ln in p.source.splitlines() if ln.strip().startswith("ent")]
        assert body[0].startswith("ent =")


def test_split_preserves_every_statement_in_order():
    from codport.gsc.splitter import split_script

    res = split_script(CREATEFX, "maps/mp/createfx/m_fx.gsc", parts=2)
    moved = [
        ln.strip()
        for p in res.parts
        if not p.is_root
        for ln in p.source.splitlines()
        if ln.strip().startswith("ent")
    ]
    original = [ln.strip() for ln in CREATEFX.splitlines() if ln.strip().startswith("ent")]

    # The parts are regenerated from the tree, so spacing inside calls and
    # subscripts is normalised. What must survive is the statements and order.
    def squash(lines):
        return [re.sub(r"\s+", "", ln) for ln in lines]

    assert squash(moved) == squash(original)


def test_root_keeps_the_original_name_and_calls_the_parts():
    """Anything referring to the script must not have to change."""
    from codport.gsc.splitter import split_script

    res = split_script(CREATEFX, "maps/mp/createfx/m_fx.gsc", parts=2)
    root = next(p for p in res.parts if p.is_root)

    assert root.name == "maps/mp/createfx/m_fx.gsc"
    assert "m_fx_part1::main();" in root.source
    assert "m_fx_part2::main();" in root.source


def test_shared_locals_refuse_to_split():
    """
    Cutting a script whose statements share a variable would strip it.

    Refusing and reporting is the only safe answer; a silent bad cut produces
    a script that compiles and then misbehaves.
    """
    from codport.gsc.splitter import split_script

    src = (
        "main()\n"
        "{\n"
        "    total = 0;\n"
        "    total = total + 1;\n"
        "    total = total + 2;\n"
        "    level.result = total;\n"
        "}\n"
    )
    res = split_script(src, "maps/mp/m.gsc", parts=2)
    assert not res.ok
    assert "shares local variables" in res.reason or "independent group" in res.reason


# ---------------------------------------------------------------------------
# per-map interface assets
# ---------------------------------------------------------------------------


def test_minimap_is_treated_as_required():
    r"""
    The map script asks for the minimap by name on its first line.

    `maps\\mp\\_compass::setupMiniMap( "compass_map_<map>" )` builds a config
    string from the material and its world bounds. With no material the string
    is built from nothing and the game dies walking it -- an access violation
    reading address 1, with no message naming the cause.
    """
    from codport.convert.map_shell import SHELL_ASSETS

    compass = next(s for s in SHELL_ASSETS if s.template.startswith("compass_map_"))
    assert compass.required
    assert compass.name_for("mp_area51") == "compass_map_mp_area51"


def test_shell_assets_cover_what_a_map_is_named_after():
    from codport.convert.map_shell import SHELL_ASSETS

    names = {s.name_for("mp_nuketown") for s in SHELL_ASSETS}
    assert names == {
        "compass_map_mp_nuketown",
        "compass_map_mp_nuketown_wager",
        "loadscreen_mp_nuketown",
    }


def test_ui_material_never_emits_all_zero_state_bits():
    """
    The same crash the material converter already guards against.

    `-1` means a technique type does not exist in the shader. Zeros claim all
    36 exist and share stateBits[0], and Direct3D rejects the draw calls with
    E_INVALIDARG the instant the fastfile loads.
    """
    from codport.bo2.schema import T6_STATE_BITS_ENTRY_COUNT
    from codport.convert.map_shell import UI_STATE_BITS_ENTRY_INDEX, ui_material

    class _Ctx:
        bo2db = None

    mat = ui_material("compass_map_mp_x", "compass_map_mp_x", 40, _Ctx())
    entry = mat["stateBitsEntry"]

    assert len(entry) == T6_STATE_BITS_ENTRY_COUNT
    assert not all(v == 0 for v in entry)
    assert entry[UI_STATE_BITS_ENTRY_INDEX] == 0
    assert all(v == -1 for i, v in enumerate(entry) if i != UI_STATE_BITS_ENTRY_INDEX)
    assert mat["stateBits"], "an index table pointing at nothing is unloadable"
    assert max(entry) < len(mat["stateBits"])


def test_ui_material_is_shaped_like_the_games_own():
    """Read off Black Ops II's compass_map_mp_hijacked and loadscreen materials."""
    from codport.convert.map_shell import UI_TECHSET, ui_material

    class _Ctx:
        bo2db = None

    mat = ui_material("loadscreen_mp_x", "loadscreen_mp_x", 4, _Ctx())
    assert mat["techniqueSet"] == UI_TECHSET
    assert len(mat["textures"]) == 1

    tex = mat["textures"][0]
    assert tex["name"] == "colorMap"
    assert tex["semantic"] == "2D"
    assert tex["samplerState"]["clampU"] and tex["samplerState"]["clampV"]
    assert tex["samplerState"]["mipMap"] == "disabled"


# ---------------------------------------------------------------------------
# the shared registry mod
# ---------------------------------------------------------------------------


def test_loadscreen_belongs_to_the_mod_not_the_map():
    """
    The engine asks for `loadscreen_<map>` before it opens the map.

    In the console log the request is 70 lines ahead of `Loading fastfile
    mp_area51`, so a loading screen shipped inside the map is too late to be
    drawn. Black Ops II keeps its own in dlc0_load_mp.ff, loaded at startup,
    for the same reason.
    """
    from codport.bo2.registry import LOADER_RAWFILE, RegisteredMap

    entry = RegisteredMap(name="mp_area51")
    assert not entry.has_loadscreen, "no files means no loading screen"
    assert LOADER_RAWFILE.endswith(".gsc")


def test_registry_reports_a_map_without_a_loadscreen(tmp_path: Path):
    """A missing loading screen is a checkerboard, not a failure."""
    from codport.bo2.registry import RegisteredMap

    entry = RegisteredMap(
        name="mp_x",
        loadscreen_image=tmp_path / "nope.iwi",
        loadscreen_material=tmp_path / "nope.json",
    )
    assert not entry.has_loadscreen


def test_discover_reads_the_map_name_from_the_project(tmp_path: Path):
    import json as _json

    from codport.bo2.registry import discover_maps

    project = tmp_path / "mp_area51_bo2"
    project.mkdir()
    (project / "project.json").write_text(
        _json.dumps(
            {
                "source": {"map": "mp_area51"},
                "build": {"package_as": "usermap", "zone_name": "mod"},
            }
        ),
        encoding="utf-8",
    )

    found = discover_maps([project])
    assert [m.name for m in found] == ["mp_area51"]
    # A usermap's zone is named after the map, never "mod", so the assets are
    # looked for under the map's own zone directory.
    assert found[0].loadscreen_image.parent.parent.name == "mp_area51"


def test_discover_skips_directories_that_are_not_projects(tmp_path: Path):
    from codport.bo2.registry import discover_maps

    (tmp_path / "random").mkdir()
    assert discover_maps([tmp_path / "random"]) == []


def test_setupminimap_argument_is_recorded_as_a_material():
    r"""
    The call that got missed, because it is not a `precache*`.

    Black Ops II's own `_compass.gsc` takes a parameter literally named
    `material` and ends `setminimap( material, nw, se )`. The engine turns that
    into a config string built from the material's name, so a missing one is an
    access violation at map load, not a blank minimap.
    """
    from codport.gsc.translator import ASSET_CALLS, GscTranslator

    assert ASSET_CALLS["setupminimap"] == ("material", 0)

    src = (
        "main()\n"
        "{\n"
        '    maps\\mp\\_compass::setupMiniMap("compass_map_mp_area51");\n'
        "}\n"
    )
    result = GscTranslator().translate(src, "maps/mp/mp_area51.gsc")
    assert "compass_map_mp_area51" in result.referenced_materials


def test_namespaced_asset_calls_are_still_collected():
    """Collection keys on the bare name, so the namespace must not hide it."""
    from codport.gsc.translator import GscTranslator

    src = 'main()\n{\n    maps\\mp\\_utility::precacheModel("p_thing");\n}\n'
    result = GscTranslator().translate(src, "maps/mp/m.gsc")
    assert "p_thing" in result.referenced_models


# ---------------------------------------------------------------------------
# signatures
# ---------------------------------------------------------------------------


def test_call_with_too_many_arguments_is_removed():
    r"""
    A function can exist and still be unreachable.

    Black Ops II binds a cross-script call by name *and* argument count. Black
    Ops' client functions take `localclientnum` first and Black Ops II's do not:
    `playloopat( localclientnum, alias, origin, volume )` became
    `playloopat( aliasname, origin )`. The name resolves; the call reports as
    `Unresolved external: "playloopat" with 4 parameters` and the map dies.
    """
    from codport.bo2.script_index import ScriptIndex
    from codport.gsc.translator import GscTranslator

    index = ScriptIndex(
        exports={"clientscripts/mp/_audio": {"playloopat"}},
        arity={"clientscripts/mp/_audio": {"playloopat": 2}},
        builtins={"client": {"println"}},
    )
    src = (
        "main()\n"
        "{\n"
        '    clientscripts\\mp\\_audio::playloopat(0, "alias", (1, 2, 3), 0.5);\n'
        "}\n"
    )
    result = GscTranslator(script_index=index).translate(src, "clientscripts/mp/m.csc")

    assert "playloopat" not in _code(result.output)
    assert result.calls_unresolved == ["clientscripts\\mp\\_audio::playloopat"]


def test_call_within_the_declared_signature_is_kept():
    """Fewer arguments than declared is legal GSC and must not be touched."""
    from codport.bo2.script_index import ScriptIndex
    from codport.gsc.translator import GscTranslator

    index = ScriptIndex(
        exports={"clientscripts/mp/_audio": {"playloopat"}},
        arity={"clientscripts/mp/_audio": {"playloopat": 2}},
        builtins={"client": {"println"}},
    )
    src = 'main()\n{\n    clientscripts\\mp\\_audio::playloopat("alias", (1, 2, 3));\n}\n'
    result = GscTranslator(script_index=index).translate(src, "clientscripts/mp/m.csc")

    assert "playloopat" in _code(result.output)
    assert not result.calls_unresolved


def test_unindexed_signature_is_not_second_guessed():
    """No arity on record means no opinion; refusing a working call is worse."""
    from codport.bo2.script_index import ScriptIndex

    index = ScriptIndex(exports={"maps/mp/_utility": {"thing"}})
    assert index.declared_parameters("maps/mp/_utility", "thing") is None


def test_builtins_are_names_called_but_never_defined():
    """
    The builtin set is derived, not listed.

    A stock script only calls what resolves, so a name called by one and
    defined by none must come from the engine.
    """
    from codport.bo2.script_index import _builtins_from

    called = {"println", "getentarray", "my_helper", "maps/mp/_util::foo"}
    defined = {"my_helper"}
    assert _builtins_from(called, defined) == {"println", "getentarray"}


def test_removal_of_a_bare_call_needs_two_sources_to_agree():
    r"""
    The builtin set is a lower bound, so absence is not proof.

    It is derived from what Black Ops II's own scripts call, so a builtin the
    engine provides but no script happens to use is missing from it. Acting on
    that alone deleted `movez` and `setspawnerteam`, which the database's
    separately-learned symbol set knows perfectly well.
    """
    from codport.bo2.script_index import ScriptIndex
    from codport.gsc.translator import GscTranslator

    index = ScriptIndex(exports={"maps/mp/_utility": {"other"}},
                        builtins={"server": {"println"}})
    src = "main()\n{\n    movez(1, 2);\n}\n"

    # Known to the second source -> reported, not cut.
    kept = GscTranslator(script_index=index,
                         known_bo2_symbols={"movez"}).translate(src, "maps/mp/m.gsc")
    assert "movez" in _code(kept.output)
    assert not kept.calls_unresolved
    assert "movez" in kept.calls_unverified

    # Unknown to both -> removed.
    cut = GscTranslator(script_index=index,
                        known_bo2_symbols={"something_else"}).translate(src, "maps/mp/m.gsc")
    assert "movez" not in _code(cut.output)
    assert cut.calls_unresolved == ["movez"]


def test_effect_placements_are_matched_by_leaf_name():
    r"""
    The two halves of a map name the same effect differently.

    The `_fx` script loads `maps/mp_maps/fx_mp_area51_jet_amb`; the createfx
    script places `fx_mp_area51_jet_amb`. Holding only full paths and comparing
    them to a leaf matches nothing, which left every placement in the map
    pointing at an effect that had failed to load.
    """
    from codport.gsc.translator import GscTranslator

    tr = GscTranslator(fx_unresolved={"maps/mp_maps/fx_mp_area51_jet_amb"})
    assert tr._fx_is_dead("maps/mp_maps/fx_mp_area51_jet_amb")
    assert tr._fx_is_dead("fx_mp_area51_jet_amb")
    assert not tr._fx_is_dead("fx_something_else")


def test_dead_effect_placement_takes_its_whole_group():
    """A placement is an assignment plus the lines configuring it."""
    from codport.gsc.translator import GscTranslator

    src = (
        "main()\n"
        "{\n"
        '    ent = maps\\mp\\_utility::createOneshotEffect("fx_dead");\n'
        '    ent.v["origin"] = (1, 2, 3);\n'
        '    ent.v["fxid"] = "fx_dead";\n'
        '    ent = maps\\mp\\_utility::createOneshotEffect("fx_alive");\n'
        '    ent.v["origin"] = (4, 5, 6);\n'
        "}\n"
    )
    result = GscTranslator(
        fx_unresolved={"maps/mp_maps/fx_dead"}
    ).translate(src, "maps/mp/createfx/m_fx.gsc")
    code = _code(result.output)

    assert "fx_dead" not in code
    assert "fx_alive" in code
    assert "(4, 5, 6)" in code
    assert result.fx_placements_dropped == 1


# ---------------------------------------------------------------------------
# shader constants
# ---------------------------------------------------------------------------


def test_constants_belong_to_the_technique_set():
    """
    Like stateBitsEntry, constants are a property of the technique set.

    Across 2117 stock materials spanning 265 technique sets, 207 always carry
    constants and not one is inconsistent -- a set needs them for every
    material using it or for none.
    """
    from codport.bo2.db import TechsetProfile

    p = TechsetProfile(name="wpc_unlit_replace_4688792e")
    p.observe(
        semantics=[], blend=None, surface=None, camera_region="lit", sort_key=4,
        two_sided=False, decal=False, material_name="m",
        constants=[{"name": "scaleRGB", "literal": [10.0, 0.0, 0.0, 1.0]}],
    )
    assert p.constants == [{"name": "scaleRGB", "literal": [10.0, 0.0, 0.0, 1.0]}]

    # First observation wins; a later material must not overwrite it.
    p.observe(
        semantics=[], blend=None, surface=None, camera_region="lit", sort_key=4,
        two_sided=False, decal=False, material_name="m2",
        constants=[{"name": "other", "literal": [0.0, 0.0, 0.0, 0.0]}],
    )
    assert p.constants[0]["name"] == "scaleRGB"


def test_constants_survive_a_database_round_trip():
    from codport.bo2.db import TechsetProfile

    p = TechsetProfile(name="t")
    p.constants = [{"name": "occlusionAmount", "literal": [1.0, 0.0, 0.0, 0.0]}]
    assert TechsetProfile.from_dict(p.to_dict()).constants == p.constants


def test_texture_slots_come_from_the_technique_set():
    """
    A texture's `name` is the shader's slot, not a description.

    `sw4_2d_compass_map_static_2feeq903` binds `BlockNoise`, `CompassMap` and
    `Lookup2` -- nothing like `colorMap`. The engine finds each by name hash,
    scanning 16-byte entries with no bounds check, so naming them wrongly runs
    the search off the end of the table.
    """
    from codport.bo2.db import TechsetProfile

    p = TechsetProfile(name="t")
    for _ in range(3):
        p.observe(
            semantics=[], blend=None, surface=None, camera_region="lit", sort_key=4,
            two_sided=False, decal=False, material_name="m",
            texture_slots=("colorMap", "detailMap", "normalMap"),
        )
    p.observe(
        semantics=[], blend=None, surface=None, camera_region="lit", sort_key=4,
        two_sided=False, decal=False, material_name="odd",
        texture_slots=("colorMap",),
    )
    assert p.required_slots() == ["colorMap", "detailMap", "normalMap"]


def test_missing_slot_is_filled_with_an_engine_builtin():
    """
    A slot the shader wants must exist even with no artwork for it.

    Black Ops II does this itself: `$identitynormalmap` fills 47 normal-map
    slots in its own materials.
    """
    from codport.bo2.db import TechsetProfile
    from codport.convert.materials import MaterialConverter

    profile = TechsetProfile(name="t")
    profile.texture_slots[("colorMap", "detailMap", "normalMap")] = 5

    existing = [{
        "name": "colorMap", "semantic": "colorMap", "image": "mytex",
        "isMatureContent": False, "samplerState": {},
    }]
    out = MaterialConverter(matcher=None)._conform_to_slots(existing, profile, material=None)

    assert [t["name"] for t in out] == ["colorMap", "detailMap", "normalMap"]
    assert out[0]["image"] == "mytex"
    assert out[2]["image"] == "$identitynormalmap"


def test_slot_the_shader_does_not_have_is_dropped():
    from codport.bo2.db import TechsetProfile
    from codport.convert.materials import MaterialConverter

    profile = TechsetProfile(name="t")
    profile.texture_slots[("colorMap", "normalMap")] = 9

    existing = [
        {"name": "colorMap", "image": "a", "semantic": "colorMap", "samplerState": {}},
        {"name": "normalMap", "image": "b", "semantic": "normalMap", "samplerState": {}},
        {"name": "specularMap", "image": "c", "semantic": "specularMap", "samplerState": {}},
    ]
    out = MaterialConverter(matcher=None)._conform_to_slots(existing, profile, material=None)
    assert [t["name"] for t in out] == ["colorMap", "normalMap"]


def test_no_profile_means_no_conforming():
    """Without evidence, leaving the bindings alone beats rearranging them."""
    from codport.convert.materials import MaterialConverter

    existing = [{"name": "colorMap", "image": "a", "semantic": "colorMap", "samplerState": {}}]
    assert MaterialConverter(matcher=None)._conform_to_slots(existing, None, material=None) == existing


def test_semantic_is_not_the_slot_name():
    """
    The semantic is an engine enum; the slot name is what the shader looks up.

    Black Ops II pairs `colorDetailMap` with the semantic `color10Map` and
    `radiantDiffuseMap` with `colorMap`. Writing the slot name into the
    semantic field invents a value the engine has no case for.
    """
    from codport.bo2.db import TechsetProfile
    from codport.convert.materials import MaterialConverter

    profile = TechsetProfile(name="t")
    profile.texture_slots[("colorMap", "colorDetailMap")] = 4
    profile.slot_semantics = {"colorMap": "colorMap", "colorDetailMap": "color10Map"}

    out = MaterialConverter(matcher=None)._conform_to_slots([], profile, material=None)
    by_slot = {t["name"]: t["semantic"] for t in out}

    assert by_slot["colorDetailMap"] == "color10Map"
    assert by_slot["colorMap"] == "colorMap"


def test_existing_binding_keeps_its_image_but_gets_the_right_semantic():
    from codport.bo2.db import TechsetProfile
    from codport.convert.materials import MaterialConverter

    profile = TechsetProfile(name="t")
    profile.texture_slots[("radiantDiffuseMap",)] = 3
    profile.slot_semantics = {"radiantDiffuseMap": "colorMap"}

    existing = [{
        "name": "radiantDiffuseMap", "semantic": "radiantDiffuseMap",
        "image": "mytex", "isMatureContent": False, "samplerState": {},
    }]
    out = MaterialConverter(matcher=None)._conform_to_slots(existing, profile, material=None)

    assert out[0]["image"] == "mytex"
    assert out[0]["semantic"] == "colorMap"


def test_texture_order_is_preserved_not_sorted():
    """
    The order the shader binds its textures in is not alphabetical.

    257 of Black Ops II's 258 texture-bearing technique sets use exactly one
    order across every material -- `specularMap, normalMap, occlusionMap,
    colorMap, colorDetailMap` for one of the commonest. Sorting the names
    produces a table the engine's scan walks straight past, which is an
    unbounded search off the end rather than a swapped texture.
    """
    from codport.bo2.db import TechsetProfile

    real = ("specularMap", "normalMap", "occlusionMap", "colorMap")
    p = TechsetProfile(name="t")
    for _ in range(4):
        p.observe(
            semantics=[], blend=None, surface=None, camera_region="lit", sort_key=4,
            two_sided=False, decal=False, material_name="m", texture_slots=real,
        )

    assert p.required_slots() == list(real)
    assert p.required_slots() != sorted(real), "alphabetical order is the bug"


def test_conformed_textures_come_out_in_shader_order():
    from codport.bo2.db import TechsetProfile
    from codport.convert.materials import MaterialConverter

    profile = TechsetProfile(name="t")
    profile.texture_slots[("specularMap", "normalMap", "colorMap")] = 7
    profile.slot_semantics = {
        "specularMap": "specularMap", "normalMap": "normalMap", "colorMap": "colorMap",
    }

    supplied = [
        {"name": "colorMap", "semantic": "colorMap", "image": "c", "samplerState": {}},
        {"name": "normalMap", "semantic": "normalMap", "image": "n", "samplerState": {}},
    ]
    out = MaterialConverter(matcher=None)._conform_to_slots(supplied, profile, material=None)

    assert [t["name"] for t in out] == ["specularMap", "normalMap", "colorMap"]
    assert out[1]["image"] == "n" and out[2]["image"] == "c"


# ---------------------------------------------------------------------------
# the reconstructed floor's material
# ---------------------------------------------------------------------------


class _FakeConverted:
    def __init__(self, image):
        self.payload = {"textures": [{"name": "colorMap", "image": image}]}


class _FakeConverter:
    def __init__(self, mapping):
        self.converted = {k: _FakeConverted(v) for k, v in mapping.items()}


class _FakeCtx:
    bo2db = None

    def __init__(self, mapping):
        self.scratch = {"material_converter": _FakeConverter(mapping)}


def test_floor_never_uses_a_non_rendering_material():
    r"""
    `mc/clip_weapon` blocks bullets and draws nothing.

    Sorting the converted materials put it first, so every reconstructed floor
    was solid and invisible and the map looked like props floating in
    blackness. Anything that does not draw must be excluded outright.
    """
    from codport.bo2.native_world import _world_material

    ctx = _FakeCtx({
        "mc/clip_weapon": "clip_weapon_c",
        "mc/mtl_crate": "crate_c",
    })
    assert _world_material(ctx) == "mc/mtl_crate"


def test_floor_never_uses_an_interface_material():
    """Loading screens and compasses sort first and are drawn by the HUD."""
    from codport.bo2.native_world import _world_material

    ctx = _FakeCtx({
        "compass_map_mp_area51": "compass_c",
        "loadscreen_mp_area51": "loadscreen_c",
        "mc/mtl_crate": "crate_c",
    })
    assert _world_material(ctx) == "mc/mtl_crate"


def test_floor_prefers_something_ground_like():
    from codport.bo2.native_world import _world_material

    ctx = _FakeCtx({
        "mc/aaa_first": "aaa_c",
        "mc/mtl_concrete_floor": "concrete_c",
    })
    assert _world_material(ctx) == "mc/mtl_concrete_floor"


def test_floor_falls_back_to_something_neutral():
    """No ground material exists in most ports; grey beats an arbitrary prop."""
    from codport.bo2.native_world import _world_material

    ctx = _FakeCtx({
        "mc/aaa_television": "tv_c",
        "mc/lambert1": "grey",
    })
    assert _world_material(ctx) == "mc/lambert1"


def test_floor_skips_placeholder_textured_materials():
    """A $white colour map is a flat fill, no better than invisible."""
    from codport.bo2.native_world import _world_material

    ctx = _FakeCtx({
        "mc/aaa_blank": "$white",
        "mc/mtl_crate": "crate_c",
    })
    assert _world_material(ctx) == "mc/mtl_crate"


# ---------------------------------------------------------------------------
# the sun
# ---------------------------------------------------------------------------


def _rotate_plus_z(q):
    """Apply a glTF quaternion [x,y,z,w] to +Z, as the compiler does."""
    x, y, z, w = q
    vx, vy, vz = 0.0, 0.0, 1.0
    # t = 2 * cross(q.xyz, v);  v' = v + w*t + cross(q.xyz, t)
    tx = 2.0 * (y * vz - z * vy)
    ty = 2.0 * (z * vx - x * vz)
    tz = 2.0 * (x * vy - y * vx)
    return (
        vx + w * tx + (y * tz - z * ty),
        vy + w * ty + (z * tx - x * tz),
        vz + w * tz + (x * ty - y * tx),
    )


def test_sun_rotation_aims_plus_z_at_the_source_direction():
    r"""
    The compiler reads a light's direction as its rotation applied to +Z.

    Not the -Z a glTF camera uses, and not the convention entity angles follow,
    so this cannot reuse the entity quaternion helper.
    """
    import math

    from codport.bo2.native_world import _sun_rotation, to_gltf
    from codport.codir.common import Vec3

    for pitch, yaw in [(-50.85, -140.0), (0.0, 0.0), (45.0, 90.0), (-90.0, 0.0)]:
        p, y = math.radians(pitch), math.radians(yaw)
        expected = to_gltf(Vec3(
            math.cos(y) * math.cos(p),
            math.sin(y) * math.cos(p),
            -math.sin(p),
        ))
        length = math.sqrt(sum(c * c for c in expected))
        expected = [c / length for c in expected]

        got = _rotate_plus_z(_sun_rotation(pitch, yaw))
        for a, b in zip(got, expected):
            assert abs(a - b) < 1e-5, f"pitch={pitch} yaw={yaw}: {got} != {expected}"


def test_sun_rotation_is_a_unit_quaternion():
    import math

    from codport.bo2.native_world import _sun_rotation

    for pitch, yaw in [(-50.85, -140.0), (10.0, 200.0), (-89.9, 12.0)]:
        q = _sun_rotation(pitch, yaw)
        assert abs(math.sqrt(sum(c * c for c in q)) - 1.0) < 1e-6


def test_sun_intensity_is_left_to_the_compiler():
    """
    Black Ops' `sunlight` is ~18; the compiler's BO2-matched default is 1000.

    Passing the source value through is not a dimmer sun, it is no sun. The
    units are not comparable, so the value is omitted rather than converted by
    a factor nobody has verified.
    """
    from codport.bo2.native_world import WorldGltfBuilder

    b = WorldGltfBuilder(map_name="m", world_material="mc/x")
    b.add_sun({"sundirection": "-50.85 -140 0", "suncolor": "1 0.95 0.84", "sunlight": "18"})

    light = b.extensions["KHR_lights_punctual"]["lights"][0]
    assert "intensity" not in light
    assert "range" not in light
    assert light["type"] == "directional"
    # Black Ops reads `suncolor` as sRGB (captured: zombie_coast's sunDiffuse = srgb_to_linear(suncolor) * sunlight).
    from codport.bo2.native_world import t5_sun_colour

    assert light["color"] == [round(c, 6) for c in t5_sun_colour((1.0, 0.95, 0.84))]
    assert [round(c * 11, 3) for c in t5_sun_colour((0.567, 0.613, 0.653))] == [3.095, 3.673, 4.223]


def test_no_sun_without_a_direction():
    from codport.bo2.native_world import WorldGltfBuilder

    b = WorldGltfBuilder(map_name="m", world_material="mc/x")
    b.add_sun({"suncolor": "1 1 1"})
    assert not b.extensions


def test_camera_region_comes_from_the_technique_set():
    """
    A skybox is `emissiveOpaque`; calling it `lit` asks the engine to light
    the sky, and it renders black. 263 of 265 technique sets use exactly one
    camera region, so the set decides it.
    """
    from codport.bo2.db import TechsetProfile

    p = TechsetProfile(name="mc_skycubemaphdr_1f117w7u")
    for _ in range(3):
        p.observe(
            semantics=[], blend=None, surface=None, camera_region="emissiveOpaque",
            sort_key=4, two_sided=False, decal=False, material_name="sky",
            contents=4, surface_flags=393264,
        )
    assert p.dominant_camera_region() == "emissiveOpaque"
    assert p.dominant_contents() == 4
    assert p.dominant_surface_flags() == 393264


def test_unknown_contents_stays_unset_rather_than_guessed():
    from codport.bo2.db import TechsetProfile

    p = TechsetProfile(name="t")
    assert p.dominant_contents() is None
    assert p.dominant_surface_flags() is None
    assert p.dominant_camera_region() == "lit"


def test_technique_set_camera_region_beats_the_source():
    """
    The source's value is its own engine's opinion.

    Black Ops calls its skybox `lit`; Black Ops II needs `emissiveOpaque`.
    Deferring to the source asks the engine to light the sky, and it comes out
    black -- so the technique set decides.
    """
    from codport.bo2.db import TechsetProfile

    p = TechsetProfile(name="mc_skycubemaphdr_1f117w7u")
    p.observe(
        semantics=[], blend=None, surface=None, camera_region="emissiveOpaque",
        sort_key=4, two_sided=False, decal=False, material_name="sky",
    )
    assert p.dominant_camera_region() == "emissiveOpaque"
    # and with nothing learned it defers rather than inventing
    assert TechsetProfile(name="t").dominant_camera_region("lit") == "lit"


# ---------------------------------------------------------------------------
# the sky shell
# ---------------------------------------------------------------------------


def test_sky_shell_is_flagged_so_the_skybox_draws_through_it():
    r"""
    Setting `gfxWorld->skyBoxModel` is not enough on its own.

    Black Ops II draws the skybox *through* surfaces flagged
    `GFX_SURFACE_IS_SKY`, and the compiler sets that from the surface's flags.
    A map with only reconstructed floors has no such surface, so everything
    past the geometry is black.
    """
    from codport.bo2.native_world import WorldGltfBuilder
    from codport.codir.common import Vec3

    b = WorldGltfBuilder(map_name="mp_x", world_material="mc/ground")
    b._add_floor_plate(0, 0, 0.0)
    b.add_sky("mc/mtl_skybox_mp_x")

    doc = b.build()
    assert [m["name"] for m in doc["materials"]] == ["mc/ground", "mc/mtl_skybox_mp_x"]

    shell = next(n for n in doc["nodes"] if n.get("name") == "sky_shell")
    flags = shell["extras"]["flags"].split(",")
    assert "sky" in flags, "without this the surface is not a sky surface"
    assert "nonsolid" in flags, "the shell must not block the player"
    assert "nocastshadow" in flags

    sky_mesh = doc["meshes"][shell["mesh"]]
    assert sky_mesh["primitives"][0]["material"] == 1


def test_sky_shell_encloses_the_map():
    """Six faces, and the world sits inside them."""
    from codport.bo2.native_world import WorldGltfBuilder

    b = WorldGltfBuilder(map_name="mp_x", world_material="mc/ground")
    b._add_floor_plate(0, 0, 0.0)
    b.add_sky("mc/mtl_skybox_mp_x", margin=1000.0, height=2000.0)

    assert b.stats["sky_faces"] == 6

    world_x = [p[0] for p in b.mesh.positions]
    sky_x = [p[0] for p in b.sky_mesh.positions]
    assert min(sky_x) < min(world_x) and max(sky_x) > max(world_x)


def test_no_sky_shell_without_a_skybox_material():
    """A shell textured with something arbitrary is worse than none."""
    from codport.bo2.native_world import WorldGltfBuilder

    b = WorldGltfBuilder(map_name="mp_x", world_material="mc/ground")
    b._add_floor_plate(0, 0, 0.0)
    b.add_sky("")

    doc = b.build()
    assert len(doc["materials"]) == 1
    assert not any(n.get("name") == "sky_shell" for n in doc["nodes"])
