r"""
The source map's traversals on Black Ops II's zm_traverse state (codport/bo2/traversals.py).

Regression for zombie_coast (2026-09-25): its 60 negotiation nodes name 13 Black Ops traversal
scripts Black Ops II does not ship; zombies never crossed them.
"""

from __future__ import annotations

from codport.bo2.traversals import add_aliases, add_to_tree, plan_traversals, read_traversal, traversal_script

JUMP = r"""
#include animscripts\traverse\zombie_shared;
#using_animtree ("generic_human");
main()
{
	jump_down_zombie();
}
jump_down_zombie()
{
	traverseData = [];
	traverseData[ "traverseAnim" ] = %ai_zombie_jump_down_184;
	DoTraverse( traverseData );
}
jump_down_director()
{
	traverseData[ "traverseAnim" ] = %ai_zombie_boss_jump_down_184_coast;
}
jump_down_monkey()
{
	traverseData[ "traverseAnim" ] = %ai_zombie_monkey_jump_down_184;
}
jump_down_crawler()
{
	// traverseData[ "traverseAnim" ] = %ai_zombie_crawl_jump_down_commented;
	traverseData[ "traverseAnim" ] = %ai_zombie_crawl_jump_down_184;
}
"""

MANTLE = r"""
main() { wall_hop_zombie(); }
wall_hop_zombie()
{
	if ( randomint( 2 ) ) anim = %ai_zombie_traverse_v1; else anim = %ai_zombie_traverse_v2;
	if ( !self.has_legs ) anim = %ai_zombie_traverse_crawl_v1;
}
"""

ASD = "zm_traverse : aliased restart notify traverse_anim\n{\n\tjump_down_96\tai_zombie_jump_down_96\n}\n\n" \
      "zm_traverse_crawl : aliased restart missing_legs notify traverse_anim\n{\n\tjump_down_96_crawl\tai_zombie_crawl_jump_down_96\n}\n"


def test_animations_are_read_by_the_kind_of_zombie_each_function_plays():
    t = read_traversal("zombie_jump_down_184", JUMP)
    assert t.zombie == ["ai_zombie_jump_down_184"]
    assert t.crawl == ["ai_zombie_crawl_jump_down_184"]         # the commented one is ignored
    assert t.boss == ["ai_zombie_boss_jump_down_184_coast"]      # the monkey is not ported
    mantle = read_traversal("zombie_mantle_over_40", MANTLE)
    assert mantle.zombie == ["ai_zombie_traverse_v1", "ai_zombie_traverse_v2"]
    assert mantle.crawl == ["ai_zombie_traverse_crawl_v1"]


def test_a_crawler_without_its_own_falls_back_to_the_nearest_crawl_of_the_same_kind():
    t = read_traversal("zombie_jump_down_184", JUMP)
    plan = plan_traversals([t], ["ai_zombie_jump_down_184", "ai_zombie_crawl_jump_down_176",
                                 "ai_zombie_crawl_jump_down_96", "ai_zombie_crawl_jump_up_222_coast"])
    assert plan.zombie == {"zombie_jump_down_184": "ai_zombie_jump_down_184"}
    assert plan.crawl == {"zombie_jump_down_184_crawl": "ai_zombie_crawl_jump_down_176"}
    assert plan.boss == {}                                       # his animation is not available


def test_random_variants_get_numbered_aliases_and_a_script_that_picks_one():
    plan = plan_traversals([read_traversal("zombie_mantle_over_40", MANTLE)],
                           ["ai_zombie_traverse_v1", "ai_zombie_traverse_v2", "ai_zombie_traverse_crawl_v1"])
    assert set(plan.zombie) == {"zombie_mantle_over_40_v0", "zombie_mantle_over_40_v1"}
    assert set(plan.crawl) == {"zombie_mantle_over_40_v0_crawl", "zombie_mantle_over_40_v1_crawl"}
    script = traversal_script(plan.traversals[0])
    assert 'dosimpletraverse( "zombie_mantle_over_40_v" + randomint( 2 ) );' in script
    assert "#include maps\\mp\\animscripts\\traverse\\zm_shared;" in script


def test_aliases_join_the_states_and_the_tree():
    asd = add_aliases(ASD, "zm_traverse", {"zombie_jump_down_184": "ai_zombie_jump_down_184"})
    asd = add_aliases(asd, "zm_traverse_crawl", {"zombie_jump_down_184_crawl": "ai_zombie_crawl_jump_down_176"})
    assert "\tzombie_jump_down_184\tai_zombie_jump_down_184\n}" in asd
    assert "\tzombie_jump_down_184_crawl\tai_zombie_crawl_jump_down_176\n}" in asd
    atr = add_to_tree("body\n{\n\tai_zombie_jump_down_96\n} // end body\n", ["ai_zombie_jump_down_184", "ai_zombie_jump_down_96"])
    assert atr.count("ai_zombie_jump_down_96") == 1 and "\tai_zombie_jump_down_184\n} // end body" in atr
