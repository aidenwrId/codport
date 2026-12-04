"""
Tests for the world package reader.

The package is produced by the T5/T6 dumpers in the vendored OpenAssetTools fork,
so these tests cannot exercise the writer. What they can do - and what actually
matters - is prove the reader agrees with the writer's record layouts byte for
byte, and that a package which has been truncated, mis-strided or built with an
out-of-range index is *rejected* rather than half-read. A world that loads with
holes in it is the failure mode this replaces.
"""

import json
import struct
from pathlib import Path

import pytest

from codport.formats.worldpkg import (
    BRUSH,
    BRUSHSIDE,
    PACKAGE_VERSION,
    PLANE,
    SMODEL,
    SURFACE,
    VERTEX,
    WorldPackage,
    WorldPackageError,
)


# --- layout agreement ---------------------------------------------------
#
# These sizes are asserted by static_assert on the C++ side. Duplicating them
# here is the point: if either side is edited alone, one of the two fails.


def test_record_layouts_match_the_dumper():
    assert VERTEX.size == 60
    assert SURFACE.size == 56
    assert SMODEL.size == 108
    assert PLANE.size == 20
    assert BRUSHSIDE.size == 12
    assert BRUSH.size == 96


# --- fixtures -----------------------------------------------------------


def vertex(x, y, z):
    """One vertex with a unit normal, so semantic checks have something real."""
    return VERTEX.pack(x, y, z, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 255, 255, 255, 255, 0.5, 0.25, 0.1, 0.2)


def surface(material=0, first_vertex=0, vertex_count=3, tri_count=1, base_index=0, lightmap=0):
    return SURFACE.pack(
        material, first_vertex, vertex_count, tri_count, base_index,
        lightmap, 0, 1, 0, 1.0, 0, 0,
        0.0, 0.0, 0.0, 1.0, 1.0, 1.0,
    )


def brush(side_count=1, first_side=0, vert_count=0, first_vert=-1):
    return BRUSH.pack(
        0.0, 0.0, 0.0, 1, 1.0, 1.0, 1.0, side_count, first_side,
        *([0] * 6), *([0] * 6),
        vert_count, first_vert,
    )


def build_package(tmp_path, *, gfx_overrides=None, clip_overrides=None, blobs=None):
    """
    Writes a minimal but internally consistent package.

    Three vertices, one triangle, one surface, one brush, one plane: the smallest
    thing that still has every cross-reference a real package has.
    """
    directory = tmp_path / "worldpkg" / "maps@mp@mp_test.d3dbsp"
    directory.mkdir(parents=True)

    files = {
        "gfx_verts.bin": vertex(0, 0, 0) + vertex(64, 0, 0) + vertex(0, 64, 0),
        "gfx_indices.bin": struct.pack("<3H", 0, 1, 2),
        "gfx_surfaces.bin": surface(),
        "clip_planes.bin": PLANE.pack(0.0, 0.0, 1.0, 0.0, 2, 0),
        "clip_brushsides.bin": BRUSHSIDE.pack(0, 1, 0),
        "clip_brushes.bin": brush(),
    }
    files.update(blobs or {})
    for name, data in files.items():
        (directory / name).write_bytes(data)

    gfx = {
        "codportWorldPackage": PACKAGE_VERSION,
        "asset": "gfxworld",
        "sourceGame": "T5",
        "name": "maps/mp/mp_test.d3dbsp",
        "bounds": {"mins": [0.0, 0.0, 0.0], "maxs": [64.0, 64.0, 64.0]},
        "materials": ["mc/test_material"],
        "models": [],
        "vertices": {"count": 3, "file": "gfx_verts.bin", "stride": VERTEX.size},
        "indices": {"count": 3, "file": "gfx_indices.bin", "stride": 2},
        "surfaces": {"count": 1, "file": "gfx_surfaces.bin", "stride": SURFACE.size, "triangleTotal": 1},
        "lighting": {"lightmaps": [{"primary": "*lightmap0_primary"}]},
        "lightGrid": {"entryCount": 4},
        "brushModels": [{"startSurfIndex": 0, "surfaceCount": 1}],
        "cells": [{"portals": []}],
    }
    gfx.update(gfx_overrides or {})

    clip = {
        "codportWorldPackage": PACKAGE_VERSION,
        "asset": "clipmap",
        "sourceGame": "T5",
        "name": "maps/mp/mp_test.d3dbsp",
        "planes": {"count": 1, "file": "clip_planes.bin", "stride": PLANE.size},
        "brushSides": {"count": 1, "file": "clip_brushsides.bin", "stride": BRUSHSIDE.size},
        "brushes": {"count": 1, "file": "clip_brushes.bin", "stride": BRUSH.size},
        "triSoup": {"triCount": 0},
        "materials": [{"name": "global_black", "surfaceFlags": 0, "contentFlags": 1}],
        "unresolvedBrushSidePlanes": 0,
    }
    clip.update(clip_overrides or {})

    (directory / "gfxworld.json").write_text(json.dumps(gfx), encoding="utf-8")
    (directory / "clipmap.json").write_text(json.dumps(clip), encoding="utf-8")
    (directory / "mapents.ents").write_text('{\n"classname" "worldspawn"\n}\n', encoding="utf-8")
    return directory


