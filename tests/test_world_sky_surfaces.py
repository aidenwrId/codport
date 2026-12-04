"""
The source's sky surfaces are not world geometry in Black Ops II.

Regression for mp_area51 v23 (2026-09-15): `wc/sky_night`, the map's six sky surfaces, was emitted
as an ordinary opaque world surface. No stock Black Ops II world carries a sky surface (0 of 4
surveyed) -- the sky is the skybox model. (The ground and outer walls missing in v23 were inverted
winding, not the sky; see test_world_winding.py.)

Regression for v24: the first fix read GfxWorld `sky.startSurfs` as surface indexes. They are not
(mp_area51's 893-898 are hangar metal walls in the dumped surface array; the sky is 5452-5457), so
it removed 141 wall surfaces and kept the sky. Sky surfaces are found by technique set instead.
"""

from __future__ import annotations

import json
import struct

from codport.convert.world_geometry import WorldGeometryBuilder, is_world_sky_techset, report_world_geometry
from codport.core.errors import FindingLog
from codport.formats.worldpkg import SURFACE, VERTEX, WorldPackage

TECHSETS = {"wc/ground": "wc_l_sm_r0c0n0s0", "wc/sky_night": "wc_sky"}
KNOWN = {"wc/ground", "wc/sky_night"}


def _vertex(x, y, z):
    return VERTEX.pack(x, y, z, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 255, 255, 255, 255, 0.0, 0.0, 0.0, 0.0)


def _surface(material, first_vertex):
    return SURFACE.pack(material, first_vertex, 3, 1, first_vertex, 0, 0, 0, 0, 0.0, 0, 0,
                        0.0, 0.0, 0.0, 1.0, 1.0, 1.0)


def _package(tmp_path, sky_starts):
    verts = [_vertex(0, 0, 0), _vertex(64, 0, 0), _vertex(0, 64, 0),          # ground
             _vertex(0, 0, 900), _vertex(9000, 0, 900), _vertex(0, 9000, 900),  # sky
             _vertex(0, 0, 901), _vertex(9000, 0, 901), _vertex(0, 9000, 901)]  # sky, second face
    (tmp_path / "gfx_verts.bin").write_bytes(b"".join(verts))
    (tmp_path / "gfx_indices.bin").write_bytes(struct.pack("<9H", 0, 1, 2, 0, 1, 2, 0, 1, 2))
    (tmp_path / "gfx_surfaces.bin").write_bytes(_surface(0, 0) + _surface(1, 3) + _surface(1, 6))
    (tmp_path / "gfxworld.json").write_text(json.dumps({
        "codportWorldPackage": 1, "asset": "gfxworld", "sourceGame": "T5", "name": "maps/mp/mp_t.d3dbsp",
        "materials": ["wc/ground", "wc/sky_night"],
        "sky": {"boxModel": "skybox_mp_t", "startSurfs": sky_starts},
        "vertices": {"count": 9, "file": "gfx_verts.bin", "stride": VERTEX.size},
        "indices": {"count": 9, "file": "gfx_indices.bin", "stride": 2},
        "surfaces": {"count": 3, "file": "gfx_surfaces.bin", "stride": SURFACE.size},
    }))
    return WorldPackage.load(tmp_path)


def test_sky_surfaces_are_left_to_the_skybox_model(tmp_path):
    builder = WorldGeometryBuilder(_package(tmp_path, [893, 894]), KNOWN, TECHSETS)
    groups = list(builder.iter_groups())
    assert [g.material for g in groups] == ["wc/ground"]
    assert builder.plan.sky_surfaces == 2 and builder.plan.sky_triangles == 2
    assert builder.plan.sky_start_surfaces == 2


def test_sky_start_surfaces_are_not_read_as_surface_indexes(tmp_path):
    # v24: startSurfs [0] would have named the ground surface.
    builder = WorldGeometryBuilder(_package(tmp_path, [0]), KNOWN, TECHSETS)
    assert [g.material for g in builder.iter_groups()] == ["wc/ground"]
    assert builder.plan.sky_surfaces == 2


def test_without_source_techsets_nothing_is_removed(tmp_path):
    builder = WorldGeometryBuilder(_package(tmp_path, [1, 2]), KNOWN)
    assert sorted(g.material for g in builder.iter_groups()) == ["wc/ground", "wc/sky_night"]
    assert builder.plan.sky_surfaces == 0


def test_a_sky_count_that_disagrees_with_the_source_is_reported(tmp_path):
    builder = WorldGeometryBuilder(_package(tmp_path, [1, 2]), KNOWN)
    list(builder.iter_groups())
    findings = FindingLog()
    report_world_geometry(builder.plan, findings)
    assert any(f.code == "WORLD_SKY_SURFACES_MISMATCH" for f in findings)


def test_only_world_sky_techsets_count():
    assert is_world_sky_techset("wc_sky")
    assert not is_world_sky_techset("mc_sky_cubemap_hdr")
    assert not is_world_sky_techset("glow_apply_sky_bleed")
    assert not is_world_sky_techset("wc_l_sm_r0c0n0s0")
