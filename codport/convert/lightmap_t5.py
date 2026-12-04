"""
Black Ops world lightmaps, rebuilt in the layout Black Ops II's world shaders read.

Both layouts were read out of the games' own world shaders -- D3DDisassemble on the
stock technique sets (`tools/diagnostics/shader_disasm.py`) -- not inferred from the
pixels. Earlier versions of this port shipped Black Ops' `secondary` image as is,
which Black Ops II samples as three unrelated bands.

**Black Ops** (`wc_l_sm_r0c0n0s0`, pixel shader `pimp_shader_lmap_5b45612b`, ps_3_0)
samples three images at lightmap UV (u, v). A *page* is the size of `secondaryB`::

    secondary   1 page wide, 2 pages tall, R5G6B5
                  page 0 at (u, v/2):       r, b = ambient chromaticity; g = direction x
                  page 1 at (u, v/2 + 1/2): r, b = directional chromaticity; g = direction y
    secondaryB  1 page, two 16-bit channels (low word r, high word g)
                  Ia = r * 31.875   Id = g * 31.875
    primary     2 pages wide, 2 pages tall, DXT1, green only. Sampled only by the
                sun and spot techniques: the primary light's baked visibility.

    ambient     = Ia * (4 r0, 2 (1 - r0 - b0), 4 b0)
    directional = Id * (4 r1, 2 (1 - r1 - b1), 4 b1)
    d           = (g0, g1) * 4 - 2
    k           = exp(-|d|^2) * 0.6 + 0.4
    diffuse     = ambient * occ(bump) + directional * saturate(dot(d, bump) * k + k)

The page size varies per map: mp_area51's is 512x1024 (secondary 512x2048, primary
1024x2048) and mp_nuked's is 1024x1024 (secondary 1024x2048, primary 2048x2048). The
encoding does not: the shader works in normalised lightmap UVs.

**Black Ops II** (`wpc_lit_sm_r0c0n0s0_1zzj1138`, `pimp_shader_lmap_353f0d80`, ps_4_0)
samples one image, lightmapSamplerSecondary, as three stacked pages::

    page 0 at (u, v/3):       ambient     = rgb / (a + 1e-6)
    page 1 at (u, v/3 + 1/3): directional = rgb / (a + 1e-6)
    page 2 at (u, v/3 + 2/3): direction   = rgb * 2 - 1, world space
                              a = primary light visibility: the sun technique
                              (`pimp_shader_lmap_49f7ec67`) multiplies sunDiffuse by it
    diffuse = ambient + directional * saturate(dot(direction, N))

**The conversion** is exact for a surface without a normal map, where Black Ops'
diffuse is `ambient + directional * k`::

    page 0 = ambient + directional * k
    page 1 = 0
    page 2 = a placeholder direction; alpha = primary visibility averaged 2x2

The atlas is one page wide and three pages tall -- 512x3072 for mp_area51, exactly the
size of stock mp_nuketown_2020's lightmap0, and 1024x3072 for a 1024-wide page, a width
stock maps use too -- and no lightmap UV changes: each shader scales v per page itself.

What is lost, and reported: Black Ops bends its directional bake with the normal map;
here that term is folded into ambient, so baked light no longer follows bump detail.
Sun light is dynamic in both games and keeps its baked shadow through page 2 alpha.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

#: mp_area51's page, kept as the default a caller gets without a set to read it from.
PAGE_WIDTH = 512
PAGE_HEIGHT = 1024
#: Black Ops' intensity scale for secondaryB, the shader constant c3.x (255 / 8).
INTENSITY_SCALE = 31.875
#: Stored in page 2's colour, which only matters where page 1 is non-zero.
PLACEHOLDER_DIRECTION = (128, 128, 255)


@dataclass
class AtlasResult:
    ok: bool = False
    reason: str = ""
    path: Path | None = None
    width: int = 0
    height: int = 0
    stats: dict[str, Any] = field(default_factory=dict)


def _read_dds(path: str | Path) -> tuple[int, int, bytes, int, tuple[int, int, int, int], bytes]:
    data = Path(path).read_bytes()
    if len(data) < 128 or data[:4] != b"DDS ":
        raise ValueError(f"{Path(path).name} is not a DDS file")
    height, width = struct.unpack_from("<II", data, 12)
    fourcc = data[84:88]
    bits = struct.unpack_from("<I", data, 88)[0]
    masks = struct.unpack_from("<4I", data, 92)
    offset = 128 + (20 if fourcc == b"DX10" else 0)
    return width, height, fourcc, bits, masks, data[offset:]


def _power_of_two(value: int) -> bool:
    return value >= 4 and value & (value - 1) == 0


def decode_secondary(path: str | Path, page: tuple[int, int] = (PAGE_WIDTH, PAGE_HEIGHT)) -> np.ndarray:
    """(2 * page height, page width, 3) floats in [0, 1]: R5G6B5 as the sampler returns it."""
    page_width, page_height = page
    width, height, fourcc, bits, masks, payload = _read_dds(path)
    if (width, height) != (page_width, 2 * page_height) or bits != 16 or masks[:3] != (0xF800, 0x07E0, 0x001F):
        raise ValueError(f"secondary is {width}x{height} {bits}-bit masks {tuple(hex(m) for m in masks[:3])}, "
                         f"expected {page_width}x{2 * page_height} R5G6B5")
    v = np.frombuffer(payload[: width * height * 2], dtype="<u2").reshape(height, width)
    return np.stack([((v >> 11) & 31) / 31.0, ((v >> 5) & 63) / 63.0, (v & 31) / 31.0], axis=-1)


def decode_secondary_b(path: str | Path) -> np.ndarray:
    """(page height, page width, 2) floats in [0, 1]: the low and high 16-bit words.

    This image is exactly one page, so its shape is what the rest of the set is
    checked against.
    """
    width, height, fourcc, bits, masks, payload = _read_dds(path)
    if not (_power_of_two(width) and _power_of_two(height)) or bits != 32 or masks[:2] != (0x0000FFFF, 0xFFFF0000):
        raise ValueError(f"secondaryB is {width}x{height} {bits}-bit masks {tuple(hex(m) for m in masks[:2])}, "
                         "expected a power-of-two page with two 16-bit channels")
    v = np.frombuffer(payload[: width * height * 4], dtype="<u4").reshape(height, width)
    return np.stack([(v & 0xFFFF) / 65535.0, (v >> 16) / 65535.0], axis=-1)


def decode_primary_visibility(path: str | Path, page: tuple[int, int] = (PAGE_WIDTH, PAGE_HEIGHT)) -> np.ndarray:
    """(page height, page width) visibility in [0, 1]: primary's green channel averaged 2x2."""
    page_width, page_height = page
    width, height, fourcc, _bits, _masks, _payload = _read_dds(path)
    if (width, height) != (2 * page_width, 2 * page_height) or fourcc != b"DXT1":
        raise ValueError(f"primary is {width}x{height} {fourcc!r}, expected {2 * page_width}x{2 * page_height} DXT1")
    from PIL import Image

    with Image.open(path) as img:
        green = np.asarray(img.convert("RGBA"))[:, :, 1].astype(np.float64) / 255.0
    return green.reshape(page_height, 2, page_width, 2).mean(axis=(1, 3))


