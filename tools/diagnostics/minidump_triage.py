"""
Offline triage of a Plutonium/T6 minidump (32-bit x86).

Reads the exception stream, the faulting thread's CONTEXT, the module list and
memory (both MemoryList and Memory64List streams), then:

* disassembles the code around the faulting EIP straight out of the dump's own
  memory (so a SteamStub-packed exe on disk does not matter),
* scans the faulting thread's stack for values that point into loaded modules
  and immediately follow a CALL instruction -- i.e. plausible return addresses
  -- and disassembles each call site.

Nothing here launches or attaches to the game. Usage:

    python tools/diagnostics/minidump_triage.py <dump.dmp> [--stack-words 400]
"""

from __future__ import annotations

import argparse
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

try:
    import capstone  # type: ignore
except ImportError:  # pragma: no cover - optional
    capstone = None

STREAM_THREAD_LIST = 3
STREAM_MODULE_LIST = 4
STREAM_MEMORY_LIST = 5
STREAM_EXCEPTION = 6
STREAM_SYSTEM_INFO = 7
STREAM_MEMORY64_LIST = 9

CTX_REGS = {
    "edi": 0x9C, "esi": 0xA0, "ebx": 0xA4, "edx": 0xA8, "ecx": 0xAC,
    "eax": 0xB0, "ebp": 0xB4, "eip": 0xB8, "eflags": 0xC0, "esp": 0xC4,
}


@dataclass
class Module:
    base: int
    size: int
    name: str


class Dump:
    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        sig, ver, nstreams, dir_rva = struct.unpack_from("<4sIII", self.data, 0)
        if sig != b"MDMP":
            raise ValueError("not a minidump")
        self.streams: dict[int, tuple[int, int]] = {}
        for i in range(nstreams):
            stype, size, rva = struct.unpack_from("<III", self.data, dir_rva + i * 12)
            self.streams.setdefault(stype, (size, rva))
        self.ranges: list[tuple[int, int, int]] = []  # (va, size, file offset)
        self._load_memory()
        self.modules = self._load_modules()

    def _string(self, rva: int) -> str:
        (length,) = struct.unpack_from("<I", self.data, rva)
        return self.data[rva + 4: rva + 4 + length].decode("utf-16-le", "replace")

    def _load_memory(self) -> None:
        if STREAM_MEMORY64_LIST in self.streams:
            _, rva = self.streams[STREAM_MEMORY64_LIST]
            count, base_rva = struct.unpack_from("<QQ", self.data, rva)
            off = base_rva
            for i in range(count):
                va, size = struct.unpack_from("<QQ", self.data, rva + 16 + i * 16)
                self.ranges.append((va, size, off))
                off += size
        if STREAM_MEMORY_LIST in self.streams:
            _, rva = self.streams[STREAM_MEMORY_LIST]
            (count,) = struct.unpack_from("<I", self.data, rva)
            for i in range(count):
                va, size, loc_rva = struct.unpack_from("<QII", self.data, rva + 4 + i * 16)
                self.ranges.append((va, size, loc_rva))
        self.ranges.sort()

    def _load_modules(self) -> list[Module]:
        mods: list[Module] = []
        if STREAM_MODULE_LIST not in self.streams:
            return mods
        _, rva = self.streams[STREAM_MODULE_LIST]
        (count,) = struct.unpack_from("<I", self.data, rva)
        for i in range(count):
            entry = rva + 4 + i * 108
            base, size, _cs, _ts, name_rva = struct.unpack_from("<QIIII", self.data, entry)
            mods.append(Module(base, size, self._string(name_rva)))
        return mods

    def read(self, va: int, size: int) -> bytes | None:
        for rva_va, rsize, off in self.ranges:
            if rva_va <= va and va + size <= rva_va + rsize:
                start = off + (va - rva_va)
                return self.data[start:start + size]
        return None

    def module_for(self, va: int) -> Module | None:
        for m in self.modules:
            if m.base <= va < m.base + m.size:
                return m
        return None

    def exception(self) -> dict:
        _, rva = self.streams[STREAM_EXCEPTION]
        thread_id, _align = struct.unpack_from("<II", self.data, rva)
        code, flags, _rec, addr, nparams, _unused = struct.unpack_from("<IIQQII", self.data, rva + 8)
        params = struct.unpack_from("<15Q", self.data, rva + 8 + 32)
        ctx_size, ctx_rva = struct.unpack_from("<II", self.data, rva + 8 + 152)
        ctx = self.data[ctx_rva: ctx_rva + ctx_size]
        regs = {k: struct.unpack_from("<I", ctx, off)[0] for k, off in CTX_REGS.items()}
        return {
            "thread": thread_id, "code": code, "flags": flags, "address": addr,
            "params": params[:nparams], "regs": regs,
        }


def disasm(dump: Dump, va: int, before: int = 48, after: int = 32, mark: int | None = None) -> list[str]:
    out: list[str] = []
    if capstone is None:
        return ["(capstone not installed)"]
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    # Linear sweep from several start offsets; keep the one that lands on `mark`.
    for back in range(before, -1, -1):
        code = dump.read(va - back, back + after)
        if code is None:
            continue
        insns = list(md.disasm(code, va - back))
        if any(i.address == (mark if mark is not None else va) for i in insns):
            for i in insns:
                flag = "=>" if i.address == (mark if mark is not None else va) else "  "
                out.append(f"{flag} {i.address:08X}  {i.bytes.hex():<20} {i.mnemonic} {i.op_str}")
            return out
    return [f"(could not disassemble around {va:08X})"]


def is_return_address(dump: Dump, value: int) -> str | None:
    """Return the call instruction text if `value` directly follows a CALL."""
    if capstone is None:
        return None
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    for length in (5, 6, 2, 3, 7):
        code = dump.read(value - length, length)
        if code is None:
            continue
        insns = list(md.disasm(code, value - length))
        if len(insns) == 1 and insns[0].mnemonic == "call" and insns[0].size == length:
            return f"{insns[0].mnemonic} {insns[0].op_str}"
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dump", type=Path)
    ap.add_argument("--stack-words", type=int, default=600)
    args = ap.parse_args(argv)

    dump = Dump(args.dump)
    exc = dump.exception()
    regs = exc["regs"]
    print(f"dump: {args.dump.name}")
    print(f"exception code 0x{exc['code']:08X} at 0x{exc['address']:08X}  params={[hex(p) for p in exc['params']]}")
    print("regs: " + " ".join(f"{k}={v:08X}" for k, v in regs.items()))
    mod = dump.module_for(regs["eip"])
    print(f"eip module: {mod.name if mod else '?'} base={mod.base:08X}" if mod else "eip module: ?")
    print("--- code at eip ---")
    for line in disasm(dump, regs["eip"]):
        print(line)

    print("--- plausible return addresses on stack ---")
    esp = regs["esp"]
    raw = dump.read(esp, args.stack_words * 4)
    if raw is None:
        # the stack range may straddle two memory ranges; read word by word
        words = []
        for i in range(args.stack_words):
            b = dump.read(esp + 4 * i, 4)
            if b is None:
                break
            words.append(struct.unpack("<I", b)[0])
    else:
        words = list(struct.unpack(f"<{len(raw)//4}I", raw))
    shown = 0
    for i, value in enumerate(words):
        m = dump.module_for(value)
        if not m:
            continue
        call = is_return_address(dump, value)
        if not call:
            continue
        print(f"[esp+{4*i:04X}] {value:08X} {m.name.rsplit(chr(92),1)[-1]}+{value-m.base:X}  after '{call}'")
        shown += 1
        if shown >= 40:
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
