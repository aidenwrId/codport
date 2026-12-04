"""
Black Ops II's own load-time checks, on a real Direct3D 11 device (WARP: no GPU needed): the shaders of
a pass must be creatable, and the pass's vertex declaration must make an input layout for its vertex
shader (every signature element fed). A ported pass that fails here would fail in the game.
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



_device: c_void_p | None = None


def device() -> c_void_p | None:
    """A cached WARP device, or None where Direct3D 11 is unavailable."""
    global _device
    if _device is None:
        try:
            _device = create_device()
        except OSError:
            _device = c_void_p()
    return _device or None


def check_pass(vs: bytes, ps: bytes, template_pass: dict) -> str:
    """"" when Direct3D 11 accepts the pass, else why not ("" too when there is no device to ask)."""
    dev = device()
    if dev is None:
        return ""
    out = c_void_p()
    if _vcall(dev, 12, ctypes.c_long, c_void_p, c_size_t, c_void_p, POINTER(c_void_p))(dev, vs, len(vs), None, byref(out)) < 0:
        return "Direct3D 11 rejects the vertex shader"
    _release(out)
    out = c_void_p()
    if _vcall(dev, 15, ctypes.c_long, c_void_p, c_size_t, c_void_p, POINTER(c_void_p))(dev, ps, len(ps), None, byref(out)) < 0:
        return "Direct3D 11 rejects the pixel shader"
    _release(out)
    routing = (template_pass.get("vertexDecl") or {}).get("routing") or []
    sources = [0] + sorted({r["source"] for r in routing if r.get("dest") or r.get("source")} - {0})
    elems = (InputElement * len(sources))()
    for slot, src in enumerate(sources):
        if src not in STREAMS:
            return f"vertex stream source {src} is not modelled"
        name, index, fmt = STREAMS[src]
        elems[slot] = InputElement(name, index, fmt, slot, 0, 0, 0)
    il = c_void_p()
    create_il = _vcall(dev, 11, ctypes.c_long, POINTER(InputElement), c_uint, c_void_p, c_size_t, POINTER(c_void_p))
    if create_il(dev, elems, len(sources), vs, len(vs), byref(il)) < 0:
        return f"the declaration (streams {sources}) cannot feed the vertex shader"
    _release(il)
    return ""
