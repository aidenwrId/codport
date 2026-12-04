"""
World surfaces must be drawn with world shaders.

Black Ops II splits its technique sets by geometry kind -- `wpc_` draws BSP
surfaces, `mc_` draws models -- and Black Ops does not: it names world materials
`wc/` but their technique sets carry over as model shaders. Handing a model
shader to a world surface costs the surface its colour map, and the whole map
renders as flat untextured geometry over the lightmap.

The two families share bodies (`wc_l_sm_r0c0n0s0` and
`wpc_lit_sm_r0c0n0s0_1zzj1138` are the same shading), which is what makes the
mapping exact rather than a guess.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from codport.convert.materials import MaterialConverter

#: A stand-in for the Black Ops II shader list, using real names.
WORLD_TECHSETS = [
    "wpc_lit_sm_r0c0n0s0_1zzj1138",
    "wpc_lit_sm_t0c0n0s0_1w68692e",
    "wpc_lit_sm_b0c0n0s0_1273jj51",
    "wpc_lit_sm_b0c0s0_33e5549e",
    "wpc_lit_sm_b0c0_6j30z67q",
    "wpc_lit_sm_r0c0_73z9fq5w",
    "wpc_unlit_replace_4688792e",
    "wpc_unlitdecalblend_multiply_35079164",
    "wpc_shadowcaster_wj6w5j60",
    # Model shaders, which must never be chosen for a world surface.
    "mc_lit_sm_r0c0n0s0_zqq1fze7",
    "mc_lit_sm_t0c0n0s0_47jq982j",
]


@pytest.fixture
def converter():
    db = SimpleNamespace(techset_names=lambda: list(WORLD_TECHSETS))
    return MaterialConverter(SimpleNamespace(db=db))


class TestBodyExtraction:
    def test_black_ops_spelling_has_no_build_hash(self):
        # `wc_l_sm_r0c0n0s0` -> body `lit_sm_r0c0n0s0`, with `l` expanded.
        assert "lit_sm_r0c0n0s0" in MaterialConverter._techset_bodies("wc_l_sm_r0c0n0s0")

    def test_black_ops_two_spelling_drops_the_build_hash(self):
        bodies = MaterialConverter._techset_bodies("mc_lit_sm_r0c0n0s0_zqq1fze7")
        assert "lit_sm_r0c0n0s0" in bodies

    def test_a_name_with_no_body_yields_nothing(self):
        assert MaterialConverter._techset_bodies("wc") == []

    def test_l_is_only_expanded_at_the_start(self):
        # `unlit_` must not become `unlit_` mangled by the `l_` rule.
        bodies = MaterialConverter._techset_bodies("wc_unlit_replace")
        assert "unlit_replace" in bodies


class TestDropFeature:
    def test_drops_one_letter_digit_pair(self):
        assert MaterialConverter._drop_feature("lit_sm_r0c0n0s0x0") == "lit_sm_r0c0n0s0"

    def test_stops_when_nothing_is_left_to_drop(self):
        assert MaterialConverter._drop_feature("lit_sm_r0") == ""

    def test_refuses_a_group_that_is_not_flags(self):
        assert MaterialConverter._drop_feature("unlit_replace") == ""


class TestWorldCounterpart:
    def test_exact_match_for_the_common_world_shader(self, converter):
        hit, exact = converter._world_counterpart("wc_l_sm_r0c0n0s0")
        assert hit == "wpc_lit_sm_r0c0n0s0_1zzj1138"
        assert exact

    def test_a_t6_spelled_source_also_maps(self, converter):
        hit, exact = converter._world_counterpart("mc_lit_sm_r0c0n0s0_zqq1fze7")
        assert hit == "wpc_lit_sm_r0c0n0s0_1zzj1138"
        assert exact

    def test_an_extra_feature_falls_back_to_the_nearest_shader(self, converter):
        # No wpc_ shader has r0c0n0s0x0, so the same shader without x0 is used.
        hit, exact = converter._world_counterpart("wc_l_sm_r0c0n0s0x0")
        assert hit == "wpc_lit_sm_r0c0n0s0_1zzj1138"
        assert not exact, "a dropped feature is a loss and must not report as exact"

    def test_unlit_and_decal_shaders_map_too(self, converter):
        assert converter._world_counterpart("wc_unlit_replace")[0] == \
            "wpc_unlit_replace_4688792e"
        assert converter._world_counterpart("wc_unlitdecalblend_multiply")[0] == \
            "wpc_unlitdecalblend_multiply_35079164"

    def test_a_shader_with_no_world_equivalent_returns_nothing(self, converter):
        # The sky is drawn by a cubemap shader that has no wpc_ form; leaving it
        # alone is correct, because stock Black Ops II uses mc_skycubemaphdr too.
        assert converter._world_counterpart("wc_sky") == ("", False)

    def test_never_returns_a_model_shader(self, converter):
        for source in ("wc_l_sm_r0c0n0s0", "wc_l_sm_t0c0n0s0", "wc_l_sm_b0c0"):
            hit, _ = converter._world_counterpart(source)
            assert hit.startswith("wpc_"), f"{source} resolved to a non-world shader {hit}"


class TestWorldMaterialDetection:
    def _context(self, world_materials):
        return SimpleNamespace(
            package=SimpleNamespace(
                world=SimpleNamespace(extras={"world_materials": world_materials})
            )
        )

    def test_a_material_the_world_draws_with_is_detected(self):
        ctx = self._context(["wc/a51_concrete_wall_01"])
        mat = SimpleNamespace(name="wc/a51_concrete_wall_01")
        assert MaterialConverter._is_world_material(mat, ctx)

    def test_a_model_material_is_not(self):
        ctx = self._context(["wc/a51_concrete_wall_01"])
        mat = SimpleNamespace(name="mc/mtl_veh_dlc_van")
        assert not MaterialConverter._is_world_material(mat, ctx)

    def test_a_context_with_no_world_is_handled(self):
        ctx = SimpleNamespace(package=None)
        mat = SimpleNamespace(name="wc/anything")
        assert not MaterialConverter._is_world_material(mat, ctx)
