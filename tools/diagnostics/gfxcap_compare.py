"""
Compare a frame captured in Black Ops with one captured in the Black Ops II port (tools/gfxcap), value by
value: every draw the port makes with a ported shader is matched to a Black Ops draw of the shader it was
translated from, and every constant that shader reads is compared by name -- what Black Ops fed it
against what Black Ops II fed the port. Passes and final frames are written as PNGs beside each capture.

    python tools/diagnostics/gfxcap_compare.py <t5 capture> <t6 capture> <project> [--out report.json]

<t5|t6 capture> are folders under %LOCALAPPDATA%\\codport\\gfxcap\\<game>\\ ("latest" takes the newest);
<project> is the port's project (its zone_raw holds codport_shader_manifest.json).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import struct
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

CAPTURES = Path(os.environ.get("LOCALAPPDATA", ".")) / "codport" / "gfxcap"


# ---- captures -------------------------------------------------------------------------------------------
class Capture:
    def __init__(self, folder: Path):
        self.folder = folder
        self.game_dir = folder.parent
        self.header: dict[str, Any] = {}
        self.draws: list[dict[str, Any]] = []
        self.passes: list[dict[str, Any]] = []
        self.clears: list[dict[str, Any]] = []
        self.rtdumps: list[dict[str, Any]] = []
        self.late: dict[str, str] = {}      # buffer -> blob, read back at the frame's end (deferred draws)
        for line in (folder / "draws.jsonl").read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if "game" in rec:
                self.header = rec
            elif "d" in rec:
                self.draws.append(rec)
            elif "rtdump" in rec:
                self.rtdumps.append(rec)       # a render target the command lists drew into, at the frame's end
            elif "file" in rec:
                self.passes.append(rec)
            elif "clear" in rec:
                self.clears.append(rec)
            elif "late" in rec:
                self.late[rec["late"]] = rec["blob"]
        self.blobs: dict[str, bytes] = {}
        data = (folder / "blobs.bin").read_bytes() if (folder / "blobs.bin").is_file() else b""
        i = 0
        while i + 12 <= len(data):
            h, n = struct.unpack_from("<QI", data, i)
            self.blobs[f"{h:016x}"] = data[i + 12:i + 12 + n]
            i += 12 + n

    @property
    def game(self) -> str:
        return self.header.get("game", self.game_dir.name)

    _shaders: dict[Path, bytes | None] = {}

    def shader(self, h: str) -> bytes | None:
        path = self.game_dir / "shaders" / f"{h}.bin"
        if path not in Capture._shaders:
            Capture._shaders[path] = path.read_bytes() if path.is_file() else None
        return Capture._shaders[path]

    def floats(self, blob: str) -> np.ndarray | None:
        data = self.blobs.get(blob)
        if data is None:
            return None
        return np.frombuffer(data[: len(data) // 16 * 16], dtype=np.float32).reshape(-1, 4)


def find_captures(spec: str, game: str) -> list[Path]:
    """"latest", "since:<YYYYMMDD-HHMMSS>" (every capture from then on), or folders separated by commas."""
    if spec.startswith("since:"):
        folders = [p for p in sorted((CAPTURES / game).glob("2*")) if p.name >= spec[6:]]
        if not folders:
            raise SystemExit(f"no {game} capture since {spec[6:]}")
        return folders
    return [find_capture(part, game) for part in spec.split(",")]


def find_capture(spec: str, game: str) -> Path:
    if spec == "latest":
        folders = sorted((CAPTURES / game).glob("2*"))
        if not folders:
            raise SystemExit(f"no {game} capture in {CAPTURES / game}")
        return folders[-1]
    return Path(spec)


# ---- images ---------------------------------------------------------------------------------------------
D3DFMT = {21: ("bgra8", 4), 22: ("bgrx8", 4), 113: ("rgba16f", 8), 116: ("rgba32f", 16), 111: ("r16f", 2),
          114: ("r32f", 4), 112: ("rg16f", 4), 115: ("rg32f", 8), 36: ("rgba16", 8), 31: ("rgb10a2", 4)}
DXGI = {28: ("rgba8", 4), 29: ("rgba8", 4), 87: ("bgra8", 4), 88: ("bgrx8", 4), 91: ("bgra8", 4),
        10: ("rgba16f", 8), 2: ("rgba32f", 16), 54: ("r16f", 2), 41: ("r32f", 4), 34: ("rg16f", 4),
        24: ("rgb10a2", 4), 26: ("r11g11b10f", 4), 11: ("rgba16", 8)}


def _decode(kind: str, raw: bytes, w: int, h: int) -> np.ndarray:
    if kind in ("rgba8", "bgra8", "bgrx8"):
        a = np.frombuffer(raw[: w * h * 4], np.uint8).reshape(h, w, 4).astype(np.float32) / 255
        return a[..., [2, 1, 0]] if kind != "rgba8" else a[..., :3]
    if kind == "rgba16f":
        return np.frombuffer(raw[: w * h * 8], np.float16).reshape(h, w, 4)[..., :3].astype(np.float32)
    if kind == "rgba32f":
        return np.frombuffer(raw[: w * h * 16], np.float32).reshape(h, w, 4)[..., :3]
    if kind == "rgba16":
        return np.frombuffer(raw[: w * h * 8], np.uint16).reshape(h, w, 4)[..., :3].astype(np.float32) / 65535
    if kind in ("r16f", "r32f"):
        a = np.frombuffer(raw[: w * h * (2 if kind == "r16f" else 4)], np.float16 if kind == "r16f" else np.float32)
        return np.repeat(a.reshape(h, w, 1).astype(np.float32), 3, axis=2)
    if kind in ("rg16f", "rg32f"):
        a = np.frombuffer(raw[: w * h * (4 if kind == "rg16f" else 8)], np.float16 if kind == "rg16f" else np.float32)
        a = a.reshape(h, w, 2).astype(np.float32)
        return np.concatenate([a, np.zeros((h, w, 1), np.float32)], axis=2)
    if kind == "rgb10a2":
        v = np.frombuffer(raw[: w * h * 4], np.uint32).reshape(h, w)
        return np.stack([(v & 1023), (v >> 10) & 1023, (v >> 20) & 1023], axis=2).astype(np.float32) / 1023
    if kind == "r11g11b10f":
        v = np.frombuffer(raw[: w * h * 4], np.uint32).reshape(h, w)

        def small_float(bits, mbits):
            e = (bits >> mbits) & 31
            m = bits & ((1 << mbits) - 1)
            return np.where(e == 0, m / (1 << mbits) * 2.0 ** -14,
                            (1 + m / (1 << mbits)) * np.power(2.0, e.astype(np.float64) - 15))
        return np.stack([small_float(v & 2047, 6), small_float((v >> 11) & 2047, 6), small_float(v >> 22, 5)],
                        axis=2).astype(np.float32)
    raise ValueError(kind)


def read_dds(path: Path) -> tuple[np.ndarray, str] | None:
    """The top level of a DDS gfxcap wrote (a pass or a final frame), as float RGB."""
    data = path.read_bytes()
    if len(data) < 128 or data[:4] != b"DDS ":
        return None
    h, w = struct.unpack_from("<II", data, 12)
    pf_flags, fourcc_raw = struct.unpack_from("<II", data, 80)
    fourcc = data[84:88]
    bits, rmask, gmask, bmask, amask = struct.unpack_from("<IIIII", data, 88)
    if fourcc == b"DX10":
        fmt = struct.unpack_from("<I", data, 128)[0]
        kind = DXGI.get(fmt)
        offset = 148
        label = f"dxgi{fmt}"
    elif pf_flags & 0x4:
        kind = D3DFMT.get(fourcc_raw)
        offset = 128
        label = f"d3dfmt{fourcc_raw}"
    else:
        offset = 128
        label = f"{bits}bpp"
        kind = {(0xFF0000, 0xFF00, 0xFF): "bgra8", (0xFF, 0xFF00, 0xFF0000): "rgba8"}.get((rmask, gmask, bmask))
        if bits != 32:
            kind = None
    if kind is None:
        return None
    return _decode(kind[0] if isinstance(kind, tuple) else kind, data[offset:], w, h), label


def save_png(rgb: np.ndarray, path: Path) -> None:
    from PIL import Image

    Image.fromarray((np.clip(np.nan_to_num(rgb), 0, 1) ** 1.0 * 255 + 0.5).astype(np.uint8)).save(path)


def image_stats(rgb: np.ndarray) -> dict[str, Any]:
    lum = rgb @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    return {"mean_rgb": [round(float(v), 4) for v in rgb.reshape(-1, 3).mean(0)],
            "luma_p5_50_95": [round(float(v), 4) for v in np.percentile(lum, [5, 50, 95])],
            "max": round(float(np.nanmax(rgb)), 4)}


def export_passes(cap: Capture) -> list[dict[str, Any]]:
    out_dir = cap.folder / "png"
    out_dir.mkdir(exist_ok=True)
    rows = []
    for p in cap.passes:
        path = cap.folder / p["file"]
        decoded = read_dds(path) if path.is_file() else None
        row = {"pass": p["pass"], "fmt": p.get("fmt"), "size": [p.get("w"), p.get("h")], "draws": p.get("draws")}
        if decoded is not None:
            rgb, label = decoded
            save_png(rgb, out_dir / f"{p['pass']:04d}.png")
            row.update(format=label, **image_stats(rgb))
        rows.append(row)
    final = cap.folder / "final.dds"
    if final.is_file():
        decoded = read_dds(final)
        if decoded is not None:
            save_png(decoded[0], out_dir / "final.png")
    return rows


# ---- Black Ops constants (CTAB) -------------------------------------------------------------------------
_SM3_CACHE: dict[int, list[tuple[str, int, int]]] = {}


def sm3_parameters(code: bytes) -> list[tuple[str, int, int]]:
    key = hash(code)
    if key not in _SM3_CACHE:
        _SM3_CACHE[key] = _sm3_parameters(code)
    return _SM3_CACHE[key]


def _sm3_parameters(code: bytes) -> list[tuple[str, int, int]]:
    """(name, first register, register count) of every float constant the shader's CTAB names."""
    from codport.shaders.sm3 import read_sm3

    try:
        shader = read_sm3(code)
    except Exception:  # noqa: BLE001 - an unreadable shader just has no names
        return []
    return [(p.name, int(p.register[1:]), p.size) for p in shader.parameters if p.register.startswith("c")]


