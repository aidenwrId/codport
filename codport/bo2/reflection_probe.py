"""
The map's own reflection probe instead of the linker's `$black` placeholder.

The OAT world linker used to bind one reflection probe, `,$black` -- a 2D texture where every lit
world shader samples a cube map. On zombie_coast (2026-09-19) the result was glass drawn as flat
cyan and a map that looked wet everywhere. The OAT fork now reads `BSP/map_reflection_probe.json`
(image name plus the image's mapType/semantic/category, which a probe image needs because it is bound
straight off the GfxWorld; stock zm_nuked's are 5 cube / 1 / 1).

A source map dumped by OAT carries its own probe cubes as `images/_reflection_probe<N>.dds`, and its
world dump lists them in order (`lighting.reflectionProbes`: image and origin). Every surface and prop
names the probe it reflects by that index, so all of them are carried, as `codport_reflection_probe<N>`
in the same order, and the fork keeps each surface's and prop's index (zombie_coast: probe 1 outdoors,
the storm sky and sea, on 5,648 surfaces; probe 2 in the lighthouse on 771; probe 0 is Black Ops' own
4x4 black placeholder, on 99). The cells' probe list -- what a moving model picks from -- is carried
too. A dump with no probe list falls back to one probe for the whole port: the brightest real cube.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROBE_IMAGE = "codport_reflection_probe"

#: How the two games read a probe (their own world shaders, lmap_5b45612b and lmap_353f0d80):
#:   Black Ops      reflection = 8 * lighting * probe^2 * envMapParms.x * specular
#:   Black Ops II   reflection = lighting * (probe.rgb / probe.a) * v8 * specular,
#:                  v8 = 1 / max(dot(probe lightingSH, normal), 0.1)
#: The fork used to leave lightingSH at zero, so v8 was 1 / 0.1 -- every reflection in a port ten
#: times Black Ops' strength -- and Black Ops' gamma-encoded cube was read as linear, about twice
#: again at mid tones. The probe is now stored linear (squared, alpha 1) and lightingSH is a
#: constant 1/8, so v8 = 8: Black Ops' own factor for envMapParms.x = 1, which 88% of
#: zombie_coast's lit materials use.
T5_REFLECTION_SCALE = 8.0
LIGHTING_SH = {
    "V0": [1.0, 1.0, 1.0, 0.0],
    "V1": [0.0, 0.0, 0.0, 1.0 / T5_REFLECTION_SCALE],
    "V2": [0.0, 0.0, 0.0, 0.0],
}
IWI_FORMAT_RGBA = 0x01
STOCK_FIELDS = {"mapType": 5, "semantic": 1, "category": 1}  # stock zm_nuked probe images
_FOURCC = {b"DXT1": (0x0B, 8), b"DXT3": (0x0C, 16), b"DXT5": (0x0D, 16)}
DDSCAPS2_CUBEMAP_ALL = 0xFE00


@dataclass
class CubeDds:
    path: Path
    width: int
    height: int
    mips: int
    fourcc: bytes

    @property
    def iwi_format(self) -> int:
        return _FOURCC[self.fourcc][0]

    def level_bytes(self, mip: int) -> int:
        block = _FOURCC[self.fourcc][1]
        return max(1, (self.width >> mip) // 4) * max(1, (self.height >> mip) // 4) * block


def read_cube_dds(path: Path) -> CubeDds | None:
    """A block-compressed cube DDS with all six faces, or None."""
    head = Path(path).read_bytes()[:128]
    if len(head) < 128 or head[:4] != b"DDS ":
        return None
    height, width = struct.unpack_from("<II", head, 12)
    mips = max(1, struct.unpack_from("<I", head, 28)[0])
    fourcc = head[84:88]
    caps2 = struct.unpack_from("<I", head, 112)[0]
    if fourcc not in _FOURCC or caps2 & DDSCAPS2_CUBEMAP_ALL != DDSCAPS2_CUBEMAP_ALL:
        return None
    return CubeDds(Path(path), width, height, mips, fourcc)


def cube_iwi(cube: CubeDds) -> bytes:
    """The cube as an IWI v27 file."""
    data = cube.path.read_bytes()
    face_bytes = sum(cube.level_bytes(m) for m in range(cube.mips))
    if len(data) < 128 + 6 * face_bytes:
        raise ValueError(f"{cube.path.name}: {len(data)} bytes, expected {128 + 6 * face_bytes}")
    faces = []
    for f in range(6):
        off, levels = 128 + f * face_bytes, []
        for m in range(cube.mips):
            levels.append(data[off:off + cube.level_bytes(m)])
            off += cube.level_bytes(m)
        faces.append(levels)
    body, sizes, total = b"", [0] * 8, 64
    for m in reversed(range(cube.mips)):
        level = b"".join(faces[f][m] for f in range(6))
        body += level
        total += len(level)
        if m < 8:
            sizes[m] = total
    header = (b"IWi" + bytes([27]) + struct.pack("<BBHHHf", cube.iwi_format, 0x04, cube.width, cube.height, 1, 0.0)
              + bytes(16) + struct.pack("<8I", *sizes))
    return header + body


def _decode_colour_blocks(blocks: "np.ndarray") -> "np.ndarray":
    """DXT colour blocks ([n, 8] bytes) -> [n, 16, 3] floats in 0..1."""
    import numpy as np

    c = blocks[:, 0:4].copy().view("<u2").astype(np.int32)
    c0, c1 = c[:, 0], c[:, 1]

    def rgb(v):
        return np.stack([((v >> 11) & 31) / 31.0, ((v >> 5) & 63) / 63.0, (v & 31) / 31.0], axis=1)

    p0, p1 = rgb(c0), rgb(c1)
    four = (c0 > c1)[:, None]
    p2 = np.where(four, (2 * p0 + p1) / 3.0, (p0 + p1) / 2.0)
    p3 = np.where(four, (p0 + 2 * p1) / 3.0, 0.0)
    palette = np.stack([p0, p1, p2, p3], axis=1)  # [n, 4, 3]
    bits = blocks[:, 4:8].copy().view("<u4")[:, 0]
    index = np.stack([(bits >> (2 * i)) & 3 for i in range(16)], axis=1)  # [n, 16]
    return np.take_along_axis(palette, index[:, :, None].astype(np.int64), axis=1)


def decode_dxt(data: bytes, width: int, height: int, fourcc: bytes) -> "np.ndarray":
    """One DXT1/3/5 level -> [height, width, 3] floats in 0..1 (alpha is not needed for a probe)."""
    import numpy as np

    block_bytes = _FOURCC[fourcc][1]
    bw, bh = max(1, width // 4), max(1, height // 4)
    raw = np.frombuffer(data, dtype=np.uint8, count=bw * bh * block_bytes).reshape(bw * bh, block_bytes)
    colour = raw[:, block_bytes - 8:]
    pixels = _decode_colour_blocks(colour).reshape(bh, bw, 4, 4, 3).transpose(0, 2, 1, 3, 4)
    pixels = pixels.reshape(bh * 4, bw * 4, 3)
    return pixels[:height, :width]


def _resize(image: "np.ndarray", width: int, height: int) -> "np.ndarray":
    """Bilinear resample of an [h, w, 3] face to [height, width, 3] (texel centres aligned)."""
    import numpy as np

    h, w = image.shape[:2]
    if (h, w) == (height, width):
        return image
    ys = np.clip((np.arange(height) + 0.5) * h / height - 0.5, 0, h - 1)
    xs = np.clip((np.arange(width) + 0.5) * w / width - 0.5, 0, w - 1)
    y0, x0 = np.floor(ys).astype(int), np.floor(xs).astype(int)
    y1, x1 = np.minimum(y0 + 1, h - 1), np.minimum(x0 + 1, w - 1)
    fy, fx = (ys - y0)[:, None, None], (xs - x0)[None, :, None]
    top = image[y0][:, x0] * (1 - fx) + image[y0][:, x1] * fx
    bottom = image[y1][:, x0] * (1 - fx) + image[y1][:, x1] * fx
    return top * (1 - fy) + bottom * fy


def linear_cube_iwi(cube: CubeDds, bo1_levels: bool = False) -> bytes:
    """
    The cube as an uncompressed RGBA8 IWI v27, linearised (Black Ops squares its probe texel).
    Alpha is 1, which Black Ops II divides by.
    """
    import numpy as np

    data = cube.path.read_bytes()
    face_bytes = sum(cube.level_bytes(m) for m in range(cube.mips))
    if len(data) < 128 + 6 * face_bytes:
        raise ValueError(f"{cube.path.name}: {len(data)} bytes, expected {128 + 6 * face_bytes}")
    decoded: list[list[np.ndarray]] = [[] for _ in range(cube.mips)]
    for f in range(6):
        off = 128 + f * face_bytes
        for m in range(cube.mips):
            w, h = max(1, cube.width >> m), max(1, cube.height >> m)
            rgb = decode_dxt(data[off:off + cube.level_bytes(m)], max(4, w), max(4, h), cube.fourcc)[:h, :w]
            decoded[m].append(rgb * rgb)
            off += cube.level_bytes(m)

    # Black Ops picks the probe level 8 * roughness; Black Ops II picks 4 - 4 * gloss, which with
    # gloss = 1 - roughness (codport.convert.gloss) is 4 * roughness. So Black Ops II's level k
    # holds Black Ops' level 2k, resampled up to level k's size: both games then blur a surface
    # of the same roughness by the same amount. With `bo1_levels` each level is Black Ops' own: the
    # port's Black Ops shaders (codport.shaders.lit) pick the level Black Ops' way, 8 * roughness, and
    # on the remapped chain every rough surface read a reflection twice as blurred.
    levels: list[list[bytes]] = [[] for _ in range(cube.mips)]
    for m in range(cube.mips):
        w, h = max(1, cube.width >> m), max(1, cube.height >> m)
        source_level = m if bo1_levels else min(2 * m, cube.mips - 1)
        for f in range(6):
            linear = _resize(decoded[source_level][f], w, h)
            pixels = np.clip(np.round(linear * 255.0), 0, 255).astype(np.uint8)
            rgba = np.concatenate([pixels, np.full((h, w, 1), 255, np.uint8)], axis=2)
            levels[m].append(rgba.tobytes())
    body, sizes, total = b"", [0] * 8, 64
    for m in reversed(range(cube.mips)):
        level = b"".join(levels[m])
        body += level
        total += len(level)
        if m < 8:
            sizes[m] = total
    header = (b"IWi" + bytes([27]) + struct.pack("<BBHHHf", IWI_FORMAT_RGBA, 0x04, cube.width, cube.height, 1, 0.0)
              + bytes(16) + struct.pack("<8I", *sizes))
    return header + body


def _brightness(path: Path) -> float:
    try:
        from PIL import Image
        import numpy as np

        return float(np.asarray(Image.open(path).convert("RGB"), dtype=np.float32).mean())
    except Exception:
        return 0.0


def choose_source_probe(images_dir: Path) -> CubeDds | None:
    """The brightest real (not placeholder-sized) probe cube a source dump carries."""
    cubes = [c for p in sorted(Path(images_dir).glob("*reflection_probe*.dds"))
             if (c := read_cube_dds(p)) is not None and c.width >= 32]
    if not cubes:
        return None
    return max(cubes, key=lambda c: (_brightness(c.path), c.width))


def source_probe_file(image: str) -> str:
    """The dumped file of a source probe image: OAT writes `*reflection_probe1` as `_reflection_probe1.dds`."""
    return image.replace("*", "_").replace("/", "_") + ".dds"


def source_probe_list(gfx: dict[str, Any] | None) -> tuple[list[dict[str, Any]], list[int]]:
    """The source world's probes (image, origin) in index order, and the probes its cells list."""
    lighting = (gfx or {}).get("lighting") or {}
    probes = [p for p in lighting.get("reflectionProbes") or [] if isinstance(p, dict)]
    cells: set[int] = set()
    for cell in (gfx or {}).get("cells") or []:
        cells.update(int(i) for i in (cell or {}).get("reflectionProbes") or [] if 0 <= int(i) < len(probes))
    return probes, sorted(cells)


