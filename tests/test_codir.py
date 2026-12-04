"""Tests for the CODIR layer: parsing, classification and round-tripping."""

from __future__ import annotations

import pytest

from codport.codir.entity import EntityRole, classify_entity, parse_mapents
from codport.codir.image import CodirImage, ColorSpace, PixelFormat
from codport.codir.material import (
    BlendMode,
    CodirMaterial,
    RenderState,
    Semantic,
    SurfaceClass,
    TextureBinding,
    classify_blend,
    classify_surface,
    normalise_semantic,
)
from codport.codir.model import MAX_VERTS_PER_LOD, CodirModel, Lod, SurfaceInfo
from codport.codir.world import lighting_from_worldspawn

# ---------------------------------------------------------------------------
# entities
# ---------------------------------------------------------------------------

MAPENTS = """
{
"sundirection" "-146.5 311.8 0"
"suncolor" "0.59 0.79 1"
"sunlight" "3.25"
"ambient" "0.20"
"_color" "0.2 0.45 1"
"skyboxmodel" "skybox_test"
"classname" "worldspawn"
}
{
"model" "*1"
"origin" "-1487 -1089 -499"
"classname" "trigger_hurt"
"dmg" "1000"
}
{
"origin" "10 20 30"
"angles" "0 90 0"
"model" "prop_crate"
"targetname" "crate_01"
"classname" "script_model"
}
"""


def test_parse_mapents_reads_every_block():
    entities = parse_mapents(MAPENTS)
    assert len(entities) == 3
    assert entities[0].classname == "worldspawn"
    assert entities[1].classname == "trigger_hurt"


def test_brush_models_are_distinguished_from_xmodels():
    entities = parse_mapents(MAPENTS)
    brush, prop = entities[1], entities[2]

    assert brush.is_brush_model
    assert brush.brush_index == 1
    assert not prop.is_brush_model
    # A brush model must never be reported as an xmodel dependency.
    assert prop.model in {e.model for e in entities if not e.is_brush_model}


def test_transform_is_parsed():
    prop = parse_mapents(MAPENTS)[2]
    assert prop.transform.origin.to_list() == [10.0, 20.0, 30.0]
    assert prop.transform.angles.to_list() == [0.0, 90.0, 0.0]


@pytest.mark.parametrize(
    "classname,expected",
    [
        ("worldspawn", EntityRole.WORLDSPAWN),
        ("info_player_start", EntityRole.PLAYER_SPAWN),
        ("trigger_use", EntityRole.TRIGGER_USE),
        ("script_brushmodel", EntityRole.BRUSH_MODEL),
        ("node_pathnode", EntityRole.PATH_NODE),
        ("light", EntityRole.LIGHT),
        ("actor_zombie_ger_zombie", EntityRole.ENEMY_SPAWNER),
        ("trigger_something_unheard_of", EntityRole.TRIGGER_TOUCH),
        ("totally_unknown_thing", EntityRole.UNKNOWN),
    ],
)
def test_entity_classification(classname, expected):
    assert classify_entity(classname) is expected


def test_worldspawn_lighting_is_read_exactly():
    """These keys are identical across COD engines, so they port losslessly."""
    worldspawn = parse_mapents(MAPENTS)[0]
    lighting = lighting_from_worldspawn(worldspawn.keys)

    assert lighting.sun.intensity == pytest.approx(3.25)
    assert lighting.sun.direction.to_list() == [-146.5, 311.8, 0.0]
    assert lighting.sun.color.to_list() == pytest.approx([0.59, 0.79, 1.0])
    assert lighting.ambient_scale == pytest.approx(0.20)
    assert lighting.sky_model == "skybox_test"


# ---------------------------------------------------------------------------
# materials
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("colorMap", Semantic.COLOR),
        ("normalMap", Semantic.NORMAL),
        ("specularMap", Semantic.SPECULAR),
        ("colorMap1", Semantic.COLOR),
        ("Detail_Map", Semantic.DETAIL),
        ("Normal_Map", Semantic.NORMAL),
        ("", Semantic.UNKNOWN),
        (None, Semantic.UNKNOWN),
    ],
)
def test_semantic_normalisation(raw, expected):
    assert normalise_semantic(raw) is expected


