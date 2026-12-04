"""George Romero's own animations on Black Ops II's zombie state machine (codport/bo2/boss_tree.py)."""

from __future__ import annotations

import re

from codport.bo2.boss_tree import build_boss_tree

STOCK_ASD = """zm_idle : notify idle_anim
{
\tai_zombie_idle_v1_delta
}

zm_move_walk : notify move_anim
{
\tai_zombie_walk_v1
\tai_zombie_walk_v2
\tai_zombie_walk_v3
}

zm_inert : aliased notify inert_anim
{
\tinert1 ai_zombie_inert_look_v1
}

zm_taunt : restart notify taunt_anim
{
\tai_zombie_taunt_v1
\tai_zombie_taunt_v2
}
"""
STOCK_ATR = "body\n{\n\tai_zombie_idle_v1_delta\n\tai_zombie_walk_v1\n} // end body\n"
BOSS = ["ai_zombie_boss_walk_a_coast", "ai_zombie_boss_walk_slow_coast", "ai_zombie_boss_idle_a_coast",
        "ai_zombie_boss_enrage_start_scream_coast", "ai_zombie_boss_return_to_water",
        "ai_zombie_boss_walk_2_sprint_coast"]


def _state(asd, name):
    body = re.search(rf"^{name} :[^\n]*\n\{{(.*?)\n\}}", asd, re.S | re.M).group(1)
    return [line.strip() for line in body.split("\n") if line.strip()]


def test_boss_states_keep_their_entry_count_and_cycle_his_animations():
    tree = build_boss_tree(STOCK_ASD, STOCK_ATR, BOSS, "zm_coast_boss")
    # Black Ops walks him only on the slow walk (its walk2 is commented out).
    assert _state(tree.asd, "zm_move_walk") == ["ai_zombie_boss_walk_slow_coast"] * 3
    assert _state(tree.asd, "zm_taunt") == ["ai_zombie_boss_enrage_start_scream_coast"] * 2
    assert _state(tree.asd, "zm_idle") == ["ai_zombie_boss_idle_a_coast"]
    # A state no boss animation plays keeps the stock one, alias and all.
    assert _state(tree.asd, "zm_inert") == ["inert1 ai_zombie_inert_look_v1"]
    # walk_2_sprint is a transition, not a walk: it plays only as its own state.
    assert "ai_zombie_boss_walk_2_sprint_coast" not in _state(tree.asd, "zm_move_walk")
    assert _state(tree.asd, "zm_boss_walk_to_sprint") == ["ai_zombie_boss_walk_2_sprint_coast"]


def test_a_boss_on_his_own_tree_is_marked_and_a_stock_zombie_is_not():
    from codport.bo2.zombies_ai import TREE, ZombieType, client_aitype, server_aitype

    george = ZombieType(aitype="zombie_director_romero", character="c_zom_romero", health=1, body="b", gibs=[])
    own = server_aitype(george, "", "zm_coast_boss")
    assert '#using_animtree( "zm_coast_boss" );' in own and 'self.animstatedef = "zm_coast_boss.asd";' in own
    assert "self.codport_boss_tree = 1;" in own
    assert 'precacheanimstatedef( ai_index, #animtree, "zm_coast_boss" );' in client_aitype(george, "zm_coast_boss")
    stock = server_aitype(george, "")
    assert f'#using_animtree( "{TREE}" );' in stock and "codport_boss_tree" not in stock


def test_set_pieces_get_their_own_states_and_every_animation_joins_the_tree():
    tree = build_boss_tree(STOCK_ASD, STOCK_ATR, BOSS, "zm_coast_boss")
    assert _state(tree.asd, "zm_boss_submerge") == ["ai_zombie_boss_return_to_water"]
    assert "zm_boss_stumble" not in tree.asd                      # no such animation in the source
    body = tree.atr[:tree.atr.rfind("}")]
    assert all(a in body for a in tree.animations) and "ai_zombie_walk_v1" in body
    assert tree.atr.rstrip().endswith("} // end body")
