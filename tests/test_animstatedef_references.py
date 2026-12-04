"""
A state machine's animations must be in its animtree at runtime (codport/bo2/zombies_ai.py,
codport/validate/output_audit.py).

Regression for zombie_coast v54 (2026-09-25), in game: `BG_AnimStateDef_Parse: state 'zm_idle' has
subState with anim 'ai_zombie_boss_idle_a_coast' that was not found in its animtree` -- Black Ops II
builds a script animtree from the animations scripts reference with `%`, and the boss's aitype
carried stock zm_nuked's references only.
"""

from __future__ import annotations

from pathlib import Path

from codport.bo2.zombies_ai import tree_references
from codport.validate.output_audit import animstatedef_animations, check_animstatedefs

ATR = "body\n{\n\tai_zombie_idle_v1_delta\n\n\tai_zombie_boss_idle_a_coast\n\tAI_Zombie_Idle_V1_Delta\n}\n"
CLEAN_ATR = "body\n{\n\tai_zombie_idle_v1_delta\n\n\tai_zombie_boss_idle_a_coast\n}\n"
ASD = ("zm_idle : restart notify idle_anim\n{\n\tai_zombie_boss_idle_a_coast\n}\n\n"
       "zm_traverse : aliased restart notify traverse_anim\n{\n\tjump_down_96\tai_zombie_idle_v1_delta\n}\n")


def _project(tmp_path: Path, aitype_refs: str) -> tuple[Path, Path]:
    raw = tmp_path / "bo2" / "zone_raw" / "zombie_coast"
    (raw / "animstatedefs").mkdir(parents=True)
    (raw / "animtrees").mkdir()
    (raw / "animstatedefs" / "zm_coast_boss.asd").write_text(ASD)
    (raw / "animstatedefs" / "zm_nuked_basic.asd").write_text(ASD)          # shipped, used by nothing
    (raw / "animtrees" / "zm_coast_boss.atr").write_text(CLEAN_ATR)
    sources = tmp_path / "scripts_src" / "aitype"
    sources.mkdir(parents=True)
    (sources / "zombie_director_romero.gsc").write_text(
        '#using_animtree( "zm_coast_boss" );\n\nreference_anims_from_animtree()\n{' + aitype_refs
        + '\n}\n\nmain()\n{\n    x = a % b;\n    self.animstatedef = "zm_coast_boss.asd";\n}\n')
    return raw, tmp_path / "scripts_src"


def test_the_references_cover_every_animation_of_the_tree_once():
    assert tree_references(ATR) == ("\n    dummy_anim_ref = %ai_zombie_idle_v1_delta;"
                                    "\n    dummy_anim_ref = %ai_zombie_boss_idle_a_coast;")
    assert animstatedef_animations(ASD) == {"zm_idle": ["ai_zombie_boss_idle_a_coast"],
                                            "zm_traverse": ["ai_zombie_idle_v1_delta"]}


def test_a_state_animation_no_script_references_blocks_as_the_game_does(tmp_path: Path):
    raw, sources = _project(tmp_path, "\n    dummy_anim_ref = %ai_zombie_idle_v1_delta;")
    report = check_animstatedefs(raw, sources)
    assert not report["ok"]
    assert report["state_machines"] == ["zm_coast_boss"]
    assert report["unreferenced"] == {"zm_coast_boss": ["zm_idle: ai_zombie_boss_idle_a_coast"]}


def test_the_generated_references_pass(tmp_path: Path):
    raw, sources = _project(tmp_path, tree_references(ATR))
    assert check_animstatedefs(raw, sources)["ok"]


def test_a_reference_outside_the_shipped_tree_blocks(tmp_path: Path):
    raw, sources = _project(tmp_path, tree_references(ATR) + "\n    dummy_anim_ref = %not_in_the_tree;")
    assert check_animstatedefs(raw, sources)["references_outside_tree"] == {"zm_coast_boss": ["not_in_the_tree"]}


def test_an_animation_the_tree_lists_twice_blocks(tmp_path: Path):
    """zombie_coast v57: `Server script compile error: duplicate animation 'ai_zombie_boss_emerge_from_water'`."""
    raw, sources = _project(tmp_path, tree_references(ATR))
    (raw / "animtrees" / "zm_coast_boss.atr").write_text(CLEAN_ATR.replace("}", "\tAI_Zombie_Boss_Idle_A_Coast\n}"))
    assert check_animstatedefs(raw, sources)["duplicate_animations"] == {"zm_coast_boss": ["ai_zombie_boss_idle_a_coast"]}


def test_the_boss_tree_does_not_list_what_the_base_tree_already_has():
    from codport.bo2.boss_tree import build_boss_tree
    from codport.bo2.carried_animtrees import tree_leaves

    base_atr = "body\n{\n\tai_zombie_idle_v1_delta\n\tAI_Zombie_Boss_Emerge_From_Water\n}\n"
    base_asd = "zm_idle : restart notify idle_anim\n{\n\tai_zombie_idle_v1_delta\n}\n"
    tree = build_boss_tree(base_asd, base_atr, ["ai_zombie_boss_emerge_from_water", "ai_zombie_boss_idle_a_coast"], "zm_x_boss")
    leaves = [n.lower() for _, n in tree_leaves(tree.atr)]
    assert len(leaves) == len(set(leaves))
    assert "ai_zombie_boss_idle_a_coast" in leaves
