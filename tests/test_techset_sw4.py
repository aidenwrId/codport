"""
Black Ops II's Shader Workshop sets are one effect each and go only to the same effect.

Regression for zombie_coast v50 (2026-09-25): scored on behaviour alone, `mc_sw4_3d_*` sets tied
the ordinary lit ones and won -- the mystery box drew with `char_skin` and its glow with
`thermal_char` (the "moving" box texture), Deadshot's sign with `char_sonar`, Double Tap with
`zombie_busdriver`, and every head of hair with `eye_cornea`.
"""

from __future__ import annotations

from collections import Counter

from codport.bo2.db import TechsetProfile
from codport.bo2.techsets import TechsetMatcher, sw4_compatible, sw4_shader
from codport.codir.material import CodirMaterial, Semantic, TextureBinding


class _Db:
    degraded = False

    def __init__(self, *profiles):
        self.techsets = {p.name: p for p in profiles}


def _profile(name, usage):
    p = TechsetProfile(name=name)
    p.usage = usage
    p.camera_regions = Counter({"lit": usage})
    p.texture_slots[("colorMap",)] = usage
    p.slot_semantics["colorMap"] = "colorMap"
    return p


def _matcher(*profiles):
    matcher = TechsetMatcher(_Db(*profiles))
    matcher._profiles = list(profiles)
    return matcher


def _material(name, source):
    m = CodirMaterial(name=name, source_techset=source)
    m.textures = [TextureBinding(semantic=Semantic.COLOR, image="c")]
    return m


def test_shader_workshop_names_are_read_from_both_games():
    assert sw4_shader("mc_sw4_3d_char_skin_j92387z3") == "char_skin"
    assert sw4_shader("mc_sw4_3d_char_skin_tension") == "char_skin_tension"
    assert sw4_shader("wpc_sw4_3d_zombie_lava_molten_hdr_qw5z14z1") == "zombie_lava_molten_hdr"
    assert sw4_shader("mc_lit_sm_r0c0n0s0_4w3wqfe5") is None


def test_only_the_same_effect_or_a_variant_of_it_is_compatible():
    assert sw4_compatible("mc_sw4_3d_char_skin_tension", "mc_sw4_3d_char_skin_j92387z3")
    assert sw4_compatible("mc_sw4_3d_char_eye_cornea_transparent", "mc_sw4_3d_char_eye_cornea_2eww29wu")
    assert not sw4_compatible("mc_l_sm_t0c0_hero", "mc_sw4_3d_char_eye_cornea_2eww29wu")
    assert not sw4_compatible("mc_sw4_3d_neon_sign", "mc_sw4_3d_char_sonar_w333zz0z")
    assert not sw4_compatible("", "mc_sw4_3d_thermal_char_17f49w63")
    assert sw4_compatible("mc_l_sm_r0c0x0", "mc_lit_sm_r0c0x0_qfe209fj")


def test_an_ordinary_prop_never_gets_an_effect_shader():
    matcher = _matcher(
        _profile("mc_sw4_3d_thermal_char_17f49w63", usage=400),
        _profile("mc_sw4_3d_char_sonar_w333zz0z", usage=400),
        _profile("mc_lit_sm_r0c0x0_qfe209fj", usage=2),
    )
    box = _material("mc/mtl_zombie_treasure_fill", "mc_l_sm_r0c0x0")
    assert matcher.match(box.signature(), source_techset="mc_l_sm_r0c0x0").techset == "mc_lit_sm_r0c0x0_qfe209fj"


def test_a_character_keeps_its_own_shader_workshop_set():
    matcher = _matcher(
        _profile("mc_sw4_3d_char_skin_j92387z3", usage=40),
        _profile("mc_lit_sm_r0c0x0_qfe209fj", usage=400),
    )
    head = _material("mc/mtl_c_zom_trejo_head_tns", "mc_sw4_3d_char_skin_tension")
    result = matcher.match(head.signature(), source_techset="mc_sw4_3d_char_skin_tension")
    assert "mc_sw4_3d_char_skin_j92387z3" in {result.techset, *(a.value for a in result.alternatives)}


def test_flag_canopy_and_objective_sets_need_the_same_behaviour_in_the_source():
    from codport.bo2.techsets import behaviour_compatible

    assert not behaviour_compatible("mc_l_sm_r0c0n0s0", "mc_lit_sm_flag_r0c0n0s0_8128652j")
    assert behaviour_compatible("mc_l_sm_flag_r0c0n0s0", "mc_lit_sm_flag_r0c0n0s0_8128652j")
    assert not behaviour_compatible("mc_l_sm_r0c0x0_clrdtl_hero", "mc_objective_f1e2e5zj")
    assert behaviour_compatible("mc_treecanopy_sm", "mc_treecanopy_sm_68zw237j")
    assert behaviour_compatible("mc_l_sm_r0c0n0s0", "mc_lit_sm_r0c0n0s0_zqq1fze7")


