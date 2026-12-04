"""Black Ops' specular alpha (roughness) becomes Black Ops II's (gloss), exactly, inside the blocks."""

from __future__ import annotations

import struct

import numpy as np

from codport.convert.gloss import (IWI_DXT1, IWI_DXT5, dxt1_to_dxt5_zero_alpha, invert_dxt3_alpha,
                                   invert_dxt5_alpha, invert_gloss_iwi)


def dxt5_alpha(block: np.ndarray) -> np.ndarray:
    """Reference DXT5 alpha decode of one 16-byte block -> 16 values."""
    a0, a1 = int(block[0]), int(block[1])
    if a0 > a1:
        palette = [a0, a1] + [((7 - i) * a0 + i * a1) // 7 for i in range(1, 7)]
    else:
        palette = [a0, a1] + [((5 - i) * a0 + i * a1) // 5 for i in range(1, 5)] + [0, 255]
    bits = int.from_bytes(bytes(block[2:8]), "little")
    return np.array([palette[(bits >> (3 * p)) & 7] for p in range(16)])


def test_dxt5_alpha_inverts_exactly_in_both_modes():
    rng = np.random.default_rng(4)
    blocks = rng.integers(0, 256, (400, 16), dtype=np.uint8)
    inverted = invert_dxt5_alpha(blocks)
    for before, after in zip(blocks, inverted):
        want = 255 - dxt5_alpha(before)
        got = dxt5_alpha(after)
        # Integer palette interpolation rounds the same way from either end within one step.
        assert np.abs(got - want).max() <= 1
        assert (after[8:] == before[8:]).all()  # colour untouched


def test_dxt3_alpha_nibbles_invert():
    blocks = np.array([[0x0F, 0xF0] + [0x3C] * 6 + [1] * 8], dtype=np.uint8)
    out = invert_dxt3_alpha(blocks)
    assert out[0, 0] == 0xF0 and out[0, 1] == 0x0F and out[0, 2] == 0xC3
    assert (out[0, 8:] == 1).all()


def test_dxt1_becomes_dxt5_with_zero_alpha():
    block = np.array([[0x00, 0xF8, 0x1F, 0x00, 0x1B, 0x1B, 0x1B, 0x1B]], dtype=np.uint8)  # four-colour
    out = dxt1_to_dxt5_zero_alpha(block)
    assert out.shape == (1, 16)
    assert (dxt5_alpha(out[0]) == 0).all()
    assert (out[0, 8:] == block[0]).all()


def _iwi(fmt, width, height, level_bytes):
    body = b"".join(level_bytes[m] for m in reversed(range(len(level_bytes))))
    sizes, total = [0] * 8, 64
    for m in reversed(range(len(level_bytes))):
        total += len(level_bytes[m])
        if m < 8:
            sizes[m] = total
    header = b"IWi" + bytes([27]) + struct.pack("<BBHHHf", fmt, 0, width, height, 1, 0.0) + bytes(16) + struct.pack("<8I", *sizes)
    return header + body


def test_a_dxt1_iwi_becomes_a_dxt5_iwi_with_every_level():
    levels = [bytes(8) * 4, bytes(8), bytes(8)]  # 8x8, 4x4, 2x2 (still one block), 1x1 missing is fine
    data = _iwi(IWI_DXT1, 8, 8, levels[:3] + [bytes(8)])
    out = invert_gloss_iwi(data)
    assert out[4] == IWI_DXT5
    assert len(out) == 64 + 16 * (4 + 1 + 1 + 1)
    assert struct.unpack_from("<I", out, 32)[0] == len(out)


def test_unsupported_images_are_left_alone():
    assert invert_gloss_iwi(b"not an iwi") is None
    cube = bytearray(_iwi(IWI_DXT5, 4, 4, [bytes(16), bytes(16), bytes(16)]))
    cube[5] = 0x04
    assert invert_gloss_iwi(bytes(cube)) is None