# --- happy path ---------------------------------------------------------


def test_consistent_package_validates_clean(tmp_path):
    directory = build_package(tmp_path)
    pkg = WorldPackage.load(directory)

    assert pkg.validate() == []
    assert pkg.map_name == "mp_test"
    assert pkg.asset_name == "maps/mp/mp_test.d3dbsp"
    assert pkg.source_game == "T5"
    assert pkg.materials == ["mc/test_material"]
    assert pkg.entity_string.startswith("{")

    summary = pkg.summary()
    assert summary["vertex_count"] == 3
    assert summary["triangle_count"] == 1
    assert summary["collision"]["brush_count"] == 1
    assert summary["has_light_grid"] is True
    assert summary["has_entities"] is True


def test_discover_finds_packages_at_any_depth(tmp_path):
    build_package(tmp_path)
    nested = tmp_path / "deeper" / "zone_dump"
    nested.mkdir(parents=True)
    build_package(nested)

    found = WorldPackage.discover(tmp_path)
    assert len(found) == 2
    assert all(p.map_name == "mp_test" for p in found)


def test_records_decode_to_the_written_values(tmp_path):
    pkg = WorldPackage.load(build_package(tmp_path))

    vertices = list(pkg.vertices.records(VERTEX))
    assert len(vertices) == 3
    assert vertices[1][0:3] == (64.0, 0.0, 0.0)
    assert vertices[0][3:6] == (0.0, 0.0, 1.0)

    (material_index, first_vertex, vertex_count, tri_count, base_index, *_rest) = next(pkg.surfaces.records(SURFACE))
    assert (material_index, first_vertex, vertex_count, tri_count, base_index) == (0, 0, 3, 1, 0)


# --- rejection ----------------------------------------------------------


def test_truncated_blob_is_reported(tmp_path):
    directory = build_package(tmp_path)
    # Lose the last vertex. The manifest still claims three.
    (directory / "gfx_verts.bin").write_bytes(vertex(0, 0, 0) + vertex(64, 0, 0))

    problems = WorldPackage.load(directory).validate()
    assert any("gfx_verts.bin" in p and "bytes on disk" in p for p in problems)


def test_missing_blob_is_reported(tmp_path):
    directory = build_package(tmp_path)
    (directory / "clip_brushes.bin").unlink()

    problems = WorldPackage.load(directory).validate()
    assert any("clip_brushes.bin" in p and "file is missing" in p for p in problems)


def test_surface_reaching_past_the_vertex_buffer_is_reported(tmp_path):
    directory = build_package(
        tmp_path,
        blobs={"gfx_surfaces.bin": surface(vertex_count=99)},
    )
    problems = WorldPackage.load(directory).validate()
    assert any("exceed buffer of 3" in p for p in problems)


