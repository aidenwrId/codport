"""Black Ops II (T6) signed fastfiles: Salsa20 stream decryption and chunk decompression (as OpenAssetTools)."""

from __future__ import annotations

import hashlib
import struct
import zlib
from pathlib import Path

from Crypto.Cipher import Salsa20

KEY_PC = bytes.fromhex("641D8A2FE31D3AA63622BBC9CE8587229D42B0F8ED9B924130BF88B65EDC50BE")
KEY_XENON = bytes.fromhex("0E50F49F41231709603866562 2DD091332A209BA0A05A00E1377CEDB0A3CB1D3".replace(" ", ""))
STREAMS = 4
BLOCK_HASHES = 200
SHA1 = 20
HEADER_END = 0x138


class Decryptor:
    def __init__(self, zone_name: str, key: bytes):
        name = zone_name[:31]
        size = BLOCK_HASHES * STREAMS * SHA1
        table = bytearray(size)
        j = 0
        for i in range(0, size, 4):
            table[i:i + 4] = bytes([ord(name[j])]) * 4
            j = (j + 1) % len(name)
        self.table = table
        self.index = [0] * STREAMS
        self.key = key

    def _block(self, stream: int) -> int:
        return self.index[stream] * STREAMS * SHA1 + stream * SHA1

    def process(self, stream: int, data: bytes) -> bytes:
        at = self._block(stream)
        iv = bytes(self.table[at:at + 8])
        out = Salsa20.new(key=self.key, nonce=iv).decrypt(data)
        digest = hashlib.sha1(out).digest()
        self.index[stream] = (self.index[stream] + 1) % BLOCK_HASHES
        at = self._block(stream)
        for k in range(SHA1):
            self.table[at + k] ^= digest[k]
        return out


def chunks(data: bytes):
    pos = HEADER_END
    while pos + 4 <= len(data):
        size = struct.unpack_from(">I", data, pos)[0]
        if size == 0 or pos + 4 + size > len(data):
            break
        yield data[pos + 4:pos + 4 + size]
        pos += 4 + size


def zone_name(data: bytes) -> str:
    return data[0x18:0x38].split(b"\0", 1)[0].decode("latin-1")


def decompress_zone(path: Path, key: bytes, codec) -> bytes:
    """The zone's decrypted, decompressed data: chunks round-robin over the streams, in order."""
    data = Path(path).read_bytes()
    dec = Decryptor(zone_name(data), key)
    out = bytearray()
    for i, chunk in enumerate(chunks(data)):
        plain = dec.process(i % STREAMS, chunk)
        out += codec(plain)
    return bytes(out)


def zlib_raw(data: bytes) -> bytes:
    return zlib.decompress(data, -15)
