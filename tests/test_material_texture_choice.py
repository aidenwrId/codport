"""
The right image lands in each shader slot.

Two regressions, both from zombie_coast (reported 2026-09-16, "texture issues"):

* **Green rock and ice.** 19 two-layer `mc_sw4_3d_dual_auto_blend` materials (iceberg, ice rocks
  and chunks, containers, lifeboat) bind nine images with no slot names. The reader labelled
  seven of them colour, and the first -- the snow overlay's gloss map `snow_cliff_4_g` -- took
  the colour slot. The iceberg's own colour map `p_zom_iceberg_c` was sixth in line.
* **Flat glass.** Black Ops II's `mc_sw4_3d_unlit_1layer` has one slot, `Layer1Map`, whose
  semantic is `colorMap`. Matching by slot name found no source texture and filled it with
  `$white`, though the source material had a perfectly good colour map.
"""

from __future__ import annotations

from codport.bo2.db import TechsetProfile
from codport.codir.material import CodirMaterial, Semantic, TextureBinding
from codport.convert.materials import MaterialConverter


def _iceberg() -> CodirMaterial:
    """zombie_coast's measured binding order and labels for mc/mtl_p_zom_iceberg."""
    order = [
        (Semantic.NORMAL, "p_zom_iceberg_n"),
        (Semantic.COLOR, "snow_cliff_4_g"),
        (Semantic.NORMAL, "snow_cliff_4_n"),
        (Semantic.COLOR, "snow_cliff_4_alpha_c"),
        (Semantic.COLOR, "p_zom_iceberg_s"),
        (Semantic.COLOR, "p_zom_iceberg_c"),
        (Semantic.COLOR, "sw4"),
        (Semantic.COLOR, "snow_cliff_4_q"),
        (Semantic.COLOR, "p_zom_iceberg_g"),
    ]
    material = CodirMaterial(name="mc/mtl_p_zom_iceberg")
    material.textures = [TextureBinding(semantic=s, image=i) for s, i in order]
    return material


def _first_per_semantic(bindings):
    seen = {}
    for b in bindings:
        seen.setdefault(b.semantic, b.image)
    return seen


def test_a_gloss_map_labelled_colour_does_not_beat_the_real_colour_map():
    chosen = _first_per_semantic(MaterialConverter._bindings_best_first(_iceberg()))

    assert chosen[Semantic.COLOR] == "p_zom_iceberg_c"
    assert chosen[Semantic.NORMAL] == "p_zom_iceberg_n", "the material's own layer wins over the overlay"


def test_a_material_the_reader_got_right_is_unchanged():
    material = CodirMaterial(name="wc/dsc_wall_concrete_snow")
    material.textures = [
        TextureBinding(semantic=Semantic.COLOR, image="dsc_wall_concrete_snow_c"),
        TextureBinding(semantic=Semantic.NORMAL, image="dsc_wall_concrete_snow_n"),
    ]
    assert MaterialConverter._bindings_best_first(material) == material.textures


def test_a_colour_labelled_gloss_map_still_binds_when_it_is_the_only_candidate():
    """Reordering must never strip a material of the only colour image it has."""
    material = CodirMaterial(name="mc/mtl_odd")
    material.textures = [TextureBinding(semantic=Semantic.COLOR, image="odd_g")]
    chosen = _first_per_semantic(MaterialConverter._bindings_best_first(material))
    assert chosen[Semantic.COLOR] == "odd_g"


def test_a_slot_with_another_name_takes_the_texture_with_its_semantic():
    profile = TechsetProfile(name="mc_sw4_3d_unlit_1layer_fwwwfwz7")
    profile.texture_slots[("Layer1Map",)] = 1
    profile.slot_semantics["Layer1Map"] = "colorMap"

    supplied = [{
        "name": "colorMap", "semantic": "colorMap", "image": "glass_v2_orange_on_c",
        "isMatureContent": False, "samplerState": {},
    }]
    out = MaterialConverter(matcher=None)._conform_to_slots(supplied, profile, material=None)

    assert [t["name"] for t in out] == ["Layer1Map"]
    assert out[0]["image"] == "glass_v2_orange_on_c", "the glass must not be drawn as $white"
    assert out[0]["semantic"] == "colorMap"


def test_a_slot_no_source_texture_can_fill_still_gets_the_engine_builtin():
    profile = TechsetProfile(name="t")
    profile.texture_slots[("colorMap", "normalMap")] = 3
    profile.slot_semantics["normalMap"] = "normalMap"

    supplied = [{"name": "colorMap", "semantic": "colorMap", "image": "tex", "samplerState": {}}]
    out = MaterialConverter(matcher=None)._conform_to_slots(supplied, profile, material=None)

    assert out[1]["image"] == "$identitynormalmap", "a colour map must never stand in for a normal map"