# ---- Black Ops II expressions ---------------------------------------------------------------------------
class V:
    """A float4 with HLSL swizzles (a.zw, a.xxxx) and arithmetic."""

    def __init__(self, a):
        self.a = np.asarray(a, dtype=np.float64).reshape(-1)

    def __getattr__(self, name):
        if name and all(c in "xyzwrgba" for c in name):
            idx = ["xyzw".index(c) if c in "xyzw" else "rgba".index(c) for c in name]
            return V(self.a[np.clip(idx, 0, len(self.a) - 1)])
        raise AttributeError(name)

    def _o(self, other):
        return other.a if isinstance(other, V) else other

    def __add__(self, o): return V(self.a + self._o(o))
    __radd__ = __add__
    def __sub__(self, o): return V(self.a - self._o(o))
    def __rsub__(self, o): return V(self._o(o) - self.a)
    def __mul__(self, o): return V(self.a * self._o(o))
    __rmul__ = __mul__
    def __truediv__(self, o): return V(self.a / self._o(o))
    def __rtruediv__(self, o): return V(self._o(o) / self.a)
    def __neg__(self): return V(-self.a)


def _ctor(*parts):
    return V(np.concatenate([p.a if isinstance(p, V) else np.atleast_1d(np.asarray(p, dtype=np.float64)) for p in parts]))


