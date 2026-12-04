"""
Tests for turning a decoded source world into world-compiler input.

The properties worth pinning here are the ones that were discovered by measuring
real maps rather than by reading a struct, because they are the ones a future edit
would plausibly break:

* surfaces share vertex ranges, so emitted vertices must not multiply;
* indices are relative to each surface's first vertex;
* a group must stay inside the 16-bit index limit;
* collision must be refused rather than half-emitted when it cannot be used,
  because graphics without collision turns a working build into a failing one.
"""

import json
import struct

import pytest

from codport.convert import world_geometry
from codport.convert.world_geometry import (
    WorldGeometryBuilder,
    plan_world_geometry,
    report_world_geometry,
    resolve_world_material,
    world_material_layers,
)
from codport.codir.common import Vec3
from codport.core.errors import FindingLog
from codport.formats.worldpkg import PACKAGE_VERSION, SURFACE, VERTEX, WorldPackage


# --- material resolution ------------------------------------------------


def test_layers_are_parsed_from_a_generated_world_material():
    assert world_material_layers("*0n_1(wc/base:wc/decal)") == ["wc/base", "wc/decal"]
    assert world_material_layers("*340n_383n_43n(wc/a:wc/b:wc/c)") == ["wc/a", "wc/b", "wc/c"]
    assert world_material_layers("wc/plain_material") == []


def test_a_known_material_resolves_to_itself():
    assert resolve_world_material("wc/plain", {"wc/plain"}) == ("wc/plain", False)


def test_a_layered_material_collapses_to_its_base_layer():
    resolved, collapsed = resolve_world_material("*0n_1(wc/base:wc/decal)", {"wc/base"})
    assert resolved == "wc/base"
    assert collapsed is True


def test_a_later_layer_is_used_when_the_base_is_missing():
    resolved, collapsed = resolve_world_material("*0n_1(wc/base:wc/decal)", {"wc/decal"})
    assert (resolved, collapsed) == ("wc/decal", True)


def test_an_unknown_material_with_unknown_layers_does_not_resolve():
    assert resolve_world_material("*0n_1(wc/base:wc/decal)", set()) == (None, False)


# --- fixtures -----------------------------------------------------------


def vertex_bytes(x, y, z, u=0.0, v=0.0):
    return VERTEX.pack(x, y, z, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 255, 255, 255, 255, u, v, 0.0, 0.0)


def surface_bytes(material, first_vertex, vertex_count, tri_count, base_index):
    return SURFACE.pack(
        material, first_vertex, vertex_count, tri_count, base_index,
        0, 0, 1, 0, 1.0, 0, 0,
        0.0, 0.0, 0.0, 1.0, 1.0, 1.0,
    )


def make_package(
    tmp_path,
    *,
    vertices,
    indices,
    surfaces,
    materials,
    collision_vertices=None,
    collision_indices=None,
    collision_vertex_count=None,
):
    """Writes a world package with exactly the geometry a test needs."""
    directory = tmp_path / "worldpkg" / "maps@mp@mp_probe.d3dbsp"
    directory.mkdir(parents=True)

    (directory / "gfx_verts.bin").write_bytes(b"".join(vertices))
    (directory / "gfx_indices.bin").write_bytes(struct.pack(f"<{len(indices)}H", *indices))
    (directory / "gfx_surfaces.bin").write_bytes(b"".join(surfaces))

    gfx = {
        "codportWorldPackage": PACKAGE_VERSION,
        "asset": "gfxworld",
        "sourceGame": "T5",
        "name": "maps/mp/mp_probe.d3dbsp",
        "bounds": {"mins": [0.0, 0.0, 0.0], "maxs": [128.0, 128.0, 128.0]},
        "materials": materials,
        "models": [],
        "vertices": {"count": len(vertices), "file": "gfx_verts.bin", "stride": VERTEX.size},
        "indices": {"count": len(indices), "file": "gfx_indices.bin", "stride": 2},
        "surfaces": {"count": len(surfaces), "file": "gfx_surfaces.bin", "stride": SURFACE.size},
    }
    (directory / "gfxworld.json").write_text(json.dumps(gfx), encoding="utf-8")

    clip = {
        "codportWorldPackage": PACKAGE_VERSION,
        "asset": "clipmap",
        "sourceGame": "T5",
        "name": "maps/mp/mp_probe.d3dbsp",
        "triSoup": {"triCount": 0},
    }
    if collision_vertices is not None:
        (directory / "clip_verts.bin").write_bytes(
            b"".join(struct.pack("<3f", *p) for p in collision_vertices)
        )
        (directory / "clip_triindices.bin").write_bytes(
            struct.pack(f"<{len(collision_indices)}H", *collision_indices)
        )
        declared = (
            collision_vertex_count if collision_vertex_count is not None else len(collision_vertices)
        )
        clip["triSoup"] = {
            "triCount": len(collision_indices) // 3,
            "verts": {"count": declared, "file": "clip_verts.bin", "stride": 12},
            "triIndices": {
                "count": len(collision_indices),
                "file": "clip_triindices.bin",
                "stride": 2,
            },
        }
    (directory / "clipmap.json").write_text(json.dumps(clip), encoding="utf-8")
    return WorldPackage.load(directory)


