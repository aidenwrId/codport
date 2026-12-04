"""
A Black Ops 2D material carried to Black Ops II with its own shader.

Black Ops II has no counterpart for some of Black Ops' screen effects -- the frost filter's
`sw4_2d_frost` warps the frame through the frost -- so the material's pixel shader is read out of
the source dump, translated (`codport.shaders.translate`), compiled with Windows' HLSL compiler and
wrapped in a Black Ops II 2D technique set (`codport.shaders.techset`). The material keeps its own
textures and constants: their names hash to what both games' technique sets bind (R_HashString).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from codport.shaders import d3d
from codport.shaders.sm3 import read_sm3
from codport.shaders.techset import build_techset
from codport.shaders.translate import r_hash, translate_pixel_shader

#: Where Black Ops II's filter shaders read their script constants: scriptVector0 in PerObjectConsts
#: (cb1, offset 368), code constant 16777385 -- as Origins' zombie blood filter
#: (`sw4_2d_tomb_blood_741zj908`) binds it.
FILTER_PASS_CONSTANTS = {"scriptVector0": (1, 368, 16777385)}


@dataclass
class PortedShaderMaterial:
    material: str
    techset: str
    pixel_shader: str
    images: dict[str, str]          # image name in the material -> source image name
    hlsl: str


def _source_pixel_shader(extracted: Path, techset: str) -> str | None:
    path = Path(extracted) / "techniquesets" / f"{techset}.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    for technique in data.get("techniques") or []:
        for p in (technique or {}).get("passArray") or []:
            shader = p.get("pixelShader")
            if isinstance(shader, dict):
                shader = shader.get("name")
            if shader:
                return shader
    return None


def port_2d_material(source_material: str, extracted: Path, zone_raw: Path, name: str,
                     image_names: dict[str, str] | None = None,
                     filter_pass: bool = False, techset_name: str | None = None) -> PortedShaderMaterial:
    """
    Black Ops' 2D material `source_material` as the Black Ops II material `name`, drawn by a
    technique set of the same name. `image_names` renames the material's images (source -> port).
    Raises ValueError (or d3d.ShaderCompileError) when it cannot be carried.

    A `filter_pass` material is drawn by Black Ops II's post-process filters
    (`set_filter_pass_material`) -- under the HUD, as Black Ops drew its filters -- and reads the
    constants its script sets as scriptVector0, where a HUD element's would read its alpha.
    """
    extracted = Path(extracted)
    src = json.loads((extracted / "materials" / f"{source_material}.json").read_text(encoding="utf-8"))
    techset = src.get("techniqueSet") or ""
    ps_name = _source_pixel_shader(extracted, techset)
    if not ps_name:
        raise ValueError(f"{source_material}: no pixel shader for technique set {techset}")
    bytecode = (extracted / "shader_bin" / f"ps_{ps_name}.cso").read_bytes()
    shader = read_sm3(bytecode)

    constant_hashes = {c.get("nameHash") for c in src.get("constants") or []}
    material_constants = {p.name for p in shader.parameters
                          if p.register[0] == "c" and r_hash(p.name) in constant_hashes}
    translation = translate_pixel_shader(
        shader, material_constants,
        buffer_constants=FILTER_PASS_CONSTANTS if filter_pass else None)
    compiled = d3d.compile_hlsl(translation.hlsl, "main", "ps_4_0", name=f"{name}.hlsl")
    # The technique set may be named apart from the material: one the game looks up by a fixed name
    # (generic_filter_frost) is still drawn by a codport_ technique set, the kind the zone embeds.
    techset_name = techset_name or name
    pixel_shader = f"codport_shader_{techset_name}.hlsl"
    build_techset(techset_name, pixel_shader, compiled, translation.bindings, zone_raw)

    # The material: the source's textures and constants by name, drawn opaque over the frame as
    # Black Ops' own (the shader outputs the whole frame, warped and frosted).
    image_names = image_names or {}
    by_hash = {r_hash(n): n for n in translation.material_textures}
    textures, images = [], {}
    for t in src.get("textures") or []:
        texture_name = by_hash.get(t.get("nameHash"))
        if not texture_name:
            continue
        image = image_names.get(t["image"], t["image"])
        images[image] = t["image"]
        textures.append({"image": image, "isMatureContent": False, "name": texture_name,
                         "samplerState": t.get("samplerState") or {}, "semantic": "2D"})
    constants = []
    for c in src.get("constants") or []:
        match = next((n for n in translation.material_constants if r_hash(n) == c.get("nameHash")), None)
        if match:
            constants.append({"name": match, "literal": list(c.get("literal") or [0, 0, 0, 0])})
    material = {
        "$schema": "http://openassettools.dev/schema/material.v1.json",
        "_game": "t6", "_type": "material", "_version": 1,
        "cameraRegion": "none", "constants": constants, "contents": 1, "gameFlags": [],
        "layeredSurfaceTypes": 536870912, "sortKey": 4, "stateFlags": 0, "surfaceFlags": 0,
        "surfaceTypeBits": 0, "textureAtlas": {"columns": 1, "rows": 1},
        "techniqueSet": techset_name,
        "stateBits": [{
            "alphaTest": "disabled", "blendOpAlpha": "disabled", "blendOpRgb": "disabled",
            "colorWriteAlpha": True, "colorWriteRgb": True, "cullFace": "back", "depthTest": "disabled",
            "depthWrite": False, "dstBlendAlpha": "zero", "dstBlendRgb": "zero", "polygonOffset": "offset0",
            "polymodeLine": False, "srcBlendAlpha": "one", "srcBlendRgb": "one",
        }],
        "stateBitsEntry": [-1, -1, 0] + [-1] * 33,
        "textures": textures,
    }
    (Path(zone_raw) / "materials").mkdir(parents=True, exist_ok=True)
    (Path(zone_raw) / "materials" / f"{name}.json").write_text(json.dumps(material, indent=4), encoding="utf-8")
    return PortedShaderMaterial(material=name, techset=techset_name, pixel_shader=pixel_shader, images=images,
                                hlsl=translation.hlsl)
