"""
A material drawn on a model must not get a shader that reads vertex data models lack.

Regression for mp_nuked and mp_area51 (2026-09-15). Both maps aborted at load:

    COM_ERROR (0): Vertex type 1 doesn't have the information used by shader
    pimp_shader_lprobe_55ebacd1.hlsl in material mc/mtl_p_us_street_light_bulb_off

The Black Ops material was a plain model material (`mc_l_sm_r0c0n0`), and the matcher
gave it `mlv_lit_sm_r0c0n0_3qf192ew`. Measured over 815 stock technique sets, 66 of 74
`mlv_` sets route vertex source 5 (baked vertex lighting that only vertex-lit stock static
models carry) while none of 207 `mc_` sets does. `wpc_` is the world's own family.
"""

from __future__ import annotations

from types import SimpleNamespace

from codport.bo2.db import Bo2Database, TechsetProfile
from codport.bo2.techsets import TechsetMatcher
from codport.codir.asset import CodirPackage
from codport.codir.material import BlendMode, CodirMaterial, Semantic, TextureBinding
from codport.convert.materials import MaterialConverter
from codport.core.errors import FindingLog, Severity
from codport.validate.validators import MaterialBinaryValidator

VERTEX_LIT = "mlv_lit_sm_r0c0n0_3qf192ew"
MODEL = "mc_lit_sm_r0c0n0_2z223015"
WORLD = "wpc_lit_sm_r0c0n0s0_1zzj1138"


def _profile(name: str, usage: int) -> TechsetProfile:
    profile = TechsetProfile(name=name, usage=usage)
    profile.semantics.update({"color": usage, "normal": usage})
    profile.blends["opaque"] = usage
    profile.surfaces["model"] = usage
    return profile


def _database() -> Bo2Database:
    db = Bo2Database(degraded=False)
    # Lopsided on purpose: the vertex-lit and world shaders are the more popular fits, so
    # a test landing on the model shader got there because the geometry required it.
    db.techsets = {p.name: p for p in (_profile(VERTEX_LIT, 500), _profile(WORLD, 400), _profile(MODEL, 20))}
    return db


def _material(name: str, source_techset: str = "mc_l_sm_r0c0n0") -> CodirMaterial:
    material = CodirMaterial(name=name, source_techset=source_techset)
    material.textures = [
        TextureBinding(semantic=Semantic.COLOR, image="c"),
        TextureBinding(semantic=Semantic.NORMAL, image="n"),
    ]
    material.state.blend = BlendMode.OPAQUE
    return material


def _context(package: CodirPackage, world_materials: tuple[str, ...] = ()):
    package.world.extras["world_materials"] = list(world_materials)
    return SimpleNamespace(package=package, config=SimpleNamespace(material_mappings={}), bo2db=None, scratch={})


def _package(*names: str) -> CodirPackage:
    package = CodirPackage()
    for name in names:
        package.materials[name] = _material(name)
    return package


def test_a_model_material_gets_a_model_shader_however_well_the_others_score():
    converter = MaterialConverter(TechsetMatcher(_database()))
    package = _package("mc/mtl_p_us_street_light_bulb_off")
    techset, _, _ = converter._choose_techset(
        package.materials["mc/mtl_p_us_street_light_bulb_off"], _context(package), FindingLog()
    )
    assert techset == MODEL


def test_a_layered_world_blend_is_not_the_fallback_either():
    # The second regression: with `mlv_` ruled out, mp_area51's data recorder landed on
    # the unprefixed world blend `lit_sm_r0c0n0_b1c1n1v1` (routes sources 5, 6 and 8).
    db = _database()
    db.techsets["lit_sm_r0c0n0_b1c1n1v1"] = _profile("lit_sm_r0c0n0_b1c1n1v1", 900)
    converter = MaterialConverter(TechsetMatcher(db))
    package = _package("mc/mtl_data_recorder01_spin")
    techset, _, _ = converter._choose_techset(
        package.materials["mc/mtl_data_recorder01_spin"], _context(package), FindingLog()
    )
    assert techset == MODEL


def test_a_stock_name_match_onto_a_vertex_lit_shader_is_refused():
    db = _database()
    db.stock_materials = {"mc/mtl_flag_american": VERTEX_LIT}
    converter = MaterialConverter(TechsetMatcher(db))
    package = _package("mc/mtl_flag_american")
    findings = FindingLog()
    techset, _, _ = converter._choose_techset(package.materials["mc/mtl_flag_american"], _context(package), findings)
    assert techset == MODEL
    assert "MAT_STOCK_MATCH" not in [f.code for f in findings]


def test_the_validator_stops_a_model_material_on_a_vertex_lit_shader_before_the_game_does():
    package = _package("mc/bulb", "wc/ground")
    converter = SimpleNamespace(converted={
        "mc/bulb": SimpleNamespace(techset=VERTEX_LIT, payload={}),
        "wc/ground": SimpleNamespace(techset=WORLD, payload={}),
    })
    findings = FindingLog()
    MaterialBinaryValidator._check_draw_families(_context(package, ("wc/ground",)), converter, findings)
    wrong = [f for f in findings if f.code == "MAT_WRONG_DRAW_FAMILY"]
    assert [f.source_asset for f in wrong] == ["mc/bulb"]
    assert wrong[0].severity is Severity.FATAL


def test_the_converter_and_the_validator_agree_on_model_materials():
    converter = MaterialConverter(TechsetMatcher(_database()))
    package = _package("mc/a", "mc/b")
    context = _context(package)
    chosen = {n: SimpleNamespace(techset=converter._choose_techset(m, context, FindingLog())[0], payload={})
              for n, m in package.materials.items()}
    findings = FindingLog()
    MaterialBinaryValidator._check_draw_families(context, SimpleNamespace(converted=chosen), findings)
    assert not [f for f in findings if f.code == "MAT_WRONG_DRAW_FAMILY"]
