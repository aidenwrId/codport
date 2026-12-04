"""
The source map's own animtrees, shipped with the port (codport/bo2/carried_animtrees.py).

Regression for zombie_coast (2026-09-25): `fxanim_props_dlc3` (the crane hook, the lifeboats) and
`zombie_coast` (the player's body in the flinger and on the ziplines) do not exist in Black Ops II, so
every call using them was deleted and nothing moved -- although the source zone carries all five
animations, which codport's Unlinker fork writes in Black Ops II's layout.
"""

from __future__ import annotations

from pathlib import Path

from codport.bo2.carried_animtrees import filter_tree, plan_carried_trees, tree_leaves
from codport.bo2.script_index import ScriptIndex
from codport.gsc.translator import GscTranslator


def _code(output: str) -> str:
    return "\n".join(ln for ln in output.splitlines() if not ln.strip().startswith("//"))


def test_leaves_are_animations_and_block_names_are_not():
    text = "body\n{\n\tanim_a\n\tblend // comment\n\t{\n\t\tanim_b\n\t}\n}\n"
    assert [n for _, n in tree_leaves(text)] == ["anim_a", "anim_b"]
    assert filter_tree(text, {"ANIM_B"}) == "body\n{\n\tblend // comment\n\t{\n\t\tanim_b\n\t}\n}\n"


def test_a_tree_is_carried_cut_to_the_animations_the_source_zone_holds(tmp_path: Path):
    trees, xanim, aitype = tmp_path / "animtrees", tmp_path / "xanim", tmp_path / "aitype"
    for folder in (trees, xanim, aitype):
        folder.mkdir()
    (trees / "fxanim_props_dlc3.atr").write_text("fxanim_mp_zoo_banner_anim\nfxanim_zom_ship_lifeboat_anim\n")
    (trees / "fxanim_props.atr").write_text("fxanim_zom_ship_lifeboat_anim\n")        # Black Ops II has it
    (trees / "zombie_other.atr").write_text("nothing_carried\n")                        # nothing to carry
    (xanim / "fxanim_zom_ship_lifeboat_anim.cpxa").write_bytes(b"CPXA")
    plan = plan_carried_trees(trees, xanim, lambda t: t == "fxanim_props", exclude={"generic_human"})
    assert list(plan) == ["fxanim_props_dlc3"]
    tree = plan["fxanim_props_dlc3"]
    assert tree.animations == ["fxanim_zom_ship_lifeboat_anim"]
    assert tree.dropped == ["fxanim_mp_zoo_banner_anim"]
    assert tree.text == "fxanim_zom_ship_lifeboat_anim\n"


SCRIPT = (
    '#using_animtree( "generic_human" );\n'
    "zombie_anims()\n"
    "{\n"
    '    level.scr_anim["zombie"]["walk3"] = %ai_zombie_walk_v2;\n'
    "}\n"
    "\n"
    '#using_animtree("fxanim_props_dlc3");\n'
    "fxanim_init()\n"
    "{\n"
    '    level.fxanims["boat_anim"] = %fxanim_zom_ship_lifeboat_anim;\n'
    '    level.fxanims["gone"] = %fxanim_mp_zoo_banner_anim;\n'
    "    self UseAnimTree( #animtree );\n"
    "}\n"
)


def test_a_carried_tree_keeps_its_calls_and_only_the_missing_trees_functions_lose_theirs():
    index = ScriptIndex(exports={"maps/mp/_utility": {"main"}}, animtrees={"fxanim_props"})
    translator = GscTranslator(script_index=index,
                               carried_animtrees={"fxanim_props_dlc3": ["fxanim_zom_ship_lifeboat_anim"]})
    result = translator.translate(SCRIPT, "maps/mp/zombie_coast.gsc")
    code = _code(result.output)
    assert result.animtrees_carried == ["fxanim_props_dlc3"]
    assert result.animtrees_removed == ["generic_human"]
    assert "%fxanim_zom_ship_lifeboat_anim" in code
    assert "self UseAnimTree(#animtree);" in code
    assert "ai_zombie_walk_v2" not in code                       # generic_human's function lost it
    assert "fxanim_mp_zoo_banner_anim" not in code                # not carried by the source zone
    assert "generic_human" not in code
    # The declaration stays before the function it governs, not hoisted above the other.
    assert code.index('#using_animtree("fxanim_props_dlc3");') > code.index("zombie_anims()")
    assert code.index('#using_animtree("fxanim_props_dlc3");') < code.index("fxanim_init()")


def test_two_surviving_trees_each_govern_their_own_functions():
    index = ScriptIndex(exports={"maps/mp/_utility": {"main"}}, animtrees={"fxanim_props"},
                        animations={"fxanim_props": {"stock_anim"}})
    src = ('#using_animtree("fxanim_props");\na()\n{\n    x = %stock_anim;\n}\n'
           '#using_animtree("zombie_coast");\nb()\n{\n    y = %pb_zombie_zipline_loop;\n}\n')
    result = GscTranslator(script_index=index, carried_animtrees={"zombie_coast": ["pb_zombie_zipline_loop"]}) \
        .translate(src, "maps/mp/m.gsc")
    code = _code(result.output)
    assert "%stock_anim" in code and "%pb_zombie_zipline_loop" in code
    assert code.index('#using_animtree("fxanim_props");') < code.index("a()") < \
        code.index('#using_animtree("zombie_coast");') < code.index("b()")
