"""
Black Ops' plain `2d` materials -- HUD icons, reticles, scope overlays -- draw with Black Ops II's
`trivial_9z33feqw` (codport/convert/materials.py, step 3b of `_choose_techset`).

Black Ops II draws all 10 of its scope overlays, all 10 reticles and 380 of its `hud_` materials
with it. zombie_coast v73 ranked 37 Black Ops `2d` materials whose names Black Ops II does not have
by behaviour, landed on `sw4_2d_anim_icon`, and drew the weapon icons, the Scavenger's indicator and
the Dragunov's scope wrong.
"""

from __future__ import annotations

from types import SimpleNamespace

from codport.bo2.db import Bo2Database, TechsetProfile
from codport.bo2.techsets import TechsetMatcher
from codport.codir.asset import CodirPackage
from codport.codir.material import BlendMode, CodirMaterial, Semantic, TextureBinding
from codport.convert.materials import PLAIN_2D_TECHSET, MaterialConverter
from codport.core.errors import FindingLog

ANIM_ICON = "sw4_2d_anim_icon_803093q5"


def _converter() -> MaterialConverter:
    db = Bo2Database(degraded=False)
    # The anim-icon shader is made the better behavioural fit, so the plain one is only chosen by rule.
    anim = TechsetProfile(name=ANIM_ICON, usage=400)
    anim.semantics.update({"color": 400})
    anim.blends["blend"] = 400
    anim.surfaces["ui"] = 400
    plain = TechsetProfile(name=PLAIN_2D_TECHSET, usage=5)
    plain.semantics.update({"color": 5})
    plain.blends["opaque"] = 5
    plain.surfaces["ui"] = 5
    db.techsets = {p.name: p for p in (anim, plain)}
    return MaterialConverter(TechsetMatcher(db))


def _material(name: str, source_techset: str) -> CodirMaterial:
    m = CodirMaterial(name=name, source_techset=source_techset)
    m.textures = [TextureBinding(semantic=Semantic.COLOR, image="img")]
    m.state.blend = BlendMode.BLEND
    return m


def _context(package: CodirPackage):
    return SimpleNamespace(package=package, config=SimpleNamespace(material_mappings={}), bo2db=None, scratch={})


def test_black_ops_2d_hud_and_scope_materials_draw_with_the_plain_shader():
    converter = _converter()
    package = CodirPackage()
    for name in ("hud_icon_crossbow", "hud_indicator_sniper_explosive", "scope_overlay_dragunov"):
        package.materials[name] = _material(name, "2d")
        techset, _, _ = converter._choose_techset(package.materials[name], _context(package), FindingLog())
        assert techset == PLAIN_2D_TECHSET, name


def test_other_source_shaders_are_still_ranked():
    converter = _converter()
    package = CodirPackage()
    package.materials["hud_meter"] = _material("hud_meter", "2d_meter_fill")
    techset, _, _ = converter._choose_techset(package.materials["hud_meter"], _context(package), FindingLog())
    assert techset == ANIM_ICON
