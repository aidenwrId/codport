"""Black Ops II Xbox 360 IPAK image packs: index, metadata and entry data (XMemCompress blocks)."""

from __future__ import annotations

import ctypes
import re
import struct
from dataclasses import dataclass
from pathlib import Path

_DLL = ctypes.CDLL(str(Path(__file__).with_name("xmem.dll")))
WINDOW_BITS = 17


def xmem_decompress(data: bytes, capacity: int = 0x100000) -> bytes:
    out = ctypes.create_string_buffer(capacity)
    n = _DLL.xmem_decompress(data, len(data), out, capacity, WINDOW_BITS)
    if n < 0:
        raise ValueError(f"xmem error {n}")
    return out.raw[:n]


@dataclass
class Entry:
    key: int
    offset: int
    size: int
    name: str = ""
    iwi_offset: int = 0
    iwi_size: int = 0


_META = re.compile(rb"iwi: (?P<name>[^\n]+)\noffset: (?P<off>\d+)\nsize: (?P<size>\d+)\n")


class Ipak:
    def __init__(self, path: Path):
        import mmap

        self.path = Path(path)
        self._file = open(self.path, "rb")
        self.data = mmap.mmap(self._file.fileno(), 0, access=mmap.ACCESS_READ)
        magic, self.version, _size, count = struct.unpack_from(">4sIII", self.data, 0)
        if magic != b"IPAK":
            raise ValueError("not an IPAK")
        self.sections = {}
        for i in range(count):
            kind, off, size, items = struct.unpack_from(">IIII", self.data, 16 + i * 16)
            self.sections[kind] = (off, size, items)
        self.entries: list[Entry] = []
        off, _size, items = self.sections[1]
        for i in range(items):
            key, eoff, esize = struct.unpack_from(">QII", self.data, off + i * 16)
            self.entries.append(Entry(key, eoff, esize))
        self._read_metadata()

    def _read_metadata(self) -> None:
        if 3 not in self.sections:
            return
        off, size, _items = self.sections[3]
        blob = self.data[off:off + size]
        by_key = {e.key: e for e in self.entries}
        pos = 0
        while pos + 16 <= len(blob):
            key, length = struct.unpack_from(">QI", blob, pos)
            text = blob[pos + 16:pos + 16 + length]
            pos += 16 + length
            m = _META.search(text)
            entry = by_key.get(key)
            if m and entry is not None:
                entry.name = m.group("name").decode("latin-1")
                entry.iwi_offset = int(m.group("off"))
                entry.iwi_size = int(m.group("size"))

    def read(self, entry: Entry) -> bytes:
        """The entry's bytes, every block's commands decompressed and joined."""
        base = self.sections[2][0]
        p = base + entry.offset
        end = p + entry.size
        out = bytearray()
        while p < end:
            header = struct.unpack_from(">32I", self.data, p)
            count = header[0] >> 24
            q = p + 128
            total = 0
            for cmd in header[1:1 + count]:
                size, flag = cmd & 0xFFFFFF, cmd >> 24
                chunk = self.data[q:q + size]
                if flag == 0:
                    out += chunk
                elif flag == 2:
                    out += xmem_decompress(chunk)
                # other flags (0xCF): no image data
                q += size
                total += size
            p = (p + 128 + total + 127) // 128 * 128
        return bytes(out)