def test_surface_reaching_past_the_index_buffer_is_reported(tmp_path):
    directory = build_package(
        tmp_path,
        blobs={"gfx_surfaces.bin": surface(tri_count=40)},
    )
    problems = WorldPackage.load(directory).validate()
    assert any("exceed buffer of 3" in p for p in problems)


def test_surface_material_outside_the_table_is_reported(tmp_path):
    directory = build_package(
        tmp_path,
        blobs={"gfx_surfaces.bin": surface(material=7)},
    )
    problems = WorldPackage.load(directory).validate()
    assert any("material index 7 outside table of 1" in p for p in problems)


def test_triangle_total_disagreement_is_reported(tmp_path):
    directory = build_package(
        tmp_path,
        gfx_overrides={
            "surfaces": {"count": 1, "file": "gfx_surfaces.bin", "stride": SURFACE.size, "triangleTotal": 99},
        },
    )
    problems = WorldPackage.load(directory).validate()
    assert any("disagrees with manifest 99" in p for p in problems)


def test_brush_reaching_past_the_side_array_is_reported(tmp_path):
    directory = build_package(tmp_path, blobs={"clip_brushes.bin": brush(side_count=12)})
    problems = WorldPackage.load(directory).validate()
    assert any("brush 0" in p and "exceed 1" in p for p in problems)


def test_unresolvable_brush_side_plane_is_reported(tmp_path):
    """An unresolved plane pointer means the dump lost a relationship, not that a
    brush has no plane. It must never be silently clamped to plane 0."""
    directory = build_package(tmp_path, clip_overrides={"unresolvedBrushSidePlanes": 3})
    problems = WorldPackage.load(directory).validate()
    assert any("3 brush sides reference a plane outside" in p for p in problems)


def test_brush_side_plane_index_outside_the_plane_array_is_reported(tmp_path):
    directory = build_package(tmp_path, blobs={"clip_brushsides.bin": BRUSHSIDE.pack(9, 1, 0)})
    problems = WorldPackage.load(directory).validate()
    assert any("plane index 9 outside 1" in p for p in problems)


def test_empty_world_bounds_are_reported(tmp_path):
    directory = build_package(
        tmp_path,
        gfx_overrides={"bounds": {"mins": [0.0, 0.0, 0.0], "maxs": [0.0, 0.0, 0.0]}},
    )
    problems = WorldPackage.load(directory).validate()
    assert any("bounds are empty" in p for p in problems)


def test_inverted_world_bounds_are_reported(tmp_path):
    directory = build_package(
        tmp_path,
        gfx_overrides={"bounds": {"mins": [10.0, 0.0, 0.0], "maxs": [-10.0, 1.0, 1.0]}},
    )
    problems = WorldPackage.load(directory).validate()
    assert any("bounds are inverted" in p for p in problems)


def test_stride_disagreement_raises_rather_than_misdecoding(tmp_path):
    """A wrong stride would decode every field at the wrong offset and still
    produce numbers, so it has to be an error and not a warning."""
    directory = build_package(
        tmp_path,
        gfx_overrides={"vertices": {"count": 3, "file": "gfx_verts.bin", "stride": 48}},
    )
    pkg = WorldPackage.load(directory)
    with pytest.raises(WorldPackageError, match="stride"):
        list(pkg.vertices.records(VERTEX))


def test_unexpected_package_version_is_noted_not_fatal(tmp_path):
    directory = build_package(tmp_path, gfx_overrides={"codportWorldPackage": PACKAGE_VERSION + 5})
    pkg = WorldPackage.load(directory)
    assert any("package version" in note for note in pkg.notes)


def test_directory_without_manifests_is_rejected(tmp_path):
    empty = tmp_path / "worldpkg" / "nothing"
    empty.mkdir(parents=True)
    with pytest.raises(WorldPackageError, match="neither gfxworld.json nor clipmap.json"):
        WorldPackage.load(empty)