FUNCS = {"float4": _ctor, "float3": _ctor, "float2": _ctor, "float": _ctor,
         "saturate": lambda v: V(np.clip(v.a, 0, 1)), "sqrt": lambda v: V(np.sqrt(np.maximum(v.a, 0))),
         "max": lambda a, b: V(np.maximum(a.a if isinstance(a, V) else a, b.a if isinstance(b, V) else b)),
         "min": lambda a, b: V(np.minimum(a.a if isinstance(a, V) else a, b.a if isinstance(b, V) else b)),
         "abs": lambda v: V(np.abs(v.a)), "rcp": lambda v: V(1.0 / v.a)}


def evaluate(expr: str, buffers: dict[int, np.ndarray]) -> np.ndarray | None:
    """What a ported shader reads for one Black Ops register, from the draw's captured constant buffers."""
    py = re.sub(r"_cb(\d+)\[(\d+)\]", lambda m: f"CB({m.group(1)},{m.group(2)})", expr)
    py = re.sub(r"(\d)\.?f\b", r"\1", py)

    def cb(buffer, index):
        rows = buffers.get(buffer)
        if rows is None or index >= len(rows):
            raise KeyError(f"cb{buffer}[{index}] not bound")
        return V(rows[index])
    try:
        value = eval(py, {"__builtins__": {}}, dict(FUNCS, CB=cb))  # noqa: S307 - expressions the tool generated
    except Exception:  # noqa: BLE001
        return None
    a = value.a if isinstance(value, V) else np.atleast_1d(np.asarray(value, dtype=np.float64))
    return np.resize(a, 4)


