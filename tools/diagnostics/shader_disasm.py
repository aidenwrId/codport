"""
Disassemble a compiled D3D11 shader (DXBC) offline.

Uses `D3DDisassemble` from the Windows system `d3dcompiler_47.dll` through
ctypes -- no downloaded tooling. Black Ops II PC ships its shaders as DXBC
blobs inside technique sets; OpenAssetTools dumps them next to the techset
JSON. Disassembly shows which textures and constants a pixel shader samples
and exactly how it decodes them, which is the only trustworthy way to learn a
lightmap's expected channel packing.

    python tools/diagnostics/shader_disasm.py <shader file> [...]
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

D3D_DISASM_ENABLE_DEFAULT_VALUE_PRINTS = 0x2


class _Blob(ctypes.Structure):
    pass


def _load():
    lib = ctypes.WinDLL("d3dcompiler_47.dll")
    fn = lib.D3DDisassemble
    fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.UINT, ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
    fn.restype = ctypes.c_long
    return fn


def disassemble(data: bytes) -> str:
    fn = _load()
    buf = ctypes.create_string_buffer(data, len(data))
    out = ctypes.c_void_p()
    hr = fn(buf, len(data), D3D_DISASM_ENABLE_DEFAULT_VALUE_PRINTS, None, ctypes.byref(out))
    if hr < 0 or not out.value:
        raise OSError(f"D3DDisassemble failed: 0x{hr & 0xFFFFFFFF:08X}")
    # ID3DBlob vtable: QueryInterface, AddRef, Release, GetBufferPointer, GetBufferSize
    vtbl = ctypes.cast(ctypes.cast(out, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    get_ptr = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)(vtbl[3])
    get_size = ctypes.WINFUNCTYPE(ctypes.c_size_t, ctypes.c_void_p)(vtbl[4])
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
    ptr, size = get_ptr(out), get_size(out)
    text = ctypes.string_at(ptr, size).decode("utf-8", "replace").rstrip("\x00")
    release(out)
    return text


def find_dxbc(data: bytes) -> bytes:
    """
    The shader program to disassemble.

    Black Ops II (D3D11) wraps its programs in a DXBC container. Black Ops (D3D9)
    stores bare shader-model 2/3 bytecode, which starts with a version token whose
    high word is 0xFFFF (pixel) or 0xFFFE (vertex); D3DDisassemble takes that as is.
    """
    index = data.find(b"DXBC")
    if index >= 0:
        (size,) = __import__("struct").unpack_from("<I", data, index + 24)
        return data[index:index + size]
    if len(data) >= 4 and data[2:4] in (b"\xff\xff", b"\xfe\xff"):
        return data
    raise ValueError("neither a DXBC container nor D3D9 shader bytecode")


def main(argv: list[str]) -> int:
    for name in argv:
        data = Path(name).read_bytes()
        print(f"===== {name}")
        print(disassemble(find_dxbc(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
