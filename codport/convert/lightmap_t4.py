"""
World at War world lightmaps, rebuilt in the layout Black Ops II's world shaders read.

Read out of World at War's own world shaders (D3DDisassemble on the Nuketown dump's shader binaries), as
codport.convert.lightmap_t5 reads Black Ops':

**World at War** (`wc_l_sm_r0c0n0s0`, `ps_lm_r0c0n0s0_sm3`, ps_3_0) samples one image,
`lightmapSamplerSecondary`, at lightmap UV (u, v) as two stacked pages (RGBA8)::

    page 0 at (u, v/2):       rgb = ambient colour;     a = direction x
    page 1 at (u, v/2 + 1/2): rgb = directional colour; a = direction y

    d       = (a0 * 4.08 - 2.08, a1 * 4.0645 - 2.0645)          (c1)
    k_d     = exp(-|d|^2) * 0.6 + 0.4                           (c3)
    diffuse = ambient * (exp(-|n|^2) * 0.6 + 0.4) + directional * saturate(dot(d, n) * k + k)

with n the normal map's tangent-plane offset and k = k_n * k_d. The sun technique
(`ps_lm_sun_r0c0n0s0_sm3`) adds `vis * sunDiffuse * saturate(N . L)`, vis being
`lightmapSamplerPrimary`'s red channel at the same UV; the primary image is two pages square
(Nuketown: 2048x2048 L8 for 1024x1024 pages).

The colour is used as sampled: no intensity scale, no chroma packing -- unlike Black Ops' three images.
Black Ops II's layout (lightmap_t5) is one page wide and three tall: page 0 the light, page 2's alpha the
primary visibility. For a surface without a normal map (n = 0, so k_n = 1) World at War's diffuse is
exactly `ambient + directional * k_d`, which goes into page 0 as Black Ops II light
(codport.bo2.t4_photometry). What is lost is what Black Ops' conversion loses: the directional bake no
longer bends with the normal map.

A World at War map can bake into several lightmaps (Nuketown: five), each one such pair. Each becomes
its own Black Ops II lightmap; surfaces keep theirs through `codport_lightmap` and the world linker.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from codport.bo2.t4_photometry import t6_light
from codport.convert.lightmap_t5 import (
    PLACEHOLDER_DIRECTION, AtlasResult, _read_dds, decode_hdr, encode_hdr, write_bgra_dds,
)

#: The direction scale and bias World at War's world shader applies to the two alphas (its c1).
DIRECTION_SCALE = (4.07999992, 4.06451607)
DIRECTION_BIAS = (-2.07999992, -2.06451607)


def _rgba8(path: str | Path) -> np.ndarray:
    """(h, w, 4) floats in [0, 1], RGBA, from an uncompressed 32-bit DDS in any channel order."""
    width, height, fourcc, bits, masks, payload = _read_dds(path)
    if bits != 32 or fourcc not in (b"\x00\x00\x00\x00",):
        raise ValueError(f"{Path(path).name} is {width}x{height} {bits}-bit {fourcc!r}, expected 32-bit RGBA")
    raw = np.frombuffer(payload[: width * height * 4], dtype="<u4").reshape(height, width)

    def channel(mask: int) -> np.ndarray:
        if not mask:
            return np.ones((height, width))
        shift = (mask & -mask).bit_length() - 1
        return ((raw & mask) >> shift) / float(mask >> shift)

    return np.stack([channel(masks[0]), channel(masks[1]), channel(masks[2]), channel(masks[3])], axis=-1)


def decode_t4_secondary(path: str | Path) -> tuple[np.ndarray, np.ndarray]:
    """World at War's secondary as its two pages, each (page h, page w, 4): rgb colour, a direction."""
    rgba = _rgba8(path)
    height = rgba.shape[0]
    if height % 2:
        raise ValueError(f"{Path(path).name} has {height} rows, expected two stacked pages")
    return rgba[: height // 2], rgba[height // 2:]


def decode_t4_primary_visibility(path: str | Path, page: tuple[int, int]) -> np.ndarray:
    """(page h, page w) visibility in [0, 1]: the primary's first channel, averaged down to a page."""
    width, height, fourcc, bits, masks, payload = _read_dds(path)
    page_width, page_height = page
    if bits == 8:
        values = np.frombuffer(payload[: width * height], dtype=np.uint8).reshape(height, width) / 255.0
    else:
        values = _rgba8(path)[:, :, 0]
    if width % page_width or height % page_height:
        raise ValueError(f"primary {width}x{height} is not a whole number of {page_width}x{page_height} pages")
    fx, fy = width // page_width, height // page_height
    return values.reshape(page_height, fy, page_width, fx).mean(axis=(1, 3))


def t4_flat_diffuse(page0: np.ndarray, page1: np.ndarray) -> tuple[np.ndarray, dict[str, Any]]:
    """World at War's baked diffuse for a surface with no normal map, one page (h, w, 3)."""
    d = np.stack([page0[:, :, 3] * DIRECTION_SCALE[0] + DIRECTION_BIAS[0],
                  page1[:, :, 3] * DIRECTION_SCALE[1] + DIRECTION_BIAS[1]], axis=-1)
    k = np.exp(-np.sum(d * d, axis=-1)) * 0.6 + 0.4
    ambient, directional = page0[:, :, :3], page1[:, :, :3]
    total = ambient + directional * k[..., None]
    stats = {
        "ambient_mean": [round(float(x), 4) for x in ambient.reshape(-1, 3).mean(axis=0)],
        "directional_mean": [round(float(x), 4) for x in directional.reshape(-1, 3).mean(axis=0)],
        "k_mean": round(float(k.mean()), 4),
        "diffuse_max": round(float(total.max()), 4),
    }
    return np.clip(total, 0.0, None), stats


def build_t4_lightmap_atlas(primary: str | Path | None, secondary: str | Path, destination: str | Path) -> AtlasResult:
    """Black Ops II's one-page-wide, three-page-tall lightmap from one World at War pair."""
    result = AtlasResult()
    try:
        page0, page1 = decode_t4_secondary(secondary)
        page_height, page_width = page0.shape[:2]
        visibility = (decode_t4_primary_visibility(primary, (page_width, page_height))
                      if primary and Path(primary).is_file() else np.ones((page_height, page_width)))
    except (OSError, ValueError) as exc:
        result.reason = str(exc)
        return result

    diffuse, stats = t4_flat_diffuse(page0, page1)
    light = t6_light(diffuse)
    atlas = np.zeros((3 * page_height, page_width, 4), dtype=np.uint8)
    atlas[:page_height] = encode_hdr(light)
    atlas[page_height:2 * page_height, :, 3] = 255
    atlas[2 * page_height:, :, 0:3] = PLACEHOLDER_DIRECTION
    atlas[2 * page_height:, :, 3] = np.clip(np.round(visibility * 255.0), 0, 255).astype(np.uint8)

    decoded = decode_hdr(atlas[:page_height])
    stats.update({
        "page": [page_width, page_height],
        "visibility_mean": round(float(visibility.mean()), 4),
        "light_max": round(float(light.max()), 4),
        "encode_max_relative_error": round(float((np.abs(decoded - light) / np.maximum(light, 0.05)).max()), 4),
    })
    result.path = write_bgra_dds(destination, atlas)
    result.width, result.height = page_width, 3 * page_height
    result.stats = stats
    result.ok = True
    return result
