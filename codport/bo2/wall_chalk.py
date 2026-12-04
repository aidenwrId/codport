"""
Chalk outlines for the Black Ops II guns a wall sells when they are chosen (codport.gsc.arsenal_choice).

Black Ops draws a wall buy as a chalk decal: an additive material over a 512 x 256 image, white
strokes on black, the gun side-on with its muzzle to the left. Black Ops II has no chalk for its own
guns, and with them chosen a wall went on showing the old gun's outline (zombie_coast v86-v87).

The outline is drawn from the gun itself: its world model, taken from a stock zombies dump, seen
from the side (glTF x is the barrel, muzzle at +x; y is up), filled, reduced to its edge and roughened
into chalk. It is written as an uncompressed IWI with its mips and a copy of the map's own chalk
material pointing at it, so it draws exactly as the Black Ops chalk it stands in for.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Iterable

import numpy as np

WIDTH, HEIGHT = 512, 256
#: The share of the image the gun fills, as in Black Ops' own chalk (about 90% by 70%).
FILL_X, FILL_Y = 0.90, 0.70
STROKE = 7
IWI_RGBA = 0x01


def weapon_world_model(weapon: str, donors: Iterable[Path]) -> str | None:
    """The weapon's world model, read from its weapon file in the first donor dump that has it."""
    for donor in donors:
        path = Path(donor) / "weapons" / weapon
        if path.is_file():
            tokens = path.read_text(encoding="latin-1").split("\\")
            fields = dict(zip(tokens[1::2], tokens[2::2]))
            return fields.get("worldModel") or None
    return None


def model_mesh(model: str, donors: Iterable[Path]) -> Path | None:
    for donor in donors:
        glb = Path(donor) / "model_export" / f"{model}_lod0.glb"
        if glb.is_file():
            return glb
    return None


