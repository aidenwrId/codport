"""
A Black Ops (Direct3D 9, shader model 3.0) shader read out of its disassembly.

Black Ops' shader bytecode keeps its constant table (CTAB), so the disassembly names every
parameter and its register -- `WarpAmplitude c6`, `IceMap s1` -- and lists every instruction.
That is what `codport.shaders.translate` turns into Black Ops II HLSL.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from codport.shaders.d3d import disassemble


@dataclass
class Parameter:
    name: str
    register: str     # c5, s1, b0 ...
    size: int
    kind: str = ""    # the declared HLSL type: float, float4, sampler2D ...


@dataclass
class Instruction:
    op: str           # mov, mad, texld ... (without modifiers)
    saturate: bool
    dest: str
    sources: list[str]
    text: str


@dataclass
class Sm3Shader:
    stage: str                                   # "ps" or "vs"
    version: str                                 # ps_3_0
    parameters: list[Parameter] = field(default_factory=list)
    defs: dict[str, tuple[float, float, float, float]] = field(default_factory=dict)
    inputs: dict[str, str] = field(default_factory=dict)      # v0 -> texcoord1 (dcl usage)
    outputs: dict[str, str] = field(default_factory=dict)     # o3 -> texcoord1 (a vertex shader's)
    centroid: set[str] = field(default_factory=set)           # inputs declared _centroid
    samplers: dict[str, str] = field(default_factory=dict)    # s1 -> 2d / cube / volume
    instructions: list[Instruction] = field(default_factory=list)

    def parameter_for(self, register: str) -> Parameter | None:
        kind, index = register[0], int(register[1:])
        for p in self.parameters:
            if p.register[0] == kind and int(p.register[1:]) <= index < int(p.register[1:]) + p.size:
                return p
        return None


_PARAM = re.compile(r"^//\s+(\w+)\s+([csbi]\d+)\s+(\d+)\s*$")
_DECL = re.compile(r"^//\s+(\w+(?:\d(?:x\d)?)?)\s+(\w+)(?:\[\d+\])?;\s*$")


def parse_sm3(text: str) -> Sm3Shader:
    lines = text.splitlines()
    kinds: dict[str, str] = {}
    shader: Sm3Shader | None = None
    params: list[Parameter] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("//"):
            m = _PARAM.match(line)
            if m:
                params.append(Parameter(m.group(1), m.group(2), int(m.group(3))))
                continue
            m = _DECL.match(line)
            if m:
                kinds[m.group(2)] = m.group(1)
            continue
        if shader is None:
            if re.match(r"^(ps|vs)_\d_\d$", line):
                shader = Sm3Shader(stage=line[:2], version=line)
            continue
        op_full, _, rest = line.partition(" ")
        operands = [o.strip() for o in rest.split(",")] if rest else []
        base = op_full.split("_")[0]
        if base == "def":
            shader.defs[operands[0]] = tuple(float(v) for v in operands[1:5])
            continue
        if base == "dcl":
            usage = op_full[4:]
            centroid = "_centroid" in usage
            for modifier in ("_pp", "_centroid"):
                usage = usage.replace(modifier, "")
            reg = operands[0]
            if reg.startswith("s"):
                shader.samplers[reg] = usage or "2d"
            elif reg.startswith("o"):
                shader.outputs[reg.split(".")[0]] = usage
            else:
                shader.inputs[reg.split(".")[0]] = usage
                if centroid:
                    shader.centroid.add(reg.split(".")[0])
            continue
        if base in ("if", "break", "breakc", "setp"):
            base = op_full    # the comparison is part of the opcode: if_ge, if_lt ...
        if base.startswith("if") or base in ("else", "endif", "ret"):
            operands = [""] + operands
        shader.instructions.append(Instruction(base, "_sat" in op_full, operands[0] if operands else "",
                                               operands[1:], line))
    if shader is None:
        raise ValueError("not a shader model 3.0 disassembly")
    for p in params:
        p.kind = kinds.get(p.name, "")
    shader.parameters = params
    return shader


def read_sm3(bytecode: bytes) -> Sm3Shader:
    return parse_sm3(disassemble(bytecode))


def ctab_defaults(bytecode: bytes) -> dict[str, tuple[float, ...]]:
    """
    Each constant's default value from the shader's constant table (D3DXSHADER_CONSTANTINFO
    DefaultValue): what Black Ops' shader was compiled to read when nothing else sets it. The
    disassembly does not print them.
    """
    import struct

    out: dict[str, tuple[float, ...]] = {}
    pos = 4
    while pos + 4 <= len(bytecode):
        token = struct.unpack_from("<I", bytecode, pos)[0]
        if token & 0xFFFF != 0xFFFE:
            break
        length = (token >> 16) & 0x7FFF
        body = bytecode[pos + 4:pos + 4 + length * 4]
        pos += 4 + length * 4
        if body[:4] != b"CTAB":
            continue
        ctab = body[4:]
        count, info = struct.unpack_from("<II", ctab, 12)
        for i in range(count):
            name_off, _set, _index, reg_count, _res, _type, default = struct.unpack_from("<IHHHHII", ctab, info + 20 * i)
            end = ctab.find(b"\0", name_off)
            name = ctab[name_off:end].decode("latin1")
            if default and default + reg_count * 16 <= len(ctab):
                out[name] = struct.unpack_from(f"<{reg_count * 4}f", ctab, default)
    return out