@pytest.mark.parametrize(
    "src,dst,op,alpha,expected",
    [
        ("one", "zero", "disabled", "disabled", BlendMode.OPAQUE),
        ("one", "zero", "disabled", "gt0", BlendMode.ALPHA_TEST),
        ("src_alpha", "one_minus_src_alpha", "add", "disabled", BlendMode.BLEND),
        ("one", "one", "add", "disabled", BlendMode.ADD),
        ("dst_color", "zero", "add", "disabled", BlendMode.MULTIPLY),
        # OpenAssetTools' own spelling, what every dumped material carries.
        ("srcalpha", "invsrcalpha", "add", "disabled", BlendMode.BLEND),
        ("srcalpha", "one", "add", "disabled", BlendMode.ADD),
        ("destcolor", "zero", "add", "disabled", BlendMode.MULTIPLY),
        ("one", "invsrccolor", "add", "disabled", BlendMode.SCREEN),
        # zombie_coast's snow/ice blend layers and Black Ops II's own shattered glass: blending
        # with an alpha test is a blend (v50 read it as alpha-tested and drew it opaque).
        ("srcalpha", "invsrcalpha", "add", "gt0", BlendMode.BLEND),
        ("one", "invsrcalpha", "add", "gt0", BlendMode.BLEND),
    ],
)
def test_blend_classification(src, dst, op, alpha, expected):
    assert classify_blend(src, dst, op, alpha) is expected


def test_polygon_offset_means_decal():
    state = RenderState(polygon_offset="offset2")
    assert state.is_decal
    assert classify_surface("some_wall", "mc_lit", state) is SurfaceClass.DECAL


def test_linear_semantics_are_not_srgb():
    """The check that stops normal maps being ruined by a colour pipeline."""
    for semantic in (Semantic.NORMAL, Semantic.SPECULAR, Semantic.GLOSS):
        assert semantic.is_linear
    assert not Semantic.COLOR.is_linear

    image = CodirImage(name="rock_n", semantic=Semantic.NORMAL)
    assert image.color_space is ColorSpace.LINEAR


def test_signature_excludes_unknown_but_remembers_texture_count():
    material = CodirMaterial(name="m")
    material.textures = [TextureBinding(semantic=Semantic.UNKNOWN, image="mystery")]

    signature = material.signature()
    assert not signature.semantics
    assert signature.texture_count == 1
    # One unclassifiable texture means we do not know what this material does.
    assert not signature.semantics_known


def test_signature_with_no_textures_is_known():
    assert CodirMaterial(name="m").signature().semantics_known


def test_material_round_trips_through_json():
    material = CodirMaterial(name="mc/wall", source_techset="mc_l_sm_r0c0n0s0")
    material.textures = [
        TextureBinding(semantic=Semantic.COLOR, image="wall_c"),
        TextureBinding(semantic=Semantic.NORMAL, image="wall_n"),
    ]
    material.state = RenderState(blend=BlendMode.ALPHA_TEST, two_sided=True)

    restored = CodirMaterial.from_dict(material.to_dict())
    assert restored.name == "mc/wall"
    assert restored.source_techset == material.source_techset
    assert restored.signature() == material.signature()


# ---------------------------------------------------------------------------
# models
# ---------------------------------------------------------------------------


def _model(vertex_count: int, face_count: int = 1000) -> CodirModel:
    model = CodirModel(name="test_model")
    model.lods.append(
        Lod(
            level=0,
            mesh_path="x.glb",
            surfaces=[
                SurfaceInfo(
                    index=0, material="mc/m", vertex_count=vertex_count,
                    face_count=face_count,
                )
            ],
        )
    )
    return model


def test_vertex_limit_is_detected():
    over = _model(MAX_VERTS_PER_LOD + 1)
    assert any("vertices" in p for p in over.problems())

    fits = _model(MAX_VERTS_PER_LOD)
    assert not any("vertices" in p for p in fits.problems())


def test_face_limit_is_detected():
    model = _model(100, face_count=70000)
    assert any("faces" in p for p in model.problems())


def test_missing_material_is_a_problem():
    model = _model(100)
    model.lods[0].surfaces[0].material = ""
    assert any("material" in p for p in model.problems())


def test_model_round_trips():
    model = _model(500)
    restored = CodirModel.from_dict(model.to_dict())
    assert restored.vertex_count == 500
    assert restored.materials() == ["mc/m"]


# ---------------------------------------------------------------------------
# images
# ---------------------------------------------------------------------------


def test_normal_map_as_dxt1_is_flagged():
    image = CodirImage(
        name="n", width=512, height=512, format=PixelFormat.DXT1,
        semantic=Semantic.NORMAL, mip_levels=4,
    )
    assert any("DXT1" in p for p in image.problems())


def test_non_power_of_two_is_flagged():
    image = CodirImage(name="x", width=300, height=200, format=PixelFormat.DXT5)
    assert any("power-of-two" in p for p in image.problems())


def test_target_format_prefers_dxt5_for_normals():
    image = CodirImage(name="n", format=PixelFormat.UNKNOWN, semantic=Semantic.NORMAL)
    assert image.target_format() is PixelFormat.DXT5


def test_saturating_additive_is_additive():
    # Black Ops' effect_*_add glows are invdestcolor/one; read as a blend they drew as squares (v108).
    from codport.codir.material import BlendMode, classify_blend

    assert classify_blend("invdestcolor", "one", "add", "disabled") is BlendMode.ADD