def _triangles(glb: Path) -> np.ndarray:
    """Every triangle of every primitive, (n, 3, 3), in the file's own space."""
    data = glb.read_bytes()
    json_len = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20:20 + json_len])
    at = 20 + json_len
    bin_len = struct.unpack_from("<I", data, at)[0]
    blob = data[at + 8: at + 8 + bin_len]

    def accessor(index: int) -> np.ndarray:
        acc = doc["accessors"][index]
        view = doc["bufferViews"][acc["bufferView"]]
        start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        kind = np.dtype({5126: np.float32, 5125: np.uint32, 5123: np.uint16, 5121: np.uint8}[acc["componentType"]])
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc["type"]]
        stride = view.get("byteStride") or kind.itemsize * width
        # Interleaved buffers (OAT's model export: 32-byte vertices) are read element by element.
        rows = [np.frombuffer(blob, dtype=kind, count=width, offset=start + i * stride)
                for i in range(acc["count"])]
        return np.array(rows).reshape(-1, width)

    tris = []
    for mesh in doc.get("meshes", []):
        for prim in mesh.get("primitives", []):
            if "POSITION" not in prim.get("attributes", {}):
                continue
            pos = accessor(prim["attributes"]["POSITION"]).astype(np.float64)
            if "indices" in prim:
                idx = accessor(prim["indices"]).reshape(-1).astype(np.int64)
            else:
                idx = np.arange(len(pos))
            idx = idx[: len(idx) // 3 * 3].reshape(-1, 3)
            tris.append(pos[idx])
    return np.concatenate(tris) if tris else np.zeros((0, 3, 3))


def render_chalk(glb: Path, seed: int = 0, units: float | None = None):
    """
    The gun's chalk outline, a 512 x 256 greyscale PIL image (white strokes on black).

    `units`: how many world units the image's width covers on its wall (the Black Ops chalk quad's own
    mapping). The gun is then drawn at its true size, the size of the model hung over it; without it, it
    fills the image as Black Ops' chalk fills it for Black Ops' guns -- and a Black Ops II gun, shorter
    or longer, came out the wrong size against its model (v153: "all wallbuys messed up kinda in size").
    """
    from PIL import Image, ImageDraw, ImageFilter

    tris = _triangles(glb)
    if not len(tris):
        return None
    xy = tris[..., :2].copy()
    xy[..., 0] *= -1.0                                  # muzzle to the left
    lo = xy.reshape(-1, 2).min(axis=0)
    hi = xy.reshape(-1, 2).max(axis=0)
    span = np.maximum(hi - lo, 1e-6)
    scale = min(WIDTH * FILL_X / span[0], HEIGHT * FILL_Y / span[1])
    if units:
        scale = min(WIDTH / units, WIDTH * 0.98 / span[0], HEIGHT * 0.98 / span[1])
    over = 2                                            # drawn at twice the size, then reduced
    offset = np.array([WIDTH, HEIGHT]) * over / 2 - (lo + hi) / 2 * scale * over
    pts = xy * scale * over + offset
    pts[..., 1] = HEIGHT * over - pts[..., 1]           # image rows run down

    mask = Image.new("L", (WIDTH * over, HEIGHT * over), 0)
    draw = ImageDraw.Draw(mask)
    for tri in pts:
        draw.polygon([tuple(p) for p in tri], fill=255)
    stroke = STROKE * over | 1
    outline = np.asarray(mask.filter(ImageFilter.MaxFilter(stroke)), dtype=np.float32) \
        - np.asarray(mask.filter(ImageFilter.MinFilter(3)), dtype=np.float32)
    outline = np.clip(outline, 0, 255)

    # Chalk: grain along the stroke, a softened edge, never quite solid white.
    rng = np.random.default_rng(seed)
    grain = rng.random(outline.shape).astype(np.float32)
    grain = np.asarray(Image.fromarray((grain * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(1.2)),
                       dtype=np.float32) / 255.0
    chalk = outline * np.clip(0.1 + grain * 1.3, 0.0, 1.0) * 0.85
    image = Image.fromarray(chalk.astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.8))
    return image.resize((WIDTH, HEIGHT), Image.LANCZOS)


def write_iwi(image, path: Path) -> None:
    """An uncompressed RGBA IWI v27 (grey in every channel, opaque) with its full mip chain."""
    from PIL import Image

    levels = []
    level = image.convert("L")
    while True:
        grey = np.asarray(level, dtype=np.uint8)
        rgba = np.stack([grey, grey, grey, np.full_like(grey, 255)], axis=-1)
        levels.append(rgba.tobytes())
        if level.width == 1 and level.height == 1:
            break
        level = level.resize((max(1, level.width // 2), max(1, level.height // 2)), Image.LANCZOS)
    body, sizes, total = b"", [0] * 8, 64
    for m in reversed(range(len(levels))):
        body += levels[m]
        total += len(levels[m])
        if m < 8:
            sizes[m] = total
    header = (b"IWi" + bytes([27]) + struct.pack("<BBHHHf", IWI_RGBA, 0, image.width, image.height, 1, 0.0)
              + bytes(16) + struct.pack("<8I", *sizes))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + body)


def write_chalk_material(template: Path, zone_raw: Path, material: str, image: str) -> Path:
    """A copy of the map's own chalk material, drawing `image`."""
    data = json.loads(Path(template).read_text(encoding="utf-8"))
    for texture in data.get("textures") or []:
        if str(texture.get("name")).lower() == "colormap":
            texture["image"] = image
    out = Path(zone_raw) / "materials" / f"{material}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return out


def plan_wall_chalk(walls: list[tuple[tuple[float, float, float], str]], equivalents: dict[str, str],
                    donors: list[Path], zone_raw: Path):
    """
    A resolver for the world builder: (chalk centre, its Black Ops material) -> the material of the
    Black Ops II gun's chalk for the wall there, built on first use; None where there is none.

    `walls` is every wall buy's (model origin, Black Ops weapon); a chalk belongs to the nearest
    within 96 units. Built chalk is listed on the resolver's `built`: (image, material).
    """
    made: dict[str, str | None] = {}

    def resolve(centre, source_material: str, units: float | None = None) -> str | None:
        best, best_d = None, 96.0 ** 2
        for origin, weapon in walls:
            d = sum((a - b) ** 2 for a, b in zip(origin, centre))
            if d < best_d:
                best, best_d = weapon, d
        target = equivalents.get(best or "")
        if not target:
            return None
        key = (target, round(units) if units else 0)
        if key not in made:
            made[key] = None
            model = weapon_world_model(target, donors)
            mesh = model_mesh(model, donors) if model else None
            template = Path(zone_raw) / "materials" / f"{source_material}.json"
            image = render_chalk(mesh, units=units) if mesh is not None and template.is_file() else None
            if image is not None:
                name = f"codport_chalk_{target}" + (f"_{key[1]}" if key[1] and any(k[0] == target for k in made if k != key) else "")
                write_iwi(image, Path(zone_raw) / "images" / f"{name}.iwi")
                material = f"wc/{name}"
                write_chalk_material(template, zone_raw, material, name)
                made[key] = material
                resolve.built.append((name, material))
        return made[key]

    resolve.built = []
    return resolve
