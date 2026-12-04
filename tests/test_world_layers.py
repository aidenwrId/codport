"""
Black Ops' layered world surfaces are drawn as their base plus a blended copy per layer
(codport/convert/world_layers.py), and world vertex colours are carried in Black Ops II's order.

zombie_coast v62 (2026-09-26, "the blending of some textures looks off on the ground"): 326 of
its 455 world materials are layered (15% of the world's triangles), and every one was reduced
to its base layer, so the snow, ice and dirt blended over rock and floors never drew; and no world
vertex colour reached the game at all (OpenAssetTools' glTF attributes did not list COLOR_0).
"""

from __future__ import annotations

import json
import struct

import pytest

from codport.convert.world_geometry import WorldGeometryBuilder
from codport.convert.world_layers import (
    generated_material,
    layer_specs,
    layer_stride,
    layered_parts,
    synthesize_layer_materials,
)
from codport.formats.worldpkg import SURFACE, VERTEX, WorldPackage


@pytest.mark.parametrize("techset, stride", [
    # zombie_coast's layer records, measured from consecutive surfaces' vertexLayerData.
    ("l_sm_r0c0n0s0x0_b1c1n1s1", 12),
    ("l_sm_r0c0s0_b1c1n1s1", 8),
    ("l_sm_r0c0n0s0_b1c1n1s1_b2c2n2s2", 24),
    ("l_sm_r0c0s0_b1c1n1s1_b2c2n2s2", 20),
    ("l_sm_r0c0s0_m1c1_b2c2n2s2", 16),
])
def test_the_layer_record_size_follows_the_technique_set(techset, stride):
    assert layer_stride(layer_specs(techset)) == stride


def test_layer_names_and_kinds():
    assert layered_parts("*10n_11n(wc/rock:wc/snow_blend)") == ("10n_11n", ["wc/rock", "wc/snow_blend"])
    assert layered_parts("wc/rock") is None
    assert generated_material("*10n_11n(wc/rock:wc/snow_blend)") == "generated/_10n_11n"
    specs = layer_specs("l_sm_r0c0s0_m1c1_b2c2n2s2")
    assert [(s.index, s.kind, s.has_normal) for s in specs] == [(0, "r", False), (1, "m", False), (2, "b", True)]
    assert layer_specs("wc_l_sm_r0c0n0s0") == []


MATERIALS = ["*1n_2n(wc/rock:wc/snow_blend)", "wc/wall"]


def _vertex(x, y, bgra, uv=(0.0, 0.0)):
    return VERTEX.pack(x, y, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, *bgra, *uv, 0.0, 0.0)


def _package(path, layered_flags=0):
    path.mkdir(parents=True, exist_ok=True)
    # Surface 0: layered, snow weight (green, byte 1) 0 / 128 / 255. Surface 1: a plain wall.
    verts = [_vertex(0, 0, (0, 0, 255, 255)), _vertex(64, 0, (0, 128, 255, 255)), _vertex(0, 64, (0, 255, 255, 255)),
             _vertex(0, 0, (10, 20, 30, 40)), _vertex(64, 0, (10, 20, 30, 40)), _vertex(0, 64, (10, 20, 30, 40))]
    (path / "gfx_verts.bin").write_bytes(b"".join(verts))
    (path / "gfx_indices.bin").write_bytes(struct.pack("<6H", 0, 1, 2, 0, 1, 2))
    surfaces = [SURFACE.pack(0, 0, 3, 1, 0, 0, 0, 0, layered_flags, 0.0, 0, 0, 0, 0, 0, 1, 1, 1),
                SURFACE.pack(1, 3, 3, 1, 3, 0, 0, 0, 0, 0.0, 0, 0, 0, 0, 0, 1, 1, 1)]
    (path / "gfx_surfaces.bin").write_bytes(b"".join(surfaces))
    # The snow layer's own coordinates, FLOAT2 per vertex (no normal maps: 8 bytes).
    (path / "gfx_vld.bin").write_bytes(struct.pack("<6f", 5.0, 6.0, 7.0, 8.0, 9.0, 10.0))
    (path / "gfxworld.json").write_text(json.dumps({
        "codportWorldPackage": 1, "asset": "gfxworld", "sourceGame": "T5", "name": "maps/mp/mp_t.d3dbsp",
        "materials": MATERIALS,
        "vertices": {"count": 6, "file": "gfx_verts.bin", "stride": VERTEX.size},
        "indices": {"count": 6, "file": "gfx_indices.bin", "stride": 2},
        "surfaces": {"count": 2, "file": "gfx_surfaces.bin", "stride": SURFACE.size},
        "vertexLayerData": {"count": 24, "file": "gfx_vld.bin", "stride": 1},
    }))
    return WorldPackage.load(path)


def test_a_layered_surface_draws_its_base_then_each_layer(tmp_path):
    builder = WorldGeometryBuilder(_package(tmp_path / "src"), {"wc/rock", "wc/snow_blend", "wc/wall"},
                                   {"generated/_1n_2n": "l_sm_r0c0s0_b1c1s1"})
    groups = list(builder.iter_groups())
    by_material = {g.material: g for g in groups}
    # The base: untinted (its vertex colour holds the layer weights, which Black Ops' layered
    # shader never multiplies by).
    assert by_material["wc/rock"].colors == [(255, 255, 255, 255)] * 3
    # The layer: after the base, its own UVs from the layer data, its weight (green) as alpha.
    snow = by_material["wc/snow_blend"]
    assert [g.material for g in groups].index("wc/snow_blend") > [g.material for g in groups].index("wc/rock")
    assert sorted(snow.uvs) == [(5.0, 6.0), (7.0, 8.0), (9.0, 10.0)]
    assert sorted(c[3] for c in snow.colors) == [0, 128, 255] and all(c[:3] == (255, 255, 255) for c in snow.colors)
    # A plain surface keeps its colour, B, G, R, A in Black Ops -> R, G, B, A.
    assert by_material["wc/wall"].colors == [(30, 20, 10, 40)] * 3
    assert builder.plan.layered_materials == 1 and builder.plan.layer_groups == 1
    assert builder.plan.collapsed_materials == 0
    assert "wc/snow_blend" in builder.resolved_material_names()


