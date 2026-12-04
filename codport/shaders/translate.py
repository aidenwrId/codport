"""
A Black Ops shader model 3.0 pixel shader as Black Ops II HLSL (shader model 4.0), with the
bindings a Black Ops II technique set needs for it.

The translation is instruction for instruction: every Black Ops temporary is a float4, every
instruction is the same arithmetic on the same components (the source swizzles, the destination
write mask, the _sat modifier, negation), `def` constants are literals, and the constant table's
names decide where each parameter comes from on Black Ops II:

* a sampler named `ResolvedScene...` / `ResolvedPostSun...` is the engine's copy of the frame
  (code textures 10 / 9, as sw4_2d_reticule_wa2000 and sw4_2d_afterlife bind them);
* any other sampler is a material texture, bound by R_HashString of its name;
* a constant the Black Ops material defines is a material constant in $Globals (cb2), bound by
  R_HashString of its name, each in its own 16 bytes after gameTime;
* a code constant is taken from `code_constants` -- by default `scriptVector0` is the vertex
  colour's alpha, which for a 2D material is the hud element's alpha.

Read out of Black Ops II's own 2D shaders (sw4_2d_ui_mp_blur, sw4_2d_afterlife): the 2D vertex
shader hands the pixel shader the vertex colour as TEXCOORD0 and the texture coordinate as
TEXCOORD1; code samplers are argument type 4, material textures type 2 (location: sampler slot
<< 8 | texture slot), code constants type 5, material constants type 6.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from codport.shaders.sm3 import Instruction, Sm3Shader


def r_hash(name: str) -> int:
    """Black Ops II's R_HashString, which names material textures and constants in technique sets."""
    h = 0
    for ch in name:
        h = ((h * 33) ^ (ord(ch) | 0x20)) & 0xFFFFFFFF
    return h


#: Engine textures by sampler name prefix: Black Ops II's code texture index.
CODE_TEXTURES = {"ResolvedScene": 10, "ResolvedPostSun": 9}
#: $Globals gameTime, bound as Black Ops II's 2D shaders bind it (type 5, buffer 2, offset 0).
GAME_TIME = 16777241


@dataclass
class Binding:
    """One technique-set argument."""
    type: int
    buffer: int
    location: int
    size: int
    value: int

    def to_json(self) -> dict:
        return {"buffer": self.buffer, "location": self.location, "size": self.size, "type": self.type,
                "u": {"value": self.value}}


@dataclass
class Translation:
    hlsl: str
    bindings: list[Binding] = field(default_factory=list)
    material_textures: list[str] = field(default_factory=list)
    material_constants: list[str] = field(default_factory=list)


class TranslateError(ValueError):
    pass


_COMPONENTS = "xyzw"


def _swizzle4(sw: str) -> str:
    sw = sw or "xyzw"
    return (sw + sw[-1] * 4)[:4]


