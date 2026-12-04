"""
Materials keep Black Ops II's draw order: camera region, sort key and world shader variant.

Measured 2026-09-15 against stock Black Ops II (the technique-set database counted from the
installed zones, and mp_nuketown_2020's dumped materials). mp_area51 v24 wrote:
* alpha-blended decals at sort key 4, the opaque key, and unlit decals at 44, a key no stock
  world material has;
* ordinary alpha-tested signs with the decal variant of their shader (litTrans) where stock
  uses the opaque one (litOpaque, 9);
* an unlit additive decal whose shader no stock material uses in the opaque range, because
  Black Ops' own region name `lit` was passed through.
Black Ops and Black Ops II share the sort-key table (80 of 90 same-named materials agree).
"""

from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest

from codport.bo2.db import TechsetProfile
from codport.convert.materials import BlendMode, MaterialConverter


def _profile(name, usage, regions, keys, decal=0):
    profile = TechsetProfile(name=name, usage=usage)
    profile.camera_regions = Counter(regions)
    profile.sort_keys = Counter({str(k): v for k, v in keys.items()})
    profile.decal = decal
    return profile


#: Real stock counts from the Black Ops II technique-set database.
PROFILES = {p.name: p for p in (
    _profile("wpc_lit_sm_r0c0n0s0_1zzj1138", 99, {"litOpaque": 99}, {4: 99}),
    _profile("wpc_lit_sm_t0c0n0s0_1w68692e", 1, {"litTrans": 1}, {12: 1}, decal=1),
    _profile("wpc_lit_sm_t0c0n0s0_weef63f3", 4, {"litOpaque": 4}, {9: 4}),
    _profile("wpc_lit_sm_b0c0n0_19f3588f", 11, {"litTrans": 11}, {12: 3, 40: 4, 14: 1, 31: 1, 24: 1, 30: 1}, decal=10),
    _profile("wpc_unlitdecalblend_multiply_35079164", 10, {"emissiveTrans": 10}, {12: 8, 30: 2}, decal=10),
    _profile("wpc_unlitdecalblend_add_j26wq580", 0, {}, {}),
)}


@pytest.fixture
def converter():
    db = SimpleNamespace(techset_names=lambda: sorted(PROFILES), techsets=PROFILES)
    return MaterialConverter(SimpleNamespace(db=db))


def _material(sort_key, region="lit", blend=BlendMode.OPAQUE):
    return SimpleNamespace(state=SimpleNamespace(sort_key=sort_key, camera_region=region, blend=blend))


def test_an_alpha_tested_sign_gets_the_opaque_variant_and_a_decal_the_decal_one(converter):
    sign = _material(4, blend=BlendMode.ALPHA_TEST)          # wc/a51_signage_alpha_01
    holes = _material(13, blend=BlendMode.ALPHA_TEST)        # wc/jun_dec_bullet_holes01
    assert converter._world_counterpart("wc_l_sm_t0c0n0s0", decal=converter._is_source_decal(sign)) == \
        ("wpc_lit_sm_t0c0n0s0_weef63f3", True)
    assert converter._world_counterpart("wc_l_sm_t0c0n0s0", decal=converter._is_source_decal(holes)) == \
        ("wpc_lit_sm_t0c0n0s0_1w68692e", True)


def test_source_decals_are_recognised_by_region_or_sort_key():
    assert not MaterialConverter._is_source_decal(_material(4))
    assert MaterialConverter._is_source_decal(_material(12))
    assert MaterialConverter._is_source_decal(_material(43, region="decal"))


def test_sort_keys_follow_stock_use_of_the_technique_set():
    key = MaterialConverter._sort_key_for
    assert key(PROFILES["wpc_lit_sm_r0c0n0s0_1zzj1138"], _material(4), "litOpaque") == 4
    # Black Ops' alpha-tested 4 is Black Ops II's 9.
    assert key(PROFILES["wpc_lit_sm_t0c0n0s0_weef63f3"], _material(4, blend=BlendMode.ALPHA_TEST), "litOpaque") == 9
    # Keys stock uses with the set are kept; 43 is not one of them and becomes the set's 40.
    blend = PROFILES["wpc_lit_sm_b0c0n0_19f3588f"]
    assert key(blend, _material(12, blend=BlendMode.BLEND), "litTrans") == 12
    assert key(blend, _material(31, region="decal", blend=BlendMode.BLEND), "litTrans") == 31
    assert key(blend, _material(43, region="decal", blend=BlendMode.BLEND), "litTrans") == 40
    # Not 44, which no stock world material has.
    assert key(PROFILES["wpc_unlitdecalblend_multiply_35079164"], _material(12, blend=BlendMode.MULTIPLY),
               "emissiveTrans") == 12
    # Nothing learned: the source's own key.
    assert key(PROFILES["wpc_unlitdecalblend_add_j26wq580"], _material(12, blend=BlendMode.ADD), "emissiveTrans") == 12
    assert key(None, _material(0, blend=BlendMode.OPAQUE), "litOpaque") == 4


def test_a_key_that_does_not_suit_the_region_is_not_carried():
    # wc/decal_yellow_strip: source key 12, but its set is litOpaque on 5 stock materials (key 9)
    # and litTrans on one (12). In the opaque range it takes 9, the key stock uses there.
    strip_set = _profile("wpc_lit_sm_t0c0_2w3887e6", 6, {"litOpaque": 5, "litTrans": 1}, {9: 5, 12: 1}, decal=1)
    strip = _material(12, blend=BlendMode.ALPHA_TEST)
    region = MaterialConverter._camera_region_for("wpc_lit_sm_t0c0_2w3887e6", strip_set, strip)
    assert region == "litOpaque"
    assert MaterialConverter._sort_key_for(strip_set, strip, region) == 9
    # Nothing learned and an opaque region: alpha-tested surfaces take stock's 9, others 4.
    assert MaterialConverter._sort_key_for(None, strip, "litOpaque") == 9
    assert MaterialConverter._sort_key_for(None, _material(24), "emissiveOpaque") == 4


def test_camera_regions_come_from_the_technique_set_or_how_stock_sets_fall():
    region = MaterialConverter._camera_region_for
    assert region("wpc_lit_sm_t0c0n0s0_weef63f3", PROFILES["wpc_lit_sm_t0c0n0s0_weef63f3"],
                  _material(4, blend=BlendMode.ALPHA_TEST)) == "litOpaque"
    # wc/a51_dec_glass_broken: no stock material uses this set; it is not opaque.
    assert region("wpc_unlitdecalblend_add_j26wq580", PROFILES["wpc_unlitdecalblend_add_j26wq580"],
                  _material(12, blend=BlendMode.ADD)) == "emissiveTrans"
    assert region("wpc_unlit_replace_x", None, _material(4)) == "emissiveOpaque"
    assert region("wpc_lit_sm_b0c0_x", None, _material(12, blend=BlendMode.BLEND)) == "litTrans"
    assert region("wpc_lit_sm_r0c0_x", None, _material(4)) == "litOpaque"
