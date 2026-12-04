"""
A technique set no stock material uses borrows its render-state pair from its stock family.

Regression for mp_area51 v26, mp_nuked v27 and mp_kowloon v2: `wpc_unlitdecalblend_add_j26wq580` had no
stock profile, got a synthesised pair marking only the unlit technique, and sat in emissiveTrans with
no emissive technique. Each map quit in game the moment that decal drew.
"""

from __future__ import annotations

from types import SimpleNamespace

from codport.convert.materials import MaterialConverter

STOCK_DECAL_ENTRY = [-1, -1, 0, 0] + [-1] * 28 + [1, -1, -1, -1]
LIT_ENTRY = [0, 1, 2, -1] + [2] * 22 + [-1] * 6 + [3, -1, -1, 4]


def _profile(entry, bits=2, usage=1):
    return SimpleNamespace(state_bits_entry=entry, state_bits=[{"b": i} for i in range(bits)], usage=usage)


DATABASE = SimpleNamespace(techsets={
    "wpc_unlitdecalblend_add_j26wq580": SimpleNamespace(state_bits_entry=[], state_bits=[], usage=0),
    "mc_unlitdecalblend_add_fzw1z66f": _profile(STOCK_DECAL_ENTRY, usage=6),
    "wpc_unlitdecalblend_multiply_35079164": _profile(STOCK_DECAL_ENTRY, usage=10),
    "wpc_lit_sm_r0c0n0s0_1zzj1138": _profile(LIT_ENTRY, bits=5, usage=90),
})


def test_an_unprofiled_additive_decal_borrows_its_familys_pair_with_the_emissive_technique():
    bits, entry = MaterialConverter._family_render_state("wpc_unlitdecalblend_add_j26wq580", DATABASE)
    assert entry == STOCK_DECAL_ENTRY
    assert entry[2] != -1 and entry[3] != -1, "unlit and emissive both present"
    assert len(bits) == 2


def test_a_set_with_no_stock_family_gets_nothing_borrowed():
    assert MaterialConverter._family_render_state("wpc_something_new_abcdefgh", DATABASE) is None


def test_a_different_family_is_never_borrowed():
    bits, entry = MaterialConverter._family_render_state("mc_unlitdecalblend_add_zzzzzzzz", DATABASE)
    assert entry == STOCK_DECAL_ENTRY  # its own family, not the lit set