def translate_pixel_shader(shader: Sm3Shader, material_constants: set[str],
                           code_constants: dict[str, str] | None = None,
                           input_semantics: dict[str, str] | None = None,
                           buffer_constants: dict[str, tuple[int, int, int]] | None = None) -> Translation:
    """
    `shader` as ps_4_0 HLSL. `material_constants` names the constant-table parameters that are the
    material's own (the rest must be in `code_constants`, name -> HLSL float4 expression).
    `input_semantics` maps a Black Ops input usage (texcoord1, color) to a member of the pixel
    input: by default texcoord1 is the 2D texture coordinate and color the vertex colour.
    `buffer_constants` binds a code constant where Black Ops II's own shaders read it: name ->
    (constant buffer, byte offset, code constant id); a filter pass reads the constants its script
    sets (`set_filter_pass_constant`) as scriptVector0.. in PerObjectConsts.
    """
    buffer_constants = dict(buffer_constants or {})
    if shader.stage != "ps":
        raise TranslateError("only pixel shaders are translated")
    code_constants = dict({"scriptVector0": "IN.color.aaaa"}, **(code_constants or {}))
    inputs = dict({"texcoord": "float4(IN.uv, 0, 0)", "texcoord0": "float4(IN.uv, 0, 0)",
                   "texcoord1": "float4(IN.uv, 0, 0)", "color": "IN.color", "color0": "IN.color"},
                  **(input_semantics or {}))
    out = Translation(hlsl="")
    lines: list[str] = ["// codport: translated from a Black Ops shader model 3.0 pixel shader.", ""]

    # Samplers: material textures from slot 1 up, engine textures after them.
    sampler_expr: dict[str, str] = {}
    slot = 1
    code_samplers = []
    for reg in sorted(shader.samplers, key=lambda r: int(r[1:])):
        p = shader.parameter_for(reg)
        name = p.name if p else f"sampler{reg[1:]}"
        code = next((idx for prefix, idx in CODE_TEXTURES.items() if name.startswith(prefix)), None)
        if code is not None:
            code_samplers.append((reg, name, code))
            continue
        ident = re.sub(r"\W", "_", name)
        lines += [f"Texture2D {ident}Texture : register(t{slot});", f"SamplerState {ident} : register(s{slot});"]
        sampler_expr[reg] = f"{ident}Texture|{ident}"
        out.bindings.append(Binding(2, 0, (slot << 8) | slot, 1, r_hash(name)))
        out.material_textures.append(name)
        slot += 1
    for reg, name, code in code_samplers:
        ident = re.sub(r"\W", "_", name)
        lines += [f"Texture2D {ident}Texture : register(t{slot});", f"SamplerState {ident} : register(s{slot});"]
        sampler_expr[reg] = f"{ident}Texture|{ident}"
        out.bindings.append(Binding(4, 0, (slot << 8) | slot, 1, code))
        slot += 1

    # Constants: the material's in $Globals (cb2) after gameTime; code constants as expressions.
    const_expr: dict[str, str] = {}
    buffered: list[tuple[int, int, str]] = []
    globals_lines = ["cbuffer CodportMaterial : register(b2)", "{", "\tfloat4 gameTime;"]
    offset = 16
    for p in shader.parameters:
        if p.register[0] != "c":
            continue
        ident = re.sub(r"\W", "_", p.name)
        if p.name in material_constants:
            globals_lines.append(f"\tfloat4 {ident};")
            out.bindings.append(Binding(6, 2, offset, 16, r_hash(p.name)))
            out.material_constants.append(p.name)
            offset += 16
            expr = ident
        elif p.name in buffer_constants:
            buffer, at, value = buffer_constants[p.name]
            buffered.append((buffer, at, ident))
            out.bindings.append(Binding(5, buffer, at, 16, value))
            expr = ident
        elif p.name in code_constants:
            expr = f"({code_constants[p.name]})"
        else:
            raise TranslateError(f"no Black Ops II source for code constant {p.name}")
        for i in range(p.size):
            const_expr[f"c{int(p.register[1:]) + i}"] = expr
    globals_lines.append("};")
    out.bindings.insert(0, Binding(5, 2, 0, 16, GAME_TIME))
    lines += [""] + globals_lines + [""]
    for buffer in sorted({b for b, _, _ in buffered}):
        members = sorted((at, ident) for b, at, ident in buffered if b == buffer)
        block = [f"cbuffer CodportCode{buffer} : register(b{buffer})", "{"]
        cursor = 0
        for at, ident in members:
            if at > cursor:
                block.append(f"\tfloat4 _codport_pad{buffer}_{cursor // 16}[{(at - cursor) // 16}];")
            block.append(f"\tfloat4 {ident};")
            cursor = at + 16
        lines += block + ["};", ""]
    for reg, vals in shader.defs.items():
        const_expr[reg] = "float4(" + ", ".join(repr(float(v)) for v in vals) + ")"

    lines += ["struct PixelInput", "{", "\tfloat4 color : TEXCOORD0;", "\tfloat2 uv : TEXCOORD1;", "};", "",
              "float4 main( PixelInput IN ) : SV_Target", "{"]
    temps = sorted({int(m) for i in shader.instructions for o in [i.dest] + i.sources
                    for m in re.findall(r"\br(\d+)", o)})
    for t in temps:
        lines.append(f"\tfloat4 r{t} = 0;")
    lines.append("\tfloat4 oC0 = 0;")

    def source(op: str) -> str:
        neg = op.startswith("-")
        op = op.lstrip("-")
        reg, _, sw = op.partition(".")
        absolute = reg.endswith("_abs")
        reg = reg.replace("_abs", "")
        if reg.startswith("r") or reg == "oC0":
            base = reg
        elif reg.startswith("c"):
            if reg not in const_expr:
                raise TranslateError(f"constant register {reg} is neither defined nor in the constant table")
            base = const_expr[reg]
        elif reg.startswith("v"):
            usage = shader.inputs.get(reg, "")
            if usage not in inputs:
                raise TranslateError(f"input {reg} ({usage}) has no Black Ops II source")
            base = inputs[usage]
        else:
            raise TranslateError(f"unsupported source register {reg}")
        expr = f"({base}).{_swizzle4(sw)}"
        if absolute:
            expr = f"abs({expr})"
        return f"(-{expr})" if neg else expr

    def sample(ins: Instruction, level: bool = False) -> str:
        reg = ins.sources[1].split(".")[0]
        tex, samp = sampler_expr[reg].split("|")
        coord = source(ins.sources[0])
        if level:
            return f"{tex}.SampleLevel({samp}, {coord}.xy, {coord}.w)"
        return f"{tex}.Sample({samp}, {coord}.xy)"

    for ins in shader.instructions:
        s = [source(o) for o in ins.sources if not re.match(r"^s\d+$", o)] if ins.op not in ("texld", "texldl", "texldb") else []
        op = ins.op
        if op == "mov":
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
            # Direct3D 9 hardware takes rsq(0) as a huge finite number, so 0 * rsq(0) is 0; on Direct3D
            # 11 it is inf and 0 * inf is NaN (the frost shader normalises a zero gradient on flat frost).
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
            e = f"float4(normalize(({s[0]}).xyz), 0)"
        elif op == "dsx":
            e = f"ddx({s[0]})"
        elif op == "dsy":
            e = f"ddy({s[0]})"
        elif op == "sincos":
            e = f"float4(cos(({s[0]}).x), sin(({s[0]}).x), 0, 0)"
        elif op == "texld":
            e = sample(ins)
        elif op == "texldl":
            e = sample(ins, level=True)
        elif op == "texkill":
            lines.append(f"\tclip(({source(ins.dest)}).xyz);")
            continue
        else:
            raise TranslateError(f"instruction {ins.text!r} is not translated")
        if ins.saturate:
            e = f"saturate({e})"
        reg, _, mask = ins.dest.partition(".")
        mask = mask or "xyzw"
        if reg not in ("oC0",) and not reg.startswith("r"):
            raise TranslateError(f"unsupported destination {ins.dest}")
        lines.append(f"\t{reg}.{mask} = ({e}).{mask};\t// {ins.text}")
    lines += ["\treturn oC0;", "}", ""]
    out.hlsl = "\n".join(lines)
    return out
