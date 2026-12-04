"""
An effect's material must use the shader family its emitter draws with.

Black Ops II submits a particle cloud through a different vertex declaration
than a sprite, and gives the two their own technique-set families. A cloud's
material must therefore be `particlecloud_`; hand it an `effect_` shader and
the level aborts the first time the effect is precached:

    COM_ERROR (0): Vertex type 17 doesn't have the information used by shader
    pimp_shader_zfeather_66a036cf.hlsl in material
    gfx_fxt_env_dust_mote_pcloud_2_blend

Nothing upstream can catch it. The material is well formed and links without a
warning -- it is only illegal for the geometry pointed at it -- so the fastfile
ships and the map dies at load.

This is the same split as world surfaces (`wpc_`) against models (`mc_`), and
it is measured the same way: across 589 stock Black Ops II effects from
common_mp, common_zm, mp_nuketown_2020 and zm_transit, every one of the 180
`cloud` element bindings uses `particlecloud_`, and none of the other 3,508
bindings ever does.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from codport.bo2.db import Bo2Database, TechsetProfile
from codport.bo2.techsets import TechsetMatcher, techset_family
from codport.codir.asset import CodirPackage
from codport.codir.fx import CodirEffect, ElementType, FxElement
from codport.codir.material import BlendMode, CodirMaterial, Semantic, TextureBinding
from codport.convert.materials import MaterialConverter
from codport.core.errors import FindingLog, Severity
from codport.validate.validators import MaterialBinaryValidator

#: Real Black Ops II names. `effect_143ew169` is the technique set that was
#: chosen for the dust motes and crashed the game; `particlecloud_9337w7f6` is
#: the one Black Ops II's own `gfx_fxt_env_dust_mote_pcloud_blend` uses.
CLOUD_TECHSET = "particlecloud_9337w7f6"
SPRITE_TECHSET = "effect_143ew169"


def _database() -> Bo2Database:
    db = Bo2Database(degraded=False)

    # Deliberately lopsided: the sprite shader is the more popular and the
    # better behavioural fit, so any test that lands on the cloud shader has
    # done so because the draw path required it, not because it scored well.
    sprite = TechsetProfile(name=SPRITE_TECHSET, usage=400)
    sprite.semantics.update({"color": 400})
    sprite.blends["blend"] = 400
    sprite.surfaces["effect"] = 400
    sprite.camera_regions["emissiveFx"] = 400

    cloud = TechsetProfile(name=CLOUD_TECHSET, usage=11)
    cloud.semantics.update({"color": 11})
    cloud.blends["blend"] = 11
    cloud.surfaces["effect"] = 11
    cloud.camera_regions["emissiveFx"] = 11

    db.techsets = {p.name: p for p in (sprite, cloud)}
    return db


def _material(name: str, source_techset: str = "") -> CodirMaterial:
    m = CodirMaterial(name=name, source_techset=source_techset)
    m.textures = [TextureBinding(semantic=Semantic.COLOR, image="img")]
    m.state.blend = BlendMode.BLEND
    return m


def _context(package: CodirPackage, mappings: dict[str, str] | None = None):
    """The slice of ConversionContext that technique-set choice reads."""
    return SimpleNamespace(
        package=package,
        config=SimpleNamespace(material_mappings=mappings or {}),
        bo2db=None,
        scratch={},
    )


def _package(*elements: tuple[str, ElementType, list[str]]) -> CodirPackage:
    """A map whose effects were described in CODIR's emitter model."""
    pkg = CodirPackage()
    for effect_name, element_type, materials in elements:
        effect = pkg.effects.setdefault(effect_name, CodirEffect(name=effect_name))
        effect.elements.append(FxElement(type=element_type, materials=list(materials)))
        for material in materials:
            pkg.materials.setdefault(material, _material(material))
    return pkg