def test_missing_directory_is_rejected(tmp_path):
    with pytest.raises(WorldPackageError, match="no world package directory"):
        WorldPackage.load(tmp_path / "does_not_exist")


def test_unreadable_manifest_is_rejected(tmp_path):
    directory = build_package(tmp_path)
    (directory / "gfxworld.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(WorldPackageError, match="not readable JSON"):
        WorldPackage.load(directory)


# --- CODIR ingestion ----------------------------------------------------


def test_source_world_survives_a_json_round_trip():
    from codport.codir.world import SourceWorld

    original = SourceWorld(
        package="somewhere",
        vertex_count=234312,
        surface_count=6217,
        triangle_count=154609,
        collision_brush_count=11819,
        lightmap_count=1,
        light_grid_entries=49036,
        primary_light_count=27,
    )
    original.lightmap_shapes.append("primary=1024x2048")

    restored = SourceWorld.from_dict(original.to_dict())
    assert restored is not None
    assert restored.vertex_count == 234312
    assert restored.lightmap_shapes == ["primary=1024x2048"]
    assert restored.usable is True
    assert restored.has_collision is True
    assert restored.has_baked_lighting is True


def test_source_world_with_problems_is_not_usable():
    from codport.codir.world import SourceWorld

    world = SourceWorld(vertex_count=10, surface_count=1, problems=["truncated buffer"])
    assert world.usable is False


def ingest(tmp_path, directory):
    """Runs the plugin's world-package ingestion against a built package."""
    from codport.codir.world import CodirWorld
    from codport.core.errors import FindingLog
    from codport.plugins.treyarch import T5Plugin

    world = CodirWorld(name="mp_test", map_name="mp_test")
    findings = FindingLog()
    T5Plugin()._ingest_world_package(world, tmp_path, findings)
    return world, findings


def test_ingesting_a_clean_package_marks_the_world_readable(tmp_path):
    build_package(tmp_path)
    world, findings = ingest(tmp_path, tmp_path)

    assert world.readable is True
    assert world.source_world is not None
    assert world.source_world.surface_count == 1
    assert world.source_world.triangle_count == 1
    assert world.source_world.collision_brush_count == 1
    assert world.source_world.lightmap_shapes == []
    # The decoded GfxWorld bounds replace whatever entity origins implied.
    assert world.bounds.maxs.x == 64.0
    assert any(f.code == "WORLD_PACKAGE_DECODED" for f in findings)
    # A decoded world must not also carry the "not decoded" limitation.
    assert not any("not decoded" in text for text in world.limitations)


def test_ingesting_an_inconsistent_package_refuses_it(tmp_path):
    """The world is recorded for reporting but never treated as ported data:
    building on a package with holes in it looks like a geometry bug later."""
    directory = build_package(tmp_path)
    (directory / "gfx_verts.bin").write_bytes(vertex(0, 0, 0))

    world, findings = ingest(tmp_path, tmp_path)

    assert world.readable is False
    assert world.source_world is not None
    assert world.source_world.problems
    assert world.source_world.usable is False
    assert any(f.code == "WORLD_PACKAGE_INCONSISTENT" for f in findings)


def test_ingesting_nothing_leaves_the_world_alone(tmp_path):
    world, findings = ingest(tmp_path, tmp_path)
    assert world.readable is False
    assert world.source_world is None
    assert len(findings) == 0


def test_ingest_prefers_the_package_matching_the_map(tmp_path):
    """A dump can hold several zones. Picking arbitrarily would attach another
    map's geometry to this one."""
    build_package(tmp_path)

    other = tmp_path / "worldpkg" / "maps@mp@mp_other.d3dbsp"
    other.mkdir(parents=True)
    (other / "gfxworld.json").write_text(
        json.dumps({
            "codportWorldPackage": PACKAGE_VERSION,
            "name": "maps/mp/mp_other.d3dbsp",
            "bounds": {"mins": [0.0, 0.0, 0.0], "maxs": [1.0, 1.0, 1.0]},
            "vertices": {"count": 0},
            "surfaces": {"count": 0},
        }),
        encoding="utf-8",
    )

    world, _findings = ingest(tmp_path, tmp_path)
    assert world.source_world is not None
    assert world.source_world.package.endswith("mp_test.d3dbsp")


# --- toolchain ----------------------------------------------------------


def test_source_unlinker_prefers_the_world_capable_build(tmp_path):
    from codport.core.toolchain import Toolchain

    plain = tmp_path / "Unlinker.exe"
    plain.write_bytes(b"stock build")
    world = tmp_path / "world" / "Unlinker.exe"
    world.parent.mkdir()
    world.write_bytes(b"has worldpkg/ and codportWorldPackage inside")

    tc = Toolchain()
    tc.unlinker.path = plain
    assert tc.source_unlinker() is tc.unlinker

    tc.world_unlinker.path = world
    assert tc.source_unlinker() is tc.world_unlinker
    assert tc.capabilities()["extract_source_world"] is True


def test_world_capable_unlinker_is_detected_by_content_not_version(tmp_path):
    """Adding a dumper does not change the version string, so the binary itself
    has to be the evidence."""
    from codport.core.toolchain import Toolchain

    tc = Toolchain()
    stock = tmp_path / "stock" / "Unlinker.exe"
    stock.parent.mkdir(parents=True)
    stock.write_bytes(b"OpenAssetTools Unlinker 0.0.0")
    assert tc._unlinker_dumps_world(stock) is False

    capable = tmp_path / "capable" / "Unlinker.exe"
    capable.parent.mkdir(parents=True)
    capable.write_bytes(b"...worldpkg/...codportWorldPackage...")
    assert tc._unlinker_dumps_world(capable) is True


def test_decoding_the_world_does_not_raise_the_world_score(tmp_path):
    """
    The regression that matters most here.

    Extraction improving must not move a score that measures output. Keying the
    world score off `readable` made it jump 0.35 -> 0.75 the moment the dumpers
    landed, for a built map that had not changed at all.
    """
    from codport.codir.world import CodirWorld, SourceWorld
    from codport.convert.world import ConvertedWorld, WorldConverter

    converter = WorldConverter()
    out = ConvertedWorld(static_models=["some_prop"])

    plain = CodirWorld(name="mp_test")
    baseline = converter._confidence(plain, out)

    decoded = CodirWorld(name="mp_test")
    decoded.readable = True
    decoded.source_world = SourceWorld(
        package="somewhere", vertex_count=234312, surface_count=6217,
        triangle_count=154609, collision_brush_count=11819,
    )
    assert converter._confidence(decoded, out) == baseline

    # A world mesh the backend actually compiles is a different matter.
    buildable = CodirWorld(name="mp_test")
    buildable.extras["world_mesh"] = {"surfaces": []}
    assert converter._confidence(buildable, out) > baseline


def test_a_decoded_but_unbuilt_world_is_reported(tmp_path):
    """Silence here would make a reconstructed shell indistinguishable from a
    ported one in the report."""
    from codport.codir.world import CodirWorld, SourceWorld
    from codport.convert.world import ConvertedWorld, WorldConverter
    from codport.core.errors import FindingLog

    world = CodirWorld(name="mp_test")
    world.readable = True
    world.source_world = SourceWorld(
        package="somewhere", vertex_count=234312, surface_count=6217,
        triangle_count=154609, collision_brush_count=11819, primary_light_count=27,
    )

    findings = FindingLog()
    WorldConverter()._report_limits(world, ConvertedWorld(), findings)

    codes = {f.code for f in findings}
    assert "WORLD_DECODED_NOT_BUILT" in codes
    assert "WORLD_NOT_DECODED" not in codes
    assert any("not yet emitted" in text for text in world.limitations)


def test_world_unlinker_is_optional(tmp_path):
    """A missing world dumper degrades the port; it must not block one."""
    from codport.core.toolchain import Toolchain

    tc = Toolchain()
    assert "world_unlinker" not in " ".join(tc.missing_requirements())