def test_a_projected_decal_set_only_for_a_projected_decal():
    """v64: the ice-cliff and snow-grime cards drew solid black on `mc_projecteddecal`."""
    from codport.bo2.techsets import behaviour_compatible

    assert not behaviour_compatible("mc_l_sm_b0c0d0n0s0", "mc_projecteddecal_27zq5445")
    assert not behaviour_compatible("mc_l_sm_b0c0n0s0", "mc_projecteddecal_27zq5445")
    assert behaviour_compatible("mc_projected_decal_lit", "mc_projecteddecal_27zq5445")
    assert behaviour_compatible("mc_projected_decal_unlit", "mc_projecteddecal_27zq5445")


def test_lit_stays_lit_and_unlit_stays_unlit():
    """With the projected decal refused, the same cards ranked `mc_unlitdecalblend` first."""
    from codport.bo2.techsets import behaviour_compatible, lighting_of

    assert lighting_of("mc_l_sm_b0c0d0n0s0") == lighting_of("mc_lit_sm_b0c0s0_805w75j2") == "lit"
    assert lighting_of("l_sm_r0c0n0s0x0_b1c1n1s1") == "lit"
    assert lighting_of("mc_unlitdecalblend_68ez089u") == lighting_of("wc_unlitdecalblend_multiply") == "unlit"
    assert lighting_of("mc_sw4_3d_char_skin_j92387z3") == lighting_of("effect_842ee834") == ""
    assert not behaviour_compatible("mc_l_sm_b0c0d0n0s0", "mc_unlitdecalblend_68ez089u")
    assert not behaviour_compatible("mc_unlit_replace", "mc_lit_sm_r0c0_77e21qq8")
    assert behaviour_compatible("mc_l_sm_b0c0d0n0s0", "mc_lit_sm_b0c0s0_805w75j2")
    assert behaviour_compatible("wc_unlitdecalblend_multiply", "wpc_unlitdecalblend_multiply_35079164")


def test_a_shader_is_scored_on_what_it_samples_not_on_what_its_materials_bind():
    """v50: `mc_lit_sm_r0c0s0`'s one stock material binds a normal map the shader never reads."""
    from codport.bo2.schema import r_hash_string

    def texture_arg(slot):
        return {"type": 2, "u": {"value": r_hash_string(slot)}}

    p = TechsetProfile(name="mc_lit_sm_r0c0s0_12zz9q21")
    p.observe(semantics=[Semantic.COLOR, Semantic.NORMAL, Semantic.SPECULAR], blend="opaque",
              surface="model", camera_region="lit", sort_key=4, two_sided=False, decal=False,
              material_name="mc/x", texture_slots=("specularMap", "normalMap", "colorMap"),
              slot_semantics={"specularMap": "specularMap", "normalMap": "normalMap", "colorMap": "colorMap"})
    assert Semantic.NORMAL in p.all_semantics()
    p.learn_sampled_semantics({"techniques": [{"passArray": [{"args": [texture_arg("colorMap"),
                                                                       texture_arg("specularMap")]}]}]})
    assert p.all_semantics() == {Semantic.COLOR, Semantic.SPECULAR}
    assert TechsetProfile.from_dict(p.to_dict()).all_semantics() == {Semantic.COLOR, Semantic.SPECULAR}


def test_the_gate_takes_black_ops_iis_own_answer_for_a_material_it_ships(tmp_path):
    """v68: `mc/mtl_fx_shell_alpha` is a lit blend in Black Ops and a view-model set in Black Ops II."""
    import json

    from codport.validate.output_audit import check_material_behaviour

    for root, techset in ((tmp_path / "port" / "materials", "mc_sw4_3d_viewmodel_transparent_z9z0z75f"),
                          (tmp_path / "source", "mc_l_sm_b0c0n0s0")):
        for name in ("mc/mtl_fx_shell_alpha", "mc/mtl_p_dec_ice_cliffs"):
            path = root / f"{name}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"techniqueSet": techset}))
    stock = {"mc/mtl_fx_shell_alpha": "mc_sw4_3d_viewmodel_transparent_z9z0z75f"}
    result = check_material_behaviour(tmp_path / "port", tmp_path / "source", stock)
    assert [w["material"] for w in result["wrong"]] == ["mc/mtl_p_dec_ice_cliffs"]


def test_the_gate_refuses_a_stock_answer_that_is_not_a_distortion_for_a_distortion(tmp_path):
    """v173: Black Ops II's `gfx_fxt_fx_distortion_water` is a tinted sprite; Black Ops' drew blue on it."""
    import json

    from codport.validate.output_audit import check_material_behaviour

    for root, techset in ((tmp_path / "port" / "materials", "effect_5f6f0490"),
                          (tmp_path / "source", "distortion_scale_zfeather")):
        root.mkdir(parents=True, exist_ok=True)
        (root / "gfx_fxt_fx_distortion_water.json").write_text(json.dumps({"techniqueSet": techset}))
    stock = {"gfx_fxt_fx_distortion_water": "effect_5f6f0490"}
    result = check_material_behaviour(tmp_path / "port", tmp_path / "source", stock)
    assert [w["material"] for w in result["wrong"]] == ["gfx_fxt_fx_distortion_water"]