def bo1_flat_diffuse(secondary: np.ndarray, secondary_b: np.ndarray) -> tuple[np.ndarray, dict[str, Any]]:
    """Black Ops' baked diffuse for a surface with no normal map, one page (h, w, 3)."""
    page_height = secondary_b.shape[0]
    p0 = secondary[:page_height]
    p1 = secondary[page_height:]
    ia = secondary_b[:, :, 0] * INTENSITY_SCALE
    id_ = secondary_b[:, :, 1] * INTENSITY_SCALE

    def chroma(page: np.ndarray, intensity: np.ndarray) -> np.ndarray:
        r, b = page[:, :, 0], page[:, :, 2]
        return intensity[..., None] * np.stack([4.0 * r, 2.0 * (1.0 - r - b), 4.0 * b], axis=-1)

    ambient = chroma(p0, ia)
    directional = chroma(p1, id_)
    d = np.stack([p0[:, :, 1], p1[:, :, 1]], axis=-1) * 4.0 - 2.0
    k = np.exp(-np.sum(d * d, axis=-1)) * 0.6 + 0.4
    total = ambient + directional * k[..., None]
    negative = int(np.sum(total < 0.0))
    stats = {
        "ambient_mean": [round(float(x), 4) for x in ambient.reshape(-1, 3).mean(axis=0)],
        "directional_mean": [round(float(x), 4) for x in directional.reshape(-1, 3).mean(axis=0)],
        "k_mean": round(float(k.mean()), 4),
        "texels_above_one": int(np.sum(total.max(axis=-1) > 1.0)),
        "negative_channels_clamped": negative,
    }
    return np.clip(total, 0.0, None), stats


