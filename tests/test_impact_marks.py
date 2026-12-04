"""Stock bullet marks replaced by the source's own when the world reads Black Ops' lightmap (codport.bo2.impact_marks)."""

from __future__ import annotations

from codport.bo2 import impact_marks as im


def test_only_marks_the_source_holds_are_declared():
    known = {"wc/gfx_impact_metal02", "wc/gfx_impact_concrete02", "wc/some_wall", "mc/gfx_impact_metal02"}
    assert im.source_marks(known) == ["wc/gfx_impact_concrete02", "wc/gfx_impact_metal02"]


def test_marks_black_ops_lacks_borrow_a_ported_sibling():
    aliases = im.aliases_for({"wc/gfx_impact_metal02", "wc/gfx_impact_concrete02"})
    assert aliases == {"wc/gfx_impact_metal01": "wc/gfx_impact_metal02",
                       "wc/gfx_impact_concrete03": "wc/gfx_impact_concrete02"}
    assert im.aliases_for(set()) == {}


def test_every_mark_is_a_world_material():
    assert all(m.startswith("wc/") for m in im.WORLD_MARKS)
    assert set(im.ALIASES) <= set(im.WORLD_MARKS)


def test_an_optional_port_never_holds_the_world_back(tmp_path):
    from codport.convert.shader_port import ShaderPorter

    porter = ShaderPorter(tmp_path, tmp_path, [], check=False)
    porter.port("wc/gfx_impact_metal02", {"techniqueSet": "wc_lit_sm_b0c0n0s0_w16w6e35"}, optional=True)
    assert porter.lightmap_blockers == [] and porter.world_ported == {}


def test_double_tap_2_swaps_in_its_own_machine(tmp_path):
    from codport.bo2.alt_arsenal import DOUBLETAP2_MACHINE, find_doubletap2_machine
    from codport.gsc.arsenal_choice import choice_script

    assert find_doubletap2_machine([tmp_path]) is None
    (tmp_path / "xmodel").mkdir()
    for model in DOUBLETAP2_MACHINE:
        (tmp_path / "xmodel" / f"{model}.json").write_text("{}")
    assert find_doubletap2_machine([tmp_path]) == DOUBLETAP2_MACHINE
    text = choice_script([], [], {}, doubletap2_machine=DOUBLETAP2_MACHINE)
    assert 'precachemodel( "zombie_vending_doubletap2_on" );' in text
    assert "codport_doubletap_machine();" in text and "level.machine_assets[\"doubletap\"].on_model = models[1];" in text
    assert "codport_doubletap2_models" not in choice_script([], [], {}).split("codport_doubletap_machine()\n{")[0]


def test_every_mark_is_ported_against_a_set_the_world_port_takes():
    """v138: the marks came out of the matcher on model sets, which the world port refuses."""
    from codport.convert.shader_port import WORLD_TEMPLATES

    assert all(techset.startswith(WORLD_TEMPLATES) for techset in im.WORLD_MARK_TECHSETS.values())