def one_quad_package(tmp_path, **kwargs):
    """Four vertices, two surfaces of one triangle each, sharing the vertex range."""
    vertices = [
        vertex_bytes(0, 0, 0),
        vertex_bytes(64, 0, 0),
        vertex_bytes(64, 64, 0),
        vertex_bytes(0, 64, 0),
    ]
    indices = [0, 1, 2, 0, 2, 3]
    return make_package(
        tmp_path,
        vertices=vertices,
        indices=indices,
        surfaces=[
            surface_bytes(0, 0, 4, 1, 0),
            surface_bytes(0, 0, 4, 1, 3),
        ],
        materials=["wc/base"],
        **kwargs,
    )


# --- vertex sharing -----------------------------------------------------


def test_surfaces_sharing_a_vertex_range_do_not_duplicate_vertices(tmp_path):
    """
    The property the whole design rests on.

    Two surfaces reference the same four-vertex range. Emitting them as
    self-contained meshes would produce eight vertices; compacting per material
    produces four. On mp_area51 the difference is 234,312 against 23.8 million.
    """
    pkg = one_quad_package(tmp_path)
    builder = WorldGeometryBuilder(pkg, {"wc/base"})
    groups = list(builder.iter_groups())

    assert len(groups) == 1
    assert len(groups[0].positions) == 4
    assert groups[0].triangle_count == 2
    assert builder.plan.triangle_count == 2


def test_only_the_vertices_a_group_touches_are_emitted(tmp_path):
    """A group carries its own vertices, not the whole shared batch."""
    vertices = [vertex_bytes(float(i), 0, 0) for i in range(10)]
    pkg = make_package(
        tmp_path,
        vertices=vertices,
        indices=[0, 1, 2, 7, 8, 9],
        surfaces=[
            surface_bytes(0, 0, 10, 1, 0),
            surface_bytes(1, 0, 10, 1, 3),
        ],
        materials=["wc/first", "wc/second"],
    )
    builder = WorldGeometryBuilder(pkg, {"wc/first", "wc/second"})
    groups = {g.material: g for g in builder.iter_groups()}

    assert set(groups) == {"wc/first", "wc/second"}
    # Three vertices each, out of a ten-vertex shared range.
    assert len(groups["wc/first"].positions) == 3
    assert len(groups["wc/second"].positions) == 3
    assert groups["wc/second"].positions[0] == (7.0, 0.0, 0.0)
    # Local indices, not the source's.
    assert sorted(groups["wc/second"].indices) == [0, 1, 2]


def test_indices_are_resolved_relative_to_the_surface_first_vertex(tmp_path):
    """
    A surface's indices count from its own `firstVertex`.

    Treating them as absolute silently draws the wrong part of the map, which is
    the kind of bug that looks like corrupt geometry rather than a bad offset.
    """
    vertices = [vertex_bytes(float(i) * 10.0, 0, 0) for i in range(6)]
    pkg = make_package(
        tmp_path,
        vertices=vertices,
        indices=[0, 1, 2],
        surfaces=[surface_bytes(0, 3, 3, 1, 0)],
        materials=["wc/base"],
    )
    builder = WorldGeometryBuilder(pkg, {"wc/base"})
    group = next(iter(builder.iter_groups()))

    # firstVertex is 3, so indices 0,1,2 mean vertices 3,4,5.
    assert sorted(p[0] for p in group.positions) == [30.0, 40.0, 50.0]


# --- rejection and accounting ------------------------------------------


def test_a_surface_whose_material_is_unknown_is_dropped_and_counted(tmp_path):
    pkg = one_quad_package(tmp_path)
    builder = WorldGeometryBuilder(pkg, set())
    groups = list(builder.iter_groups())

    assert groups == []
    assert builder.plan.dropped_surfaces == 2
    assert builder.plan.unresolved_materials == ["wc/base"]


def test_degenerate_triangles_are_skipped(tmp_path):
    vertices = [vertex_bytes(0, 0, 0), vertex_bytes(64, 0, 0), vertex_bytes(64, 64, 0)]
    pkg = make_package(
        tmp_path,
        vertices=vertices,
        indices=[0, 1, 1, 0, 1, 2],
        surfaces=[surface_bytes(0, 0, 3, 2, 0)],
        materials=["wc/base"],
    )
    builder = WorldGeometryBuilder(pkg, {"wc/base"})
    groups = list(builder.iter_groups())

    assert builder.plan.degenerate_triangles == 1
    assert groups[0].triangle_count == 1