def probe_image_name(index: int) -> str:
    return f"{PROBE_IMAGE}{index}"


def write_probe(images_dir: Path, zone_raw: Path, gfx: dict[str, Any] | None = None,
                bo1_levels: bool = False) -> str | None:
    """
    Write the probe images and BSP/map_reflection_probe.json; a description of the source probes
    used, or None.

    With the source world's probe list (`gfx`), every probe is written in index order; one whose
    cube is missing or unreadable takes the brightest cube's image, so no index points nowhere.
    """
    side_car = Path(zone_raw) / "BSP" / "map_reflection_probe.json"
    cube = choose_source_probe(images_dir)
    if cube is None:
        if side_car.exists():
            side_car.unlink()  # a stale one would light this map by another's probe
        return None
    images = Path(zone_raw) / "images"
    images.mkdir(parents=True, exist_ok=True)
    (images / f"{PROBE_IMAGE}.iwi").write_bytes(linear_cube_iwi(cube, bo1_levels))
    document: dict[str, Any] = {"image": PROBE_IMAGE, "source": cube.path.name, "lightingSH": LIGHTING_SH}

    probes, cells = source_probe_list(gfx)
    used = cube.path.name
    if probes:
        entries = []
        for index, probe in enumerate(probes):
            source = Path(images_dir) / source_probe_file(str(probe.get("image") or ""))
            own = read_cube_dds(source) if source.is_file() else None
            # Black Ops' probe 0 is a 4x4 black placeholder its engine fills at run time; shipped as it is, a
            # model Black Ops II hands probe 0 -- the view model -- reflects black (the M1911, v128). A
            # placeholder takes the brightest real probe, as a missing cube does.
            if own is not None and own.width < 32:
                own = None
            name = PROBE_IMAGE
            if own is not None:
                name = probe_image_name(index)
                (images / f"{name}.iwi").write_bytes(linear_cube_iwi(own, bo1_levels))
            origin = [float(v) for v in (probe.get("origin") or [0.0, 0.0, 0.0])[:3]]
            entries.append({"image": name, "origin": origin, "source": own.path.name if own else None})
        document["probes"] = entries
        if cells:
            document["cellProbes"] = cells
        used = f"{len(entries)} probes ({', '.join(e['source'] or 'fallback' for e in entries)})"
    side_car.parent.mkdir(parents=True, exist_ok=True)
    side_car.write_text(json.dumps(dict(document, **STOCK_FIELDS), indent=2), encoding="utf-8")
    return used
