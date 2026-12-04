"""
When Black Ops II ships the source's own shader, the matcher uses it.

Regression for zombie_coast (2026-09-17): behaviour scoring missed an exact shader-family match
for 12 materials. Eight glowing lights whose source is `mc_unlit_replace` -- which Black Ops II
ships as `mc_unlit_replace_3j970129` -- were given `mc_sw4_3d_vcs`, a screen-display shader whose
vignette, line, mask and lookup inputs had nothing to bind. They rendered flat cyan: the
lighthouse and ship windows.
"""

from __future__ import annotations

from collections import Counter

from codport.bo2.db import TechsetProfile
from codport.bo2.techsets import TechsetMatcher
from codport.codir.material import CodirMaterial, Semantic, TextureBinding


class _Db:
    degraded = False

    def __init__(self, *profiles):
        self.techsets = {p.name: p for p in profiles}


def _profile(name, usage, region="lit"):
    p = TechsetProfile(name=name)
    p.usage = usage
    p.camera_regions = Counter({region: usage})
    p.texture_slots[("colorMap",)] = usage
    p.slot_semantics["colorMap"] = "colorMap"
    return p


def _light():
    m = CodirMaterial(name="mc/mtl_lights_cagelight01_on_b", source_techset="mc_unlit_replace")
    m.textures = [TextureBinding(semantic=Semantic.COLOR, image="cagelight_on_c")]
    return m


def _matcher(*profiles):
    matcher = TechsetMatcher(_Db(*profiles))
    matcher._profiles = list(profiles)
    return matcher


def test_the_source_shader_is_used_when_black_ops_ii_ships_it():
    matcher = _matcher(
        _profile("mc_sw4_3d_vcs_3764z530", usage=40),
        _profile("mc_unlit_replace_3j970129", usage=3),
    )
    result = matcher.match(_light().signature(), source_techset="mc_unlit_replace", family="mc")
    assert result.techset == "mc_unlit_replace_3j970129"


def test_the_draw_path_constraint_still_wins():
    """A model shader must never be handed to world geometry, however well its name matches."""
    matcher = _matcher(
        _profile("mc_unlit_replace_3j970129", usage=3),
        _profile("wc_unlit_replace_abcdefgh", usage=2),
    )
    result = matcher.match(_light().signature(), source_techset="mc_unlit_replace", family="wc")
    assert result.techset.startswith("wc_")


def test_several_variants_are_ambiguous_and_left_to_behaviour_scoring():
    """
    Black Ops II ships many `effect_*` variants that differ in blend mode. Taking the most-used
    moved five zombie_coast effects off their scored variants; that must not happen.
    """
    matcher = _matcher(
        _profile("effect_842ee834", usage=1),
        _profile("effect_w77q49e8", usage=9),
    )
    effect = CodirMaterial(name="gfx_fxt_bio_blooddrops", source_techset="effect")
    effect.textures = [TextureBinding(semantic=Semantic.COLOR, image="fxt_bio_blooddrops")]
    assert matcher._exact_family(effect.signature(), "effect", "", frozenset()) is None


def test_a_partial_name_match_is_not_an_exact_family():
    matcher = _matcher(_profile("mc_unlit_replace_extra_3j970129", usage=50))
    assert matcher._exact_family(_light().signature(), "mc_unlit_replace", "mc", frozenset()) is None
