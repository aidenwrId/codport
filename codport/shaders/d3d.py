"""
Windows' HLSL compiler (d3dcompiler_47.dll, shipped with Windows 10 and later) over ctypes.

`compile_hlsl` builds Direct3D 11 bytecode for Black Ops II; `disassemble` prints either game's
bytecode -- Black Ops' Direct3D 9 shader model 3.0 and Black Ops II's DXBC -- as assembly text.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import threading
from ctypes import wintypes
from functools import lru_cache
from pathlib import Path


class ShaderCompileError(RuntimeError):
    pass


class _Blob:
    """An ID3DBlob, read through its vtable (GetBufferPointer = 3, GetBufferSize = 4, Release = 2)."""

    def __init__(self, ptr: ctypes.c_void_p):
        self.ptr = ptr

    def _method(self, index: int, restype):
        vtable = ctypes.cast(ctypes.cast(self.ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                             ctypes.POINTER(ctypes.c_void_p))
        return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p)(vtable[index])

    def data(self) -> bytes:
        if not self.ptr:
            return b""
        pointer = self._method(3, ctypes.c_void_p)(self.ptr)
        size = self._method(4, ctypes.c_size_t)(self.ptr)
        return ctypes.string_at(pointer, size)

    def release(self) -> None:
        if self.ptr:
            self._method(2, wintypes.ULONG)(self.ptr)
            self.ptr = None


@lru_cache(maxsize=1)
def _dll():
    try:
        return ctypes.WinDLL("d3dcompiler_47.dll")
    except OSError as exc:  # pragma: no cover - Windows only
        raise ShaderCompileError(f"d3dcompiler_47.dll is not available: {exc}") from exc


def available() -> bool:
    try:
        _dll()
        return True
    except ShaderCompileError:
        return False


#: D3DCOMPILE_OPTIMIZATION_LEVEL3 | D3DCOMPILE_ENABLE_BACKWARDS_COMPATIBILITY (sampler / texture
#: pairs as Black Ops II's own shaders declare them).
_DEFAULT_FLAGS = (1 << 15) | (1 << 12)


#: Compiled bytecode by content, for this run. Zombie_coast compiles 25,853 shaders, most of them the same
#: pass again (the technique sets share Black Ops' passes), at 0.12 s each: 51 of a build's 88 minutes.
_MEMO: dict[str, bytes] = {}
_MEMO_LOCK = threading.Lock()


def _cache_dir():
    """Compiled shaders kept between builds (`%LOCALAPPDATA%/codport/shader_cache`); None to keep none."""
    if os.environ.get("CODPORT_NO_SHADER_CACHE"):
        return None
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return Path(base) / "codport" / "shader_cache"


@lru_cache(maxsize=1)
def _compiler_stamp() -> str:
    """Which d3dcompiler made a cached blob: its size and modification time (a Windows update replaces it)."""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetModuleFileNameW(ctypes.c_void_p(_dll()._handle), buf, 1024)
        st = os.stat(buf.value)
        return f"{st.st_size}:{int(st.st_mtime)}"
    except (OSError, AttributeError, ShaderCompileError):
        return "unknown"


def compile_hlsl(source: str, entry: str, target: str, name: str = "codport.hlsl",
                 defines: dict[str, str] | None = None, flags: int = _DEFAULT_FLAGS) -> bytes:
    """
    `source` compiled to bytecode for `target` (ps_4_0, vs_4_0, ...); raises ShaderCompileError.

    The same input always compiles to the same bytecode, so results are kept by a hash of everything
    that goes in -- source, entry, target, name, defines, flags and the compiler itself -- in memory for
    the run and on disk for the next one. Failures are not kept. Thread-safe: the compiler runs outside
    the GIL (ctypes releases it), so callers may compile on several threads at once.
    """
    key = hashlib.sha256("\0".join([
        _compiler_stamp(), entry, target, name, str(flags),
        repr(sorted((defines or {}).items())), source,
    ]).encode("utf-8")).hexdigest()
    with _MEMO_LOCK:
        hit = _MEMO.get(key)
    if hit is not None:
        return hit
    folder = _cache_dir()
    path = folder / key[:2] / f"{key}.cso" if folder is not None else None
    if path is not None:
        try:
            out = path.read_bytes()
            if out[:4] == b"DXBC":
                with _MEMO_LOCK:
                    _MEMO[key] = out
                return out
        except OSError:
            pass
    out = _compile_hlsl(source, entry, target, name, defines, flags)
    with _MEMO_LOCK:
        _MEMO[key] = out
    if path is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            temp.write_bytes(out)
            os.replace(temp, path)
        except OSError:
            pass
    return out


def _compile_hlsl(source: str, entry: str, target: str, name: str, defines: dict[str, str] | None,
                  flags: int) -> bytes:
    dll = _dll()
    fn = dll.D3DCompile
    fn.restype = ctypes.c_long
    fn.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint, ctypes.c_uint,
                   ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p)]

    class Macro(ctypes.Structure):
        _fields_ = [("Name", ctypes.c_char_p), ("Definition", ctypes.c_char_p)]

    macros = None
    if defines:
        items = list(defines.items())
        macros = (Macro * (len(items) + 1))(*[Macro(k.encode(), str(v).encode()) for k, v in items],
                                            Macro(None, None))
    code = ctypes.c_void_p()
    errors = ctypes.c_void_p()
    data = source.encode("utf-8")
    hr = fn(data, len(data), name.encode(), ctypes.cast(macros, ctypes.c_void_p) if macros else None, None,
            entry.encode(), target.encode(), flags, 0, ctypes.byref(code), ctypes.byref(errors))
    message = _Blob(errors).data().decode("utf-8", "replace").strip() if errors else ""
    _Blob(errors).release()
    if hr < 0:
        _Blob(code).release()
        raise ShaderCompileError(message or f"D3DCompile failed (0x{hr & 0xFFFFFFFF:08x})")
    blob = _Blob(code)
    out = blob.data()
    blob.release()
    return out


HEX_LITERALS = 0x80   # D3D_DISASM_PRINT_HEX_LITERALS: literals as their exact bits, not six decimals


def disassemble(bytecode: bytes, flags: int = 0) -> str:
    """Either game's shader bytecode as assembly text."""
    dll = _dll()
    fn = dll.D3DDisassemble
    fn.restype = ctypes.c_long
    fn.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_char_p,
                   ctypes.POINTER(ctypes.c_void_p)]
    out = ctypes.c_void_p()
    hr = fn(bytecode, len(bytecode), flags, None, ctypes.byref(out))
    if hr < 0:
        raise ShaderCompileError(f"D3DDisassemble failed (0x{hr & 0xFFFFFFFF:08x})")
    blob = _Blob(out)
    text = blob.data().rstrip(b"\0").decode("utf-8", "replace")
    blob.release()
    return text