def _dumped_context(*elements: tuple[str, str, list[str]]):
    """
    A map whose effects came off the dumper, which is the real pipeline.

    The OAT plugin does not fold recovered effects into CODIR -- they are
    copied verbatim -- so it leaves `FxPackage`s on the context instead, and it
    writes the engine's own element-kind spelling rather than CODIR's.
    """
    pkg = CodirPackage()
    packages: dict[str, Any] = {}
    for effect_name, dumper_type, materials in elements:
        package = packages.setdefault(
            effect_name, SimpleNamespace(name=effect_name, elements=[])
        )
        package.elements.append(
            SimpleNamespace(type=dumper_type, materials=list(materials))
        )
        for material in materials:
            pkg.materials.setdefault(material, _material(material))

    context = _context(pkg)
    context.scratch["fx_packages"] = packages
    return context


@pytest.fixture
def converter():
    return MaterialConverter(TechsetMatcher(_database()))


class TestFamilyConstrainedMatching:
    def test_a_family_restricts_the_candidate_pool(self):
        matcher = TechsetMatcher(_database())
        signature = _material("m").signature()

        unconstrained = matcher.match(signature)
        constrained = matcher.match(signature, family="particlecloud")

        assert unconstrained.techset == SPRITE_TECHSET, "the sprite shader fits better"
        assert constrained.techset == CLOUD_TECHSET

    def test_excluding_a_family_drops_it(self):
        matcher = TechsetMatcher(_database())
        match = matcher.match(
            _material("m").signature(), exclude_families=frozenset({"effect"})
        )
        assert match.techset == CLOUD_TECHSET

    def test_the_cache_does_not_confuse_two_constraints(self):
        matcher = TechsetMatcher(_database())
        signature = _material("m").signature()

        first = matcher.match(signature, family="particlecloud")
        second = matcher.match(signature)

        assert first.techset == CLOUD_TECHSET
        assert second.techset == SPRITE_TECHSET

    def test_an_impossible_constraint_returns_nothing_rather_than_the_wrong_family(self):
        # Returning the best of a forbidden family would link cleanly and then
        # kill the level, which is strictly worse than refusing to convert.
        matcher = TechsetMatcher(_database())
        match = matcher.match(_material("m").signature(), family="distortion")

        assert match.techset == ""
        assert any("distortion" in reason for reason in match.reasons)


class TestDrawConstraint:
    def test_a_cloud_element_requires_the_cloud_family(self, converter):
        package = _package(("fx_dust", ElementType.CLOUD, ["dust"]))
        family, forbidden = converter._fx_draw_constraint(
            package.materials["dust"], _context(package), FindingLog()
        )
        assert family == "particlecloud"
        assert not forbidden

    def test_a_sprite_element_forbids_the_cloud_family(self, converter):
        package = _package(("fx_smoke", ElementType.BILLBOARD_SPRITE, ["smoke"]))
        family, forbidden = converter._fx_draw_constraint(
            package.materials["smoke"], _context(package), FindingLog()
        )
        assert family == ""
        assert "particlecloud" in forbidden

    def test_a_material_no_effect_draws_is_unconstrained(self, converter):
        package = _package(("fx_smoke", ElementType.BILLBOARD_SPRITE, ["smoke"]))
        package.materials["wall"] = _material("wall")
        family, forbidden = converter._fx_draw_constraint(
            package.materials["wall"], _context(package), FindingLog()
        )
        assert family == ""
        assert not forbidden

    def test_a_material_drawn_two_ways_is_reported_not_silently_picked(self, converter):
        package = _package(
            ("fx_dust", ElementType.CLOUD, ["motes"]),
            ("fx_puff", ElementType.BILLBOARD_SPRITE, ["motes"]),
        )
        findings = FindingLog()
        family, _ = converter._fx_draw_constraint(
            package.materials["motes"], _context(package), findings
        )

        assert family == "particlecloud", "honour the requirement known to be fatal"
        codes = [f.code for f in findings]
        assert "MAT_FX_FAMILY_CONFLICT" in codes