def _vcs_profile():
    """Black Ops II's mc_sw4_3d_vcs, the shader the cage lights landed on: five colour-typed slots."""
    profile = TechsetProfile(name="mc_sw4_3d_vcs_3764z530")
    slots = ("Vignette", "LineMap", "C002_File", "MaskMap", "LookupMap")
    profile.texture_slots[slots] = 1
    profile.slot_semantics.update({
        "Vignette": "colorMap", "LineMap": "colorMap", "C002_File": "color1Map",
        "MaskMap": "colorMap", "LookupMap": "colorMap",
    })
    return profile


def test_masks_and_lookups_typed_as_colour_keep_their_neutral_filler():
    """Putting a lamp's colour map into its Vignette, LineMap, MaskMap and LookupMap was measured wrong."""
    supplied = [{"name": "colorMap", "semantic": "colorMap", "image": "cagelight_on_c", "samplerState": {}}]
    out = MaterialConverter(matcher=None)._conform_to_slots(supplied, _vcs_profile(), material=None)
    assert all(t["image"] == "$white" for t in out), [(t["name"], t["image"]) for t in out]


def test_a_character_shader_gets_its_diffuse_normal_and_specular():
    """zombie_coast's zombie heads and bodies were drawn with $white in all three."""
    profile = TechsetProfile(name="mc_sw4_3d_char_skin_j92387z3")
    profile.texture_slots[("SpecularAndGloss", "Normal_Map", "Diffuse_Map")] = 1
    profile.slot_semantics.update({
        "SpecularAndGloss": "specularMap", "Normal_Map": "normalMap", "Diffuse_Map": "colorMap",
    })
    supplied = [
        {"name": "colorMap", "semantic": "colorMap", "image": "c_zom_zombie_heads_c", "samplerState": {}},
        {"name": "normalMap", "semantic": "normalMap", "image": "c_zom_zombie_heads_n", "samplerState": {}},
        {"name": "specularMap", "semantic": "specularMap", "image": "c_zom_zombie_heads_s", "samplerState": {}},
    ]
    out = MaterialConverter(matcher=None)._conform_to_slots(supplied, profile, material=None)
    assert {t["name"]: t["image"] for t in out} == {
        "SpecularAndGloss": "c_zom_zombie_heads_s",
        "Normal_Map": "c_zom_zombie_heads_n",
        "Diffuse_Map": "c_zom_zombie_heads_c",
    }


def test_of_two_colour_typed_slots_only_the_diffuse_takes_the_colour_map():
    profile = TechsetProfile(name="mc_sw4_3d_char_eye_cornea_2eww29wu")
    profile.texture_slots[("Mask", "Surface_Normal_Map", "radiantDiffuseMap")] = 1
    profile.slot_semantics.update({
        "Mask": "colorMap", "Surface_Normal_Map": "normalMap", "radiantDiffuseMap": "colorMap",
    })
    supplied = [{"name": "colorMap", "semantic": "colorMap", "image": "hair_c", "samplerState": {}}]
    out = {t["name"]: t["image"] for t in
           MaterialConverter(matcher=None)._conform_to_slots(supplied, profile, material=None)}
    assert out["radiantDiffuseMap"] == "hair_c"
    assert out["Mask"] == "$white"


def test_a_slot_the_source_names_beats_an_unnamed_guess():
    # zombie_coast v105: the Porter's X2 (mc/mtl_ray_gun_p) binds its packed reveal/occlusion map in
    # an unnamed slot the reader labels colour, ahead of the named colorMap; it drew as the colour.
    material = CodirMaterial(name="mc/mtl_ray_gun_p")
    material.textures = [
        TextureBinding(semantic=Semantic.SPECULAR, image="~~-gray_gun_s-rgb&~-rray_gun_~0d7425f4",
                       slot_name="specularMap"),
        TextureBinding(semantic=Semantic.NORMAL, image="ray_gun_n", slot_name="normalMap"),
        TextureBinding(semantic=Semantic.COLOR, image="~ray_gun_sr-rgb&ray_gun_ao-l"),
        TextureBinding(semantic=Semantic.COLOR, image="~-gray_gun", slot_name="colorMap"),
    ]
    first = _first_per_semantic(MaterialConverter._bindings_best_first(material))
    assert first[Semantic.COLOR] == "~-gray_gun"


def test_the_editor_preview_slot_never_takes_a_real_colour_slots_texture():
    # v108: the AUG's crosshair on mc_sw4_3d_viewmodel_unlit put its image in radiantDiffuseMap and
    # left Color_Map $white -- a white disc in the scope.
    profile = TechsetProfile(name="mc_sw4_3d_viewmodel_unlit_8216051u")
    profile.texture_slots[("Color_Map", "radiantDiffuseMap")] = 1
    profile.slot_semantics.update({"Color_Map": "colorMap", "radiantDiffuseMap": "colorMap"})
    supplied = [{"name": "colorMap", "semantic": "colorMap", "image": "t5_weapon_aug_crosshair_c", "samplerState": {}}]
    out = {t["name"]: t["image"] for t in
           MaterialConverter(matcher=None)._conform_to_slots(supplied, profile, material=None)}
    assert out["Color_Map"] == "t5_weapon_aug_crosshair_c"
    assert out["radiantDiffuseMap"] == "$white"
