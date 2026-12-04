"""
Offline check of a 3D shader port (codport.shaders.lit): Black Ops' own vertex and pixel shader and
codport's compiled translation run on the same vertices, constants and textures, and every output
is compared.

Each game is handed its inputs in its own form: Black Ops' packed vertex (half-float texture
coordinate in a UBYTE4, offset-byte normal and tangent) and Black Ops II's (float2, signed bytes as
UNORM); each constant in Black Ops' register and at the Black Ops II buffer offset the port binds;
the reflection probe gamma-encoded for Black Ops and linear for Black Ops II; the shadow map as a
depth comparison in both. Textures are smooth procedural functions of the coordinate, so filtering
and mip level do not matter. A pass passes when every output agrees to 1e-3 (relative above 1).

    python tools/diagnostics/shader_harness.py <extracted dump> <zone_raw materials> [material ...]

Also the gate codport.convert.shader_port runs on every ported pass before a material is rewritten.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np

from codport.shaders import d3d
from codport.shaders.emulate import run_sm3, run_sm4, signatures
from codport.shaders.hlsl3d import canonical_usage, semantic
from codport.shaders.lit import (CODE_SAMPLERS, CONSTANT_ALIASES, CONSTANT_TRANSFORMS, constant_transform, LIGHTMAP_REGISTER, bo2_layout,
                                 MaterialInputs, T6_TECHNIQUES, is_world_decl,
                                 port_pass, t5_candidates)
from codport.shaders.sm3 import read_sm3
from codport.shaders.translate import TranslateError, r_hash

F = np.float32
COMPARE = {n for n, v in CODE_SAMPLERS.items() if v[3]}
PROBE = "reflectionProbeSampler"


def _rng(name: str) -> np.random.Generator:
    return np.random.default_rng(r_hash(name) ^ 0x5EED)


def procedural(name: str, coords: np.ndarray) -> np.ndarray:
    g = _rng("tex:" + name)
    k = coords.shape[1]
    freq = g.uniform(0.5, 3.0, size=(k, 4)).astype(F)
    phase = g.uniform(0, 6.28, size=4).astype(F)
    return (0.5 + 0.5 * np.sin(coords.astype(F) @ freq + phase)).astype(F)


def _coords(dim: str, c: np.ndarray) -> np.ndarray:
    if dim == "2d":
        return c[:, :2]
    v = c[:, :3]
    if dim == "cube":
        v = v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-20)
    return v


# Black Ops' three lightmap images as texel grids, and the atlas the port packs them into. Both games'
# fetches filter the same texels (Black Ops' hardware; the port's shader by hand), so they must agree.
LM_PAGE = 8
_lm = np.random.default_rng(0x11A7)
LM_SEC_RAW = _lm.integers(0, 65536, (2 * LM_PAGE, LM_PAGE)).astype(np.uint16)
LM_SECB_RAW = _lm.integers(0, 2 ** 32, (LM_PAGE, LM_PAGE), dtype=np.uint64).astype(np.uint32)
LM_PRIM_RAW = _lm.integers(0, 256, (2 * LM_PAGE, 2 * LM_PAGE)).astype(np.uint8)
LM_SEC = np.stack([(LM_SEC_RAW >> 11) & 31, (LM_SEC_RAW >> 5) & 63, LM_SEC_RAW & 31], -1) / np.array([31.0, 63.0, 31.0])
LM_SECB = np.stack([LM_SECB_RAW & 0xFFFF, LM_SECB_RAW >> 16], -1) / 65535.0
LM_PRIM = LM_PRIM_RAW[..., None] / 255.0


def _lm_atlas() -> np.ndarray:
    from codport.convert.lightmap_t5 import pack_bo1_lightmaps

    return pack_bo1_lightmaps(LM_SEC_RAW, LM_SECB_RAW, LM_PRIM_RAW)


LM_ATLAS = _lm_atlas()


def bilerp(grid: np.ndarray, uv: np.ndarray) -> np.ndarray:
    """Bilinear filtering of a (H, W, C) texel grid at [0, 1] coordinates, clamped: as the hardware does."""
    h, w = grid.shape[:2]
    xy = uv * np.array([w, h]) - 0.5
    p = np.floor(xy).astype(np.int64)
    f = xy - p
    def at(dx, dy):
        return grid[np.clip(p[:, 1] + dy, 0, h - 1), np.clip(p[:, 0] + dx, 0, w - 1)]
    top = at(0, 0) * (1 - f[:, :1]) + at(1, 0) * f[:, :1]
    bottom = at(0, 1) * (1 - f[:, :1]) + at(1, 1) * f[:, :1]
    return (top * (1 - f[:, 1:2]) + bottom * f[:, 1:2]).astype(F)


def _value(name: str, registers: int) -> np.ndarray:
    return _rng("const:" + CONSTANT_ALIASES.get(name, name)).uniform(0.1, 1, size=(registers, 4)).astype(F)


def _compare(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    """(fraction of lanes that differ, worst relative error)."""
    a, b = np.asarray(a, F), np.asarray(b, F)
    both_nan = np.isnan(a) & np.isnan(b)
    same_inf = np.isinf(a) & np.isinf(b) & (np.sign(a) == np.sign(b))
    err = np.abs(a - b) / np.maximum(1.0, np.abs(a))
    err = np.where(both_nan | same_inf, 0, err)
    err = np.nan_to_num(err, nan=1e9, posinf=1e9)
    bad = (err > 1e-3).any(axis=1)
    return float(bad.mean()), float(err.max())


def check_pass(root: Path, source_pass: dict, template_pass: dict, material: dict, n: int = 256,
               alpha_test: str = "", water_waves: dict | None = None) -> dict:
    ported = port_pass(root, source_pass, template_pass, MaterialInputs(material), alpha_test, water_waves)
    vs_name = source_pass["vertexShader"] if isinstance(source_pass["vertexShader"], str) else source_pass["vertexShader"]["name"]
    ps_name = source_pass["pixelShader"] if isinstance(source_pass["pixelShader"], str) else source_pass["pixelShader"]["name"]
    vs = read_sm3((root / "shader_bin" / f"vs_{vs_name}.cso").read_bytes())
    ps = read_sm3((root / "shader_bin" / f"ps_{ps_name}.cso").read_bytes())
    vtext = d3d.disassemble(ported.shaders[f"vs_{ported.json['vertexShader']['name']}.cso"], d3d.HEX_LITERALS)
    ptext = d3d.disassemble(ported.shaders[f"ps_{ported.json['pixelShader']['name']}.cso"], d3d.HEX_LITERALS)
    binder = ported.binder
    g = np.random.default_rng(1234)

    # Constants: each Black Ops register, and the same value where the port reads it.
    buffers = {b: np.zeros((binder.buffer_size(b), 4), F) for b in (0, 1, 2, 3)}

    def constants_for(shader, stage):
        regs = {}
        binder.stage = stage
        for p in shader.parameters:
            if p.register[0] != "c":
                continue
            loc = binder.constant(p.name, p.size)
            if binder.water_waves is not None and p.name.startswith("postFxControl"):
                # Black Ops' own values for its water waves, at the time the port's gameTime reads.
                game_time = float(_value("gameTime", 1)[0][3])
                val = np.asarray([binder.water_values(game_time)[p.name]], F)
            elif p.name in binder.material_constants:
                val = np.asarray([binder.material_constants[p.name][1]], F)
            else:
                val = _value(p.name, p.size)
            transform = constant_transform(p.name, getattr(binder, "spot", False))
            if transform is not None:
                # Black Ops' value from its own range; Black Ops II's constants are the ones it comes from.
                if transform.negative:
                    val = -np.abs(val)
                if transform.fixed is not None:
                    val = np.asarray([transform.fixed] * p.size, F)
                layout = bo2_layout()["constants"]
                for other, row_value in transform.inverse(val[0]).items():
                    e = layout[other]
                    buffers[e["buffer"]][e["offset"] // 16] = np.asarray(row_value, F)
            for i in range(p.size):
                regs[int(p.register[1:]) + i] = val[i]
                if loc.buffer is not None and transform is None:
                    row, rem = divmod(loc.offset, 16)
                    k = rem // 4
                    buffers[loc.buffer][row + i, k:] = val[i][:4 - k]
        return regs

    vconst, pconst = constants_for(vs, "vs"), constants_for(ps, "ps")
    # Engine constants only an adapter reads: zNear (row 58) and hdrControl0 (row 20).
    buffers[0][58] = _value("zNear", 1)[0]
    if not buffers[0][20].any():
        buffers[0][20] = _value("hdrControl0", 1)[0]
    reg_to_name = {s.register: name for name, s in binder.samplers.items()}

    def tex_bo1(name, dim, coord, op):
        c = coord / coord[:, 3:4] if op == "texldp" and dim != "cube" else coord
        if name == "lightmapSamplerSecondary":
            return np.concatenate([bilerp(LM_SEC, c[:, :2]), np.ones((len(c), 1), F)], 1)
        if name == "lightmapSamplerSecondaryB":
            return np.concatenate([bilerp(LM_SECB, c[:, :2]), np.ones((len(c), 2), F)], 1)
        if name == "lightmapSamplerPrimary":
            z = np.zeros((len(c), 1), F)
            return np.concatenate([z, bilerp(LM_PRIM, c[:, :2]), z, np.ones((len(c), 1), F)], 1)
        if name in COMPARE:
            return np.repeat((c[:, 2:3] <= procedural(name, c[:, :2])[:, :1]).astype(F), 4, 1)
        v = procedural(name, _coords({"volume": "3d"}.get(dim, dim), c))
        if name == PROBE:
            v[:, 3] = 1
        return v

    def tex_bo2(reg, op, coord, ref):
        if reg == LIGHTMAP_REGISTER and binder.uses_lightmap:
            # The packed atlas (lightmap_t5.pack_bo1_lightmaps), fetched texel by texel.
            if op == "resinfo":
                return np.array([LM_PAGE, 3 * LM_PAGE, 1, 1])
            x = np.clip(coord[:, 0], 0, LM_PAGE - 1)
            y = np.clip(coord[:, 1], 0, 3 * LM_PAGE - 1)
            return LM_ATLAS[y, x].astype(F) / 255.0
        name = reg_to_name[reg]
        s = binder.samplers[name]
        if ref is not None:
            return np.repeat((ref[:, None] <= procedural(name, coord[:, :2])[:, :1]).astype(F), 4, 1)
        v = procedural(name, _coords(s.dim, coord))
        if name == PROBE:
            v = np.concatenate([v[:, :3] ** 2, np.ones((len(v), 1), F)], 1)
        elif name == "floatZSampler":
            # Black Ops II's float z holds zNear / depth.
            v = np.repeat(buffers[0][58, 0] / np.maximum(v[:, :1], 1e-6), 4, 1).astype(F)
        elif name == "refractMap":
            # ... and its frame reads linear as t^2 * hdrControl0.z (Black Ops: t^2 / hdrControl0.x).
            hdr = buffers[0][20]
            v = np.concatenate([v[:, :3] / np.sqrt(hdr[2] * hdr[0]), v[:, 3:]], 1).astype(F)
        return v

    # Vertices, in each game's form.
    pos = np.concatenate([g.uniform(-50, 50, (n, 3)), g.choice([-1.0, 1.0], (n, 1))], 1).astype(F)
    color = g.uniform(0, 1, (n, 4)).astype(F)
    uv = g.uniform(-2, 2, (n, 2)).astype(np.float16)
    h = uv.view(np.uint16).astype(np.int64)
    uv_bo1 = np.stack([h[:, 1] & 255, h[:, 1] >> 8, h[:, 0] & 255, h[:, 0] >> 8], 1).astype(F)

    def packed():
        s = g.integers(-127, 128, (n, 3))
        v = ((s & 255) / 255.0).astype(F)
        decoded = np.where(v >= 0.5, v * 2 - 2, v * 2)
        return np.concatenate([v, np.zeros((n, 1), F)], 1), np.concatenate([(decoded + 1) * 127, np.full((n, 1), 63)], 1).astype(F)

    normal2, normal1 = packed()
    tangent2, tangent1 = packed()
    lmap = g.uniform(0, 1, (n, 2)).astype(F)
    world = is_world_decl(template_pass)
    if world:
        uv_bo1 = np.concatenate([uv.astype(F), lmap], 1)
    by_usage1 = {"position0": pos, "color0": color, "texcoord0": uv_bo1, "normal0": normal1, "texcoord2": tangent1,
                 "blendweight0": np.zeros((n, 4), F)}
    by_sem2 = {"POSITION0": pos, "COLOR0": color, "TEXCOORD0": np.concatenate([uv.astype(F), np.zeros((n, 2), F)], 1),
               "TEXCOORD1": np.concatenate([lmap, np.zeros((n, 2), F)], 1),
               "NORMAL0": normal2, "TEXCOORD2": tangent2}
    vin1 = {r: by_usage1[canonical_usage(u)] for r, u in vs.inputs.items()}
    sig_in, sig_out = signatures(vtext)
    vin2 = {r: by_sem2[s] for r, s in sig_in.items()}
    out1 = run_sm3(vs, n, vconst, vin1, tex_bo1)
    out2 = run_sm4(vtext, n, buffers, vin2, tex_bo2)
    result = {"vs": {}, "ps": {}}
    sem_reg2 = {s: r for r, s in sig_out.items()}
    for reg, usage in vs.outputs.items():
        sem = "SV_Position0" if usage == "position" else semantic(canonical_usage(usage))
        a = out1.get(reg, np.zeros((n, 4), F))
        b = out2.get(sem_reg2.get(sem, -1), np.zeros((n, 4), F))
        result["vs"][usage] = _compare(a, b)

    # Pixels: the same interpolants for both.
    sig_in, _ = signatures(ptext)
    # Each game's interpolants are what its own vertex shader wrote (as the rasteriser hands them on).
    usage_reg1 = {canonical_usage(u): r for r, u in vs.outputs.items()}
    data1 = {u: out1.get(usage_reg1.get(u, ""), np.zeros((n, 4), F)) for u in ported.varyings}
    data2 = {u: out2.get(sem_reg2.get(semantic(u), -1), np.zeros((n, 4), F)) for u in ported.varyings}
    pix = np.floor(g.uniform(0, 1024, (n, 2))).astype(F)
    pin1 = {}
    for r, u in ps.inputs.items():
        if r == "vPos":
            pin1[r] = np.concatenate([pix, np.zeros((n, 2), F)], 1)
        else:
            pin1[r] = data1[canonical_usage(u)]
    sem_of = {semantic(u): u for u in ported.varyings}
    pin2 = {}
    for r, s in sig_in.items():
        if s == "SV_Position0":
            pin2[r] = np.concatenate([pix + 0.5, np.zeros((n, 2), F)], 1)
        elif s in sem_of:
            pin2[r] = data2[sem_of[s]]
    p1 = run_sm3(ps, n, pconst, pin1, tex_bo1)
    p2 = run_sm4(ptext, n, buffers, pin2, tex_bo2)
    c1 = p1.get("oC0", np.zeros((n, 4), F))
    # The port takes Black Ops' colour into its own frame units (codport.shaders.lit OUTPUT_SCALE).
    # Black Ops' 8-bit render target clamped what it wrote; the port clamps the same before its scale.
    expected = np.clip(np.nan_to_num(np.array(c1, F), nan=0.0), 0.0, 1.0)
    expected[:, :3] *= float(getattr(binder, "output_scale", 1.0) or 1.0)
    result["ps"]["oC0"] = _compare(expected, p2.get(0, np.zeros((n, 4), F)))
    result["finite"] = float(np.isfinite(c1).all(axis=1).mean())
    result["ok"] = all(v[0] == 0 for part in ("vs", "ps") for v in result[part].values())
    return result


def main() -> int:
    root = Path(sys.argv[1])
    materials_bo2 = Path(sys.argv[2])
    names = sys.argv[3:]
    from codport.bo2.db import stock_techset_roots

    stock = {}
    for r in stock_techset_roots():
        for p in Path(r).glob("*/techniquesets/*.json"):
            stock.setdefault(p.stem, p)
    files = sorted(materials_bo2.rglob("*.json")) if not names else [next(materials_bo2.rglob(f"{n}.json")) for n in names]
    from collections import Counter
    reasons = Counter()
    totals = {"passes": 0, "ok": 0, "failed": 0, "not_ported": 0}
    seen = set()
    for f in files:
        bo2 = json.loads(f.read_text(encoding="utf-8"))
        rel = f.relative_to(materials_bo2).with_suffix("").as_posix()
        src_file = next((root / "materials").glob(f"**/{Path(rel).name}.json"), None)
        tpl_file = stock.get(bo2.get("techniqueSet", ""))
        if src_file is None or tpl_file is None:
            continue
        src = json.loads(src_file.read_text(encoding="utf-8"))
        ts = src.get("techniqueSet", "")
        src_ts_file = root / "techniquesets" / f"{ts}.json"
        if not src_ts_file.is_file():
            continue
        src_ts = json.loads(src_ts_file.read_text(encoding="utf-8"))
        tpl = json.loads(tpl_file.read_text(encoding="utf-8"))
        for t6 in (4, 5, 6, 13, 7, 0, 1):
            tpl_t = (tpl.get("techniques") or [None] * 36)[t6]
            if not tpl_t:
                continue
            chosen = next((i for i in t5_candidates(t6) if i < len(src_ts["techniques"]) and src_ts["techniques"][i]), None)
            if chosen is None:
                continue
            sp = src_ts["techniques"][chosen]["passArray"][0]
            key = (json.dumps(sp, sort_keys=True), tpl_file.stem, json.dumps(src.get("constants"), sort_keys=True))
            if key in seen:
                continue
            seen.add(key)
            totals["passes"] += 1
            try:
                r = check_pass(root, sp, tpl_t["passArray"][0], src)
            except (TranslateError, d3d.ShaderCompileError, KeyError, OSError, ValueError) as exc:
                totals["not_ported"] += 1
                reasons[re.sub(r"[A-Z][A-Za-z_]*\d*|\d+", "#", str(exc).splitlines()[0])[:90] + " | " + str(exc).splitlines()[0][:60]] += 1
                if names:
                    print(f"{rel} {T6_TECHNIQUES[t6]}: not ported: {str(exc).splitlines()[0][:150]}")
                continue
            if r["ok"]:
                totals["ok"] += 1
            else:
                totals["failed"] += 1
                print(f"MISMATCH {rel} [{ts}] {T6_TECHNIQUES[t6]}: "
                      + ", ".join(f"{k}={v[0]:.2f}/{v[1]:.3g}" for part in ("vs", "ps") for k, v in r[part].items() if v[0]))
            if names:
                print(f"{rel} {T6_TECHNIQUES[t6]}: {'ok' if r['ok'] else 'MISMATCH'} {r}")
    for why, count in reasons.most_common(40):
        print(f"{count:5d}  {why}")
    print(totals)
    return 0 if totals["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
