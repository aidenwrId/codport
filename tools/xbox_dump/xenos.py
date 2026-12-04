"""Xbox 360 (Xenos) texture untiling and block decoding, numpy-vectorised."""

from __future__ import annotations

import numpy as np

#: format -> (bytes per 4x4 block or texel, block-compressed)
FORMATS = {
    "DXT1": (8, True),
    "DXT3": (16, True),
    "DXT5": (16, True),
    "DXN": (16, True),
    "CTX1": (8, True),
    "A8R8G8B8": (4, False),
    "L8": (1, False),
}


def _tiled_offsets(width: int, height: int, bpp: int) -> np.ndarray:
    """Byte offset of each (x, y) element in a Xenos 2D tiled surface (XGAddress2DTiledOffset)."""
    log_bpp = {1: 0, 2: 1, 4: 2, 8: 3, 16: 4}[bpp]
    aligned_w = (width + 31) & ~31
    y, x = np.mgrid[0:height, 0:width].astype(np.int64)
    macro = ((x >> 5) + (y >> 5) * (aligned_w >> 5)) << (log_bpp + 7)
    micro = ((x & 7) + ((y & 0xE) << 2)) << log_bpp
    offset = macro + ((micro & ~0xF) << 1) + (micro & 0xF) + ((y & 1) << 4)
    return (((offset & ~0x1FF) << 3) + ((y & 16) << 7) + ((offset & 0x1C0) << 2)
            + (((((y & 8) >> 2) + (x >> 3)) & 3) << 6) + (offset & 0x3F))


