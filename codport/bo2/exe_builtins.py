"""
Engine builtins read out of Black Ops II's own executable, with the argument counts its linker enforces.

At map load the script linker (t6zm.exe r5346, 0x4f03e0) walks every compiled script's import table --
name, namespace, parameter count, and a kind: 1 function reference, 2 call, 3 thread, 4 method call,
5 method thread -- and resolves each unqualified call or method against the builtin tables:

    server functions  0x4ad040: 0xd42bc8 (334), then the common table 0xc6acc8 (220)
    client functions  0x666590: 0xd3b038 (250), then 0xd3c838 (91)
    server methods    0x486120: player 0xc68218 (278), script mover 0xc6ca90 (22), vehicle 0xc6d0b0
                      (114), hud 0xc6a0e8 (29), helicopter 0xc6aa00 (29), actor 0xc7cc70 (109),
                      entity 0xc6c168 (95), 0xd44b18 (286)
    client methods    0x539c40: 0xc62c90 (166), then 0xc63ca8 (46)

Each entry is {name, canonical id, minimum args, maximum args, handler, developer}; the first match in
that order wins. Found with fewer arguments than the minimum, or not found and no script function of
that name in scope, the import is an `Unresolved external` and the map is dropped (Plutonium raises
it as ERR 6). More than the maximum reports `Too many parameters` but is not by itself fatal; the
extra arguments are ignored. Plutonium patches out the developer-only check (0x4f04bd, 0x4f0609) and
hooks the four lookups to add its own builtins, so the tables here are a lower bound on what links.

Threads (kinds 3 and 5) never resolve to builtins.

zombie_coast v44 stopped on `Unresolved external : "isspectating" with 0 parameters` in
clientscripts/mp/zombie_coast_player_zipline.csc: Black Ops' client method `IsSpectating()` is a client
*function* here, `isspectating(localclientnum [, ...])`, 1 to 2 arguments.

`BUILTIN_CHAINS` records, per executable build, where each lookup's tables are; the entries themselves
are read from the user's executable. `EXE_BUILTINS` lists names confirmed in those tables that the
name-only fallback needs when no executable can be read.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path

EXE_BUILTINS: dict[str, frozenset[str]] = {
    "client": frozenset({
        "setclientvolumetricfog",
        "switchtoservervolumetricfog",
        "switchtoclientvolumetricfog",
        "setworldfogactivebank",
        "launchragdoll",
    }),
    "server": frozenset(),
}

#: Lookup tables per executable (sha256): {"instance|kind": [(table address, entry count), ...]}, in the
#: order the linker searches them. Resolved from each lookup routine's `mov ecx, [esi + table]` /
#: `cmp esi, bound` and the calls it chains to, starting from the two calls before each
#: `"**** Too many parameters"` in the linker (server first: it tests the instance for zero).
BUILTIN_CHAINS: dict[str, dict[str, list[tuple[int, int]]]] = {
    # Plutonium r5346 t6zm.exe (13,090,072 bytes)
    "2aff340f22f0c68bf46511c7bbc6167e4bb84524817f54cae08e8f60e6f9afc3": {
        "server|function": [(0xD42BC8, 334), (0xC6ACC8, 220)],
        "client|function": [(0xD3B038, 250), (0xD3C838, 91)],
        "server|method": [(0xC68218, 278), (0xC6CA90, 22), (0xC6D0B0, 114), (0xC6A0E8, 29), (0xC6AA00, 29),
                          (0xC7CC70, 109), (0xC6C168, 95), (0xD44B18, 286)],
        "client|method": [(0xC62C90, 166), (0xC63CA8, 46)],
    },
    # Plutonium r5346 t6mp.exe (13,263,640 bytes)
    "770318175f0161aa7a1ff0f9a5530336836a99e72900d7608a63973e56004adf": {
        "server|function": [(0xD4DD28, 334), (0xC75160, 220)],
        "client|function": [(0xD461B8, 250), (0xD479B8, 90)],
        "server|method": [(0xC726A8, 278), (0xC76F18, 22), (0xC77538, 114), (0xC74580, 29), (0xC74E98, 29),
                          (0xC871A0, 109), (0xC76600, 95), (0xD4FC78, 286)],
        "client|method": [(0xC6D0D0, 166), (0xC6E0E8, 46)],
    },
}

#: A removed builtin: both counts are -1 and the handler is a stub; any call reports too many.
_REMOVED = 0xFFFFFFFF
_VARIADIC = 0x7FFFFFFF
_IDENT = re.compile(rb"^[a-z_][a-z0-9_]*$")


@dataclass(frozen=True)
class Builtin:
    name: str
    min_args: int
    max_args: int  # -1 for a removed builtin
    developer: bool

    def accepts(self, params: int) -> bool:
        return self.min_args <= params <= self.max_args


BuiltinTables = dict[str, dict[str, Builtin]]
"""{"server|function" | "server|method" | "client|function" | "client|method": {name: Builtin}}."""


def is_exe_builtin(name: str, instance: str) -> bool:
    return name.lower() in EXE_BUILTINS.get(instance, frozenset())


def _sections(data: bytes) -> tuple[int, list[tuple[int, int, int]]]:
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("not a PE image")
    count = struct.unpack_from("<H", data, pe + 6)[0]
    optional = struct.unpack_from("<H", data, pe + 20)[0]
    image_base = struct.unpack_from("<I", data, pe + 24 + 28)[0]
    first = pe + 24 + optional
    sections = []
    for k in range(count):
        virtual_size, virtual_address, raw_size, raw_pointer = struct.unpack_from("<IIII", data, first + 40 * k + 8)
        sections.append((virtual_address, raw_pointer, max(raw_size, 0)))
    return image_base, sections


def read_builtin_tables(exe: Path, *, cache_dir: Path | None = None) -> BuiltinTables | None:
    """
    The builtin tables of `exe`, or None when its build is not one `BUILTIN_CHAINS` knows (or any entry
    fails to read as a builtin, which means the addresses do not describe this file).
    """
    exe = Path(exe)
    try:
        stat = exe.stat()
    except OSError:
        return None
    cache = Path(cache_dir) / f"builtins_{exe.stem}_{stat.st_size}_{stat.st_mtime_ns}.json" if cache_dir else None
    if cache is not None and cache.is_file():
        try:
            raw = json.loads(cache.read_text(encoding="utf-8"))
            return {key: {n: Builtin(*v) for n, v in table.items()} for key, table in raw.items()}
        except (OSError, ValueError, TypeError):
            pass

    data = exe.read_bytes()
    chains = BUILTIN_CHAINS.get(hashlib.sha256(data).hexdigest())
    if chains is None:
        return None
    base, sections = _sections(data)

    def offset(address: int) -> int | None:
        rva = address - base
        for virtual_address, raw_pointer, raw_size in sections:
            if virtual_address <= rva < virtual_address + raw_size:
                return rva - virtual_address + raw_pointer
        return None

    tables: BuiltinTables = {}
    for key, chain in chains.items():
        found: dict[str, Builtin] = {}
        for start, count in chain:
            for k in range(count):
                at = offset(start + 24 * k)
                if at is None:
                    return None
                name_va, _id, low, high, _handler, flag = struct.unpack_from("<6I", data, at)
                name_at = offset(name_va)
                end = data.find(b"\0", name_at, name_at + 96) if name_at is not None else -1
                if end < 0 or not _IDENT.match(data[name_at:end]) or flag > 1:
                    return None
                name = data[name_at:end].decode("ascii")
                if low == high == _REMOVED:
                    entry = Builtin(name, 0, -1, bool(flag))
                else:
                    entry = Builtin(name, low, 1 << 30 if high == _VARIADIC else high, bool(flag))
                found.setdefault(name, entry)
        tables[key] = found

    if cache is not None:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({key: {n: [b.name, b.min_args, b.max_args, b.developer]
                                               for n, b in table.items()} for key, table in tables.items()}),
                             encoding="utf-8")
        except OSError:
            pass
    return tables


def game_executable(plutonium_storage: Path | None, gamemode: str) -> Path | None:
    """Plutonium's t6zm.exe / t6mp.exe beside its storage folder (`.../Plutonium/storage/t6`)."""
    if plutonium_storage is None:
        return None
    exe = Path(plutonium_storage).parent.parent / "games" / ("t6zm.exe" if gamemode == "zm" else "t6mp.exe")
    return exe if exe.is_file() else None