def test_a_group_is_split_at_the_sixteen_bit_index_limit(tmp_path, monkeypatch):
    """
    glTF indices here are unsigned shorts, so a primitive cannot reference more
    than 65,535 distinct vertices. The limit is lowered for the test rather than
    building a map big enough to reach it.
    """
    monkeypatch.setattr(world_geometry, "MAX_GROUP_VERTICES", 6)

    vertices = [vertex_bytes(float(i), 0, 0) for i in range(12)]
    indices = list(range(12))  # four triangles, all distinct vertices
    pkg = make_package(
        tmp_path,
        vertices=vertices,
        indices=indices,
        surfaces=[surface_bytes(0, 0, 12, 4, 0)],
        materials=["wc/base"],
    )
    builder = WorldGeometryBuilder(pkg, {"wc/base"})
    groups = list(builder.iter_groups())

    assert len(groups) > 1
    assert builder.plan.split_groups == len(groups) - 1
    assert all(len(g.positions) <= 6 for g in groups)
    # Nothing is lost by splitting.
    assert sum(g.triangle_count for g in groups) == 4


# --- collision ----------------------------------------------------------


def test_collision_comes_from_the_source_triangle_soup(tmp_path):
    pkg = one_quad_package(
        tmp_path,
        collision_vertices=[(0, 0, 0), (64, 0, 0), (64, 64, 0)],
        collision_indices=[0, 1, 2],
    )
    builder = WorldGeometryBuilder(pkg, {"wc/base"})
    mesh = builder.collision_mesh()

    assert mesh is not None
    assert mesh.triangle_count == 1
    assert len(mesh.positions) == 3
    assert builder.plan.collision_triangle_count == 1
    assert builder.plan.collision_rejected == ""


def test_collision_over_the_backend_limit_is_split_not_refused(tmp_path):
    """
    The world compiler counts faces and vertices in 16 bits **per primitive**.

    A soup past either limit used to be thrown away, which cost the map every
    solid surface it had. It is split across primitives instead: Call of the
    Dead's 72,252 collision triangles are a real map, not an edge case.
    """
    pkg = one_quad_package(
        tmp_path,
        collision_vertices=[(0, 0, 0), (64, 0, 0), (64, 64, 0)],
        collision_indices=[0, 1, 2],
        collision_vertex_count=world_geometry.MAX_COLLISION_VERTICES + 1,
    )
    builder = WorldGeometryBuilder(pkg, {"wc/base"})

    assert builder.collision_mesh() is not None, "a large soup must be split, not refused"
    assert not builder.plan.collision_rejected


