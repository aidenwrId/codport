"""
A translated script must mean what its source meant.

Each test here pins a defect found on zombie_coast on 2026-09-17. Every one of them produced a
script that compiled, loaded and ran, and did something other than the original:

- rendering dropped grouping parentheses, so `(a || b) && c` shipped as `a || b && c`;
- `GetTime()`, `abs()` and `vectortoangles()` were deleted as unavailable, because Black Ops II
  encodes them as opcodes and the builtin index only saw calls by name;
- `realwait` and `vector_scale` had Black Ops II equivalents under other names and were deleted
  instead of renamed;
- models named only by character and xmodelalias scripts never entered the dependency graph, and
  character scripts were skipped altogether, so Coast's zombies could have neither heads nor gibs.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from codport.bo2.script_index import OPCODE_BUILTINS, ScriptIndex
from codport.codir.asset import AssetKind, CodirPackage
from codport.codir.script import CodirScript, classify_script
from codport.core.errors import FindingLog

from codport.core.toolchain import Toolchain
from codport.gsc.compiler import GscCompiler
from codport.gsc.model_refs import model_references
from codport.gsc.parser import parse
from codport.gsc.translator import GscTranslator

_tc = Toolchain.discover()
needs_gsc = pytest.mark.skipif(not _tc.gsc_tool.available, reason="gsc-tool is not available")

GROUPING = {
    "(yaw < -95 || yaw > 95) && abs( z_diff ) < 50": "( yaw < -95 || yaw > 95 ) && abs(z_diff) < 50",
    "(a + b) * c": "( a + b ) * c",
    "a + b * c": "a + b * c",
    "a - (b - c)": "a - ( b - c )",
    "a - b - c": "a - b - c",
    "!(a && b)": "!( a && b )",
    "!a && b": "!a && b",
    "(a ? b : c) + 1": "( a ? b : c ) + 1",
    "(a || b) && c": "( a || b ) && c",
    "a || b && c": "a || b && c",
    "-(a + b)": "-( a + b )",
    "a * (b / c)": "a * ( b / c )",
    "(a + b)[0]": "( a + b )[0]",
}


def _render_expression(expression: str) -> str:
    result = parse(f"f(){{ x = {expression}; }}")
    assert result.ok
    statement = result.script.functions[0].body.statements[0].render()
    return statement.removeprefix("x = ").removesuffix(";")


@pytest.mark.parametrize("source, expected", sorted(GROUPING.items()))
def test_grouping_parentheses_survive_rendering(source, expected):
    rendered = _render_expression(source)
    assert rendered == expected
    assert _render_expression(rendered) == expected


@needs_gsc
def test_rendering_compiles_to_the_same_bytecode_as_the_source(tmp_path: Path):
    """The strongest check available offline: gsc-tool must emit identical bytecode for both."""
    # gsc-tool's grammar has no subscript on a parenthesised expression, even in source.
    compilable = [expr for expr in GROUPING if ")[" not in expr]
    body = "\n".join(f"    v{i} = {expr};" for i, expr in enumerate(compilable))
    source = (
        "f( a, b, c, yaw, z_diff )\n{\n" + body + "\n    return v0;\n}\n"
    )
    rendered = parse(source).script.render()

    name = "maps/mp/codport_grouping.gsc"
    trees = {}
    for label, text in (("source", source), ("rendered", rendered)):
        root = tmp_path / label
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")

        class _Tc:
            gsc_tool = _tc.gsc_tool
            runner = _tc.runner

        summary = GscCompiler(_Tc()).compile_tree(root, [name], FindingLog())
        assert not summary.failed, summary.failed
        trees[label] = (root / name).read_bytes()
    assert trees["source"] == trees["rendered"]


def _index_without_opcode_builtins() -> ScriptIndex:
    # Built the way a real index is: builtins are names stock scripts call and none define, which
    # never includes an opcode builtin.
    return ScriptIndex(
        exports={"maps/mp/_utility": {"add_to_array"}},
        builtins={"server": {"println", "spawn"}, "client": {"println"}},
    )


def test_opcode_builtins_are_not_deleted_as_unavailable():
    translator = GscTranslator(script_index=_index_without_opcode_builtins())
    result = translator.translate(
        "f( d, x, t )\n{\n"
        "    elapsed = GetTime() - t;\n"
        "    a = abs( x );\n"
        "    v = vectortoangles( d );\n"
        "    made_up_engine_call( x );\n"
        "}\n",
        "maps/zombie_coast_test.gsc",
    )
    code = "\n".join(l for l in result.output.splitlines() if not l.strip().startswith("//"))
    assert "GetTime() - t" in code
    assert "abs(x)" in code
    assert "vectortoangles(d)" in code
    # The gate is live: a name nothing provides is still removed.
    assert "made_up_engine_call" not in code


def test_black_ops_wait_and_vector_helpers_are_renamed_not_deleted():
    translator = GscTranslator(script_index=_index_without_opcode_builtins())
    result = translator.translate(
        "f( v )\n{\n    realwait( 0.3 );\n    s = vector_scale( v, 2 );\n}\n",
        "maps/zombie_coast_test.gsc",
    )
    code = "\n".join(l for l in result.output.splitlines() if not l.strip().startswith("//"))
    assert "waitrealtime(0.3)" in code
    assert "vectorscale(v, 2)" in code
    assert "realwait(" not in code and "vector_scale(" not in code


@needs_gsc
def test_every_opcode_builtin_really_compiles_to_an_opcode(tmp_path: Path):
    """OPCODE_BUILTINS is a measurement; re-measure it against the installed compiler."""
    args = {
        "gettime": "", "abs": "x", "vectortoangles": "v", "anglestoforward": "v",
        "anglestoright": "v", "anglestoup": "v", "angleclamp180": "x", "vectorscale": "v, 2",
        "getfirstarraykey": "arr", "getnextarraykey": "arr, x", "isdefined": "x",
    }
    lines = [f"    r{i} = {name}( {a} );" for i, (name, a) in enumerate(args.items())]
    lines += ["    waitrealtime( 1 );", "    waittillframeend;"]
    assert set(args) | {"waitrealtime", "waittillframeend"} == set(OPCODE_BUILTINS)

    work = tmp_path / "w"
    work.mkdir()
    (work / "t.gsc").write_text("f( x, v, arr )\n{\n" + "\n".join(lines) + "\n}\n", encoding="utf-8")
    tool = str(_tc.gsc_tool.path)
    subprocess.run([tool, "-m", "comp", "-g", "t6", "-s", "pc", "t.gsc"], cwd=work, check=True,
                   capture_output=True)
    compiled = next((work / "compiled").rglob("*.gsc"))
    (work / "t2.gsc").write_bytes(compiled.read_bytes())
    subprocess.run([tool, "-m", "disasm", "-g", "t6", "-s", "pc", "t2.gsc"], cwd=work, check=True,
                   capture_output=True)
    listing = next((work / "disassembled").rglob("*.gscasm")).read_text(encoding="utf-8")
    called = {l.split()[-1].lower() for l in listing.splitlines() if "FunctionCall" in l}
    assert not (called & OPCODE_BUILTINS), called & OPCODE_BUILTINS


SOLDIER = """
main()
{
	self setModel("c_zom_soldier_body");
	self.headModel = codescripts\\character::randomElement(xmodelalias\\c_zom_head_alias::main());
	self attach(self.headModel, "", true);
	self attach("c_zom_beanie", "", true);
	self.torsoDmg1 = "c_zom_soldier_body_g_upclean";
}

