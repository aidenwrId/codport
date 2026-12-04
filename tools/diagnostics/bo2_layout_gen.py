"""Black Ops II's code constants and textures, from an audit dump: every argument (types 3, 4, 5) with
the name shader reflection gives its slot. Writes codport/shaders/bo2_layout.json."""
import json, re, sys
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, "C:/Users/iibug/Desktop/My Projects/COD Universal Map Porting Tool")
from codport.shaders import d3d

A = Path(sys.argv[1]); OUT = Path(sys.argv[2])
VAR = re.compile(r"^//\s+(?:row_major\s+)?(\w+)\s+(\w+)(\[(\d+)\])?;\s*// Offset:\s+(\d+)\s+Size:\s+(\d+)")
CB = re.compile(r"^// cbuffer (\w+)")
BIND = re.compile(r"^// (\w+)\s+(cbuffer|texture|sampler|sampler_c)\s+(\S+)\s+(\S+)\s+(cb|t|s)(\d+)\s+\d+")
buffers = {}
cb_reg = {}
names = {}
textures = {}
args = defaultdict(set)
seen = set()
for ts in sorted((A / "techniquesets").glob("*.json")):
    if ts.name.startswith("codport"):
        continue
    try:
        t = json.loads(ts.read_text(encoding="utf-8"))
    except ValueError:
        continue
    for tech in t.get("techniques") or []:
        for p in (tech or {}).get("passArray") or []:
            for a in p.get("args") or []:
                if a["type"] in (3, 4, 5):
                    args[(a["type"], a["buffer"], a["location"])].add(a["u"]["value"])
            for kind, key in (("vs", "vertexShader"), ("ps", "pixelShader")):
                n = (p.get(key) or {}).get("name")
                if not n or (kind, n) in seen:
                    continue
                seen.add((kind, n))
                f = A / "shader_bin" / f"{kind}_{n}.cso"
                if not f.is_file():
                    continue
                try:
                    text = d3d.disassemble(f.read_bytes())
                except Exception:
                    continue
                cur = None
                local_cb = {}
                decls = []
                for line in text.splitlines():
                    m = CB.match(line)
                    if m:
                        cur = m.group(1); continue
                    m = VAR.match(line)
                    if m and cur:
                        decls.append((cur, m.group(2), m.group(1) + (m.group(3) or ""), int(m.group(5)), int(m.group(6))))
                        continue
                    m = BIND.match(line)
                    if m:
                        if m.group(2) == "cbuffer":
                            local_cb[m.group(1)] = int(m.group(6))
                        elif m.group(2) == "texture":
                            textures.setdefault(m.group(1), {"register": int(m.group(6)), "dim": m.group(4), "format": m.group(3)})
                for cb, name, typ, off, size in decls:
                    reg = local_cb.get(cb)
                    if reg is None:
                        continue
                    buffers.setdefault(reg, set()).add(cb)
                    names.setdefault((reg, name), (typ, off, size))
consts = {}
for (reg, name), (typ, off, size) in sorted(names.items()):
    e = {"buffer": reg, "offset": off, "size": size, "type": typ}
    for kind in (3, 5):
        ids = args.get((kind, reg, off))
        if ids:
            e["arg"] = kind
            e["id"] = sorted(ids)[0]
            if len(ids) > 1:
                e["ids"] = sorted(ids)
    if name in consts and consts[name] != e:
        consts.setdefault("_conflicts", []).append([name, e])
        continue
    consts[name] = e
# Per-draw constants no stock shader happened to bind (lightSpotMatrix3, lightAttenuation ...) get the id
# OAT's T6 enum gives them: 0x1000000 + index, for the "maybe dirty" and "always dirty" ranges (0x00-0x24),
# the ones Black Ops II binds with arguments.
header = Path(__file__).resolve().parents[2] / "vendor/oat-src/src/Common/Game/T6/T6_Assets.h"
if header.is_file():
    enum = {m.group(1).replace("_", "").lower(): int(m.group(2), 16)
            for m in re.finditer(r"CONST_SRC_CODE_(\w+) = 0x([0-9A-F]+)", header.read_text(encoding="utf-8"))
            if "DIRTY" not in m.group(1)}
    for name, e in consts.items():
        if not isinstance(e, dict) or "arg" in e or e.get("buffer") not in (0, 1):
            continue
        index = enum.get(name.lower())
        if index is not None and index <= 0x24 and e.get("size", 0) <= 16:
            e["arg"], e["id"], e["id_from"] = 5, 0x1000000 + index, "oat enum"
for name, tex in textures.items():
    r = tex["register"]
    ids = args.get((4, 0, (r << 8) | r))
    if ids:
        tex["ids"] = sorted(ids)
OUT.write_text(json.dumps({"buffers": {str(k): sorted(v) for k, v in buffers.items()}, "constants": consts}, indent=1, sort_keys=True))
print(len(consts), "constants", sum(1 for v in consts.values() if isinstance(v, dict) and "arg" in v), "with args;",
      len(textures), "textures;", {k: sorted(v) for k, v in buffers.items()}, "conflicts", consts.get("_conflicts"))