# ---- matching --------------------------------------------------------------------------------------------
def texture_sizes(draw: dict[str, Any], game: str) -> list[tuple[int, int]]:
    cached = draw.get("_sizes")
    if cached is not None:
        return cached
    draw["_sizes"] = _texture_sizes(draw, game)
    return draw["_sizes"]


def _texture_sizes(draw: dict[str, Any], game: str) -> list[tuple[int, int]]:
    if game == "t5":
        return sorted((t[4], t[5]) for t in draw.get("tex", []))
    return sorted((t[4], t[5]) for t in draw.get("ptex", []) if t[4])


def overlap(a: list, b: list) -> float:
    if not a and not b:
        return 1.0
    common = sum(min(a.count(x), b.count(x)) for x in set(a))
    return common / max(len(a), len(b))


def bo1_values(cap: Capture, draw: dict[str, Any], stage: str) -> dict[str, np.ndarray]:
    code = cap.shader(draw[stage])
    regs = cap.floats(draw["psc" if stage == "ps" else "vsc"])
    out = {}
    if code is None or regs is None:
        return out
    for name, first, size in sm3_parameters(code):
        for i in range(size):
            if first + i < len(regs):
                out[name + (f"[{i}]" if size > 1 else "")] = regs[first + i].astype(np.float64)
    return out


def bo2_values(cap: Capture, draw: dict[str, Any], entry: dict[str, Any], stage: str) -> dict[str, Any]:
    buffers = {}
    for entry_cb in draw.get("pcb" if stage == "ps" else "vcb", []):
        slot, blob = entry_cb[0], entry_cb[1]
        if len(entry_cb) > 3 and entry_cb[3] == "late":
            blob = cap.late.get(blob, "")
        rows = cap.floats(blob)
        if rows is not None:
            buffers[int(slot)] = rows
    out = {}
    for _reg, (name, expr) in entry.get("constants", {}).items():
        if expr.startswith("float4(") and "_cb" not in expr:
            out[name] = ("literal", evaluate(expr, buffers))
        else:
            out[name] = ("bound", evaluate(expr, buffers), expr)
    return out


def rel_error(a: np.ndarray, b: np.ndarray) -> float:
    scale = max(float(np.abs(a).max()), float(np.abs(b).max()), 1e-6)
    return float(np.abs(a - b).max()) / scale


