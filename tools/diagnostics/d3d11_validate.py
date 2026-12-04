"""
Create every codport-built technique set's shaders on a real Direct3D 11 device (WARP, no GPU needed)
the way Black Ops II does when a map loads: CreateVertexShader / CreatePixelShader for each pass, and
CreateInputLayout from the pass's vertex declaration against its vertex shader. A shader the runtime
rejects, or a signature the declaration cannot feed, fails here instead of in the game.

    python tools/diagnostics/d3d11_validate.py <zone_raw>
"""

from __future__ import annotations

import ctypes
import json
import sys
from ctypes import POINTER, byref, c_char_p, c_size_t, c_uint, c_void_p
from pathlib import Path

D3D_DRIVER_TYPE_WARP = 5
D3D11_SDK_VERSION = 7

#: Black Ops II's stream sources as their vertex shader semantics and D3D formats
#: (position xyz + binormal sign float4, colour UNORM4, texcoord half2, normal / tangent UNORM4, lmap float2).
STREAMS = {
    0: (b"POSITION", 0, 2),    # DXGI_FORMAT_R32G32B32A32_FLOAT
    1: (b"COLOR", 0, 28),      # R8G8B8A8_UNORM
    2: (b"TEXCOORD", 0, 34),   # R16G16_FLOAT
    3: (b"NORMAL", 0, 28),
    4: (b"TEXCOORD", 2, 28),
    5: (b"TEXCOORD", 1, 16),   # R32G32_FLOAT
}


class InputElement(ctypes.Structure):
    _fields_ = [("SemanticName", c_char_p), ("SemanticIndex", c_uint), ("Format", c_uint), ("InputSlot", c_uint),
                ("AlignedByteOffset", c_uint), ("InputSlotClass", c_uint), ("InstanceDataStepRate", c_uint)]


def _vcall(obj: c_void_p, index: int, restype, *argtypes):
    vtable = ctypes.cast(ctypes.cast(obj, POINTER(c_void_p))[0], POINTER(c_void_p))
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return proto(vtable[index])


def _release(obj: c_void_p) -> None:
    if obj:
        _vcall(obj, 2, c_uint)(obj)


def create_device() -> c_void_p:
    d3d11 = ctypes.WinDLL("d3d11")
    device, context, level = c_void_p(), c_void_p(), c_uint()
    hr = d3d11.D3D11CreateDevice(None, D3D_DRIVER_TYPE_WARP, None, 0, None, 0, D3D11_SDK_VERSION,
                                 byref(device), byref(level), byref(context))
    if hr < 0:
        raise OSError(f"D3D11CreateDevice failed 0x{hr & 0xFFFFFFFF:08x}")
    _release(context)
    return device


def validate(zone_raw: Path) -> tuple[int, list[str]]:
    device = create_device()
    create_vs = _vcall(device, 12, ctypes.c_long, c_void_p, c_size_t, c_void_p, POINTER(c_void_p))
    create_ps = _vcall(device, 15, ctypes.c_long, c_void_p, c_size_t, c_void_p, POINTER(c_void_p))
    create_il = _vcall(device, 11, ctypes.c_long, POINTER(InputElement), c_uint, c_void_p, c_size_t, POINTER(c_void_p))
    problems, checked = [], 0
    # Only the technique sets the zone builds: zone_raw keeps earlier builds' files.
    zone_file = zone_raw.parent.parent / "zone_source" / f"{zone_raw.name}.zone"
    listed = None
    if zone_file.is_file():
        listed = {line.split(",", 1)[1].split("//")[0].strip() for line in zone_file.read_text(encoding="utf-8").splitlines()
                  if line.startswith("techniqueset,") and not line.startswith("techniqueset,,")}
    for ts in sorted((zone_raw / "techniquesets").glob("codport_*.json")):
        if listed is not None and ts.stem not in listed:
            continue
        data = json.loads(ts.read_text(encoding="utf-8"))
        for ti, tech in enumerate(data.get("techniques") or []):
            if tech and "passCount" not in tech:
                problems.append(f"{ts.stem} technique {ti}: no passCount")
            for p in (tech or {}).get("passArray") or []:
                vs_name, ps_name = p["vertexShader"]["name"], p["pixelShader"]["name"]
                vs_file = zone_raw / "shader_bin" / f"vs_{vs_name}.cso"
                ps_file = zone_raw / "shader_bin" / f"ps_{ps_name}.cso"
                if not vs_file.is_file() or not ps_file.is_file():
                    continue  # a stock shader the linker takes from the game
                checked += 1
                vs, ps, il = vs_file.read_bytes(), ps_file.read_bytes(), c_void_p()
                out = c_void_p()
                if create_vs(device, vs, len(vs), None, byref(out)) < 0:
                    problems.append(f"{ts.stem} technique {ti}: CreateVertexShader rejected {vs_name}")
                _release(out)
                out = c_void_p()
                if create_ps(device, ps, len(ps), None, byref(out)) < 0:
                    problems.append(f"{ts.stem} technique {ti}: CreatePixelShader rejected {ps_name}")
                _release(out)
                routing = (p.get("vertexDecl") or {}).get("routing") or []
                sources = [0] + sorted({r["source"] for r in routing if r.get("dest") or r.get("source")} - {0})
                elems = (InputElement * len(sources))()
                for slot, src in enumerate(sources):
                    name, index, fmt = STREAMS[src]
                    elems[slot] = InputElement(name, index, fmt, slot, 0, 0, 0)
                if create_il(device, elems, len(sources), vs, len(vs), byref(il)) < 0:
                    problems.append(f"{ts.stem} technique {ti}: CreateInputLayout failed for {vs_name} "
                                    f"with streams {sources}")
                _release(il)
    _release(device)
    return checked, problems


def main() -> int:
    checked, problems = validate(Path(sys.argv[1]))
    for p in problems:
        print(p)
    print(f"{checked} passes created on Direct3D 11; {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
