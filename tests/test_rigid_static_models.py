"""
Props link rigid, and the audit blocks a map whose props would not (codport/formats/glb.py,
codport/validate/output_audit.py, the LoaderXModel change in tools/oat-world).

zombie_coast v72 crashed right after spawning, in a memcpy called from t6zm 0x77c736: OpenAssetTools
gave every model a generated root bone and so linked every surface deformed, and Black Ops II
copies a deformed static model's vertices into a fixed 20 MB per-frame cache that it only warns
about (a no-op) before writing past. The surface being copied was rus_cargo_palette_snow's (1,456
vertices, 1,556 triangles), a one-bone prop.
"""

from __future__ import annotations

import json
import struct
from types import SimpleNamespace

from codport.formats.glb import rigid_and_skinned_vertices, write_glb
from codport.validate.output_audit import STATIC_SKINNED_VERTEX_BUDGET, check_static_models_rigid


def _model(path, triangles, joints=None, weights=None, named=True):
    """One primitive over len(joints or triangles) vertices; joints/weights are per-vertex 4-tuples."""
    vertex_count = 1 + max(max(t) for t in triangles)
    binary = bytearray(struct.pack(f"<{3 * vertex_count}f", *([0.0] * 3 * vertex_count)))
    views = [{"buffer": 0, "byteOffset": 0, "byteLength": len(binary)}]
    accessors = [{"bufferView": 0, "componentType": 5126, "count": vertex_count, "type": "VEC3"}]
    attributes = {"POSITION": 0}

    def add(data, component, count, kind):
        views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(data)})
        binary.extend(data)
        binary.extend(b"\0" * (-len(binary) % 4))
        accessors.append({"bufferView": len(views) - 1, "componentType": component, "count": count, "type": kind})
        return len(accessors) - 1

    indices = add(struct.pack(f"<{3 * len(triangles)}H", *[i for t in triangles for i in t]), 5123, 3 * len(triangles), "SCALAR")
    if joints is not None:
        attributes["JOINTS_0"] = add(struct.pack(f"<{4 * vertex_count}B", *[j for v in joints for j in v]), 5121, vertex_count, "VEC4")
        attributes["WEIGHTS_0"] = add(struct.pack(f"<{4 * vertex_count}f", *[w for v in weights for w in v]), 5126, vertex_count, "VEC4")
    js = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": views,
        "accessors": accessors,
        "meshes": [{"primitives": [{"attributes": attributes, "indices": indices}]}],
        "nodes": [{"mesh": 0}] if named else [{}],
    }
    write_glb(path, js, bytes(binary))
    return path


QUAD = [(0, 1, 2), (0, 2, 3)]
ONE = (1.0, 0.0, 0.0, 0.0)


def test_a_mesh_without_weights_is_rigid(tmp_path):
    # The generated root bone: Black Ops' static props dump with no skin at all.
    assert rigid_and_skinned_vertices(_model(tmp_path / "prop.glb", QUAD)) == (4, 0)


def test_one_bone_per_vertex_and_triangle_is_rigid(tmp_path):
    # rus_cargo_palette_snow: every vertex weighted 1.0 to joint 0.
    path = _model(tmp_path / "pallet.glb", QUAD, joints=[(0, 0, 0, 0)] * 4, weights=[ONE] * 4)
    assert rigid_and_skinned_vertices(path) == (4, 0)
    # A view model: two bones, each triangle on one of them.
    path = _model(tmp_path / "gun.glb", [(0, 1, 2), (3, 4, 5)],
                  joints=[(0, 0, 0, 0)] * 3 + [(1, 0, 0, 0)] * 3, weights=[ONE] * 6)
    assert rigid_and_skinned_vertices(path) == (6, 0)


def test_blended_or_straddling_surfaces_are_skinned(tmp_path):
    blended = _model(tmp_path / "zombie.glb", QUAD, joints=[(0, 1, 0, 0)] * 4, weights=[(0.5, 0.5, 0.0, 0.0)] * 4)
    assert rigid_and_skinned_vertices(blended) == (0, 4)
    straddling = _model(tmp_path / "hinge.glb", QUAD, joints=[(0, 0, 0, 0), (1, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0)],
                        weights=[ONE] * 4)
    assert rigid_and_skinned_vertices(straddling) == (0, 4)