def compare(t5s: list[Capture], t6s: list[Capture], manifest: dict[str, Any]) -> dict[str, Any]:
    """Every ported draw of every Black Ops II capture against the Black Ops draws of its source shader."""
    by_shader: dict[tuple[str, str], list[tuple[Capture, dict]]] = defaultdict(list)
    for t5 in t5s:
        for d in t5.draws:
            by_shader[("ps", d.get("ps", ""))].append((t5, d))
            by_shader[("vs", d.get("vs", ""))].append((t5, d))
    stats: dict[tuple[str, str, str], list[dict]] = defaultdict(list)   # (stage, shader name, constant) -> rows
    matched = unmatched = stock = 0
    for t6, d in ((t6, d) for t6 in t6s for d in t6.draws):
        entries = [(stage, manifest.get(d.get(stage, ""))) for stage in ("vs", "ps")]
        if not any(e for _, e in entries):
            stock += 1
            continue
        pair = None
        for stage, entry in entries:
            if not entry:
                continue
            candidates = by_shader.get((stage, entry["source"]), [])
            if not candidates:
                continue
            if pair is None:
                sizes = texture_sizes(d, "t6")
                best: dict[tuple, tuple] = {}
                for c in candidates:
                    best.setdefault(tuple(texture_sizes(c[1], "t5")), c)
                t5, pair = max(best.values(), key=lambda c: overlap(texture_sizes(c[1], "t5"), sizes))
        if pair is None:
            unmatched += 1
            continue
        matched += 1
        for stage, entry in entries:
            if not entry or pair.get(stage) != entry["source"]:
                continue
            original = bo1_values(t5, pair, stage)
            ported = bo2_values(t6, d, entry, stage)
            for name, value in ported.items():
                bo1 = original.get(name)
                bo2 = value[1]
                row = {"t5_draw": f"{t5.folder.name}#{pair['d']}", "t6_draw": f"{t6.folder.name}#{d['d']}", "kind": value[0]}
                if value[0] == "bound":
                    row["expr"] = value[2]
                if bo1 is not None:
                    row["t5"] = [round(float(x), 6) for x in bo1]
                if bo2 is not None:
                    row["t6"] = [round(float(x), 6) for x in bo2]
                if bo1 is not None and bo2 is not None:
                    row["error"] = rel_error(bo1, bo2)
                stats[(stage, entry.get("source_name", ""), name)].append(row)
    constants = []
    for (stage, shader, name), rows in stats.items():
        errors = [r["error"] for r in rows if "error" in r]
        constants.append({
            "stage": stage, "shader": shader, "constant": name, "draws": len(rows),
            "median_error": round(float(np.median(errors)), 5) if errors else None,
            "max_error": round(float(max(errors)), 5) if errors else None,
            "example": rows[len(rows) // 2],
        })
    constants.sort(key=lambda c: -(c["median_error"] or 0))
    return {"matched_draws": matched, "unmatched_ported_draws": unmatched, "stock_draws": stock,
            "constants": constants}


def summarize(report: dict[str, Any]) -> str:
    lines = [f"ported draws matched: {report['matched_draws']}, unmatched: {report['unmatched_ported_draws']}, "
             f"stock (not ported) draws: {report['stock_draws']}"]
    by_name: dict[str, list[dict]] = defaultdict(list)
    for c in report["constants"]:
        by_name[c["constant"]].append(c)
    worst = sorted(by_name.items(), key=lambda kv: -max((c["median_error"] or 0) for c in kv[1]))
    lines.append("constant                         shaders  median err  example (t5 -> t6)")
    for name, rows in worst[:60]:
        top = max(rows, key=lambda c: c["median_error"] or 0)
        ex = top["example"]
        lines.append(f"{name:32} {len(rows):7}  {top['median_error'] if top['median_error'] is not None else '-':>10}  "
                     f"{ex.get('t5')} -> {ex.get('t6')}  [{ex.get('expr', ex.get('kind'))}]")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("t5")
    ap.add_argument("t6")
    ap.add_argument("project")
    ap.add_argument("--out")
    ap.add_argument("--png", action="store_true", help="also write every pass as a PNG (slow)")
    args = ap.parse_args(argv)
    t5s = [Capture(p) for p in find_captures(args.t5, "t5")]
    t6s = [Capture(p) for p in find_captures(args.t6, "t6")]
    zone_raw = next((p for p in (Path(args.project) / "bo2" / "zone_raw").glob("*") if p.is_dir()), None)
    manifest_path = zone_raw / "codport_shader_manifest.json" if zone_raw else None
    if manifest_path is None or not manifest_path.is_file():
        raise SystemExit(f"no shader manifest in {zone_raw}: rebuild the project with this version of the tool")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report = {"t5": [str(c.folder) for c in t5s], "t6": [str(c.folder) for c in t6s],
              "t5_passes": {c.folder.name: export_passes(c) for c in t5s} if args.png else {},
              "t6_passes": {c.folder.name: export_passes(c) for c in t6s} if args.png else {}}
    report.update(compare(t5s, t6s, manifest))
    out = Path(args.out) if args.out else t6s[-1].folder / "compare.json"
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"t5: {len(t5s)} capture(s), {sum(len(c.draws) for c in t5s)} draws; "
          f"t6: {len(t6s)} capture(s), {sum(len(c.draws) for c in t6s)} draws")
    print(summarize(report))
    print("wrote", out, "and PNGs in each capture's png\\ folder")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
