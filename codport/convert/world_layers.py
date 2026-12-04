"""
Black Ops' layered world surfaces, drawn in Black Ops II as a base surface plus one blended copy per layer.

Black Ops compiles terrain blends into generated world materials, `*10n_11n(wc/rock:wc/snow_blend)`,
drawn by one `layer_lmap` shader (`l_sm_r0c0n0s0x0_b1c1n1s1`). Measured in its own shaders
(zombie_coast's `pimp_shader_layer_lmap_*`, disassembled):

* layer k is mixed over what is below it, `lrp(colorMap{k}.a * weight_k, layer_k, below)`, layer 1
  first, then layer 2;
* the weights are the vertex colour: layer 1 in `COLOR0.y`, layer 2 in `COLOR0.z` (the vertex shader
  copies `COLOR0.xy` into `TEXCOORD6.xy`; the 3-layer pixel shader reads `v0.y` and `v0.z`). The
  vertex colour is `D3DDECLTYPE_D3DCOLOR` (OpenBLOPS `s_streamSourceInfo`), stored B, G, R, A, so
  layer 1's weight is byte 1 and layer 2's byte 0;
* each extra layer has its own texture coordinates in the world's vertex layer data (stream 1:
  `gfx_vld.bin`), at the surface's `vertexLayerData` byte offset: a `FLOAT2` for a 2-layer material,
  a `FLOAT4` (layer 1 in xy, layer 2 in zw) for a 3-layer one, followed by a 4-byte normal transform
  (`UBYTE4N`) per layer that has a normal map. zombie_coast's 1,652 layered surfaces measure 8, 12,
  16, 20 and 24 bytes per vertex, as this predicts.

Black Ops II has layered world shaders of its own, but links them from a second vertex stream the
world compiler does not write. Its single-layer blend shader (`wpc_lit_sm_b0c0n0s0`) computes the
same mix one layer at a time -- premultiplied, `colorMap.a * vertex alpha` -- and so does its
multiply decal (`lerp(1, colorMap, colorMap.a * vertex alpha)`). So a layered surface is emitted as
its base layer, untinted, and then each layer as a coplanar copy with that layer's material, its
own UVs and its weight in vertex alpha, drawn after the base (litTrans) and offset in depth as stock
blend layers are.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

#: `*10n_11n(wc/a:wc/b)`: the generated material's key, then its layers, base first.
_LAYERED = re.compile(r"^\*([^(]+)\((.*)\)$")

#: Layer k's weight: the byte of the Black Ops vertex colour (B, G, R, A in memory) its shader reads.
WEIGHT_BYTE: dict[int, int] = {1: 1, 2: 0}

#: Byte offset of layer k's texture coordinates in its vertex layer record.
UV_OFFSET: dict[int, int] = {1: 0, 2: 8}


@dataclass(frozen=True)
class LayerSpec:
    """One layer of a layered world material, as its generated technique set names it."""

    index: int
    kind: str
    """b blend, m multiply, t alpha test, r replace (the base)."""
    has_normal: bool


#: World at War's layered world materials name no layers, only the generated key: `*15_17`.
_WAW_LAYERED = re.compile(r"^\*(\d+n?(?:_\d+n?)+)$")


def layered_parts(name: str) -> tuple[str, list[str]] | None:
    """
    (generated key, layers base first) of a layered world material name, else None.

    World at War names only the key (`*15_17`, one number per layer); its layers live only inside the
    generated material, so they are named `wc/codport_layer_<key>_<k>` and synthesized from its slots
    (Nuketown, 2026-10-05: 503 of 669 world materials, the whole map's blends, were dropped).
    """
    waw = _WAW_LAYERED.match(name)
    if waw:
        key = waw.group(1)
        count = len(key.split("_"))
        return key, [f"wc/codport_layer_{key}_{k}" for k in range(count)]
    match = _LAYERED.match(name)
    if not match:
        return None
    layers = [part for part in match.group(2).split(":") if part]
    return (match.group(1), layers) if len(layers) >= 2 else None


def generated_material(name: str) -> str | None:
    """The asset name OpenAssetTools dumps a layered material under: `generated/_10n_11n`."""
    parts = layered_parts(name)
    return f"generated/_{parts[0]}" if parts else None


def layer_specs(techset: str) -> list[LayerSpec]:
    """
    Parse a Black Ops layered technique set: `l_sm_r0c0n0s0x0_b1c1n1s1_b2c2n2s2` ->
    base r, then layer 1 and 2 blends with normal maps. Empty when it is not one.
    """
    segments = techset.lower().split("_")
    if len(segments) < 4 or segments[0] not in ("l", "wc") or "sm" not in segments[:3]:
        return []
    layer_segments = segments[segments.index("sm") + 1:]
    specs: list[LayerSpec] = []
    for index, segment in enumerate(layer_segments):
        match = re.match(rf"([a-z])({index})", segment)
        if not match:
            return []
        specs.append(LayerSpec(index=index, kind=match.group(1), has_normal=f"n{index}" in segment))
    return specs if len(specs) >= 2 else []


def layer_stride(specs: list[LayerSpec]) -> int | None:
    """Bytes per vertex of the layer record, or None for a layer count this does not know."""
    extra = [s for s in specs if s.index >= 1]
    if len(extra) == 1:
        uv = 8
    elif len(extra) == 2:
        uv = 16
    else:
        return None
    # The first normal-mapped layer's tangent frame is the vertex's own; each later normal-mapped
    # layer carries a transform into it. With a normal-mapped base that is every layer's normal
    # map; without one, one fewer (`l_sm_r0c0s0_b1c1n1s1`: 8 bytes, `..._b2c2n2s2`: 20).
    normal_layers = sum(1 for s in specs if s.has_normal)
    return uv + 4 * max(0, normal_layers - 1)


# ---------------------------------------------------------------------------
# layer materials
# ---------------------------------------------------------------------------

#: A layer's Black Ops technique set when it is drawn on its own, by layer kind.
_STANDALONE_TECHSET = {"b": "wc_l_sm_b0c0{n}s0", "m": "wc_unlitdecalblend_multiply"}


def _synthesize_base_layer(materials_dir: Path, name: str, base: str, generated: dict,
                           by_techset: dict[str, dict]) -> str | None:
    """
    The base layer of a layered world material, when the dump has no copy of it.

    zombie_coast's glacier rock (`wc/rus_ter_glacier_rock_clean`) and wall vent exist only inside the
    materials that blend snow over them; without a base the surfaces fell back to their snow layer
    (v88: "2 layered world materials were reduced"). The base's own textures are the generated
    material's unsuffixed slots, its technique set the layered one's first segment
    (`l_sm_r0c0n0s0_b1c1n1s1` -> `wc_l_sm_r0c0n0s0`), its render state a real material's with it.
    """
    target = materials_dir / f"{base}.json"
    if target.exists():
        return None
    segments = str(generated.get("techniqueSet", "")).lower().split("_")
    if "sm" not in segments[:3]:
        return None
    first = segments[segments.index("sm") + 1]
    template = by_techset.get(f"wc_l_sm_{first}") or by_techset.get(f"l_sm_{first}")
    if template is None:
        # The nearest opaque world material: same base letters, fewest extra ones.
        candidates = sorted((t for t in by_techset if t.startswith("wc_l_sm_r0c0")), key=len)
        template = by_techset.get(candidates[0]) if candidates else None
    if template is None:
        return None
    textures = [dict(t) for t in generated.get("textures") or []
                if str(t.get("name", "")) in ("colorMap", "normalMap", "specularMap")]
    if not any(t["name"] == "colorMap" for t in textures):
        return None
    constants = [dict(c) for c in generated.get("constants") or []
                 if str(c.get("name", "")) in ("colorTint", "envMapParms")]
    material = {key: value for key, value in template.items() if key not in ("textures", "constants")}
    material.update(techniqueSet=template.get("techniqueSet"), textures=textures, constants=constants,
                    codportSynthesized=f"layer 0 of {name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(material, indent=1), encoding="utf-8")
    return base


def synthesize_layer_materials(materials_dir: Path, world_materials: list[str]) -> list[str]:
    """
    Write a standalone Black Ops material for every layer of a layered world material that the
    dump has no copy of: some layers exist only inside the generated materials that blend them.

    The layer's own textures (`colorMap{k}`, `normalMap{k}`, `specularMap{k}`) and constants are
    taken from the generated material and renamed to slot 0; the render state is a real material's
    with the same standalone technique set, so the blend is read the way every other one is.
    Returns the materials written.
    """
    materials_dir = Path(materials_dir)
    by_techset: dict[str, dict] = {}
    for path in materials_dir.rglob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("_type") == "material" and data.get("stateBits"):
            by_techset.setdefault(str(data.get("techniqueSet", "")).lower(), data)

    written: list[str] = []
    for name in world_materials:
        parts = layered_parts(name)
        if parts is None:
            continue
        generated_path = materials_dir / "generated" / f"_{parts[0]}.json"
        try:
            generated = json.loads(generated_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        specs = layer_specs(str(generated.get("techniqueSet", "")))
        base = _synthesize_base_layer(materials_dir, name, parts[1][0], generated, by_techset)
        if base:
            written.append(base)
        for spec, layer in zip(specs[1:], parts[1][1:]):
            target = materials_dir / f"{layer}.json"
            if target.exists() or spec.kind not in _STANDALONE_TECHSET:
                continue
            techset = _STANDALONE_TECHSET[spec.kind].format(n="n0" if spec.has_normal else "")
            template = by_techset.get(techset)
            if template is None:
                continue
            suffix = str(spec.index)
            textures = []
            for texture in generated.get("textures") or []:
                slot = str(texture.get("name", ""))
                if slot.endswith(suffix) and slot[:-1] in ("colorMap", "normalMap", "specularMap"):
                    textures.append(dict(texture, name=slot[:-1]))
            if not any(t["name"] == "colorMap" for t in textures):
                continue
            constants = []
            for constant in generated.get("constants") or []:
                cname = str(constant.get("name", ""))
                if cname.endswith(suffix) and cname[:-1] in ("colorTint", "envMapParms"):
                    constants.append(dict(constant, name=cname[:-1]))
            material = {key: value for key, value in template.items() if key not in ("textures", "constants")}
            material.update(
                techniqueSet=template.get("techniqueSet"),
                textures=textures,
                constants=constants,
                codportSynthesized=f"layer {spec.index} of {name}",
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(material, indent=1), encoding="utf-8")
            written.append(layer)
    return written
