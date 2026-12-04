"""
Generate the Black Ops -> Black Ops II weapon conversion for the OpenAssetTools fork.

Black Ops and Black Ops II describe a weapon with the same two structures, `WeaponVariantDef`
and `WeaponDef`, and mostly the same member names (both are Treyarch's; Black Ops II grew
attachments, camos and a few dozen fields). This reads both games' `*_Assets.h` and writes one C++
file that copies every member present in both under the same name:

* numbers, bools, strings and fixed arrays as they are;
* asset pointers (`XModel*`, `FxEffectDef*`, `Material*`) as the same pointer -- the Black Ops II
  weapon writer only reads each asset's name, which both games keep as its first member;
* enums through their enumerator names (`WEAPTYPE_BULLET` is `WEAPTYPE_BULLET` in both), never by
  value, since the lists differ;
* the index-mapped arrays by enumerator name as well: animations (`weapAnimFiles_t`), hit
  locations (`hitLocation_t`) and surface types (`materialSurfType_t`).

Members only one game has are listed in the generated file's header comment, so what is not carried
is on record.

    python tools/oat-gen/gen_weapon_t5_to_t6.py
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OAT = ROOT / "vendor" / "oat-src" / "src"
T5_HEADER = OAT / "Common" / "Game" / "T5" / "T5_Assets.h"
T6_HEADER = OAT / "Common" / "Game" / "T6" / "T6_Assets.h"
OUT = OAT / "ObjWriting" / "Game" / "T5" / "Weapon" / "WeaponConvertT5ToT6.cpp"

#: Asset types the Black Ops II weapon writer only names: safe to pass through as the same pointer.
NAMED_ASSETS = {"XModel", "FxEffectDef", "Material"}
PRIMITIVES = {"int", "float", "bool", "unsigned int", "uint16_t", "char", "vec3_t", "vec2_t", "short",
              "unsigned char", "uint8_t", "int16_t", "uint32_t", "int32_t", "const char*"}
MEMBER = re.compile(r"^\s*(const char\*|const char\*\*|unsigned int|[\w:]+\**)\s+(\**)(\w+)\s*((?:\[\s*\w+\s*\])*)\s*;")


def struct_body(text: str, name: str) -> list[str]:
    match = re.search(rf"^(\s*)struct {name}\s*\n\1\{{\n(.*?)^\1\}};", text, re.S | re.M)
    if not match:
        raise SystemExit(f"struct {name} not found")
    lines, depth = [], 0
    for line in match.group(2).splitlines():
        stripped = line.strip()
        if stripped.startswith("{"):
            depth += 1
            continue
        if stripped.startswith("}"):
            depth -= 1
            continue
        if depth == 0:
            lines.append(line)
    return lines


def members(text: str, name: str) -> dict[str, tuple[str, str]]:
    """name -> (type, array dims) of a struct's direct members."""
    out: dict[str, tuple[str, str]] = {}
    for line in struct_body(text, name):
        line = re.sub(r"//.*$", "", line)
        match = MEMBER.match(line)
        if not match:
            continue
        kind, stars, member, dims = match.groups()
        out[member] = ((kind + stars).replace(" *", "*"), dims.replace(" ", ""))
    return out


def enum(text: str, name: str) -> dict[str, int] | None:
    """Enumerator name -> value, honouring explicit values (Black Ops II's are not in order)."""
    match = re.search(rf"enum {name}\s*\n\s*\{{(.*?)\}};", text, re.S)
    if not match:
        return None
    values: dict[str, int] = {}
    current = -1
    for part in re.sub(r"//[^\n]*", "", match.group(1)).split(","):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            key, value = (p.strip() for p in part.split("=", 1))
            try:
                current = int(value, 0)
            except ValueError:
                current = values.get(value, current + 1)
        else:
            key = part
            current += 1
        values.setdefault(key, current)
    return values