def encode_hdr(rgb: np.ndarray) -> np.ndarray:
    """RGBA8 whose `rgb / (a + 1e-6)` is `rgb`, the way the T6 world shader decodes it."""
    rgb = np.clip(rgb, 0.0, None)
    peak = rgb.max(axis=-1)
    alpha = np.where(peak <= 1.0, 255.0, np.maximum(1.0, np.floor(255.0 / np.maximum(peak, 1e-9))))
    scaled = np.clip(np.round(rgb * alpha[..., None]), 0.0, 255.0)
    return np.concatenate([scaled, alpha[..., None]], axis=-1).astype(np.uint8)


def decode_hdr(rgba: np.ndarray) -> np.ndarray:
    """The T6 shader's own decode, for verification."""
    rgba = rgba.astype(np.float64) / 255.0
    return rgba[..., :3] / (rgba[..., 3:4] + 1e-6)


def write_bgra_dds(path: str | Path, rgba: np.ndarray) -> Path:
    height, width = rgba.shape[:2]
    header = bytearray(124)
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x8
    struct.pack_into("<IIIIIII", header, 0, 124, flags, height, width, width * 4, 1, 1)
    struct.pack_into("<IIII", header, 72, 32, 0x40 | 0x1, 0, 32)
    struct.pack_into("<IIII", header, 88, 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    struct.pack_into("<I", header, 104, 0x1000)
    bgra = rgba[:, :, [2, 1, 0, 3]]
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("wb") as fh:
        fh.write(b"DDS ")
        fh.write(bytes(header))
        fh.write(np.ascontiguousarray(bgra).tobytes())
    return dst


def build_t6_lightmap_atlas(
    primary: str | Path, secondary: str | Path, secondary_b: str | Path, destination: str | Path
) -> AtlasResult:
    """Build the one-page-wide, three-page-tall Black Ops II lightmap from one Black Ops set."""
    result = AtlasResult()
    try:
        sec_b = decode_secondary_b(secondary_b)
        page = (sec_b.shape[1], sec_b.shape[0])
        sec = decode_secondary(secondary, page)
        visibility = decode_primary_visibility(primary, page)
    except (OSError, ValueError) as exc:
        result.reason = str(exc)
        return result

    page_width, page_height = page
    diffuse, stats = bo1_flat_diffuse(sec, sec_b)
    atlas = np.zeros((3 * page_height, page_width, 4), dtype=np.uint8)
    atlas[:page_height] = encode_hdr(diffuse)
    atlas[page_height:2 * page_height, :, 3] = 255
    atlas[2 * page_height:, :, 0:3] = PLACEHOLDER_DIRECTION
    atlas[2 * page_height:, :, 3] = np.clip(np.round(visibility * 255.0), 0, 255).astype(np.uint8)

    decoded = decode_hdr(atlas[:page_height])
    error = np.abs(decoded - diffuse)
    stats.update({
        "page": [page_width, page_height],
        "visibility_mean": round(float(visibility.mean()), 4),
        "page0_decoded_luminance_mean": round(float((decoded @ np.array([0.299, 0.587, 0.114])).mean()), 4),
        "encode_max_relative_error": round(float((error / np.maximum(diffuse, 0.05)).max()), 4),
    })

    result.path = write_bgra_dds(destination, atlas)
    result.width, result.height = page_width, 3 * page_height
    result.stats = stats
    result.ok = True
    return result


# ---------------------------------------------------------------------------------------------------
# The "bo1" layout: Black Ops' own three lightmaps, for world surfaces drawn with Black Ops' own shaders
# (codport.shaders.lit, LIGHTMAP_PRELUDE). Black Ops II binds one lightmap image to a world surface, so
# the three are packed into it, losslessly and at their own resolution:
#
#     width 2 pages, height 3 pages, A16B16G16R16F
#     row 0:    secondary page 0 | secondary page 1   (rgb as the R5G6B5 sampler returns it)
#               alpha: secondaryB's low word | its high word (the 16-bit intensities)
#     rows 1-2: primary, 2 pages x 2 pages            (rgb as the DXT1 sampler returns it)
#
# Filtering is per channel, so each packed image filters exactly as Black Ops filtered it on its own.

IWI_FORMAT_RGBA16F = 0x13
IWI_FLAG_NOMIPMAPS = 0x2


def build_bo1_native_atlas(primary: str | Path, secondary: str | Path, secondary_b: str | Path) -> np.ndarray:
    """(3 pages, 2 pages, 4) float32 in the "bo1" layout."""
    sec_b = decode_secondary_b(secondary_b)
    page_height, page_width = sec_b.shape[:2]
    sec = decode_secondary(secondary, (page_width, page_height))
    width, height, fourcc, _bits, _masks, _payload = _read_dds(primary)
    if (width, height) != (2 * page_width, 2 * page_height) or fourcc != b"DXT1":
        raise ValueError(f"primary is {width}x{height} {fourcc!r}, expected {2 * page_width}x{2 * page_height} DXT1")
    from PIL import Image

    with Image.open(primary) as img:
        prim = np.asarray(img.convert("RGB")).astype(np.float32) / 255.0
    atlas = np.zeros((3 * page_height, 2 * page_width, 4), dtype=np.float32)
    atlas[:page_height, :page_width, :3] = sec[:page_height]
    atlas[:page_height, page_width:, :3] = sec[page_height:]
    atlas[:page_height, :page_width, 3] = sec_b[:, :, 0]
    atlas[:page_height, page_width:, 3] = sec_b[:, :, 1]
    atlas[page_height:, :, :3] = prim
    atlas[page_height:, :, 3] = 1.0
    return atlas


def rgba16f_iwi(pixels: np.ndarray) -> bytes:
    """An uncompressed A16B16G16R16F IWI v27 without mips (R, G, B, A halves per texel)."""
    height, width = pixels.shape[:2]
    body = np.ascontiguousarray(pixels, dtype=np.float16).tobytes()
    size = 64 + len(body)
    header = (b"IWi" + bytes([27]) + struct.pack("<BBHHHf", IWI_FORMAT_RGBA16F, IWI_FLAG_NOMIPMAPS, width, height, 1, 0.0)
              + bytes(16) + struct.pack("<8I", size, 0, 0, 0, 0, 0, 0, 0))
    return header + body


# ---------------------------------------------------------------------------------------------------
# The "bo1" layout, packed: Black Ops II refuses to load any image past a 16 MB scratch buffer
# (Image_... Com_Error "Needed to allocate at least %.1f MB to load images", limit 0x1000000), and the
# float16 layout above is 48 MB for a 1024 page. So Black Ops' three images are packed as their own bytes
# into an RGBA8 atlas one page wide and three tall -- the size of the Black Ops II layout -- and the ported
# shaders fetch texels and filter them themselves (codport.shaders.lit LIGHTMAP_PRELUDE), exactly as the
# hardware filtered each image in Black Ops:
#
#     page 0 (x, y): secondary page 0's R5G6B5 word (lo, hi byte), secondary page 1's (lo, hi byte)
#     page 1 (x, y): secondaryB's low word (lo, hi byte), its high word (lo, hi byte)
#     page 2 (x, y): primary's green at (2x, 2y), (2x+1, 2y), (2x, 2y+1), (2x+1, 2y+1)
#                    (primary is green only: zombie_coast's red and blue are 0, alpha 255)


def pack_bo1_lightmaps(secondary: np.ndarray, secondary_b: np.ndarray, primary_green: np.ndarray) -> np.ndarray:
    """(3P, P, 4) uint8 from secondary (2P, P) uint16, secondaryB (P, P) uint32, primary green (2P, 2P) uint8."""
    page_height, page_width = secondary_b.shape
    if secondary.shape != (2 * page_height, page_width) or primary_green.shape != (2 * page_height, 2 * page_width):
        raise ValueError(f"lightmap shapes {secondary.shape}, {secondary_b.shape}, {primary_green.shape} do not agree")
    sec = secondary.astype(np.uint32)
    atlas = np.zeros((3 * page_height, page_width, 4), dtype=np.uint8)
    s0, s1 = sec[:page_height], sec[page_height:]
    atlas[:page_height] = np.stack([s0 & 255, s0 >> 8, s1 & 255, s1 >> 8], axis=-1)
    b = secondary_b.astype(np.uint32)
    lo, hi = b & 0xFFFF, b >> 16
    atlas[page_height:2 * page_height] = np.stack([lo & 255, lo >> 8, hi & 255, hi >> 8], axis=-1)
    g = primary_green.astype(np.uint8)
    atlas[2 * page_height:] = np.stack([g[0::2, 0::2], g[0::2, 1::2], g[1::2, 0::2], g[1::2, 1::2]], axis=-1)
    return atlas


def read_bo1_lightmaps(primary: str | Path, secondary: str | Path, secondary_b: str | Path
                       ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Black Ops' three lightmap images as their raw words: secondary uint16, secondaryB uint32, primary green."""
    width, height, fourcc, bits, masks, payload = _read_dds(secondary_b)
    if bits != 32 or masks[:2] != (0x0000FFFF, 0xFFFF0000):
        raise ValueError("secondaryB is not two 16-bit channels")
    sec_b = np.frombuffer(payload[: width * height * 4], dtype="<u4").reshape(height, width)
    sw, sh, _f, sbits, smasks, spayload = _read_dds(secondary)
    if (sw, sh) != (width, 2 * height) or sbits != 16 or smasks[:3] != (0xF800, 0x07E0, 0x001F):
        raise ValueError(f"secondary is {sw}x{sh}, expected {width}x{2 * height} R5G6B5")
    sec = np.frombuffer(spayload[: sw * sh * 2], dtype="<u2").reshape(sh, sw)
    pw, ph, pfourcc, _b, _m, _p = _read_dds(primary)
    if (pw, ph) != (2 * width, 2 * height) or pfourcc != b"DXT1":
        raise ValueError(f"primary is {pw}x{ph} {pfourcc!r}, expected {2 * width}x{2 * height} DXT1")
    from PIL import Image

    with Image.open(primary) as img:
        prim = np.asarray(img.convert("RGBA"))
    if prim[..., 0].any() or prim[..., 2].any():
        raise ValueError("primary carries red or blue; the packed layout keeps green only")
    return sec, sec_b, prim[..., 1].copy()


def rgba8_iwi(pixels: np.ndarray) -> bytes:
    """An uncompressed RGBA8 IWI v27 without mips (format 1, as the port's other lightmap)."""
    height, width = pixels.shape[:2]
    body = np.ascontiguousarray(pixels, dtype=np.uint8).tobytes()
    size = 64 + len(body)
    header = (b"IWi" + bytes([27]) + struct.pack("<BBHHHf", 1, IWI_FLAG_NOMIPMAPS, width, height, 1, 0.0)
              + bytes(16) + struct.pack("<8I", size, 0, 0, 0, 0, 0, 0, 0))
    return header + body
