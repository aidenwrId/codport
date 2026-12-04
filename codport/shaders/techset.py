"""
A Black Ops II technique set around a pixel shader codport compiled, in the layout the OAT linker
loads: `techniquesets/<name>.json` and `shader_bin/ps_<shader>.cso` (vs_ for the vertex shader).

The pass is Black Ops II's own 2D pass, copied from a stock technique set (by default
sw4_2d_ui_mp_blur's): its vertex shader, vertex declaration, the vertex shader's arguments and its
flags; the pixel shader and the pixel shader's arguments are the translation's. Arguments are
ordered by type, buffer and location as the stock ones are, the first as the per-primitive and
the second as the per-object argument (the vertex shader's two matrices), the rest stable.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

from codport.shaders.translate import Binding

#: The 2D technique stock menus and hud draw with, and where its technique set is cached.
TEMPLATE_TECHSET = "sw4_2d_ui_mp_blur_815e1520"
TEMPLATE_ZONE = "code_post_gfx_zm"
TECHNIQUE_2D = 2
#: The vertex shader's own arguments in the template (its world-view-projection matrices).
VERTEX_ARG_TYPES = {3}


def template_root() -> Path:
    from codport.bo2.db import default_cache_path

    return default_cache_path().parent / "techsets" / TEMPLATE_ZONE


def build_techset(name: str, pixel_shader: str, pixel_bytecode: bytes, bindings: list[Binding],
                  zone_raw: Path, template: Path | None = None) -> Path:
    """Write the technique set and its shaders into `zone_raw`; the technique set's path."""
    root = Path(template) if template else template_root()
    base = json.loads((root / "techniquesets" / f"{TEMPLATE_TECHSET}.json").read_text(encoding="utf-8"))
    technique = copy.deepcopy(base["techniques"][TECHNIQUE_2D])
    pass_ = technique["passArray"][0]
    vertex_args = [a for a in pass_["args"] if a["type"] in VERTEX_ARG_TYPES]
    pixel_args = sorted((b.to_json() for b in bindings), key=lambda a: (a["type"], a["buffer"], a["location"]))
    pass_["args"] = vertex_args + pixel_args
    pass_["perPrimArgCount"] = 1
    pass_["perObjArgCount"] = 1
    pass_["stableArgCount"] = len(pass_["args"]) - 2
    pass_["pixelShader"] = {"name": pixel_shader}
    technique["name"] = f"codport_technique_{name}"

    out = copy.deepcopy(base)
    out["name"] = name
    out["techniques"] = [{} for _ in base["techniques"]]
    out["techniques"][TECHNIQUE_2D] = technique

    zone_raw = Path(zone_raw)
    (zone_raw / "techniquesets").mkdir(parents=True, exist_ok=True)
    (zone_raw / "shader_bin").mkdir(parents=True, exist_ok=True)
    path = zone_raw / "techniquesets" / f"{name}.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    (zone_raw / "shader_bin" / f"ps_{pixel_shader}.cso").write_bytes(pixel_bytecode)
    vertex = pass_["vertexShader"]["name"]
    target = zone_raw / "shader_bin" / f"vs_{vertex}.cso"
    if not target.is_file():
        shutil.copy2(root / "shader_bin" / f"vs_{vertex}.cso", target)
    return path
