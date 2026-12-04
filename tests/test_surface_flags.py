"""
Ported world surfaces keep their source surfaces' no-draw and sun-shadow flags.

Regression for zombie_coast v50 (2026-09-25): the world compiler derived every surface's
flags from its material alone, so Black Ops' 49 `wc/shadowcaster` surfaces (flags 0x09:
NO_DRAW | CASTS_SUN_SHADOW) -- invisible light blockers in window openings and wall holes --
drew their cyan editor texture ("glowing blue boxes"), and no surface cast a sun shadow.
"""

from __future__ import annotations

import json
import struct

from codport.convert.world_geometry import (
    CARRIED_SURFACE_FLAGS,
    SURFACE_NO_DRAW,
    WorldGeometryBuilder,
)
from codport.formats.worldpkg import SURFACE, VERTEX, WorldPackage
from codport.validate.output_audit import check_surface_flags

MATERIALS = ["wc/wall", "wc/shadowcaster", "wc/sky_night"]


def _vertex(x, y, z):
    return VERTEX.pack(x, y, z, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 255, 255, 255, 255, 0.0, 0.0, 0.0, 0.0)


def _surface(material, first_vertex, flags):
    return SURFACE.pack(material, first_vertex, 3, 1, first_vertex, 0, 0, 0, flags, 0.0, 0, 0,
                        0.0, 0.0, 0.0, 1.0, 1.0, 1.0)


def _package(path, surfaces):
    path.mkdir(parents=True, exist_ok=True)
    count = len(surfaces)
    (path / "gfx_verts.bin").write_bytes(b"".join(
        _vertex(64 * i, 0, 0) + _vertex(64 * i + 64, 0, 0) + _vertex(64 * i, 64, 0) for i in range(count)))
    (path / "gfx_indices.bin").write_bytes(struct.pack(f"<{3 * count}H", *([0, 1, 2] * count)))
    (path / "gfx_surfaces.bin").write_bytes(
        b"".join(_surface(material, 3 * i, flags) for i, (material, flags) in enumerate(surfaces)))
    (path / "gfxworld.json").write_text(json.dumps({
        "codportWorldPackage": 1, "asset": "gfxworld", "sourceGame": "T5", "name": "maps/mp/mp_t.d3dbsp",
        "materials": MATERIALS,
        "vertices": {"count": 3 * count, "file": "gfx_verts.bin", "stride": VERTEX.size},
        "indices": {"count": 3 * count, "file": "gfx_indices.bin", "stride": 2},
        "surfaces": {"count": count, "file": "gfx_surfaces.bin", "stride": SURFACE.size},
    }))
    return WorldPackage.load(path)


# zombie_coast's own values: walls 0x01 / 0x03 / 0x00, shadowcasters 0x09, sky 0x05.
SOURCE = [(0, 0x01), (0, 0x03), (0, 0x00), (1, 0x09), (1, 0x09), (2, 0x05)]


def test_groups_split_by_the_carried_flags_and_keep_them(tmp_path):
    builder = WorldGeometryBuilder(_package(tmp_path / "src", SOURCE), set(MATERIALS))
    groups = {(g.material, g.surface_flags): g.triangle_count for g in builder.iter_groups()}
    assert groups[("wc/shadowcaster", 0x09)] == 2
    assert groups[("wc/wall", 0x01)] == 1 and groups[("wc/wall", 0x03)] == 1 and groups[("wc/wall", 0x00)] == 1
    # Sky (0x04) is never carried.
    assert all(flags & ~CARRIED_SURFACE_FLAGS == 0 for (_, flags) in groups)


def test_the_audit_blocks_a_port_that_draws_its_no_draw_surfaces(tmp_path):
    source = _package(tmp_path / "src", SOURCE)
    lost = _package(tmp_path / "v50", [(0, 0x00), (0, 0x00), (0, 0x00), (1, 0x00), (1, 0x00)])
    report = check_surface_flags(source, lost)
    assert not report["ok"]
    assert report["no_draw_materials_drawn"] == ["wc/shadowcaster"]
    assert report["source_no_draw_triangles"] == 2 and report["port_no_draw_triangles"] == 0
    assert report["port_sun_shadow_share"] == 0.0 and report["source_sun_shadow_share"] == 0.8


def test_the_audit_passes_a_port_that_keeps_them(tmp_path):
    source = _package(tmp_path / "src", SOURCE)
    kept = _package(tmp_path / "v51", [(0, 0x11), (0, 0x13), (0, 0x10), (1, 0x19), (1, 0x19)])
    report = check_surface_flags(source, kept)
    assert report["ok"], report


def test_a_brush_entity_is_no_draw_only_when_every_surface_is():
    from types import SimpleNamespace as G

    from codport.bo2.native_world import entity_surface_flags

    assert entity_surface_flags([G(surface_flags=0x01), G(surface_flags=0x03)]) == 0x03
    assert entity_surface_flags([G(surface_flags=0x09), G(surface_flags=0x01)]) == 0x01
    assert entity_surface_flags([G(surface_flags=0x09), G(surface_flags=0x08)]) == 0x09
    assert entity_surface_flags([G(surface_flags=0x09), G(surface_flags=-1)]) == 0x01
    assert entity_surface_flags([G(surface_flags=-1)]) == -1 and SURFACE_NO_DRAW == 0x08