def test_meshes_no_node_names_are_not_read(tmp_path):
    # The loader reads only meshes a node names (merge_primitives_by_material detaches the rest).
    path = _model(tmp_path / "detached.glb", QUAD, joints=[(0, 1, 0, 0)] * 4, weights=[(0.5, 0.5, 0.0, 0.0)] * 4, named=False)
    assert rigid_and_skinned_vertices(path) == (0, 0)


def _zone_raw(tmp_path, models):
    root = tmp_path / "zone_raw"
    (root / "xmodel").mkdir(parents=True)
    (root / "model_export").mkdir()
    for name, glb in models.items():
        target = root / "model_export" / f"{name}_lod0.glb"
        target.write_bytes(glb.read_bytes())
        (root / "xmodel" / f"{name}.json").write_text(json.dumps({"lods": [{"file": f"model_export/{name}_lod0.glb"}]}))
    return root


def _world(names, placements):
    return SimpleNamespace(model_names=lambda: names,
                           read_static_models=lambda: iter(SimpleNamespace(model_index=i) for i in placements))


def test_the_gate_passes_rigid_props_and_ignores_stock_models(tmp_path):
    root = _zone_raw(tmp_path, {"pallet": _model(tmp_path / "a.glb", QUAD, joints=[(0, 0, 0, 0)] * 4, weights=[ONE] * 4)})
    result = check_static_models_rigid(_world(["pallet", "p6_stock_crate"], [0, 0, 1, 1, 1]), root)
    assert result["ok"] and result["placements"] == 5 and result["models_judged"] == 1
    assert result["skinned_placement_vertices"] == 0


def test_the_gate_blocks_skinned_props_over_budget(tmp_path):
    root = _zone_raw(tmp_path, {"statue": _model(tmp_path / "b.glb", QUAD, joints=[(0, 1, 0, 0)] * 4,
                                                  weights=[(0.5, 0.5, 0.0, 0.0)] * 4)})
    few = check_static_models_rigid(_world(["statue"], [0] * 10), root)
    assert few["ok"] and few["skinned_placement_vertices"] == 40
    many = check_static_models_rigid(_world(["statue"], [0] * (STATIC_SKINNED_VERTEX_BUDGET // 4 + 1)), root)
    assert not many["ok"] and many["skinned_models"] == 1
    assert many["examples"][0]["model"] == "statue"


def test_a_one_bone_prop_that_dumps_back_skinned_blocks(tmp_path):
    # v72's linker: 229 prop models, every one dumped back with a skin; 2,954,227 vertices over 4,751
    # placements against a 655,360-vertex cache.
    pallet = _model(tmp_path / "a.glb", QUAD, joints=[(0, 0, 0, 0)] * 4, weights=[ONE] * 4)
    root = _zone_raw(tmp_path, {"pallet": pallet})
    shipped = tmp_path / "dump"
    (shipped / "model_export").mkdir(parents=True)
    old = _model(shipped / "model_export" / "pallet_lod0.glb", QUAD, joints=[(0, 0, 0, 0)] * 4, weights=[ONE] * 4)
    js, binary = __import__("codport.formats.glb", fromlist=["read_glb_json"]).read_glb_json(old)
    js["skins"] = [{"joints": [0]}]
    write_glb(old, js, binary)
    world = _world(["pallet"], [0] * (STATIC_SKINNED_VERTEX_BUDGET // 4 + 1))
    blocked = check_static_models_rigid(world, root, shipped=shipped)
    assert not blocked["ok"] and blocked["one_bone_models_shipped_skinned"] == 1
    # The fixed linker's dump leaves the skin off.
    _model(shipped / "model_export" / "pallet_lod0.glb", QUAD)
    passed = check_static_models_rigid(world, root, shipped=shipped)
    assert passed["ok"] and passed["one_bone_models_checked_as_shipped"] == 1


def test_an_unreadable_model_blocks(tmp_path):
    root = _zone_raw(tmp_path, {})
    (root / "xmodel" / "broken.json").write_text(json.dumps({"lods": [{"file": "model_export/missing_lod0.glb"}]}))
    result = check_static_models_rigid(_world(["broken"], [0]), root)
    assert not result["ok"] and result["models_unreadable"] == 1
