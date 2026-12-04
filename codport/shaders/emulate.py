"""
Two small shader interpreters, to check a port offline: Black Ops' shader model 3.0 program (read by
`codport.shaders.sm3`) and the shader model 4.0 program codport compiled for it (read from its
disassembly) run on the same inputs, many lanes at once, and their outputs are compared.

Textures are the caller's: a function of (sampler name or register, dimension, coordinates) that
returns one float4 per lane, so both programs can be handed the same procedural images in the form
each game stores them (see `tools/diagnostics/shader_harness.py`). Derivatives read as zero.
"""

from __future__ import annotations

import re
from typing import Callable

import numpy as np

from codport.shaders.sm3 import Sm3Shader

F = np.float32
_COMP = {"x": 0, "y": 1, "z": 2, "w": 3, "r": 0, "g": 1, "b": 2, "a": 3}


def _sw(s: str | None) -> list[int]:
    s = s or "xyzw"
    s = (s + s[-1] * 4)[:4]
    return [_COMP[c] for c in s]


def _mask(s: str | None) -> list[int]:
    return [_COMP[c] for c in (s or "xyzw")]


class _Masks:
    def __init__(self, n: int):
        self.stack = [np.ones(n, dtype=bool)]

    @property
    def active(self) -> np.ndarray:
        return self.stack[-1]

    def push(self, cond: np.ndarray) -> None:
        self.stack.append(self.stack[-1] & cond)
        self._last = cond

    def flip(self) -> None:
        cur = self.stack.pop()
        parent = self.stack[-1]
        self.stack.append(parent & ~cur)

    def pop(self) -> None:
        self.stack.pop()


# ---------------------------------------------------------------------------------------------------
# Shader model 3.0

_SM3_OPERAND = re.compile(r"^(-)?([a-zA-Z]+)(\d*)(_abs)?(?:\[(a0)\.([xyzw])(?:\s*\+\s*(\d+))?\])?(?:\.([xyzw]+))?$")

Sm3Texture = Callable[[str, str, np.ndarray, str], np.ndarray]