def main() -> None:
    t5 = T5_HEADER.read_text(encoding="utf-8", errors="replace")
    t6 = T6_HEADER.read_text(encoding="utf-8", errors="replace")
    code: list[str] = []
    skipped: list[str] = []
    enums_used: set[str] = set()

    def convert(struct: str, source_var: str, target_var: str) -> None:
        a, b = members(t5, struct), members(t6, struct)
        for member, (kind6, dims6) in b.items():
            if member not in a:
                skipped.append(f"{struct}.{member}: Black Ops II only")
                continue
            kind5, dims5 = a[member]
            base5, base6 = kind5.rstrip("*"), kind6.rstrip("*")
            stars5, stars6 = kind5.count("*"), kind6.count("*")
            src, dst = f"{source_var}.{member}", f"{target_var}.{member}"
            vectors = {"vec3_t": "[3]", "vec2_t": "[2]"}
            if (kind5 == "float" and kind6 in vectors and dims5 == vectors[kind6] and not dims6) or (
                    kind6 == "float" and kind5 in vectors and dims6 == vectors[kind5] and not dims5):
                code.append(f"    std::memcpy(&{dst}, &{src}, sizeof(float) * {(vectors.get(kind6) or vectors[kind5])[1]});")
                continue
            if dims5 or dims6:
                if dims5 and dims6 and kind5 == kind6 and kind5 in PRIMITIVES | {"const char*"}:
                    n5 = dims5.strip("[]")
                    n6 = dims6.strip("[]")
                    code.append(f"    CopyArray({dst}, {src}, std::min(std::extent_v<decltype({dst})>, std::extent_v<decltype({src})>));")
                    continue
                skipped.append(f"{struct}.{member}: array {kind5}{dims5} -> {kind6}{dims6}")
                continue
            if kind5 == kind6 and (kind5 in PRIMITIVES or kind5.endswith("_t*") is False and kind5 in PRIMITIVES):
                code.append(f"    {dst} = {src};")
                continue
            if stars5 == stars6 and stars5 >= 1 and base5 == base6 and base5 in NAMED_ASSETS:
                code.append(f"    {dst} = reinterpret_cast<decltype({dst})>({src});")
                continue
            if kind5 == kind6 and stars5 == 1 and base5 in {"vec2_t", "float", "uint16_t"}:
                # Pointers into arrays the full definition owns (knots, bounces, hide tags): same data.
                code.append(f"    {dst} = reinterpret_cast<decltype({dst})>({src});")
                continue
            if stars5 == 0 and stars6 == 0 and base5 == base6:
                values5, values6 = enum(t5, base5), enum(t6, base6)
                if values5 is not None and values6 is not None:
                    enums_used.add(base5)
                    code.append(f"    {dst} = static_cast<T6::{base6}>(Map_{base5}(static_cast<int>({src})));")
                    continue
            skipped.append(f"{struct}.{member}: {kind5} -> {kind6}")

    code.append("void ConvertWeaponDef(const T5::WeaponDef& in, T6::WeaponDef& out)\n{")
    convert("WeaponDef", "in", "out")
    enums_used.add("PenetrateType")
    code.extend([
        "",
        "    // Black Ops II's header spells this member `penetrateTWeaponAttachmentype`.",
        "    out.penetrateTWeaponAttachmentype = static_cast<T6::PenetrateType>(Map_PenetrateType(static_cast<int>(in.penetrateType)));",
        "",
        "    // Damage: Black Ops has a near and a far value with a linear fall-off between them; Black Ops II",
        "    // six steps, the first and last of which are those two (its own field table: `damage` is",
        "    // damage[0], `minDamage` damage[5], `maxDamageRange` damageRange[0], `minDamageRange`",
        "    // damageRange[5]). The four between are filled on Black Ops' straight line.",
        "    for (auto i = 0; i < 6; i++)",
        "    {",
        "        const auto t = static_cast<float>(i) / 5.0f;",
        "        out.damage[i] = static_cast<int>(static_cast<float>(in.damage) + (static_cast<float>(in.minDamage) - static_cast<float>(in.damage)) * t + 0.5f);",
        "        out.damageRange[i] = in.fMaxDamageRange + (in.fMinDamageRange - in.fMaxDamageRange) * t;",
        "    }",
    ])
    code.append("}\n")
    code.append("void ConvertWeaponVariantDef(const T5::WeaponVariantDef& in, T6::WeaponVariantDef& out)\n{")
    convert("WeaponVariantDef", "in", "out")
    code.append("}\n")

    enum_code: list[str] = []
    for name in sorted(enums_used | {"weapAnimFiles_t", "hitLocation_t", "materialSurfType_t"}):
        values5, values6 = enum(t5, name), enum(t6, name)
        if values5 is None or values6 is None:
            raise SystemExit(f"enum {name} missing in one game")
        cases = []
        seen: set[int] = set()
        for v, i in values5.items():
            if i in seen:
                continue  # an alias (`..._COUNT`, `..._FIRST`) of a value already mapped
            seen.add(i)
            if v in values6:
                cases.append(f"    case {i}: return {values6[v]}; // {v}")
            else:
                skipped.append(f"enum {name}: {v} has no Black Ops II value")
        enum_code.append(f"int Map_{name}(const int value)\n{{\n    switch (value)\n    {{\n" +
                         "\n".join("    " + c for c in cases) +
                         "\n    default: return -1;\n    }\n}\n")

    header = [
        "// GENERATED by tools/oat-gen/gen_weapon_t5_to_t6.py from T5_Assets.h and T6_Assets.h. Do not edit.",
        "//",
        "// Not carried (present in only one game, or of an incompatible type):",
        *[f"//   {s}" for s in skipped],
        "",
        '#include "WeaponConvertT5ToT6.h"',
        "",
        "#include <algorithm>",
        "#include <cstring>",
        "#include <type_traits>",
        "",
        "namespace weapon_t5_to_t6",
        "{",
        "namespace",
        "{",
        "template<typename D, typename S> void CopyArray(D& dst, const S& src, const size_t count)",
        "{",
        "    for (size_t i = 0; i < count; i++)",
        "        dst[i] = src[i];",
        "}",
        "} // namespace",
        "",
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(header + enum_code + code + ["} // namespace weapon_t5_to_t6", ""]), encoding="utf-8")
    copied = sum(1 for line in code if line.startswith("    ") and "=" in line or "CopyArray(" in line)
    print(f"wrote {OUT.relative_to(ROOT)}: {copied} members copied, {len(skipped)} not carried, "
          f"{len(enums_used)} enums mapped by name")


if __name__ == "__main__":
    main()