class TestTechsetChoice:
    def test_a_cloud_material_gets_a_cloud_shader(self, converter):
        package = _package(("fx_dust", ElementType.CLOUD, ["dust"]))
        techset, _, _ = converter._choose_techset(
            package.materials["dust"], _context(package), FindingLog()
        )
        assert techset == CLOUD_TECHSET

    def test_a_sprite_material_keeps_the_sprite_shader(self, converter):
        package = _package(("fx_smoke", ElementType.BILLBOARD_SPRITE, ["smoke"]))
        techset, _, _ = converter._choose_techset(
            package.materials["smoke"], _context(package), FindingLog()
        )
        assert techset == SPRITE_TECHSET

    def test_a_stock_name_match_in_the_wrong_family_is_refused(self, converter):
        # The regression. Black Ops II may ship a material of the same name and
        # draw it as a sprite; our emitter is a cloud, and our geometry decides.
        converter.matcher.db.stock_materials = {"dust": SPRITE_TECHSET}
        package = _package(("fx_dust", ElementType.CLOUD, ["dust"]))

        findings = FindingLog()
        techset, _, _ = converter._choose_techset(
            package.materials["dust"], _context(package), findings
        )

        assert techset == CLOUD_TECHSET
        assert "MAT_STOCK_MATCH" not in [f.code for f in findings]

    def test_a_source_techset_that_exists_in_bo2_is_refused_in_the_wrong_family(
        self, converter
    ):
        package = _package(("fx_dust", ElementType.CLOUD, ["dust"]))
        package.materials["dust"] = _material("dust", source_techset=SPRITE_TECHSET)

        techset, _, _ = converter._choose_techset(
            package.materials["dust"], _context(package), FindingLog()
        )
        assert techset == CLOUD_TECHSET

    def test_a_stock_name_match_that_is_not_a_distortion_is_refused_for_a_distortion(self, converter):
        # v173: Black Ops' gfx_fxt_fx_distortion_water is a distortion, Black Ops II's a tinted sprite;
        # taking its set drew the V-R11's distortion colour as a blue cloud.
        converter.matcher.db.stock_materials = {"water": SPRITE_TECHSET}
        package = _package(("fx_muzzle", ElementType.BILLBOARD_SPRITE, ["water"]))
        package.materials["water"] = _material("water", source_techset="distortion_scale_zfeather")

        findings = FindingLog()
        converter._choose_techset(package.materials["water"], _context(package), findings)

        assert "MAT_STOCK_MATCH" not in [f.code for f in findings]

    def test_the_behaviour_ranking_never_gives_a_distortion_another_family(self, converter):
        # v174's audit: no stock material of the name, and the ranking took the water distortion for a
        # tinted sprite ("matches color", "used on water surfaces").
        package = _package(("fx_muzzle", ElementType.BILLBOARD_SPRITE, ["water"]))
        package.materials["water"] = _material("water", source_techset="distortion_scale_zfeather")
        techset, _, _ = converter._choose_techset(package.materials["water"], _context(package), FindingLog())
        assert not techset.startswith("effect_")

    def test_distortion_agreement(self):
        agrees = MaterialConverter._distortion_agrees
        assert agrees(_material("m", "distortion_scale_zfeather"), "distortion_81587199")
        assert not agrees(_material("m", "distortion_scale_zfeather"), "effect_5f6f0490")
        assert not agrees(_material("m", "effect_zfeather"), "distortion_81587199")
        assert agrees(_material("m", "effect_zfeather"), "effect_5f6f0490")
        assert agrees(_material("m"), "distortion_81587199"), "no source set: nothing to disagree with"

    def test_an_explicit_override_still_wins(self, converter):
        # A project override is the user overruling the tool on purpose.
        package = _package(("fx_dust", ElementType.CLOUD, ["dust"]))
        techset, _, _ = converter._choose_techset(
            package.materials["dust"],
            _context(package, {"dust": SPRITE_TECHSET}),
            FindingLog(),
        )
        assert techset == SPRITE_TECHSET


