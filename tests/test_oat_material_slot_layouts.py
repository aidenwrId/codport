"""
Reading a dump whose first material uses a hash-slot shader must not break the next one.

Regression (2026-09-25, v51 convert): the slot table for `mc_sw4_3d_dual_auto_blend` was bound to
the name `layout`, shadowing the dump layout, and the next material's `layout.materials` raised
"'NoneType' object has no attribute 'materials'".
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from codport.codir.material import Semantic
from codport.codir.asset import CodirPackage
from codport.core.errors import FindingLog
from codport.plugins.oat import SOURCE_SLOT_LAYOUTS, _DumpLayout
from codport.plugins.treyarch import T5Plugin


def _write(root, name, techset, textures):
    path = root / "materials" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"_type": "material", "techniqueSet": techset, "textures": textures}))


def test_materials_after_a_hash_slot_shader_are_still_read(tmp_path):
    colour_hash = next(h for h, s in SOURCE_SLOT_LAYOUTS["mc_sw4_3d_dual_auto_blend"].items() if s is Semantic.COLOR)
    _write(tmp_path, "mc/a_blend", "mc_sw4_3d_dual_auto_blend", [{"nameHash": colour_hash, "image": "ice_c"}])
    _write(tmp_path, "mc/b_plain", "mc_l_sm_r0c0", [{"name": "colorMap", "semantic": "colorMap", "image": "wood_c"}])
    pkg = CodirPackage()
    progress = SimpleNamespace(progress=lambda *a, **k: None)
    T5Plugin()._ingest_materials(_DumpLayout(tmp_path), pkg, FindingLog(), SimpleNamespace(progress=progress))
    assert set(pkg.materials) == {"mc/a_blend", "mc/b_plain"}
    assert pkg.materials["mc/a_blend"].textures[0].semantic is Semantic.COLOR


def test_a_2d_texture_is_read_by_its_slot(tmp_path):
    # zombie_coast v71: Black Ops types a HUD material's texture `2D`; read as unknown, the reticles,
    # HUD icons and scope overlays bound `$white` and drew as white squares.
    _write(tmp_path, "reticle_side_small", "2d",
           [{"name": "colorMap", "semantic": "2D", "image": "side_small"}])
    pkg = CodirPackage()
    progress = SimpleNamespace(progress=lambda *a, **k: None)
    T5Plugin()._ingest_materials(_DumpLayout(tmp_path), pkg, FindingLog(), SimpleNamespace(progress=progress))
    binding = pkg.materials["reticle_side_small"].textures[0]
    assert binding.semantic is Semantic.COLOR and binding.image == "side_small"