def run_sm3(shader: Sm3Shader, n: int, constants: dict[int, np.ndarray], inputs: dict[str, np.ndarray],
            texture: Sm3Texture) -> dict[str, np.ndarray]:
    """
    Run `shader` on `n` lanes. `constants` maps a c register to its float4 (defs are the shader's own);
    `inputs` maps an input register (v0, vPos) to [n, 4]. Returns every output register written
    (o0.., oC0..), [n, 4].
    """
    regs: dict[str, np.ndarray] = {}
    const = {k: np.asarray(v, dtype=F).reshape(4) for k, v in constants.items()}
    for reg, vals in shader.defs.items():
        if reg.startswith("c"):
            const[int(reg[1:])] = np.asarray(vals, dtype=F)
    a0 = np.zeros((n, 4), dtype=np.int64)
    masks = _Masks(n)
    names = {}
    for reg in shader.samplers:
        p = shader.parameter_for(reg)
        names[reg] = (p.name if p else reg, shader.samplers[reg])

    def read(op: str) -> np.ndarray:
        m = _SM3_OPERAND.match(op.strip())
        if not m:
            raise ValueError(f"operand {op}")
        neg, kind, num, absolute, rel, rel_comp, rel_add, sw = m.groups()
        reg = kind + num
        if kind == "c":
            if rel:
                idx = int(num) + int(rel_add or 0) + a0[:, _COMP[rel_comp]]
                v = np.stack([const.get(int(i), np.zeros(4, F)) for i in idx])
            else:
                v = np.broadcast_to(const.get(int(num), np.zeros(4, F)), (n, 4))
        elif kind == "a":
            v = a0.astype(F)
        elif reg in inputs:
            v = inputs[reg]
        else:
            v = regs.get(reg, np.zeros((n, 4), F))
        v = np.asarray(v, dtype=F)[:, _sw(sw)]
        if absolute:
            v = np.abs(v)
        return -v if neg else v

    def write(dest: str, value: np.ndarray, sat: bool) -> None:
        nonlocal a0
        reg, _, mask = dest.partition(".")
        value = np.asarray(value, dtype=F)
        if sat:
            value = np.clip(value, 0, 1)
        comps = _mask(mask)
        act = masks.active
        if reg == "a0":
            cur = a0
            new = np.floor(value + 0.5).astype(np.int64)
        else:
            cur = regs.setdefault(reg, np.zeros((n, 4), F))
            new = value
        for c in comps:
            cur[act, c] = new[act, c]

    with np.errstate(all="ignore"):
        for ins in shader.instructions:
            op = ins.op
            if op.startswith("if_"):
                a, b = read(ins.sources[0])[:, 0], read(ins.sources[1])[:, 0]
                cmp = {"gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b, "eq": a == b, "ne": a != b}[op[3:]]
                masks.push(cmp)
                continue
            if op == "else":
                masks.flip()
                continue
            if op == "endif":
                masks.pop()
                continue
            if op == "ret":
                continue
            if op == "texkill":
                continue
            if op in ("texld", "texldp", "texldl", "texldb", "texldd"):
                coord = read(ins.sources[0])
                name, dim = names[ins.sources[1].split(".")[0]]
                write(ins.dest, texture(name, dim, coord, op), ins.saturate)
                continue
            s = [read(o) for o in ins.sources]
            x = lambda i: s[i][:, 0:1]  # noqa: E731
            if op in ("mov", "mova"):
                v = s[0]
            elif op == "add":
                v = s[0] + s[1]
            elif op == "mul":
                v = s[0] * s[1]
            elif op == "mad":
                v = s[0] * s[1] + s[2]
            elif op == "min":
                v = np.minimum(s[0], s[1])
            elif op == "max":
                v = np.maximum(s[0], s[1])
            elif op == "dp3":
                v = np.repeat((s[0][:, :3] * s[1][:, :3]).sum(1, keepdims=True), 4, 1)
            elif op == "dp4":
                v = np.repeat((s[0] * s[1]).sum(1, keepdims=True), 4, 1)
            elif op == "dp2add":
                v = np.repeat((s[0][:, :2] * s[1][:, :2]).sum(1, keepdims=True) + x(2), 4, 1)
            elif op == "rsq":
                v = np.repeat(1 / np.sqrt(np.maximum(np.abs(x(0)), F(1e-30))), 4, 1)
            elif op == "rcp":
                v = np.repeat(1 / x(0), 4, 1)
            elif op == "exp":
                v = np.repeat(np.exp2(x(0)), 4, 1)
            elif op == "log":
                v = np.repeat(np.log2(np.abs(x(0))), 4, 1)
            elif op == "pow":
                v = np.repeat(np.power(np.abs(x(0)), x(1)), 4, 1)
            elif op == "lrp":
                v = s[0] * s[1] + (1 - s[0]) * s[2]
            elif op == "cmp":
                v = np.where(s[0] >= 0, s[1], s[2])
            elif op == "slt":
                v = (s[0] < s[1]).astype(F)
            elif op == "sge":
                v = (s[0] >= s[1]).astype(F)
            elif op == "frc":
                v = s[0] - np.floor(s[0])
            elif op == "abs":
                v = np.abs(s[0])
            elif op == "nrm":
                f = 1 / np.sqrt(np.maximum((s[0][:, :3] ** 2).sum(1, keepdims=True), F(1e-30)))
                v = s[0] * f
            elif op in ("dsx", "dsy"):
                v = np.zeros_like(s[0])
            elif op == "sincos":
                v = np.concatenate([np.cos(x(0)), np.sin(x(0)), np.zeros((n, 2), F)], 1)
            else:
                raise ValueError(f"sm3 op {ins.text}")
            write(ins.dest, v, ins.saturate)
    return {k: v for k, v in regs.items() if k.startswith("o")}


# ---------------------------------------------------------------------------------------------------
# Shader model 4.0 (the subset fxc emits for the translations)

def _split_operands(rest: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in rest:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


_SIG = re.compile(r"^//\s+(\w+)\s+(\d+)\s+([xyzw]+)\s+(\d+)\s+(\w+)\s+(\w+)")


def signatures(text: str) -> tuple[dict[int, str], dict[int, str]]:
    """Input and output signatures: register -> SEMANTICindex."""
    ins, outs, cur = {}, {}, None
    for line in text.splitlines():
        if line.startswith("// Input signature"):
            cur = ins
        elif line.startswith("// Output signature"):
            cur = outs
        elif cur is not None:
            m = _SIG.match(line)
            if m and m.group(1) != "Name":
                cur[int(m.group(4))] = f"{m.group(1)}{m.group(2)}"
    return ins, outs


Sm4Texture = Callable[[int, str, np.ndarray, str, np.ndarray | None], np.ndarray]


def _literal(body: str) -> np.ndarray:
    vals = [v.strip() for v in body.split(",")]
    out = np.zeros(4, dtype=np.uint32)
    for i, v in enumerate(vals):
        if re.match(r"^-?0x[0-9a-fA-F]+$", v):
            out[i] = np.uint32(int(v, 16) & 0xFFFFFFFF)
        elif re.match(r"^-?\d+$", v):
            out[i] = np.uint32(int(v) & 0xFFFFFFFF)
        else:
            out[i] = np.float32(float(v)).view(np.uint32)
    if len(vals) == 1:
        out[1:] = out[0]
    return out.view(np.float32)


def run_sm4(text: str, n: int, buffers: dict[int, np.ndarray], inputs: dict[int, np.ndarray],
            texture: Sm4Texture) -> dict[int, np.ndarray]:
    """
    Run a vs_4_0 / ps_4_0 disassembly on `n` lanes. `buffers` maps a constant buffer to [size, 4]
    float32; `inputs` maps an input register to [n, 4]. Returns the output registers, [n, 4].
    `texture(register, op, coords, reference)` returns [n, 4].
    """
    regs: dict[str, np.ndarray] = {}
    outs: dict[int, np.ndarray] = {}
    masks = _Masks(n)
    body = [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("//")]
    # dcl_immediateConstantBuffer { {a, b, c, d}, ... } spans lines: take its rows, drop them from the body.
    icb = np.zeros((0, 4), F)
    joined = "\n".join(body)
    m_icb = re.search(r"dcl_immediateConstantBuffer\s*\{(.*?)\}\s*\}", joined, flags=re.S)
    if m_icb:
        rows = re.findall(r"\{([^{}]*)\}", m_icb.group(1) + "}")
        icb = np.stack([_literal(r) for r in rows]) if rows else icb
        joined = joined.replace(m_icb.group(0), "dcl_immediateConstantBuffer")
        body = joined.splitlines()

    def lanes(v) -> np.ndarray:
        return np.broadcast_to(np.asarray(v, dtype=F), (n, 4)).copy()

    def read(op: str) -> np.ndarray:
        op = op.strip()
        neg = op.startswith("-")
        op = op.lstrip("-")
        absolute = op.startswith("|")
        op = op.strip("|")
        if op.startswith("l("):
            v = lanes(_literal(op[2:op.rindex(")")]))
            sw = op[op.rindex(")") + 1:].lstrip(".") or None
        else:
            m_i = re.match(r"^icb\[(r\d+)\.([xyzw])\s*\+\s*(\d+)\](?:\.([xyzw]+))?$", op)
            m = None if m_i else re.match(r"^(cb)(\d+)\[(.+?)\](?:\.([xyzw]+))?$", op)
            if m_i:
                idx = regs[m_i.group(1)][:, _COMP[m_i.group(2)]].view(np.int32) + int(m_i.group(3))
                v = np.stack([icb[i] if 0 <= i < len(icb) else np.zeros(4, F) for i in idx])
                sw = m_i.group(4)
            elif m:
                idx = m.group(3)
                buf = buffers.get(int(m.group(2)))
                mm = re.match(r"^(r\d+)\.([xyzw])\s*\+\s*(\d+)$", idx)
                if mm:
                    offs = regs[mm.group(1)][:, _COMP[mm.group(2)]].view(np.int32) + int(mm.group(3))
                    v = np.stack([buf[i] if buf is not None and 0 <= i < len(buf) else np.zeros(4, F) for i in offs])
                else:
                    i = int(idx)
                    v = lanes(buf[i] if buf is not None and i < len(buf) else np.zeros(4, F))
                sw = m.group(4)
            else:
                reg, _, sw = op.partition(".")
                if reg.startswith("v"):
                    v = np.asarray(inputs.get(int(reg[1:]), np.zeros((n, 4), F)), dtype=F)
                else:
                    v = regs.get(reg, np.zeros((n, 4), F))
                sw = sw or None
        v = np.asarray(v, dtype=F)[:, _sw(sw)]
        if absolute:
            v = np.abs(v)
        return -v if neg else v

    def write(dest: str, value: np.ndarray, sat: bool) -> None:
        reg, _, mask = dest.partition(".")
        if reg == "null":
            return
        value = np.asarray(value, dtype=F)
        if sat:
            value = np.clip(value, 0, 1)
        if reg.startswith("o"):
            cur = outs.setdefault(int(reg[1:]), np.zeros((n, 4), F))
        else:
            cur = regs.setdefault(reg, np.zeros((n, 4), F))
        act = masks.active
        for c in _mask(mask):
            cur[act, c] = value[act, c]

    u = lambda v: v.view(np.uint32)   # noqa: E731
    i32 = lambda v: v.view(np.int32)  # noqa: E731
    fb = lambda b: np.where(b, np.uint32(0xFFFFFFFF), np.uint32(0)).view(F)  # noqa: E731

    with np.errstate(all="ignore"):
        for line in body:
            if line.startswith(("vs_", "ps_", "dcl_")):
                continue
            head, _, rest = line.partition(" ")
            parts = head.split("_")
            sat = "sat" in parts
            opc = "_".join(p for p in parts if p != "sat")
            ops = _split_operands(rest)
            if opc in ("if_nz", "if_z"):
                c = u(read(ops[0])[:, 0]) != 0
                masks.push(c if opc == "if_nz" else ~c)
                continue
            if opc == "else":
                masks.flip()
                continue
            if opc == "endif":
                masks.pop()
                continue
            if opc in ("ret", "discard_nz", "discard_z"):
                continue
            if opc in ("ld", "resinfo_uint", "resinfo"):
                # Texel fetch at integer coordinates, and the texture's size: texture(register, op, int coords).
                res = ops[2]
                reg = int(re.match(r"t(\d+)", res).group(1))
                res_sw = res.partition(".")[2] or None
                if opc == "ld":
                    coord = read(ops[1]).view(np.int32)
                    val = np.asarray(texture(reg, "ld", coord, None), dtype=F)[:, _sw(res_sw)]
                else:
                    dims = np.asarray(texture(reg, "resinfo", None, None), dtype=np.float64).reshape(4)
                    raw = dims.astype(np.uint32).view(F) if opc == "resinfo_uint" else dims.astype(F)
                    val = lanes(raw)[:, _sw(res_sw)]
                write(ops[0], val, sat)
                continue
            if opc.startswith("sample"):
                coord = read(ops[1])
                res = ops[2]
                reg = int(re.match(r"t(\d+)", res).group(1))
                res_sw = res.partition(".")[2] or None
                ref = read(ops[4])[:, 0] if opc.startswith("sample_c") else None
                val = np.asarray(texture(reg, opc, coord, ref), dtype=F)[:, _sw(res_sw)]
                write(ops[0], val, sat)
                continue
            if opc == "sincos":
                src = read(ops[2])
                write(ops[0], np.sin(src), sat)
                write(ops[1], np.cos(src), sat)
                continue
            s = [read(o) for o in ops[1:]]
            if opc == "mov":
                v = s[0]
            elif opc == "movc":
                v = np.where(u(s[0]) != 0, s[1], s[2])
            elif opc == "add":
                v = s[0] + s[1]
            elif opc == "mul":
                v = s[0] * s[1]
            elif opc == "mad":
                v = s[0] * s[1] + s[2]
            elif opc == "div":
                v = s[0] / s[1]
            elif opc in ("dp2", "dp3", "dp4"):
                k = int(opc[2])
                v = np.repeat((s[0][:, :k] * s[1][:, :k]).sum(1, keepdims=True), 4, 1)
            elif opc == "rsq":
                v = 1 / np.sqrt(s[0])
            elif opc == "sqrt":
                v = np.sqrt(s[0])
            elif opc == "exp":
                v = np.exp2(s[0])
            elif opc == "log":
                v = np.log2(s[0])
            elif opc == "max":
                v = np.maximum(s[0], s[1])
            elif opc == "min":
                v = np.minimum(s[0], s[1])
            elif opc == "frc":
                v = s[0] - np.floor(s[0])
            elif opc == "round_ni":
                v = np.floor(s[0])
            elif opc == "round_pi":
                v = np.ceil(s[0])
            elif opc == "round_z":
                v = np.trunc(s[0])
            elif opc == "round_ne":
                v = np.round(s[0])
            elif opc in ("lt", "ge", "eq", "ne"):
                v = fb({"lt": s[0] < s[1], "ge": s[0] >= s[1], "eq": s[0] == s[1], "ne": s[0] != s[1]}[opc])
            elif opc in ("ilt", "ige", "ieq", "ine"):
                a, b = i32(s[0]), i32(s[1])
                v = fb({"ilt": a < b, "ige": a >= b, "ieq": a == b, "ine": a != b}[opc])
            elif opc in ("ult", "uge"):
                v = fb(u(s[0]) < u(s[1]) if opc == "ult" else u(s[0]) >= u(s[1]))
            elif opc == "and":
                v = (u(s[0]) & u(s[1])).view(F)
            elif opc == "or":
                v = (u(s[0]) | u(s[1])).view(F)
            elif opc == "xor":
                v = (u(s[0]) ^ u(s[1])).view(F)
            elif opc == "not":
                v = (~u(s[0])).view(F)
            elif opc == "iadd":
                v = (i32(s[0]) + i32(s[1])).astype(np.int32).view(F)
            elif opc == "imad":
                v = (i32(s[0]) * i32(s[1]) + i32(s[2])).astype(np.int32).view(F)
            elif opc == "imul":
                v = (i32(s[0]) * i32(s[1])).astype(np.int32).view(F)
            elif opc == "ineg":
                v = (-i32(s[0])).astype(np.int32).view(F)
            elif opc == "ishl":
                v = (u(s[0]) << (u(s[1]) & 31)).astype(np.uint32).view(F)
            elif opc == "ushr":
                v = (u(s[0]) >> (u(s[1]) & 31)).astype(np.uint32).view(F)
            elif opc == "ishr":
                v = (i32(s[0]) >> (u(s[1]) & 31).astype(np.int32)).astype(np.int32).view(F)
            elif opc in ("imax", "imin"):
                v = (np.maximum if opc == "imax" else np.minimum)(i32(s[0]), i32(s[1])).view(F)
            elif opc in ("umax", "umin"):
                v = (np.maximum if opc == "umax" else np.minimum)(u(s[0]), u(s[1])).view(F)
            elif opc == "ftoi":
                v = np.trunc(s[0]).astype(np.int64).astype(np.int32).view(F)
            elif opc == "ftou":
                v = np.trunc(np.maximum(s[0], 0)).astype(np.int64).astype(np.uint32).view(F)
            elif opc == "itof":
                v = i32(s[0]).astype(F)
            elif opc == "utof":
                v = u(s[0]).astype(F)
            elif opc in ("deriv_rtx", "deriv_rty"):
                v = np.zeros_like(s[0])
            else:
                raise ValueError(f"sm4 op {line}")
            write(ops[0], v, sat)
    return outs
