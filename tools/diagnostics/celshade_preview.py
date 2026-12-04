"""
Preview the cel shading mod's shader offline (codport/mods/celshade.py): a small ray-traced scene (floor,
back wall, a box, a sphere, a bright lamp and a floating glow with no depth of its own), with Black Ops II's
float z (zNear / depth), run through the compiled shader in codport's shader model 4 emulator.

    python tools/diagnostics/celshade_preview.py <out.png> [width height] [outline toon color distance]
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from codport.mods import celshade  # noqa: E402
from codport.shaders import d3d  # noqa: E402
from codport.shaders.emulate import run_sm4  # noqa: E402

Z_NEAR = 4.0


def scene(width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    """Colour [h, w, 3] in 0..1 and float z [h, w]."""
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float64)
    u = (xs + 0.5) / width * 2 - 1
    v = 1 - (ys + 0.5) / height * 2
    tan_half = 0.62
    d = np.stack([u * tan_half * width / height, v * tan_half, np.ones_like(u)], -1)
    d /= np.linalg.norm(d, axis=-1, keepdims=True)
    eye = np.array([0.0, 64.0, 0.0])
    inf = np.full(u.shape, np.inf)
    t_best, normal, albedo = inf.copy(), np.zeros(u.shape + (3,)), np.zeros(u.shape + (3,))
    hit_pos = np.zeros(u.shape + (3,))

    def take(t, n, col):
        nonlocal t_best
        mask = (t > 0.1) & (t < t_best)
        t_best = np.where(mask, t, t_best)
        normal[mask] = n[mask] if n.ndim == 3 else n
        albedo[mask] = col[mask] if col.ndim == 3 else col
        hit_pos[mask] = (eye + d * t[..., None])[mask]

    # Floor y = 0, wood-ish planks.
    with np.errstate(divide="ignore", invalid="ignore"):
        t = -eye[1] / d[..., 1]
    p = eye + d * t[..., None]
    grain = 0.5 + 0.5 * np.sin(p[..., 0] * 0.35 + np.sin(p[..., 2] * 0.05) * 3)
    plank = (np.floor(p[..., 2] / 40) % 2)[..., None]
    floor_col = np.stack([0.45 + 0.1 * grain, 0.3 + 0.07 * grain, 0.18 + 0.04 * grain], -1) * (0.85 + 0.15 * plank)
    take(np.where(d[..., 1] < 0, t, np.inf), np.array([0, 1, 0.0]), floor_col)
    # Back wall z = 900, concrete with cracks.
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (900 - eye[2]) / d[..., 2]
    p = eye + d * t[..., None]
    noise = 0.5 + 0.25 * np.sin(p[..., 0] * 0.13) * np.sin(p[..., 1] * 0.17) + 0.25 * np.sin(p[..., 0] * 0.041 + p[..., 1] * 0.07)
    wall_col = np.stack([0.55 * noise + 0.2, 0.55 * noise + 0.2, 0.6 * noise + 0.22], -1)
    take(np.where(d[..., 2] > 0, t, np.inf), np.array([0, 0, -1.0]), wall_col)
    # Box: x -140..-40, y 0..90, z 300..400 (a crate).
    lo, hi = np.array([-140.0, 0, 300]), np.array([-40.0, 90, 400])
    with np.errstate(divide="ignore", invalid="ignore"):
        t1, t2 = (lo - eye) / d, (hi - eye) / d
    tn, tf = np.minimum(t1, t2).max(-1), np.maximum(t1, t2).min(-1)
    hit = (tn < tf) & (tf > 0)
    axis = np.argmax(np.minimum(t1, t2), -1)
    n_box = np.zeros(u.shape + (3,))
    for a in range(3):
        n_box[..., a] = np.where(axis == a, -np.sign(d[..., a]), 0)
    p = eye + d * tn[..., None]
    slats = 0.8 + 0.2 * (np.floor((p[..., 1] + p[..., 0]) / 18) % 2)
    take(np.where(hit, tn, np.inf), n_box, np.stack([0.5 * slats, 0.36 * slats, 0.2 * slats], -1))
    # Sphere: a zombie head-ish, at (90, 55, 350) r 55.
    c, r = np.array([90.0, 55, 350]), 55.0
    oc = eye - c
    b = (d * oc).sum(-1)
    disc = b * b - (oc @ oc - r * r)
    t = np.where(disc > 0, -b - np.sqrt(np.maximum(disc, 0)), np.inf)
    p = eye + d * t[..., None]
    take(t, (p - c) / r, np.array([0.55, 0.62, 0.45]))

    light = np.array([-0.4, 0.8, -0.45])
    light /= np.linalg.norm(light)
    lambert = np.clip((normal * light).sum(-1), 0, 1)
    colour = albedo * (0.25 + 0.75 * lambert)[..., None]
    sky = ~np.isfinite(t_best)
    colour[sky] = np.array([0.35, 0.45, 0.6])
    # A bright lamp on the wall (geometry), and a glow sprite with no depth of its own.
    lamp = np.hypot(u + 0.55, v - 0.35) < 0.05
    colour[lamp] = 1.4
    glow = np.exp(-(np.hypot(u - 0.45, v + 0.05) / 0.12) ** 2)[..., None]
    colour = colour + glow * np.array([0.3, 1.2, 0.4])
    depth = np.where(sky, np.inf, t_best * d[..., 2])
    float_z = np.where(sky, 0.0, Z_NEAR / depth)
    return colour.astype(np.float32), float_z.astype(np.float32)


def run(colour: np.ndarray, float_z: np.ndarray, settings=(1.0, 1.0, 1.0, 1.0)) -> np.ndarray:
    h, w = float_z.shape
    compiled = d3d.compile_hlsl(celshade.HLSL, "main", "ps_4_0", name="celshade.hlsl")
    text = d3d.disassemble(compiled)
    n = w * h
    ys, xs = np.mgrid[0:h, 0:w]
    uv = np.stack([(xs + 0.5) / w, (ys + 0.5) / h, np.zeros_like(xs, float), np.zeros_like(xs, float)], -1)
    frame = np.zeros((64, 4), np.float32)
    frame[58] = (Z_NEAR, 0, 0, 0)
    obj = np.zeros((32, 4), np.float32)
    obj[23] = settings
    images = {1: np.concatenate([colour, np.ones((h, w, 1), np.float32)], -1),
              2: np.repeat(float_z[..., None], 4, -1)}

    def texture(reg, op, coords, reference):
        image = images[reg]
        if op == "resinfo":
            return np.array([w, h, 1, 1])
        x = np.clip((coords[:, 0] * w).astype(int), 0, w - 1)
        y = np.clip((coords[:, 1] * h).astype(int), 0, h - 1)
        return image[y, x]

    out = run_sm4(text, n, {0: frame, 1: obj}, {1: uv.reshape(n, 4).astype(np.float32)}, texture)
    return out[0].reshape(h, w, 4)[..., :3]


def main() -> int:
    target = Path(sys.argv[1])
    w, h = (int(sys.argv[2]), int(sys.argv[3])) if len(sys.argv) > 3 else (480, 270)
    settings = tuple(float(x) for x in sys.argv[4:8]) if len(sys.argv) > 7 else (1.0, 1.0, 1.0, 1.0)
    from PIL import Image

    colour, float_z = scene(w, h)
    shaded = run(colour, float_z, settings)
    both = np.concatenate([colour, shaded], 0)
    Image.fromarray((np.clip(both, 0, 1) ** (1 / 1.0) * 255).astype(np.uint8)).save(target)
    print(f"wrote {target} (top: input, bottom: cel shaded)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