class TestCollisionChunking:
    """`CollisionMesh.chunks` is what keeps a big map's collision intact."""

    def _soup(self, triangles: int) -> world_geometry.CollisionMesh:
        mesh = world_geometry.CollisionMesh()
        for i in range(triangles):
            base = len(mesh.positions)
            mesh.positions += [
                (float(i), 0.0, 0.0), (float(i) + 1.0, 0.0, 0.0), (float(i), 1.0, 0.0)
            ]
            mesh.indices += [base, base + 1, base + 2]
        return mesh

    def test_a_small_soup_stays_one_piece(self):
        assert len(self._soup(100).chunks()) == 1

    def test_every_triangle_survives_the_split(self):
        # 30,000 triangles is 90,000 vertices, so this splits on the vertex
        # limit well before the face limit.
        soup = self._soup(30_000)
        chunks = soup.chunks()
        assert len(chunks) > 1
        assert sum(len(indices) // 3 for _, indices in chunks) == soup.triangle_count

    def test_no_chunk_exceeds_either_limit(self):
        for positions, indices in self._soup(30_000).chunks():
            assert len(indices) // 3 <= world_geometry.MAX_COLLISION_FACES
            assert len(positions) <= world_geometry.MAX_COLLISION_VERTICES

    def test_indices_stay_inside_their_own_chunk(self):
        # Each chunk is re-indexed against only the vertices it uses, which is
        # what makes a 16-bit index accessor valid for it.
        for positions, indices in self._soup(30_000).chunks():
            assert max(indices) < len(positions)

    def test_an_empty_soup_yields_no_chunks(self):
        assert world_geometry.CollisionMesh().chunks() == []


def test_a_package_with_no_collision_soup_is_refused(tmp_path):
    pkg = one_quad_package(tmp_path)
    builder = WorldGeometryBuilder(pkg, {"wc/base"})

    assert builder.collision_mesh() is None
    assert "no collision triangle soup" in builder.plan.collision_rejected


# --- collision materials --------------------------------------------------
#
# Regression for mp_nuked v26: every soup triangle shipped on one flagless clip material, so the
# ground had no surface type -- no footsteps, and bullets went through it.

CARPET = {"name": "us_art_officecarpet1_pea", "surfaceFlags": 0x300000, "contentFlags": 0x2080}
GRASS = {"name": "us_ter_grass_fairway01", "surfaceFlags": 0xA00000, "contentFlags": 1}
PORTAL = {"name": "portal_nodraw", "surfaceFlags": -0x7FFBBF60, "contentFlags": 0}


def _two_triangle_package(tmp_path):
    return one_quad_package(
        tmp_path,
        collision_vertices=[(0, 0, 0), (64, 0, 0), (64, 64, 0), (0, 64, 0)],
        collision_indices=[0, 1, 2, 0, 2, 3],
    )


def _with_soup_materials(pkg, materials, leaves):
    """Adds a clip material table and AABB leaves `(material, firstTri, triCount)` to a package."""
    from codport.formats.worldpkg import CLIP_AABB_TREE, PARTITION

    directory = pkg.directory
    (directory / "clip_partitions.bin").write_bytes(
        b"".join(PARTITION.pack(count, 0, first, 0, 0, 0) for _material, first, count in leaves)
    )
    (directory / "clip_aabbtrees.bin").write_bytes(
        b"".join(
            CLIP_AABB_TREE.pack(0.0, 0.0, 0.0, material, 0, 1.0, 1.0, 1.0, i)
            for i, (material, _first, _count) in enumerate(leaves)
        )
    )
    clip = json.loads((directory / "clipmap.json").read_text(encoding="utf-8"))
    clip["materials"] = materials
    clip["triSoup"]["partitions"] = {"count": len(leaves), "file": "clip_partitions.bin", "stride": PARTITION.size}
    clip["triSoup"]["aabbTrees"] = {"count": len(leaves), "file": "clip_aabbtrees.bin", "stride": CLIP_AABB_TREE.size}
    (directory / "clipmap.json").write_text(json.dumps(clip), encoding="utf-8")
    return WorldPackage.load(directory)


def test_every_collision_triangle_keeps_its_source_material(tmp_path):
    pkg = _with_soup_materials(_two_triangle_package(tmp_path), [CARPET, GRASS], [(1, 0, 1), (0, 1, 1)])
    mesh = WorldGeometryBuilder(pkg, {"wc/base"}).collision_mesh()

    assert mesh.triangle_materials == [1, 0]
    assert [m["name"] for m in mesh.materials] == [CARPET["name"], GRASS["name"]]
    groups = {material: len(indices) // 3 for material, _positions, indices in mesh.material_chunks()}
    assert groups == {1: 1, 0: 1}


def test_a_soup_without_a_tree_stays_one_unflagged_group(tmp_path):
    mesh = WorldGeometryBuilder(_two_triangle_package(tmp_path), {"wc/base"}).collision_mesh()

    assert mesh.triangle_materials == [-1, -1]
    assert [material for material, _p, _i in mesh.material_chunks()] == [-1]


def test_the_collision_document_carries_each_source_materials_exact_flags(tmp_path):
    from codport.bo2.native_world import WorldGltfBuilder

    pkg = _with_soup_materials(_two_triangle_package(tmp_path), [CARPET, PORTAL], [(0, 0, 1), (1, 1, 1)])
    gltf = WorldGltfBuilder(map_name="mp_probe", world_material="mc/default")
    gltf.add_world_geometry(WorldGeometryBuilder(pkg, {"wc/base"}))
    collision = gltf.build_collision()

    by_name = {m["name"]: m for m in collision["materials"]}
    assert by_name[CARPET["name"]]["extras"] == {"surfaceFlags": 0x300000, "contentFlags": 0x2080}
    # Source packages store flags signed; the compiler reads them unsigned.
    assert by_name[PORTAL["name"]]["extras"] == {"surfaceFlags": 0x800440A0, "contentFlags": 0}
    used = sorted(
        collision["materials"][primitive["material"]]["name"]
        for mesh in collision["meshes"]
        if mesh["name"].startswith("collision")
        for primitive in mesh["primitives"]
    )
    assert used == sorted([CARPET["name"], PORTAL["name"]])


# --- reporting ----------------------------------------------------------


def test_planning_reports_collapsed_and_unresolved_materials(tmp_path):
    vertices = [vertex_bytes(0, 0, 0), vertex_bytes(64, 0, 0), vertex_bytes(64, 64, 0)]
    pkg = make_package(
        tmp_path,
        vertices=vertices,
        indices=[0, 1, 2],
        surfaces=[surface_bytes(0, 0, 3, 1, 0)],
        materials=["*0n_1(wc/base:wc/decal)", "*0n_2(wc/gone:wc/also_gone)"],
    )
    findings = FindingLog()
    builder = plan_world_geometry(pkg, {"wc/base"}, findings)

    codes = {f.code for f in findings}
    assert "WORLD_GEO_MATERIAL_COLLAPSED" in codes
    assert "WORLD_GEO_MATERIAL_UNRESOLVED" in codes
    assert builder.plan.collapsed_materials == 1
    assert builder.resolved_material_names() == ["wc/base"]


def test_reporting_after_emit_surfaces_the_counts(tmp_path):
    pkg = one_quad_package(tmp_path)
    builder = WorldGeometryBuilder(pkg, set())
    list(builder.iter_groups())
    builder.collision_mesh()

    findings = FindingLog()
    report_world_geometry(builder.plan, findings)

    codes = {f.code for f in findings}
    assert "WORLD_GEO_SURFACES_DROPPED" in codes
    assert "WORLD_GEO_COLLISION_REJECTED" in codes


def test_resolution_is_computed_once(tmp_path):
    """Resolution is cached: reporting it per surface would repeat the same loss
    thousands of times in the findings."""
    pkg = one_quad_package(tmp_path)
    builder = WorldGeometryBuilder(pkg, {"wc/base"})
    first = builder.resolve_materials()
    assert builder.resolve_materials() is first
    list(builder.iter_groups())
    assert builder.plan.collapsed_materials == 0


# --- glTF emission ------------------------------------------------------


def test_the_builder_emits_groups_as_gltf_primitives(tmp_path):
    from codport.bo2.native_world import WorldGltfBuilder

    pkg = one_quad_package(
        tmp_path,
        collision_vertices=[(0, 0, 0), (64, 0, 0), (64, 64, 0)],
        collision_indices=[0, 1, 2],
    )
    geometry = WorldGeometryBuilder(pkg, {"wc/base"})

    gltf = WorldGltfBuilder(map_name="mp_probe", world_material="mc/default")
    plan = gltf.add_world_geometry(geometry)
    assert plan.usable

    document = gltf.build()
    names = [m["name"] for m in document["meshes"]]
    assert any(n.startswith("world_") for n in names)

    # The reconstructed world must not be drawn alongside the real one, but its
    # mesh slot has to stay so xmodel nodes keep pointing at the bounds marker.
    node_names = [n.get("name") for n in document["nodes"]]
    assert "world" not in node_names
    assert names[0] == "world"

    materials = [m["name"] for m in document["materials"]]
    assert "wc/base" in materials

    collision = gltf.build_collision()
    assert collision is not None
    assert collision["meshes"][0]["name"] == "collision"
    # Collision indices are unsigned shorts (component type 5123).
    assert any(a["componentType"] == 5123 for a in collision["accessors"])


def test_no_collision_means_no_collision_document(tmp_path):
    from codport.bo2.native_world import WorldGltfBuilder

    pkg = one_quad_package(tmp_path)
    geometry = WorldGeometryBuilder(pkg, {"wc/base"})

    gltf = WorldGltfBuilder(map_name="mp_probe", world_material="mc/default")
    gltf.add_world_geometry(geometry)
    assert gltf.build_collision() is None


def test_reconstructed_plates_are_merged_into_the_collision_mesh(tmp_path):
    """
    The map has to stay walkable.

    The backend takes no convex brushes, so the source's walls and many of its
    floors cannot be carried. The plates go into collision only -- never into the
    drawn world, which is the map's own geometry.
    """
    from codport.bo2.native_world import WorldGltfBuilder

    pkg = one_quad_package(
        tmp_path,
        collision_vertices=[(0, 0, 0), (64, 0, 0), (64, 64, 0)],
        collision_indices=[0, 1, 2],
    )
    gltf = WorldGltfBuilder(map_name="mp_probe", world_material="mc/default")
    gltf.add_world_geometry(WorldGeometryBuilder(pkg, {"wc/base"}))

    gltf.collision_extra.add_quad(
        [Vec3(0, 0, 0), Vec3(64, 0, 0), Vec3(64, 64, 0), Vec3(0, 64, 0)], Vec3(0, 0, 1)
    )

    collision = gltf.build_collision()
    # Three soup vertices plus four plate vertices.
    assert collision["accessors"][0]["count"] == 7
    # One soup triangle plus two plate triangles.
    assert collision["accessors"][3]["count"] == 9

    # And the plates are not drawn.
    document = gltf.build()
    assert "world" not in [n.get("name") for n in document["nodes"]]


def test_a_large_collision_soup_is_emitted_as_several_primitives(tmp_path):
    """
    A soup past the backend's per-primitive limits must still ship whole.

    The loader throws on a primitive with more than 65,535 faces or vertices, so
    the emit splits across primitives -- and every one of them has to stay
    inside both limits or the split achieved nothing.
    """
    from codport.bo2.native_world import WorldGltfBuilder

    pkg = one_quad_package(
        tmp_path,
        collision_vertices=[(0, 0, 0), (64, 0, 0), (64, 64, 0)],
        collision_indices=[0, 1, 2],
    )
    gltf = WorldGltfBuilder(map_name="mp_probe", world_material="mc/default")
    gltf.add_world_geometry(WorldGeometryBuilder(pkg, {"wc/base"}))

    # A soup bigger than one primitive can hold: 40,000 triangles of their own
    # vertices is 120,000, well past the 65,535 limit.
    positions: list[tuple[float, float, float]] = []
    indices: list[int] = []
    for i in range(40_000):
        base = len(positions)
        positions += [(float(i), 0.0, 0.0), (float(i) + 1.0, 0.0, 0.0), (float(i), 1.0, 0.0)]
        indices += [base, base + 1, base + 2]
    gltf.collision.positions = positions
    gltf.collision.indices = indices

    collision = gltf.build_collision()

    chunk_meshes = [m for m in collision["meshes"] if m["name"].startswith("collision")]
    assert len(chunk_meshes) > 1, "the soup should have been split"

    accessors = collision["accessors"]
    total_faces = 0
    for mesh in chunk_meshes:
        primitive = mesh["primitives"][0]
        face_count = accessors[primitive["indices"]]["count"] // 3
        vertex_count = accessors[primitive["attributes"]["POSITION"]]["count"]
        assert face_count <= 65535
        assert vertex_count <= 65535
        total_faces += face_count
    assert total_faces == 40_000, "no triangle may be lost to the split"

    # Every chunk needs a node, or the loader never reads it.
    chunk_nodes = [n for n in collision["nodes"] if n.get("name", "").startswith("collision")]
    assert len(chunk_nodes) == len(chunk_meshes)


# --- brush entities -----------------------------------------------------


def brush_builder(tmp_path):
    """A world builder with real collision and one brush model's bounds."""
    from codport.bo2.native_world import WorldGltfBuilder

    pkg = one_quad_package(
        tmp_path,
        collision_vertices=[(0, 0, 0), (64, 0, 0), (64, 64, 0)],
        collision_indices=[0, 1, 2],
    )
    gltf = WorldGltfBuilder(map_name="mp_probe", world_material="mc/default")
    gltf.add_world_geometry(WorldGeometryBuilder(pkg, {"wc/base"}))
    # Brush model 0 is unused; 1 is the one the entities name.
    gltf.brush_model_bounds = [
        (Vec3(0, 0, 0), Vec3(0, 0, 0)),
        (Vec3(-32, -32, -8), Vec3(32, 32, 96)),
    ]
    return gltf


def entity(classname, keys=None, role=None, origin=(0.0, 0.0, 0.0)):
    from codport.codir.entity import CodirEntity, EntityRole, Transform

    e = CodirEntity(classname=classname, keys=dict(keys or {}))
    e.transform = Transform(origin=Vec3(*origin))
    if role is not None:
        e.role = role
    return e


def test_a_trigger_becomes_a_box_from_its_brush_model_bounds(tmp_path):
    """
    The bounds in the world package are already local to the entity origin, which
    is the space the backend stores brush vertices in -- so they transfer directly.
    """
    gltf = brush_builder(tmp_path)
    assert gltf._add_brush_entity(
        entity("trigger_multiple", {"model": "*1", "targetname": "door"}, origin=(100.0, 0.0, 0.0))
    )

    assert len(gltf.brush_entities) == 1
    brush = gltf.brush_entities[0]
    assert brush["extras"]["classname"] == "trigger_multiple"
    assert brush["extras"]["targetname"] == "door"
    # The model key must NOT survive: the backend refuses a brush-class node that
    # still carries one.
    assert "model" not in brush["extras"]
    assert (brush["mins"].x, brush["maxs"].z) == (-32.0, 96.0)


def test_a_trigger_radius_becomes_a_box_from_its_radius(tmp_path):
    """`trigger_radius` has no brush at all, but the backend still demands a mesh
    for anything named `trigger_*`."""
    gltf = brush_builder(tmp_path)
    assert gltf._add_brush_entity(entity("trigger_radius", {"radius": "64", "height": "128"}))

    brush = gltf.brush_entities[0]
    assert (brush["mins"].x, brush["maxs"].x) == (-64.0, 64.0)
    assert (brush["mins"].z, brush["maxs"].z) == (-64.0, 64.0)


def test_a_trigger_radius_keeps_its_radius_key(tmp_path):
    """
    The regression that aborted a level after the map had otherwise loaded:

        COM_ERROR (1): radius not specified for trigger_radius at (-5656 2440 52)

    Black Ops II reads `radius` off the spawned entity, so dropping it while
    building the box makes the whole level fail at start.
    """
    gltf = brush_builder(tmp_path)
    gltf._add_brush_entity(
        entity("trigger_radius", {"radius": "64", "height": "128", "script_noteworthy": "x"})
    )

    extras = gltf.brush_entities[0]["extras"]
    assert extras["radius"] == "64"
    assert extras["height"] == "128"
    assert extras["script_noteworthy"] == "x"


def test_entity_extras_carry_everything_except_what_the_compiler_owns():
    """Not a whitelist: an unanticipated key must survive, and the five keys the
    compiler owns must not."""
    from codport.bo2.native_world import _entity_extras

    e = entity(
        "trigger_multiple",
        {
            "classname": "ignored",
            "origin": "1 2 3",
            "angles": "0 90 0",
            "model": "*17",
            "flags": "metal",
            "radius": "64",
            "some_future_key": "keep me",
        },
    )
    extras = _entity_extras(e)

    assert extras["classname"] == "trigger_multiple"
    assert extras["radius"] == "64"
    assert extras["some_future_key"] == "keep me"
    for owned in ("origin", "angles", "model", "flags"):
        assert owned not in extras


def test_a_class_the_backend_builds_no_brush_for_is_refused(tmp_path):
    """
    `glass` names a brush model but is not a class the compiler builds one for, so
    emitting it would leave a dangling model reference -- the crash this project
    already paid for once.
    """
    gltf = brush_builder(tmp_path)
    assert gltf._add_brush_entity(entity("glass", {"model": "*1"})) is False
    assert gltf.brush_entities == []


def test_a_brush_entity_with_no_extent_is_refused(tmp_path):
    gltf = brush_builder(tmp_path)
    assert gltf._add_brush_entity(entity("trigger_multiple", {})) is False
    assert gltf._add_brush_entity(entity("trigger_multiple", {"model": "*99"})) is False


def test_a_flat_brush_is_padded_to_something_traceable(tmp_path):
    gltf = brush_builder(tmp_path)
    gltf.brush_model_bounds = [(Vec3(-32, -32, 0), Vec3(32, 32, 0))]
    assert gltf._add_brush_entity(entity("trigger_multiple", {"model": "*0"}))

    brush = gltf.brush_entities[0]
    assert brush["maxs"].z - brush["mins"].z >= 1.0


def test_brush_entities_are_emitted_into_the_collision_document(tmp_path):
    """They are read only on the collision pass, and their visible surfaces are
    already part of the world geometry, so the graphics document does not need them."""
    gltf = brush_builder(tmp_path)
    gltf._add_brush_entity(entity("trigger_multiple", {"model": "*1", "targetname": "door"}))

    collision = gltf.build_collision()
    names = [m["name"] for m in collision["meshes"]]
    assert names[0] == "collision" and names[1] == "xmodel_marker"
    assert any(n.startswith("brush_") for n in names)

    node = next(n for n in collision["nodes"] if n["name"].startswith("brush_"))
    assert node["extras"]["classname"] == "trigger_multiple"
    # Eight shared corners, twelve triangles. The corners are shared rather than
    # duplicated per face because the clipmap stores its total brush vertex count
    # in a uint16 -- with a cast, not a check.
    mesh = collision["meshes"][node["mesh"]]
    position = collision["accessors"][mesh["primitives"][0]["attributes"]["POSITION"]]
    assert position["count"] == 8
    assert collision["accessors"][mesh["primitives"][0]["indices"]]["count"] == 36

    graphics = gltf.build()
    assert not any(n.get("name", "").startswith("brush_") for n in graphics["nodes"])


# --- scoring ------------------------------------------------------------


def test_a_ported_world_raises_the_world_score(tmp_path):
    from codport.codir.world import CodirWorld, CollisionStrategy, WorldStrategy
    from codport.convert.world import ConvertedWorld, WorldConverter

    converter = WorldConverter()
    world = CodirWorld(name="mp_probe")

    baseline = converter._confidence(world, ConvertedWorld(static_models=["prop"]))

    ported = ConvertedWorld(static_models=["prop"])
    ported.ported_geometry = {"triangle_count": 154609, "group_count": 134, "has_collision": True}
    assert converter._confidence(world, ported) > baseline


def test_a_ported_world_reports_the_missing_brushes_not_the_stale_warning(tmp_path):
    """
    Once the decoded world IS built, the "decoded but not built" warning is wrong
    and the brush gap is the thing worth saying.
    """
    from codport.codir.world import CodirWorld, SourceWorld
    from codport.convert.world import ConvertedWorld, WorldConverter

    world = CodirWorld(name="mp_probe")
    world.readable = True
    world.source_world = SourceWorld(
        package="somewhere", vertex_count=234312, surface_count=6217,
        triangle_count=154609, collision_brush_count=11819,
    )
    out = ConvertedWorld()
    out.ported_geometry = {"triangle_count": 154609, "group_count": 134, "has_collision": True}

    findings = FindingLog()
    WorldConverter()._report_limits(world, out, findings)

    codes = {f.code for f in findings}
    assert "WORLD_COLLISION_BRUSHES_MISSING" in codes
    assert "WORLD_DECODED_NOT_BUILT" not in codes
    assert any("own surfaces were compiled" in text for text in world.limitations)


def test_the_collision_document_carries_the_entities(tmp_path):
    """
    The regression this exists to prevent.

    BSPCreator skips every classname node while parsing the graphics file and reads
    entities only from the collision pass. With no separate collision file it parses
    the graphics glTF twice, which is how entities used to arrive. Writing map_col
    removes that second pass, so the collision document has to carry them or the map
    loses worldspawn, every spawn point and mp_global_intermission -- and the
    compiler refuses to build a map without the last of those.
    """
    from codport.bo2.native_world import WorldGltfBuilder

    pkg = one_quad_package(
        tmp_path,
        collision_vertices=[(0, 0, 0), (64, 0, 0), (64, 64, 0)],
        collision_indices=[0, 1, 2],
    )
    gltf = WorldGltfBuilder(map_name="mp_probe", world_material="mc/default")
    gltf.add_world_geometry(WorldGeometryBuilder(pkg, {"wc/base"}))
    gltf.nodes.append(
        {"name": "intermission", "extras": {"classname": "mp_global_intermission"}}
    )
    gltf.nodes.append({"name": "prop", "mesh": 1, "extras": {"xmodel": "p_thing"}})

    collision = gltf.build_collision()
    classnames = [
        (n.get("extras") or {}).get("classname") for n in collision["nodes"]
    ]
    assert "mp_global_intermission" in classnames

    # Placement nodes reference the bounds marker as mesh 1, so it must exist here
    # with the same index it has in the graphics document.
    assert collision["meshes"][1]["name"] == "xmodel_marker"
    assert collision["scenes"][0]["nodes"] == list(range(len(collision["nodes"])))


def test_a_lod_skeleton_signature_distinguishes_structure_not_just_names():
    """
    The signature is deliberately stricter than OpenAssetTools' own bone
    derivation. Replicating that derivation and getting it subtly wrong produced a
    model that passed our check and was still refused by the linker, which fails
    the whole build -- so anything structurally different counts as different.

    These two shapes are the real ones from `p_glo_bomb_stack`.
    """
    from codport.formats.glb import glb_skeleton_signature

    lod0 = {
        "nodes": [
            {"name": "surf0", "mesh": 0},
            {"name": "p_glo_bomb_stack_lod0_skel", "children": [0]},
        ],
    }
    lod1 = {
        "nodes": [
            {"name": "p_glo_bomb_stack_lod0"},
            {"name": "surf0", "mesh": 0},
            {"name": "p_glo_bomb_stack_lod1_skel", "children": [1, 0]},
        ],
        "skins": [{"joints": [0]}],
    }

    assert glb_skeleton_signature(lod0) != glb_skeleton_signature(lod1)
    # A skin alone is enough of a difference.
    assert glb_skeleton_signature(lod0) != glb_skeleton_signature(dict(lod0, skins=[{"joints": [1]}]))
    # And an identical shape matches itself.
    assert glb_skeleton_signature(lod0) == glb_skeleton_signature(json.loads(json.dumps(lod0)))


def test_the_collision_dimension_scores_ported_soup(tmp_path):
    from types import SimpleNamespace

    from codport.report.fidelity import _collision

    context = SimpleNamespace(
        scratch={
            "native_world": SimpleNamespace(
                ok=True, stats={"collision_triangles": 22052, "floor_plates": 1733}
            ),
            "world": None,
            "collision": None,
        }
    )
    dimension = _collision(context)

    assert dimension.measured is True
    assert dimension.score > 0.15
    assert any("triangle soup" in n for n in dimension.notes)
    # The gap must be stated, not implied by a number.
    assert any("without being solid" in n for n in dimension.notes)


# --- brush models -------------------------------------------------------


def _with_brush_models(pkg, models):
    import json as _json
    manifest = pkg.directory / "gfxworld.json"
    data = _json.loads(manifest.read_text())
    data["brushModels"] = models
    manifest.write_text(_json.dumps(data))
    return WorldPackage.load(pkg.directory)


def test_brush_model_surfaces_are_not_baked_into_the_world(tmp_path):
    """
    Regression, zombie_coast 2026-09-24: a brush model's surfaces are stored relative to its
    entity, so baking them into the world piled every door and window board up at the map
    origin. Only brush model 0 -- the world -- is emitted as world geometry.
    """
    pkg = _with_brush_models(one_quad_package(tmp_path), [
        {"bounds": {}, "startSurfIndex": 0, "surfaceCount": 1},
        {"bounds": {}, "startSurfIndex": 4294967295, "surfaceCount": 0},   # a trigger
        {"bounds": {}, "startSurfIndex": 1, "surfaceCount": 1},            # a board
    ])
    builder = WorldGeometryBuilder(pkg, {"wc/base"})
    world = list(builder.iter_groups())
    assert sum(g.triangle_count for g in world) == 1
    assert builder.plan.brush_model_surfaces == 1

    board = builder.model_groups(2)
    assert sum(g.triangle_count for g in board) == 1
    assert builder.model_groups(1) == []
    assert builder.model_groups(9) == []
    # Building a model's surfaces does not add to the world's tally.
    assert builder.plan.triangle_count == 1


def test_without_brush_models_every_surface_is_the_worlds(tmp_path):
    pkg = one_quad_package(tmp_path)
    builder = WorldGeometryBuilder(pkg, {"wc/base"})
    assert sum(g.triangle_count for g in builder.iter_groups()) == 2
    assert builder.plan.brush_model_surfaces == 0


def test_groups_split_by_reflection_probe_keep_the_sources_index(tmp_path):
    """Each surface keeps the probe the source reflected it with (zombie_coast: outdoors vs the lighthouse)."""
    vertices = [vertex_bytes(0, 0, 0), vertex_bytes(64, 0, 0), vertex_bytes(64, 64, 0), vertex_bytes(0, 64, 0)]

    def surface(base_index, probe):
        return SURFACE.pack(0, 0, 4, 1, base_index, 0, probe, 1, 0, 1.0, 0, 0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0)

    pkg = make_package(tmp_path, vertices=vertices, indices=[0, 1, 2, 0, 2, 3],
                       surfaces=[surface(0, 1), surface(3, 2)], materials=["wc/base"])
    builder = WorldGeometryBuilder(pkg, {"wc/base"})
    assert [g.reflection_probe for g in builder.iter_groups()] == [-1]    # not split unless asked

    builder = WorldGeometryBuilder(pkg, {"wc/base"})
    builder.split_by_probe = True
    groups = list(builder.iter_groups())
    assert sorted(g.reflection_probe for g in groups) == [1, 2]
    assert all(g.triangle_count == 1 for g in groups)
