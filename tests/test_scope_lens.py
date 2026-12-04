from types import SimpleNamespace

from codport.convert.materials import scope_lens_techset

DB = SimpleNamespace(techsets={"mc_lit_sm_b0c0n0s0o0_f3qezf7u": 1, "mc_sw4_3d_optic_lens_4w47028j": 1})


def lens(name, source):
    return SimpleNamespace(name=name, source_techset=source)


def test_a_blended_hero_scope_lens_takes_black_ops_iis_lens_set():
    assert scope_lens_techset(lens("mc/mtl_weapon_acog_lens_adzscale", "mc_l_sm_b0c0n0s0_adszscale_hero"), DB) \
        == "mc_sw4_3d_optic_lens_4w47028j"


def test_interiors_unlit_lenses_and_glasses_keep_their_match():
    assert scope_lens_techset(lens("mc/mtl_weapon_scope_redfield_lens_interior", "mc_l_sm_b0c0s0sc0x0_clrdtl_hero"), DB) is None
    assert scope_lens_techset(lens("mc/mtl_t5_weapon_scope_nsp3a_lens_unlit", "mc_unlit_replace"), DB) is None
    assert scope_lens_techset(lens("mc/mtl_c_zom_romero_glasses_lens", "mc_l_sm_b0c0s0"), DB) is None