def test_without_the_layer_data_it_collapses_as_before(tmp_path):
    package = _package(tmp_path / "src")
    (tmp_path / "src" / "gfx_vld.bin").unlink()
    builder = WorldGeometryBuilder(WorldPackage.load(tmp_path / "src"), {"wc/rock", "wc/snow_blend", "wc/wall"},
                                   {"generated/_1n_2n": "l_sm_r0c0s0_b1c1s1"})
    assert package is not None
    assert {g.material for g in builder.iter_groups()} == {"wc/rock", "wc/wall"}
    assert builder.plan.collapsed_materials == 1


def _port(path, surfaces, colour, flags=None):
    """A compiled world: `surfaces` is [(material index, triangles)] over MATERIALS_PORT."""
    path.mkdir(parents=True, exist_ok=True)
    flags = flags or [0] * len(surfaces)
    (path / "gfx_verts.bin").write_bytes(_vertex(0, 0, colour) * 3)
    (path / "gfx_indices.bin").write_bytes(struct.pack("<3H", 0, 1, 2))
    (path / "gfx_surfaces.bin").write_bytes(b"".join(
        SURFACE.pack(m, 0, 3, t, 0, 0, 0, 0, f, 0.0, 0, 0, 0, 0, 0, 1, 1, 1) for (m, t), f in zip(surfaces, flags)))
    (path / "gfxworld.json").write_text(json.dumps({
        "codportWorldPackage": 1, "asset": "gfxworld", "sourceGame": "T6", "name": "maps/mp/mp_t.d3dbsp",
        "materials": ["wc/rock", "wc/snow_blend", "wc/wall"],
        "vertices": {"count": 3, "file": "gfx_verts.bin", "stride": VERTEX.size},
        "indices": {"count": 3, "file": "gfx_indices.bin", "stride": 2},
        "surfaces": {"count": len(surfaces), "file": "gfx_surfaces.bin", "stride": SURFACE.size},
    }))
    return WorldPackage.load(path)


def test_the_audit_blocks_a_world_drawn_without_its_layers_or_colour(tmp_path):
    from codport.validate.output_audit import check_world_layers

    source = _package(tmp_path / "src")
    # v62: the layered surface as its base only, every vertex opaque white.
    collapsed = check_world_layers(source, _port(tmp_path / "v62", [(0, 1), (2, 1)], (255, 255, 255, 255)))
    assert not collapsed["ok"] and collapsed["source_layer_triangles"] == 1 and collapsed["port_layer_triangles"] == 0
    kept = check_world_layers(source, _port(tmp_path / "v63", [(0, 1), (1, 1), (2, 1)], (30, 20, 10, 40)))
    assert kept["ok"], kept


def test_the_sun_shadow_audit_counts_each_layer_copy(tmp_path):
    # v64: counted once, the layer copies moved the sun-shadow share 0.943 -> 0.921 and blocked a
    # port that kept every flag.
    from codport.validate.output_audit import check_surface_flags

    source = _package(tmp_path / "src", layered_flags=0x01)
    port = _port(tmp_path / "v64", [(0, 1), (1, 1), (2, 1)], (255, 255, 255, 255), flags=[0x01, 0x01, 0x00])
    report = check_surface_flags(source, port)
    assert report["ok"], report
    assert report["source_sun_shadow_share"] == report["port_sun_shadow_share"] == round(2 / 3, 4)


def test_a_layer_only_found_inside_the_blend_gets_its_own_material(tmp_path):
    materials = tmp_path / "materials"
    (materials / "generated").mkdir(parents=True)
    (materials / "wc").mkdir()
    state = [{"srcBlendRgb": "one", "dstBlendRgb": "invsrcalpha", "alphaTest": "gt0"}]
    (materials / "wc" / "ice_blend.json").write_text(json.dumps({
        "_type": "material", "techniqueSet": "wc_l_sm_b0c0n0s0", "stateBits": state, "stateBitsEntry": [0],
        "textures": [{"name": "colorMap", "image": "ice_c"}]}))
    (materials / "generated" / "_1n_2n.json").write_text(json.dumps({
        "_type": "material", "techniqueSet": "l_sm_r0c0n0s0_b1c1n1s1",
        "textures": [{"name": "colorMap", "image": "rock_c"}, {"name": "colorMap1", "image": "snow_c"},
                     {"name": "normalMap1", "image": "snow_n"}, {"name": "specularMap1", "image": "snow_s"}],
        "constants": [{"name": "colorTint1", "literal": [1, 1, 1, 1]}, {"name": "colorTint", "literal": [1, 1, 1, 1]}]}))
    written = synthesize_layer_materials(materials, ["*1n_2n(wc/rock:wc/snow_disturbed_blend)", "*3(wc/a:wc/ice_blend)"])
    assert written == ["wc/snow_disturbed_blend"]
    made = json.loads((materials / "wc" / "snow_disturbed_blend.json").read_text())
    assert made["techniqueSet"] == "wc_l_sm_b0c0n0s0" and made["stateBits"] == state
    assert {t["name"]: t["image"] for t in made["textures"]} == {"colorMap": "snow_c", "normalMap": "snow_n",
                                                                "specularMap": "snow_s"}
    assert [c["name"] for c in made["constants"]] == ["colorTint"]