precache()
{
	precacheModel("c_zom_soldier_body_g_upclean");
	codescripts\\character::precacheModelArray(xmodelalias\\c_zom_head_alias::main());
}
"""

HEAD_ALIAS = """
main()
{
	a[0] = "c_zom_head_1";
	a[1] = "c_zom_head_2";
	return a;
}
"""


def test_models_named_by_character_and_alias_scripts_are_found_at_ingest():
    assert model_references("character/c_zom_soldier.gsc", SOLDIER) == [
        "c_zom_soldier_body", "c_zom_beanie", "c_zom_soldier_body_g_upclean",
    ]
    assert model_references("xmodelalias/c_zom_head_alias.gsc", HEAD_ALIAS) == [
        "c_zom_head_1", "c_zom_head_2",
    ]
    # String literals outside an alias script are not guessed to be models.
    assert "c_zom_head_1" not in model_references("maps/zombie_coast.gsc", HEAD_ALIAS)


def test_those_models_are_in_the_closure_the_model_stage_converts():
    package = CodirPackage()
    for name, source in (("character/c_zom_soldier.gsc", SOLDIER),
                         ("xmodelalias/c_zom_head_alias.gsc", HEAD_ALIAS)):
        package.scripts[name] = CodirScript(
            name=name, source=source, domain=classify_script(name),
            precached_models=model_references(name, source),
        )
    needed = {n.name for n in package.build_graph().closure() if n.kind == AssetKind.MODEL}
    assert {"c_zom_soldier_body", "c_zom_soldier_body_g_upclean", "c_zom_head_1",
            "c_zom_head_2", "c_zom_beanie"} <= needed


def test_a_map_character_script_is_translated_not_skipped():
    from codport.convert.scripts import ScriptConverter

    script = CodirScript(name="character/c_zom_soldier.gsc", source=SOLDIER,
                         domain=classify_script("character/c_zom_soldier.gsc"))
    assert ScriptConverter(plugin=None)._skip_reason(script) == ""