class TestValidator:
    @staticmethod
    def _findings(package: CodirPackage, chosen: dict[str, str]):
        converter = SimpleNamespace(
            converted={
                name: SimpleNamespace(techset=techset, payload={})
                for name, techset in chosen.items()
            }
        )
        findings = FindingLog()
        MaterialBinaryValidator._check_draw_families(
            _context(package), converter, findings
        )
        return [f for f in findings if f.code == "MAT_WRONG_DRAW_FAMILY"]

    def test_a_cloud_drawn_by_a_sprite_shader_is_fatal(self):
        package = _package(("fx_dust", ElementType.CLOUD, ["dust"]))
        found = self._findings(package, {"dust": SPRITE_TECHSET})

        assert len(found) == 1
        assert found[0].severity is Severity.FATAL
        assert "dust" in found[0].summary

    def test_a_sprite_drawn_by_a_cloud_shader_is_fatal(self):
        package = _package(("fx_smoke", ElementType.BILLBOARD_SPRITE, ["smoke"]))
        found = self._findings(package, {"smoke": CLOUD_TECHSET})

        assert len(found) == 1
        assert found[0].severity is Severity.FATAL

    def test_correct_pairings_pass(self):
        package = _package(
            ("fx_dust", ElementType.CLOUD, ["dust"]),
            ("fx_smoke", ElementType.BILLBOARD_SPRITE, ["smoke"]),
        )
        assert not self._findings(
            package, {"dust": CLOUD_TECHSET, "smoke": SPRITE_TECHSET}
        )

    def test_the_converter_and_the_validator_agree(self, converter):
        # Whatever the converter chooses must satisfy the validator, or the
        # two halves of this rule have drifted apart.
        package = _package(
            ("fx_dust", ElementType.CLOUD, ["dust"]),
            ("fx_smoke", ElementType.BILLBOARD_SPRITE, ["smoke"]),
        )
        context = _context(package)
        chosen = {
            name: converter._choose_techset(material, context, FindingLog())[0]
            for name, material in package.materials.items()
        }
        assert not self._findings(package, chosen)


class TestFamilyNames:
    def test_the_family_is_the_leading_token(self):
        assert techset_family("particlecloud_9337w7f6") == "particlecloud"
        assert techset_family("wpc_lit_sm_r0c0n0s0_1zzj1138") == "wpc"
        assert techset_family("") == ""


class TestDumpedEffects:
    """
    The representation the real pipeline actually uses.

    Reading only `package.effects` would leave this check passing on every map
    while enforcing nothing, because the OAT plugin never puts an effect there.
    """

    def test_a_dumped_cloud_constrains_the_material(self, converter):
        context = _dumped_context(("fx_dust", "cloud", ["dust"]))
        techset, _, _ = converter._choose_techset(
            context.package.materials["dust"], context, FindingLog()
        )
        assert techset == CLOUD_TECHSET

    def test_a_dumped_sprite_is_not_given_the_cloud_family(self, converter):
        # The dumper writes `sprite_billboard`; CODIR spells the same kind
        # `billboard_sprite`. Casting instead of translating yields UNKNOWN,
        # which still happens to be safe here -- so assert the translation
        # itself, below, as well as the outcome.
        context = _dumped_context(("fx_smoke", "sprite_billboard", ["smoke"]))
        techset, _, _ = converter._choose_techset(
            context.package.materials["smoke"], context, FindingLog()
        )
        assert techset == SPRITE_TECHSET

    def test_the_validator_sees_dumped_effects_too(self):
        context = _dumped_context(("fx_dust", "cloud", ["dust"]))
        converted = SimpleNamespace(
            converted={"dust": SimpleNamespace(techset=SPRITE_TECHSET, payload={})}
        )
        findings = FindingLog()
        MaterialBinaryValidator._check_draw_families(context, converted, findings)

        assert [f.code for f in findings] == ["MAT_WRONG_DRAW_FAMILY"]

    @pytest.mark.parametrize(
        ("dumped", "expected"),
        [
            ("sprite_billboard", ElementType.BILLBOARD_SPRITE),
            ("sprite_oriented", ElementType.ORIENTED_SPRITE),
            ("sprite_rotated", ElementType.ROTATED_SPRITE),
            ("cloud", ElementType.CLOUD),
            ("line", ElementType.LINE),
            ("tail", ElementType.TAIL),
            ("trail", ElementType.TRAIL),
            ("runner", ElementType.RUNNER),
            ("", ElementType.UNKNOWN),
            ("something_new", ElementType.UNKNOWN),
        ],
    )
    def test_every_dumper_spelling_translates(self, dumped, expected):
        assert ElementType.parse(dumped) is expected

    def test_parsing_is_idempotent(self):
        assert ElementType.parse(ElementType.CLOUD) is ElementType.CLOUD
