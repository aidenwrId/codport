"""
A Black Ops shader model 3.0 vertex or pixel shader as shader model 4.0 HLSL, instruction for
instruction, for a 3D technique pass.

`codport.shaders.translate` carries 2D pixel shaders, whose inputs are fixed (the 2D vertex shader's
colour and texture coordinate). A 3D pass carries both of Black Ops' programs, so here the vertex
shader's outputs are the pixel shader's inputs: both stages declare the same `Varyings` struct, one
member per Black Ops usage (texcoord3 -> TEXCOORD3), and each program reads and writes its own
registers through it exactly as it did on Direct3D 9.

Everything a program reads from the engine is resolved by name through a `PassBinder` (see
`codport.shaders.lit`): a constant comes from a flat constant buffer at the byte offset Black Ops
II keeps it at, or from an HLSL expression; a sampler is a texture register, its dimension and an
optional adapter function that turns what Black Ops II stores into what Black Ops read. One binder
serves both programs of a pass, because a technique pass has one argument list for both stages.

Direct3D 9 semantics kept on Direct3D 11: rsq and nrm of zero stay finite (hardware returns a huge
number, not inf, so 0 * rsq(0) is 0), log and pow take |x|, mova rounds to nearest, vPos is the
pixel's integer corner (SV_Position is its centre), and a shadow sampler's texld is a depth
comparison (Black Ops' hardware shadow fetch) -- SampleCmpLevelZero on Black Ops II's comparison
sampler.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

from codport.shaders.sm3 import Instruction, Sm3Shader
from codport.shaders.translate import TranslateError


@dataclass
class Constant:
    """Where a Black Ops constant is read: a flat constant buffer and byte offset, or an expression."""
    buffer: int | None = None
    offset: int = 0
    expr: str | None = None


@dataclass
class Sampler:
    register: int
    dim: str                  # "2d", "3d" or "cube"
    compare: bool = False     # a shadow map: texld compares against coordinate z
    adapter: str = ""         # HLSL function of the fetched float4
    # An HLSL function that does the whole fetch -- f(texture, sampler, float4 coord, float lod), lod < 0
    # for an implicit mip -- for a Black Ops image Black Ops II packs into another (the lightmap atlas).
    # Samplers with a function may share a register.
    function: str = ""
    # Constant buffers the adapter reads (its HLSL names _cb<n> directly: floatZ needs zNear).
    buffers: tuple[int, ...] = ()
    adapter_code: str = ""    # the adapter's HLSL, emitted once where the sampler is used


class PassBinder(Protocol):
    def constant(self, name: str, registers: int) -> Constant: ...
    def sampler(self, name: str, dim: str) -> Sampler: ...
    def buffer_size(self, buffer: int) -> int: ...


#: A Black Ops usage as an HLSL semantic.
def semantic(usage: str) -> str:
    m = re.match(r"^([a-z]+?)(\d*)$", usage)
    if not m:
        raise TranslateError(f"usage {usage!r} has no semantic")
    base, index = m.group(1), m.group(2) or "0"
    names = {"texcoord": "TEXCOORD", "color": "COLOR", "normal": "NORMAL", "tangent": "TANGENT",
             "binormal": "BINORMAL", "blendweight": "BLENDWEIGHT", "blendindices": "BLENDINDICES",
             "fog": "FOG", "psize": "PSIZE"}
    if base not in names:
        raise TranslateError(f"usage {usage!r} has no semantic")
    return f"{names[base]}{index}"


def member(usage: str) -> str:
    return "m_" + usage


def canonical_usage(usage: str) -> str:
    """texcoord and texcoord0 are one usage (so are color and color0)."""
    m = re.match(r"^([a-z]+?)(\d*)$", usage)
    return f"{m.group(1)}{m.group(2) or '0'}" if m else usage


def varyings_struct(usages: list[str], centroid: set[str] | None = None, pixel: bool = False) -> str:
    """The struct both programs of a pass declare; SV_Position first, then every usage in order."""
    centroid = centroid or set()
    lines = ["struct Varyings", "{", "\tfloat4 position : SV_Position;"]
    for u in usages:
        mod = "centroid " if pixel and u in centroid else ""
        lines.append(f"\t{mod}float4 {member(u)} : {semantic(u)};")
    lines += ["};", ""]
    return "\n".join(lines)


def order_usages(usages: set[str]) -> list[str]:
    def key(u: str) -> tuple[str, int]:
        m = re.match(r"^([a-z]+?)(\d+)$", u)
        return (m.group(1), int(m.group(2))) if m else (u, 0)
    return sorted(usages, key=key)


_OPERAND = re.compile(r"^(-)?([a-zA-Z]+)(\d*)(_abs)?(?:\[(a0\.[xyzw])(?:\s*\+\s*(\d+))?\])?(?:\.([xyzw]+))?$")


def _swizzle4(sw: str) -> str:
    sw = sw or "xyzw"
    return (sw + sw[-1] * 4)[:4]


@dataclass
class Stage:
    hlsl: str
    registers: dict[str, int] = field(default_factory=dict)   # sampler name -> texture register
    constants: dict[int, tuple[str, str]] = field(default_factory=dict)   # Black Ops c# -> (name, HLSL read)


#: Black Ops' alpha test modes: the condition on the output alpha that discards the pixel (D3D9 compares
#: the colour's 8-bit alpha against the reference with the state's function).
ALPHA_TESTS = {"gt0": "oC0.a < 0.5 / 255.0", "ge128": "oC0.a < 128.0 / 255.0", "ge255": "oC0.a < 1.0"}


def translate_stage(shader: Sm3Shader, binder: PassBinder, varyings: list[str], *,
                    vertex_inputs: dict[str, str] | None = None, vertex_struct: str = "",
                    prelude: str = "", centroid: set[str] | None = None, alpha_test: str = "") -> Stage:
    """
    One program of a pass as HLSL whose entry point is `main`. A vertex shader reads the vertex
    through `vertex_struct` (struct VertexInput), each Black Ops input usage given by
    `vertex_inputs` as a float4 expression of `IN`; a pixel shader reads `Varyings`.
    """
    vs = shader.stage == "vs"
    lines: list[str] = [f"// codport: translated from a Black Ops shader model 3.0 {'vertex' if vs else 'pixel'} shader.", ""]
    stage = Stage(hlsl="")

    # Samplers.
    sampler_of: dict[str, Sampler] = {}
    ident_of: dict[str, str] = {}
    buffers_needed: set[int] = set()
    used_registers: dict[int, str] = {}
    sampler_of_register: dict[int, Sampler] = {}
    ident_of_register: dict[int, str] = {}
    for reg in sorted(shader.samplers, key=lambda r: int(r[1:])):
        p = shader.parameter_for(reg)
        name = p.name if p else f"sampler{reg[1:]}"
        dim = {"2d": "2d", "volume": "3d", "cube": "cube"}.get(shader.samplers[reg], shader.samplers[reg])
        s = binder.sampler(name, dim)
        shared = s.register in used_registers
        if shared and not (s.function and sampler_of_register[s.register].function):
            raise TranslateError(f"samplers {used_registers[s.register]} and {name} share register {s.register}")
        if not shared:
            used_registers[s.register] = name
            sampler_of_register[s.register] = s
            ident = re.sub(r"\W", "_", name)
            texture_type = {"2d": "Texture2D", "3d": "Texture3D", "cube": "TextureCube"}[s.dim]
            state_type = "SamplerComparisonState" if s.compare else "SamplerState"
            lines += [f"{texture_type} {ident}Texture : register(t{s.register});",
                      f"{state_type} {ident} : register(s{s.register});"]
            ident_of_register[s.register] = ident
        ident = ident_of_register[s.register]
        sampler_of[reg] = s
        buffers_needed.update(s.buffers)
        ident_of[reg] = ident
        stage.registers[name] = s.register

    # Constants.
    const_expr: dict[int, str] = {}
    relative_base: dict[int, tuple[int, int]] = {}   # register -> (buffer, float4 index of that register)
    buffers: set[int] = set(buffers_needed)
    for p in shader.parameters:
        if p.register[0] != "c":
            continue
        src = binder.constant(p.name, p.size)
        first = int(p.register[1:])
        for i in range(p.size):
            if src.expr is not None and src.buffer is not None:
                # A Black Ops II value converted to what Black Ops fed the shader (lit.CONSTANT_TRANSFORMS).
                const_expr[first + i] = f"({src.expr})"
                buffers.add(src.buffer)
            elif src.buffer is not None:
                index, rem = divmod(src.offset, 16)
                sw = "xyzw"[rem // 4:]
                sw = (sw + sw[-1] * 4)[:4] if rem else ""
                const_expr[first + i] = f"_cb{src.buffer}[{index + i}]" + (f".{sw}" if sw else "")
                relative_base[first + i] = (src.buffer, index + i)
                buffers.add(src.buffer)
            else:
                const_expr[first + i] = f"({src.expr})"
    def_regs: dict[int, tuple[float, ...]] = {}
    for reg, vals in shader.defs.items():
        if reg.startswith("c"):
            const_expr[int(reg[1:])] = "float4(" + ", ".join(repr(float(v)) for v in vals) + ")"
            def_regs[int(reg[1:])] = tuple(vals)
    # Literals read by relative address become one static table, first register .. last.
    def_table: tuple[int, int] | None = None
    if def_regs and any("[a0" in o for i in shader.instructions for o in i.sources):
        lo, hi = min(def_regs), max(def_regs)
        rows = [def_regs.get(r, (0.0, 0.0, 0.0, 0.0)) for r in range(lo, hi + 1)]
        def_table = (lo, hi)
        prelude = (prelude + "\n" if prelude else "") + f"static const float4 _codport_defs[{len(rows)}] = {{ " + ", ".join(
            "float4(" + ", ".join(repr(float(v)) for v in row) + ")" for row in rows) + " };"
    for b in sorted(buffers):
        lines += [f"cbuffer CodportBuffer{b} : register(b{b})", "{", f"\tfloat4 _cb{b}[{binder.buffer_size(b)}];", "};"]
    lines.append("")
    if prelude:
        lines += [prelude, ""]
    for code in dict.fromkeys(s.adapter_code for s in sampler_of.values() if s.adapter_code):
        lines += [code, ""]

    # Interface.
    lines.append(varyings_struct(varyings, centroid, pixel=not vs))
    if vs:
        lines += [vertex_struct, "", "Varyings main( VertexInput IN )", "{", "\tVaryings OUT = (Varyings)0;"]
        for reg, usage in sorted(shader.inputs.items(), key=lambda kv: int(kv[0][1:]) if kv[0][1:].isdigit() else 99):
            expr = (vertex_inputs or {}).get(canonical_usage(usage))
            if expr is None:
                raise TranslateError(f"vertex input {reg} ({usage}) has no Black Ops II source")
            lines.append(f"\tfloat4 {reg} = {expr};")
    else:
        outputs = sorted({int(m) for i in shader.instructions for m in re.findall(r"\boC(\d)", i.dest)})
        if outputs and outputs != [0]:
            lines += ["struct PixelOutput", "{"] + [f"\tfloat4 oC{n} : SV_Target{n};" for n in outputs] + ["};", ""]
            lines += ["PixelOutput main( Varyings IN )", "{"]
        else:
            lines += ["float4 main( Varyings IN ) : SV_Target", "{"]
        for n in outputs or [0]:
            lines.append(f"\tfloat4 oC{n} = 0;")
        for reg, usage in shader.inputs.items():
            if reg == "vPos":
                lines.append("\tfloat4 vPos = float4(IN.position.xy - 0.5, 0, 0);")
            elif reg == "vFace":
                raise TranslateError("vFace is not carried")
            else:
                u = canonical_usage(usage)
                if u not in varyings:
                    raise TranslateError(f"pixel input {reg} ({usage}) is not written by the vertex shader")
                lines.append(f"\tfloat4 {reg} = IN.{member(u)};")
    temps = sorted({int(m) for i in shader.instructions for o in [i.dest] + i.sources
                    for m in re.findall(r"\br(\d+)", o)})
    for t in temps:
        lines.append(f"\tfloat4 r{t} = 0;")
    if any("a0" in o for i in shader.instructions for o in [i.dest] + i.sources):
        lines.append("\tint4 a0 = 0;")
    out_member = {reg: ("OUT.position" if usage == "position" else f"OUT.{member(canonical_usage(usage))}")
                  for reg, usage in shader.outputs.items()}

    def operand(op: str) -> tuple[str, str]:
        """(expression of the register, 4-wide swizzle) for a source operand."""
        m = _OPERAND.match(op.strip())
        if not m:
            raise TranslateError(f"operand {op!r} is not understood")
        neg, kind, num, absolute, rel, rel_add, sw = m.groups()
        reg = kind + num
        if kind == "r":
            base = reg
        elif kind == "c":
            n = int(num)
            if rel:
                if n in relative_base:
                    buf, index = relative_base[n]
                    base = f"_cb{buf}[{index} + {int(rel_add or 0)} + {rel}]"
                elif def_table and n in def_regs:
                    # A table of the shader's own literals (Black Ops' particle cloud picks its corner so).
                    base = f"_codport_defs[{n - def_table[0]} + {int(rel_add or 0)} + {rel}]"
                else:
                    raise TranslateError(f"relative constant {op} is not in a constant buffer")
            elif n in const_expr:
                base = const_expr[n]
            else:
                raise TranslateError(f"constant register {reg} is neither defined nor in the constant table")
        elif kind == "v" or reg in ("vPos",):
            if reg not in shader.inputs:
                raise TranslateError(f"input {reg} is not declared")
            base = reg
        elif kind == "oC":
            base = reg
        elif kind == "o":
            base = out_member.get(reg) or ""
            if not base:
                raise TranslateError(f"output {reg} is not declared")
        elif kind == "a":
            base = f"float4({reg})"
        else:
            raise TranslateError(f"unsupported source register {reg}")
        expr = f"({base}).{_swizzle4(sw or '')}"
        if absolute:
            expr = f"abs({expr})"
        if neg:
            expr = f"(-{expr})"
        return expr, _swizzle4(sw or "")

    def src(op: str) -> str:
        return operand(op)[0]

    def dest(op: str) -> tuple[str, str]:
        reg, _, mask = op.partition(".")
        mask = mask or "xyzw"
        if reg.startswith("r") or re.match(r"^oC\d$", reg) or reg == "a0":
            return reg, mask
        if reg.startswith("o") and reg in out_member:
            return out_member[reg], mask
        raise TranslateError(f"unsupported destination {op}")

    def fetch(ins: Instruction) -> str:
        coord_op, sampler_op = ins.sources[0], ins.sources[1]
        reg = sampler_op.split(".")[0]
        if reg not in sampler_of:
            raise TranslateError(f"sampler {reg} is not declared")
        s, ident = sampler_of[reg], ident_of[reg]
        c = src(coord_op)
        n = {"2d": "xy", "3d": "xyz", "cube": "xyz"}[s.dim]
        tex = f"{ident}Texture"
        op = ins.op
        if s.function:
            if op not in ("texld", "texldl", "texldb"):
                raise TranslateError(f"{op} on a packed image")
            lod = f"({c}).w" if op == "texldl" else "-1.0"
            if op == "texldb":
                raise TranslateError("biased fetch from a packed image")
            e = f"{s.function}({tex}, {ident}, {c}, {lod})"
            return f"{s.adapter}({e})" if s.adapter else e
        if s.compare:
            if s.dim != "2d":
                raise TranslateError("only 2D shadow maps are carried")
            if op == "texldp":
                e = f"{tex}.SampleCmpLevelZero({ident}, ({c}).xy / ({c}).w, ({c}).z / ({c}).w).xxxx"
            else:
                e = f"{tex}.SampleCmpLevelZero({ident}, ({c}).xy, ({c}).z).xxxx"
        elif op == "texld":
            e = f"{tex}.Sample({ident}, ({c}).{n})"
        elif op == "texldp":
            e = f"{tex}.Sample({ident}, ({c}).{n} / ({c}).w)" if s.dim != "cube" else f"{tex}.Sample({ident}, ({c}).xyz)"
        elif op == "texldl":
            e = f"{tex}.SampleLevel({ident}, ({c}).{n}, ({c}).w)"
        elif op == "texldb":
            e = f"{tex}.SampleBias({ident}, ({c}).{n}, ({c}).w)"
        elif op == "texldd":
            e = (f"{tex}.SampleGrad({ident}, ({c}).{n}, ({src(ins.sources[2])}).{n}, "
                 f"({src(ins.sources[3])}).{n})")
        else:
            raise TranslateError(f"texture instruction {op}")
        return f"{s.adapter}({e})" if s.adapter else e

    compare_ops = {"gt": ">", "ge": ">=", "lt": "<", "le": "<=", "eq": "==", "ne": "!="}
    depth = 1
    for ins in shader.instructions:
        op = ins.op
        pad = "\t" * depth
        if op.startswith("if_"):
            a, b = (src(o) for o in ins.sources[:2])
            lines.append(f"{pad}if ((({a}).x) {compare_ops[op[3:]]} (({b}).x)) {{\t// {ins.text}")
            depth += 1
            continue
        if op == "else":
            lines.append("\t" * (depth - 1) + "} else {")
            continue
        if op == "endif":
            depth -= 1
            lines.append("\t" * depth + "}")
            continue
        if op == "ret":
            continue
        if op == "texkill":
            reg, _, mask = ins.dest.partition(".")
            lines.append(f"{pad}clip(({src(reg)}).{mask or 'xyzw'});\t// {ins.text}")
            continue
        if op in ("texld", "texldp", "texldl", "texldb", "texldd"):
            e = fetch(ins)
        else:
            s = [src(o) for o in ins.sources]
            if op == "mov" or op == "mova":
                e = s[0]
            elif op in ("add", "mul", "min", "max"):
                e = {"add": f"{s[0]} + {s[1]}", "mul": f"{s[0]} * {s[1]}", "min": f"min({s[0]}, {s[1]})",
                     "max": f"max({s[0]}, {s[1]})"}[op]
            elif op == "mad":
                e = f"{s[0]} * {s[1]} + {s[2]}"
            elif op == "dp2add":
                e = f"(dot(({s[0]}).xy, ({s[1]}).xy) + ({s[2]}).x).xxxx"
            elif op in ("dp3", "dp4"):
                n = "xyz" if op == "dp3" else "xyzw"
                e = f"dot(({s[0]}).{n}, ({s[1]}).{n}).xxxx"
            elif op == "rsq":
                e = f"rsqrt(max(abs(({s[0]}).x), 1.0e-30)).xxxx"
            elif op == "rcp":
                e = f"(1.0 / ({s[0]}).x).xxxx"
            elif op == "exp":
                e = f"exp2(({s[0]}).x).xxxx"
            elif op == "log":
                e = f"log2(abs(({s[0]}).x)).xxxx"
            elif op == "pow":
                e = f"pow(abs(({s[0]}).x), ({s[1]}).x).xxxx"
            elif op == "lrp":
                e = f"lerp({s[2]}, {s[1]}, {s[0]})"
            elif op == "cmp":
                e = f"(({s[0]}) >= 0 ? {s[1]} : {s[2]})"
            elif op == "slt":
                e = f"float4(({s[0]}) < ({s[1]}))"
            elif op == "sge":
                e = f"float4(({s[0]}) >= ({s[1]}))"
            elif op == "frc":
                e = f"frac({s[0]})"
            elif op == "abs":
                e = f"abs({s[0]})"
            elif op == "nrm":
                e = f"(({s[0]}) * rsqrt(max(dot(({s[0]}).xyz, ({s[0]}).xyz), 1.0e-30)))"
            elif op == "dsx":
                e = f"ddx({s[0]})"
            elif op == "dsy":
                e = f"ddy({s[0]})"
            elif op == "sincos":
                e = f"float4(cos(({s[0]}).x), sin(({s[0]}).x), 0, 0)"
            else:
                raise TranslateError(f"instruction {ins.text!r} is not translated")
        target, mask = dest(ins.dest)
        if target == "a0":
            e = f"int4(floor(({e}) + 0.5))"
        elif ins.saturate:
            e = f"saturate({e})"
        lines.append(f"{pad}{target}.{mask} = ({e}).{mask};\t// {ins.text}")
    if depth != 1:
        raise TranslateError("unbalanced if/endif")
    if vs:
        lines += ["\treturn OUT;", "}", ""]
    else:
        # Direct3D 9's fixed-function alpha test, which Black Ops set per material and Black Ops II does in
        # the pixel shader (its t0 sets: discard when alpha < 128/255), on the colour the shader wrote.
        if alpha_test in ALPHA_TESTS:
            lines.append(f"\tif ({ALPHA_TESTS[alpha_test]}) discard;\t// alpha test {alpha_test}")
        elif alpha_test not in ("", "disabled"):
            raise TranslateError(f"alpha test {alpha_test} is not carried")
        # Black Ops drew into an 8-bit target: whatever a shader wrote was clamped to 0..1 before it blended.
        # Black Ops II's is floating point and keeps it. A fogged effect mixes towards fogColor * fogColor.w
        # ((0.96, 1.34, 1.67) on zombie_coast), which Black Ops' target clipped to near white; kept, the
        # V-R11's smoke drew deep blue (2026-10-05 captures). Clamped here, before the frame-unit scale.
        for n in sorted({int(m) for i in shader.instructions for m in re.findall(r"\boC(\d)", i.dest)}):
            lines.append(f"\toC{n} = saturate(oC{n});\t// Black Ops' 8-bit render target")
        scale = float(getattr(binder, "output_scale", 1.0) or 1.0)
        if scale != 1.0 and any(re.search(r"\boC0\b", i.dest) for i in shader.instructions):
            # Black Ops' frame units -> the port's (codport.shaders.lit OUTPUT_SCALE); alpha is not a colour.
            lines.append(f"\toC0.rgb *= {scale!r};\t// the port's frame units")
        outputs = sorted({int(m) for i in shader.instructions for m in re.findall(r"\boC(\d)", i.dest)})
        if outputs and outputs != [0]:
            lines += ["\tPixelOutput OUT;"] + [f"\tOUT.oC{n} = oC{n};" for n in outputs] + ["\treturn OUT;", "}", ""]
        else:
            lines += ["\treturn oC0;", "}", ""]
    stage.hlsl = "\n".join(lines)
    # What each Black Ops constant register reads in the port (tools/diagnostics/gfxcap_compare.py).
    for p in shader.parameters:
        if p.register[0] == "c":
            first = int(p.register[1:])
            for i in range(p.size):
                if first + i in const_expr:
                    stage.constants[first + i] = (p.name + (f"[{i}]" if p.size > 1 else ""), const_expr[first + i])
    return stage