def tiled_size(width: int, height: int, fmt: str) -> int:
    bpp, block = FORMATS[fmt]
    w, h = ((width + 3) // 4, (height + 3) // 4) if block else (width, height)
    return ((w + 31) & ~31) * ((h + 31) & ~31) * bpp


def untile(data: bytes, width: int, height: int, fmt: str) -> np.ndarray | None:
    """The surface's elements (blocks or texels) in linear order, 16-bit words swapped to little-endian."""
    bpp, block = FORMATS[fmt]
    w, h = ((width + 3) // 4, (height + 3) // 4) if block else (width, height)
    offs = _tiled_offsets(w, h, bpp)
    if offs.max() + bpp > len(data):
        return None
    raw = np.frombuffer(data, dtype=np.uint8)
    idx = offs[..., None] + np.arange(bpp)
    elems = raw[idx]                                   # (h, w, bpp)
    if bpp >= 2:
        elems = elems.reshape(h, w, bpp // 2, 2)[..., ::-1].reshape(h, w, bpp)
    return elems


def _rgb565(c: np.ndarray) -> np.ndarray:
    r = ((c >> 11) & 31) * 255 // 31
    g = ((c >> 5) & 63) * 255 // 63
    b = (c & 31) * 255 // 31
    return np.stack([r, g, b], axis=-1).astype(np.int32)


def _dxt1_colour(blocks: np.ndarray, force_four: bool = False) -> np.ndarray:
    c0 = blocks[..., 0].astype(np.int32) | (blocks[..., 1].astype(np.int32) << 8)
    c1 = blocks[..., 2].astype(np.int32) | (blocks[..., 3].astype(np.int32) << 8)
    p0, p1 = _rgb565(c0), _rgb565(c1)
    four = (c0 > c1)[..., None] | force_four
    p2 = np.where(four, (2 * p0 + p1) // 3, (p0 + p1) // 2)
    p3 = np.where(four, (p0 + 2 * p1) // 3, 0)
    palette = np.stack([p0, p1, p2, p3], axis=-2)      # (h, w, 4, 3)
    bits = (blocks[..., 4].astype(np.uint32) | (blocks[..., 5].astype(np.uint32) << 8)
            | (blocks[..., 6].astype(np.uint32) << 16) | (blocks[..., 7].astype(np.uint32) << 24))
    sel = (bits[..., None] >> (2 * np.arange(16))) & 3  # (h, w, 16)
    px = np.take_along_axis(palette, sel[..., None].repeat(3, axis=-1), axis=-2)
    return px                                            # (h, w, 16, 3)


def _alpha_interp(blocks: np.ndarray) -> np.ndarray:
    a0 = blocks[..., 0].astype(np.int32)
    a1 = blocks[..., 1].astype(np.int32)
    eight = (a0 > a1)[..., None]
    k = np.arange(8)
    lerp8 = np.where(k == 0, a0[..., None], np.where(k == 1, a1[..., None],
                     ((8 - k) * a0[..., None] + (k - 1) * a1[..., None]) // 7))
    lerp6 = np.where(k == 0, a0[..., None], np.where(k == 1, a1[..., None],
                     np.where(k < 6, ((6 - k) * a0[..., None] + (k - 1) * a1[..., None]) // 5,
                              np.where(k == 6, 0, 255))))
    table = np.where(eight, lerp8, lerp6)               # (h, w, 8)
    bits = np.zeros(blocks.shape[:-1], dtype=np.uint64)
    for i in range(6):
        bits |= blocks[..., 2 + i].astype(np.uint64) << np.uint64(8 * i)
    sel = ((bits[..., None] >> (np.arange(16, dtype=np.uint64) * np.uint64(3))) & np.uint64(7)).astype(np.int64)
    return np.take_along_axis(table, sel, axis=-1)      # (h, w, 16)


def _assemble(px: np.ndarray) -> np.ndarray:
    """(h, w, 16, c) block texels -> (4h, 4w, c) image."""
    h, w = px.shape[:2]
    c = px.shape[-1]
    return px.reshape(h, w, 4, 4, c).transpose(0, 2, 1, 3, 4).reshape(h * 4, w * 4, c)


def decode(data: bytes, width: int, height: int, fmt: str) -> np.ndarray | None:
    """An RGBA uint8 image of the surface's top level, or None if the data is too short."""
    elems = untile(data, width, height, fmt)
    if elems is None:
        return None
    if fmt == "DXT1":
        rgb = _dxt1_colour(elems)
        img = np.concatenate([rgb, np.full(rgb.shape[:-1] + (1,), 255)], axis=-1)
    elif fmt in ("DXT3", "DXT5"):
        rgb = _dxt1_colour(elems[..., 8:], force_four=True)
        if fmt == "DXT5":
            a = _alpha_interp(elems[..., :8])
        else:
            nib = np.zeros(elems.shape[:-1] + (16,), dtype=np.int32)
            for i in range(8):
                byte = elems[..., i].astype(np.int32)
                nib[..., 2 * i] = (byte & 15) * 17
                nib[..., 2 * i + 1] = (byte >> 4) * 17
            a = nib
        img = np.concatenate([rgb, a[..., None]], axis=-1)
    elif fmt == "DXN":
        x = _alpha_interp(elems[..., :8])
        y = _alpha_interp(elems[..., 8:])
        nx, ny = x / 127.5 - 1, y / 127.5 - 1
        nz = np.sqrt(np.clip(1 - nx * nx - ny * ny, 0, 1))
        img = np.stack([x, y, (nz * 127.5 + 127.5).astype(np.int32), np.full_like(x, 255)], axis=-1)
    elif fmt == "CTX1":
        x0, y0, x1, y1 = (elems[..., i].astype(np.int32) for i in range(4))
        pal_x = np.stack([x0, x1, (2 * x0 + x1) // 3, (x0 + 2 * x1) // 3], axis=-1)
        pal_y = np.stack([y0, y1, (2 * y0 + y1) // 3, (y0 + 2 * y1) // 3], axis=-1)
        bits = (elems[..., 4].astype(np.uint32) | (elems[..., 5].astype(np.uint32) << 8)
                | (elems[..., 6].astype(np.uint32) << 16) | (elems[..., 7].astype(np.uint32) << 24))
        sel = ((bits[..., None] >> (2 * np.arange(16))) & 3).astype(np.int64)
        x = np.take_along_axis(pal_x, sel, axis=-1)
        y = np.take_along_axis(pal_y, sel, axis=-1)
        nx, ny = x / 127.5 - 1, y / 127.5 - 1
        nz = np.sqrt(np.clip(1 - nx * nx - ny * ny, 0, 1))
        img = np.stack([x, y, (nz * 127.5 + 127.5).astype(np.int32), np.full_like(x, 255)], axis=-1)
    elif fmt == "A8R8G8B8":
        e = elems.astype(np.int32)                   # bytes A R G B after word swap? keep ARGB order
        return np.stack([e[..., 1], e[..., 2], e[..., 3], e[..., 0]], axis=-1).astype(np.uint8)
    elif fmt == "L8":
        l = elems[..., 0].astype(np.int32)
        return np.stack([l, l, l, np.full_like(l, 255)], axis=-1).astype(np.uint8)
    else:
        return None
    return _assemble(np.clip(img, 0, 255)).astype(np.uint8)


def seam_ratio(img: np.ndarray, tile: int) -> float:
    """How much sharper the edges between Xenos macro tiles are than the picture's own: ~1 when the guessed
    width is right, far above 1 when tiles have been laid out in the wrong order."""
    f = img[..., :3].astype(np.float32)
    h, w = f.shape[:2]
    inner_x = np.abs(np.diff(f, axis=1)).mean() + 1e-3
    inner_y = np.abs(np.diff(f, axis=0)).mean() + 1e-3
    ratios = []
    xs = [x for x in range(tile, w, tile)]
    ys = [y for y in range(tile, h, tile)]
    if xs:
        ratios.append(np.mean([np.abs(f[:, x] - f[:, x - 1]).mean() for x in xs]) / inner_x)
    if ys:
        ratios.append(np.mean([np.abs(f[y] - f[y - 1]).mean() for y in ys]) / inner_y)
    return float(np.mean(ratios)) if ratios else 1.0


def roughness(img: np.ndarray) -> float:
    """Mean neighbour difference of the colour channels: low for a real picture, high for noise."""
    f = img[..., :3].astype(np.float32)
    return float(np.abs(np.diff(f, axis=0)).mean() + np.abs(np.diff(f, axis=1)).mean())
