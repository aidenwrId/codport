"""An unqualified call into an included sibling script is kept (Five Nights, 2026-10-04: DLC3_FX())."""

from codport.bo2.script_index import ScriptIndex
from codport.gsc.translator import GscTranslator

MAP = """#include maps\\dlc3_code;

main()
{
	DLC3_FX();
	no_such_function_anywhere();
}
"""


def _translate(sibling_functions):
    index = ScriptIndex(exports={"maps/mp/_utility": {"main"}}, animtrees=set(), builtins={"server": {"wait"}, "client": set()})
    return GscTranslator(
        script_index=index,
        include_map={"maps\\dlc3_code": "maps\\mp\\dlc3_code"},
        sibling_namespaces={"maps/mp/dlc3_code"},
        sibling_functions=sibling_functions,
    ).translate(MAP, "maps/nazi_zombie_test.gsc")


def _code(result):
    return "\n".join(l for l in result.output.splitlines() if not l.strip().startswith("//"))


def test_a_sibling_definition_keeps_the_call():
    result = _translate({"maps/mp/dlc3_code": {"DLC3_FX"}})
    assert "DLC3_FX();" in _code(result)
    assert "DLC3_FX" not in result.calls_unresolved


def test_without_the_sibling_map_the_call_is_unresolved():
    result = _translate({})
    assert "DLC3_FX" in result.calls_unresolved
