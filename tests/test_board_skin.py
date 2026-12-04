"""
Window boards drawn with the map's own board texture (codport/bo2/board_skin.py).

zombie_coast v145: "the boards on the windows aren't snowy like in bo1" -- the windows' ZBarrier
boards are stock zm_transit's plain wood, and Call of the Dead's are snowy barn planks.
"""

from __future__ import annotations

import base64
import json
import struct

import numpy as np

from codport.bo2.board_skin import _glb, _write_glb, board_material, write_board_skin


def _board_glb(path, material="mc/mtl_p6_wood_plank_rustic01"):
    # A 104 x 8 x 2 board, length on x: position, normal, uv interleaved as the donor's are.
    pos = np.array([[-52, -4, 0], [52, -4, 0], [52, 4, 0], [-52, 4, 0]], dtype=np.float32)
    rows = np.zeros((4, 8), dtype=np.float32)
    rows[:, :3] = pos
    rows[:, 5] = 1.0
    blob = rows.tobytes() + np.array([0, 1, 2, 0, 2, 3], dtype=np.uint16).tobytes()
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 128, "byteStride": 32},
                        {"buffer": 0, "byteOffset": 128, "byteLength": 12}],
        "accessors": [
            {"bufferView": 0, "byteOffset": 0, "componentType": 5126, "count": 4, "type": "VEC3"},
            {"bufferView": 0, "byteOffset": 12, "componentType": 5126, "count": 4, "type": "VEC3"},
            {"bufferView": 0, "byteOffset": 24, "componentType": 5126, "count": 4, "type": "VEC2"},
            {"bufferView": 1, "componentType": 5123, "count": 6, "type": "SCALAR"},
        ],
        "materials": [{"name": material}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                                    "indices": 3, "material": 0}]}],
    }
    _write_glb(path, doc, blob)


def _world(path, density=1 / 128):
    # One board brush: a 128-long quad whose uv runs 0..1 along it.
    pos = np.array([[0, 0, 0], [128, 0, 0], [128, 8, 0]], dtype=np.float32)
    uv = np.array([[0, 0], [density * 128, 0], [density * 128, density * 8]], dtype=np.float32)
    idx = np.array([0, 1, 2], dtype=np.uint16)
    blob = pos.tobytes() + uv.tobytes() + idx.tobytes()
    doc = {
        "buffers": [{"uri": "data:application/octet-stream;base64," + base64.b64encode(blob).decode(),
                     "byteLength": len(blob)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36},
                        {"buffer": 0, "byteOffset": 36, "byteLength": 24},
                        {"buffer": 0, "byteOffset": 60, "byteLength": 6}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                      {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC2"},
                      {"bufferView": 2, "componentType": 5123, "count": 3, "type": "SCALAR"}],
        "materials": [{"name": "wc/rus_art_floor_wood_barn_sno"}, {"name": "wc/other"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}]},
                   {"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 1}]}],
        "nodes": [{"mesh": 0, "extras": {"script_parameters": "board"}},
                  {"mesh": 1, "extras": {"targetname": "door"}}],
    }
    path.write_text(json.dumps(doc), encoding="utf-8")
    return doc


def test_the_boards_material_is_the_one_the_board_brushes_use(tmp_path):
    assert board_material(_world(tmp_path / "w.gltf")) == "wc/rus_art_floor_wood_barn_sno"


def test_boards_are_reskinned_with_the_maps_texture_at_its_density(tmp_path):
    donor, raw = tmp_path / "donor", tmp_path / "raw"
    _board_glb(donor / "model_export" / "board_01_lod0.glb")
    (donor / "xmodel").mkdir(parents=True)
    (donor / "xmodel" / "board_01.json").write_text(
        json.dumps({"lods": [{"file": "model_export/board_01_lod0.glb"}]}), encoding="utf-8")
    (donor / "materials" / "mc").mkdir(parents=True)
    (donor / "materials" / "mc" / "mtl_p6_wood_plank_rustic01.json").write_text(json.dumps({
        "techniqueSet": "mc_lit_sm_r0c0d0n0", "textures": [
            {"name": "colorMap", "image": "~-gp6_wood_plank_rustic01_c"},
            {"name": "normalMap", "image": "p6_wood_plank_rustic01_n"},
            {"name": "detailMap", "image": "detail_map_wood_grain_n"}]}), encoding="utf-8")
    (raw / "materials" / "wc").mkdir(parents=True)
    (raw / "materials" / "wc" / "rus_art_floor_wood_barn_sno.json").write_text(json.dumps({"textures": [
        {"name": "colorMap", "image": "~-grus_floor_wood_barn_sno_c"},
        {"name": "normalMap", "image": "rus_floor_wood_barn_sno_n"}]}), encoding="utf-8")
    _world(tmp_path / "w.gltf", density=1 / 128)

    skin = write_board_skin(tmp_path / "w.gltf", raw, donor, ["board_01"])

    assert skin.material == "mc/codport_board_rus_art_floor_wood_barn_sno" and skin.models == ["board_01"]
    material = json.loads((raw / "materials" / f"{skin.material}.json").read_text(encoding="utf-8"))
    images = {t["name"]: t["image"] for t in material["textures"]}
    assert images == {"colorMap": "~-grus_floor_wood_barn_sno_c", "normalMap": "rus_floor_wood_barn_sno_n",
                      "detailMap": "detail_map_wood_grain_n"}
    assert material["techniqueSet"] == "mc_lit_sm_r0c0d0n0"
    assert (raw / "xmodel" / "board_01.json").is_file()
    doc, blob = _glb(raw / "model_export" / "board_01_lod0.glb")
    assert doc["materials"][0]["name"] == skin.material
    uv = np.frombuffer(bytes(blob), dtype=np.float32, count=32).reshape(4, 8)[:, 6:8]
    # Grain (v) along the 104-long board at 1/128 per unit; u across its 8 units.
    assert np.allclose(uv[:, 1], [0, 104 / 128, 104 / 128, 0], atol=1e-5)
    assert np.allclose(uv[:, 0] - uv[:, 0].min(), [0, 0, 8 / 128, 8 / 128], atol=1e-5)


def test_a_map_without_board_brushes_keeps_the_stock_boards(tmp_path):
    (tmp_path / "w.gltf").write_text(json.dumps({"nodes": [], "meshes": [], "materials": []}), encoding="utf-8")
    skin = write_board_skin(tmp_path / "w.gltf", tmp_path / "raw", tmp_path / "donor", ["board_01"])
    assert skin.material is None and "no board brushes" in skin.reason
