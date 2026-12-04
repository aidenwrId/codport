"""
Black Ops' `sc` specular packing, baked into what Black Ops II's lit shaders read.

Black Ops' lit technique sets with an `sc0` token (`mc_l_sm_r0c0n0s0sc0x0_clrdtl_hero` -- the LAW,
M202, Strela, the monkey bomb, the crossbow's string, suppressors, 52 materials on zombie_coast) do
not store a specular colour. Read out of their lprobe shader (ps_3_0, `lrp r3, r1.x, c0.y, r2`):

    specular colour = lerp( albedo, 0.2, spec.r )    -- spec.r 1: a plain dielectric; 0: bare metal
    diffuse         = albedo * spec.r
    occlusion       = spec.g                          -- scales the specular and ambient terms
    roughness       = spec.a

all in gamma space. Black Ops II's `mc_lit_sm_*` sets read the specular map's RGB as the specular
colour and its alpha as gloss, so the packed map was drawn as a yellow-green specular colour --
the LAW came out "golden" and bright green (v108). Here both images are baked per material: the
colour map with the metal darkened out of its diffuse, and a specular map with the colour, the
occlusion folded in, and gloss (1 - roughness) in alpha.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

#: Black Ops' dielectric specular for these sets (`def c0, -0.5, 0.2, 8, 31.875`: c0.y).
DIELECTRIC = 0.2
#: How much of its colour bare metal keeps as diffuse. Black Ops lights bare metal almost wholly through its
#: reflection probe; Black Ops II's stock hero/weapon shaders reflect far less, so bare metal baked to no diffuse
#: at all drew black (MP5K, M14 rail, HK mount, v136). Half keeps it dark steel.
METAL_DIFFUSE = 0.5
#: The largest baked image side; Black Ops' weapon maps are 1024 at most.
MAX_SIZE = 1024


def _tokens(source_techset: str) -> str:
    parts = (source_techset or "").lower().split("_")
    for part in parts:
        if "sc0" in part:
            return part
    return ""


def is_metal_packed(source_techset: str) -> bool:
    """A Black Ops lit set whose input list spells `sc0`: the metalness packing above."""
    name = (source_techset or "").lower()
    return name.startswith(("mc_l_sm_", "wc_l_sm_", "l_sm_")) and bool(_tokens(name))


def baked_names(color: str, spec: str) -> tuple[str, str]:
    """Names for the pair baked from `color` and `spec` (a specular depends on its colour map)."""
    from codport.formats.iwi import fit_image_name

    tag = hashlib.sha1(f"{color}|{spec}".encode()).hexdigest()[:8]
    return fit_image_name(f"{color}_bo1metal_{tag}"), fit_image_name(f"{spec}_bo1metal_{tag}")


def bake(color_iwi: Path, spec_iwi: Path, out_dir: Path, color_name: str, spec_name: str) -> bool:
    """Write the baked colour and specular IWIs; False when either source cannot be read."""
    from PIL import Image

    from codport.formats.iwi_image import read_iwi_image, write_iwi_image

    def read(path: Path):
        # The packed specular may be the untouched source DDS (the zone's copy is greyed for stock shaders).
        if Path(path).suffix.lower() == ".dds":
            try:
                return Image.open(path).convert("RGBA")
            except OSError:
                return None
        return read_iwi_image(path)

    color_img = read(color_iwi)
    spec_img = read(spec_iwi)
    if color_img is None or spec_img is None:
        return False
    if spec_img.size != color_img.size:
        spec_img = spec_img.resize(color_img.size, Image.BILINEAR)
    albedo = np.asarray(color_img).astype(np.float32) / 255.0
    packed = np.asarray(spec_img).astype(np.float32) / 255.0
    dielectric = packed[..., 0:1]
    occlusion = packed[..., 1:2]
    roughness = packed[..., 3:4]

    diffuse = albedo[..., :3] * (dielectric + (1.0 - dielectric) * METAL_DIFFUSE)
    specular = (dielectric * DIELECTRIC + (1.0 - dielectric) * albedo[..., :3]) * occlusion
    gloss = 1.0 - roughness

    color_out = np.concatenate([diffuse, albedo[..., 3:4]], axis=-1)
    spec_out = np.concatenate([specular, gloss], axis=-1)
    out_dir = Path(out_dir)
    write_iwi_image(Image.fromarray((np.clip(color_out, 0, 1) * 255 + 0.5).astype(np.uint8), "RGBA"),
                    out_dir / f"{color_name}.iwi", max_size=MAX_SIZE)
    write_iwi_image(Image.fromarray((np.clip(spec_out, 0, 1) * 255 + 0.5).astype(np.uint8), "RGBA"),
                    out_dir / f"{spec_name}.iwi", max_size=MAX_SIZE)
    return True
