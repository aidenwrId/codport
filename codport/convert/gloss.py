"""
Black Ops' specular alpha is roughness; Black Ops II's is gloss.

Read out of both games' lit shaders (Black Ops wc_l_sm lmap_5b45612b and the mc_l_sm lprobe
shaders; Black Ops II lmap_353f0d80 / lmap_b0662fa9):

    Black Ops      probe LOD = 8 * a        highlight power = 2^(13 (1 - a))   fresnel / (1 + 3.5 a)
    Black Ops II   probe LOD = 4 - 4 * a    highlight power = 2^(13 a)         fresnel rises with a

so Black Ops' `a` is Black Ops II's `1 - a`. Carried as it was, every rough Black Ops surface
became a sharp mirror in Black Ops II -- a DXT1 specular map, which reads alpha 1, most of all:
fully rough in Black Ops, perfectly glossy in Black Ops II. zombie_coast binds 198 specular maps,
median alpha 0.66.

The inversion is done inside the compressed blocks, so nothing is re-encoded: a DXT5 alpha block
swaps its endpoints and remaps its indices (both of its modes keep their mode), a DXT3 block
inverts its 4-bit alphas, and a DXT1 map becomes DXT5 with alpha 0 (its alpha was 1).
"""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np

IWI_DXT1, IWI_DXT3, IWI_DXT5 = 0x0B, 0x0C, 0x0D
_BLOCK = {IWI_DXT1: 8, IWI_DXT3: 16, IWI_DXT5: 16}

#: Index remaps for an inverted DXT5 alpha block whose endpoints are swapped.
_REMAP_8 = np.array([1, 0, 7, 6, 5, 4, 3, 2], dtype=np.uint64)   # a0 > a1: 8 interpolated values
_REMAP_6 = np.array([1, 0, 5, 4, 3, 2, 7, 6], dtype=np.uint64)   # a0 <= a1: 6 values + 0 and 255


def invert_dxt5_alpha(blocks: np.ndarray) -> np.ndarray:
    """[n, 16] DXT5 blocks with alpha replaced by 255 - alpha, exactly."""
    out = blocks.copy()
    a0 = blocks[:, 0].astype(np.int32)
    a1 = blocks[:, 1].astype(np.int32)
    out[:, 0] = 255 - a1
    out[:, 1] = 255 - a0
    bits = np.zeros(len(blocks), dtype=np.uint64)
    for i in range(6):
        bits |= blocks[:, 2 + i].astype(np.uint64) << np.uint64(8 * i)
    eight = (a0 > a1)
    new_bits = np.zeros_like(bits)
    for p in range(16):
        idx = (bits >> np.uint64(3 * p)) & np.uint64(7)
        mapped = np.where(eight, _REMAP_8[idx.astype(np.int64)], _REMAP_6[idx.astype(np.int64)])
        new_bits |= mapped.astype(np.uint64) << np.uint64(3 * p)
    for i in range(6):
        out[:, 2 + i] = ((new_bits >> np.uint64(8 * i)) & np.uint64(0xFF)).astype(np.uint8)
    return out


def invert_dxt3_alpha(blocks: np.ndarray) -> np.ndarray:
    out = blocks.copy()
    out[:, :8] = 255 - blocks[:, :8]  # every 4-bit alpha a becomes 15 - a
    return out


def dxt1_to_dxt5_zero_alpha(blocks: np.ndarray) -> np.ndarray:
    """[n, 8] DXT1 blocks as [n, 16] DXT5 blocks with alpha 0 everywhere."""
    out = np.zeros((len(blocks), 16), dtype=np.uint8)
    out[:, 8:] = blocks
    # DXT5 always reads its colour block in four-colour mode. A DXT1 block in three-colour mode
    # (c0 <= c1) is swapped into four-colour order; its midpoint entry lands on the nearer third.
    c0 = blocks[:, 0].astype(np.uint16) | (blocks[:, 1].astype(np.uint16) << 8)
    c1 = blocks[:, 2].astype(np.uint16) | (blocks[:, 3].astype(np.uint16) << 8)
    three = c0 <= c1
    if three.any():
        sel = np.where(three)[0]
        swapped = out[sel].copy()
        swapped[:, 8:10] = blocks[sel, 2:4]
        swapped[:, 10:12] = blocks[sel, 0:2]
        bits = (blocks[sel, 4].astype(np.uint32) | (blocks[sel, 5].astype(np.uint32) << 8)
                | (blocks[sel, 6].astype(np.uint32) << 16) | (blocks[sel, 7].astype(np.uint32) << 24))
        remap = np.array([1, 0, 2, 3], dtype=np.uint32)  # c0<->c1; mid -> 2/3 point; black -> 1/3 point
        new = np.zeros_like(bits)
        for p in range(16):
            new |= remap[(bits >> (2 * p)) & 3] << (2 * p)
        for i in range(4):
            swapped[:, 12 + i] = (new >> (8 * i)) & 0xFF
        out[sel] = swapped
    return out


def invert_gloss_iwi(data: bytes) -> bytes | None:
    """An IWI v27 specular map with its alpha turned from roughness into gloss; None if unsupported."""
    if len(data) < 64 or data[:3] != b"IWi" or data[3] != 27:
        return None
    fmt, flags, width, height, depth = struct.unpack_from("<BBHHH", data, 4)
    if fmt not in _BLOCK or flags & 0x04 or depth != 1:
        return None
    unit = _BLOCK[fmt]

    def level_size(m: int, block: int) -> int:
        return max(1, (max(1, width >> m) + 3) // 4) * max(1, (max(1, height >> m) + 3) // 4) * block

    # Levels are stored smallest first; count them from the file size.
    body = data[64:]
    mips, total = 0, 0
    while True:
        size = level_size(mips, unit)
        if total + size > len(body):
            break
        total += size
        mips += 1
        if max(1, width >> (mips - 1)) == 1 and max(1, height >> (mips - 1)) == 1:
            break
    if mips == 0 or total != len(body):
        return None

    out_fmt = IWI_DXT5 if fmt == IWI_DXT1 else fmt
    levels, at = {}, 0
    for m in reversed(range(mips)):
        size = level_size(m, unit)
        blocks = np.frombuffer(body[at:at + size], dtype=np.uint8).reshape(-1, unit)
        at += size
        if fmt == IWI_DXT5:
            levels[m] = invert_dxt5_alpha(blocks).tobytes()
        elif fmt == IWI_DXT3:
            levels[m] = invert_dxt3_alpha(blocks).tobytes()
        else:
            levels[m] = dxt1_to_dxt5_zero_alpha(blocks).tobytes()

    new_body, sizes, running = b"", [0] * 8, 64
    for m in reversed(range(mips)):
        new_body += levels[m]
        running += len(levels[m])
        if m < 8:
            sizes[m] = running
    header = bytearray(data[:64])
    header[4] = out_fmt
    struct.pack_into("<8I", header, 32, *sizes)
    return bytes(header) + new_body


def gloss_image_name(image: str) -> str:
    from codport.formats.iwi import fit_image_name

    return fit_image_name(f"{image}_cpgloss")


def write_gloss_variant(source_iwi: Path, destination_dir: Path) -> Path | None:
    """Write `<image>_cpgloss.iwi` beside the others; its path, or None when it cannot be made."""
    try:
        converted = invert_gloss_iwi(Path(source_iwi).read_bytes())
    except OSError:
        return None
    if converted is None:
        return None
    target = Path(destination_dir) / f"{gloss_image_name(Path(source_iwi).stem)}.iwi"
    target.write_bytes(converted)
    return target
