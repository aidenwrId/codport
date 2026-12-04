"""
Window boards drawn with the source map's own board texture.

Black Ops II tears and repairs a window only through a ZBarrier, so every window gets stock
zm_transit's `zmcore_BasicWoodBarrier` (codport.bo2.zombies_entities), and `blocker_init` removes
the map's own planks once it stands. Its six boards are Transit's plain wood
(`mc/mtl_p6_wood_plank_rustic01*`); Call of the Dead's are snowy barn planks
(`wc/rus_art_floor_wood_barn_sno`), and the windows lost their snow (zombie_coast v145).

The boards keep Transit's models, tags and animations -- the ZBarrier asset names them, so they
are written into the project's zone_raw under the same names, which the linker reads before the
donor dump. Only their texturing changes: a copy of Transit's plank material with the map's colour
and normal maps, and texture coordinates laid out as the map's board brushes lay theirs: the grain
along the board at the brushes' own texel density, each board on its own strip of planks.
"""

from __future__ import annotations

import json
import shutil
import struct
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np

#: The brush models a Black Ops window is boarded with (`script_parameters` on each plank).
BOARD_PARAMETER = "board"
#: Black Ops' world texel density on its board brushes when it cannot be measured: 1/128 per unit
#: (zombie_coast's, median over every board triangle).
DEFAULT_DENSITY = 1.0 / 128.0
MATERIAL_PREFIX = "mc/codport_board_"


@dataclass
class BoardSkin:
    material: str | None = None
    """The material written for the boards, or None when nothing was done."""
    source: str | None = None
    models: list[str] = field(default_factory=list)
    reason: str = ""


def board_material(gltf: dict[str, Any]) -> str | None:
    """The material most of the map's board brushes are drawn with, from the world glTF."""
    counts: Counter[str] = Counter()
    for node in gltf.get("nodes", []):
        extras = node.get("extras") or {}
        if extras.get("script_parameters") != BOARD_PARAMETER or "mesh" not in node:
            continue
        for primitive in gltf["meshes"][node["mesh"]].get("primitives", []):
            if "material" in primitive:
                counts[gltf["materials"][primitive["material"]].get("name", "")] += 1
    counts.pop("", None)
    return counts.most_common(1)[0][0] if counts else None


def _glb(path: Path) -> tuple[dict[str, Any], bytearray]:
    data = path.read_bytes()
    json_len = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20:20 + json_len])
    at = 20 + json_len
    bin_len = struct.unpack_from("<I", data, at)[0]
    return doc, bytearray(data[at + 8:at + 8 + bin_len])


def _write_glb(path: Path, doc: dict[str, Any], blob: bytes) -> None:
    text = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    blob = bytes(blob) + b"\0" * (-len(blob) % 4)
    total = 12 + 8 + len(text) + 8 + len(blob)
    out = struct.pack("<III", 0x46546C67, 2, total)
    out += struct.pack("<II", len(text), 0x4E4F534A) + text
    out += struct.pack("<II", len(blob), 0x004E4942) + blob
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out)


def _view(doc: dict[str, Any], blob: bytearray, accessor: int) -> np.ndarray:
    """A float accessor as a writable (count, n) array onto `blob`."""
    acc = doc["accessors"][accessor]
    if acc["componentType"] != 5126:
        raise ValueError("only float accessors are rewritten")
    view = doc["bufferViews"][acc["bufferView"]]
    n = {"VEC2": 2, "VEC3": 3, "VEC4": 4}[acc["type"]]
    stride = view.get("byteStride") or 4 * n
    start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    rows = np.ndarray((acc["count"], n), dtype=np.float32, buffer=blob, offset=start, strides=(stride, 4))
    return rows


def reskin_model(src: Path, dst: Path, material: str, density: float, strip: float) -> None:
    """
    `src`'s board with every primitive drawn by `material`, its texture coordinates laid out from
    its own shape: the grain (the texture's v) along the board's longest axis, across it u, both at
    `density` per unit, the board on the strip of the texture starting at `strip`.
    """
    doc, blob = _glb(src)
    for mesh in doc.get("meshes", []):
        for primitive in mesh.get("primitives", []):
            attrs = primitive.get("attributes", {})
            if "POSITION" not in attrs or "TEXCOORD_0" not in attrs:
                continue
            pos = _view(doc, blob, attrs["POSITION"]).astype(np.float64)
            uv = _view(doc, blob, attrs["TEXCOORD_0"])
            extent = pos.max(axis=0) - pos.min(axis=0)
            along, across = (int(i) for i in np.argsort(extent)[::-1][:2])
            uv[:, 0] = strip + (pos[:, across] - pos[:, across].min()) * density
            uv[:, 1] = (pos[:, along] - pos[:, along].min()) * density
    for entry in doc.get("materials", []):
        entry["name"] = material
    _write_glb(dst, doc, blob)


def board_material_json(template: dict[str, Any], colour: str, normal: str | None) -> dict[str, Any]:
    """Transit's plank material with the map's colour (and normal) map in place of its own."""
    out = json.loads(json.dumps(template))
    for texture in out.get("textures", []):
        if texture.get("name") == "colorMap":
            texture["image"] = colour
        elif texture.get("name") == "normalMap" and normal:
            texture["image"] = normal
    return out


def write_board_skin(
    gltf_path: Path,
    zone_raw: Path,
    donor: Path,
    models: Iterable[str],
) -> BoardSkin:
    """
    Reskin the ZBarrier's board `models` (from the `donor` dump) with the map's own board material,
    written into `zone_raw` under their own names. The source material is the one the world glTF's
    board brushes use; its colour and normal maps must already be in the project.
    """
    zone_raw, donor = Path(zone_raw), Path(donor)
    try:
        gltf = json.loads(Path(gltf_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return BoardSkin(reason=f"the world glTF could not be read: {exc}")
    source = board_material(gltf)
    if not source:
        return BoardSkin(reason="the map has no board brushes")
    try:
        source_json = json.loads((zone_raw / "materials" / f"{source}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return BoardSkin(source=source, reason=f"{source} was not written to the project")
    textures = {t.get("name"): t.get("image") for t in source_json.get("textures", [])}
    colour = textures.get("colorMap")
    if not colour:
        return BoardSkin(source=source, reason=f"{source} has no colour map")
    density = measured_density(gltf, gltf_path) or DEFAULT_DENSITY
    material = MATERIAL_PREFIX + source.split("/")[-1]

    models = list(models)
    template_name = None
    written: list[str] = []
    for i, model in enumerate(models):
        xmodel = donor / "xmodel" / f"{model}.json"
        if not xmodel.is_file():
            return BoardSkin(source=source, reason=f"the donor has no {model}")
        spec = json.loads(xmodel.read_text(encoding="utf-8"))
        # Each board its own plank: the strips step by about a plank's width across the texture.
        strip = (i * 0.29) % 1.0
        for lod in spec.get("lods", []):
            rel = lod.get("file", "")
            src = donor / rel
            if not src.is_file():
                return BoardSkin(source=source, reason=f"the donor has no {rel}")
            if template_name is None:
                doc, _ = _glb(src)
                template_name = next((m.get("name") for m in doc.get("materials", []) if m.get("name")), None)
            reskin_model(src, zone_raw / rel, material, density, strip)
        (zone_raw / "xmodel").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(xmodel, zone_raw / "xmodel" / xmodel.name)
        written.append(model)

    if not template_name:
        return BoardSkin(source=source, reason="the donor boards name no material")
    try:
        template = json.loads((donor / "materials" / f"{template_name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return BoardSkin(source=source, reason=f"the donor has no {template_name}")
    target = zone_raw / "materials" / f"{material}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(board_material_json(template, colour, textures.get("normalMap")), indent=2),
                      encoding="utf-8")
    return BoardSkin(material=material, source=source, models=written)


def measured_density(gltf: dict[str, Any], gltf_path: Path) -> float | None:
    """The board brushes' texture coordinates per world unit (median over their edges)."""
    import base64

    buffers: list[bytes] = []
    for buf in gltf.get("buffers", []):
        uri = buf.get("uri", "")
        try:
            buffers.append(base64.b64decode(uri.split(",", 1)[1]) if uri.startswith("data:")
                           else (Path(gltf_path).parent / uri).read_bytes())
        except (OSError, ValueError, IndexError):
            return None

    def read(index: int) -> np.ndarray:
        acc = gltf["accessors"][index]
        view = gltf["bufferViews"][acc["bufferView"]]
        n = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc["type"]]
        dtype = {5126: np.float32, 5125: np.uint32, 5123: np.uint16, 5121: np.uint8}[acc["componentType"]]
        size = np.dtype(dtype).itemsize * n
        stride = view.get("byteStride") or size
        start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        raw = np.frombuffer(buffers[view["buffer"]], dtype=np.uint8)
        rows = np.stack([raw[start + i * stride:start + i * stride + size] for i in range(acc["count"])])
        return rows.copy().view(dtype).reshape(acc["count"], n)

    ratios: list[float] = []
    for node in gltf.get("nodes", []):
        if (node.get("extras") or {}).get("script_parameters") != BOARD_PARAMETER or "mesh" not in node:
            continue
        for primitive in gltf["meshes"][node["mesh"]].get("primitives", []):
            attrs = primitive.get("attributes", {})
            if "POSITION" not in attrs or "TEXCOORD_0" not in attrs or "indices" not in primitive:
                continue
            pos, uv = read(attrs["POSITION"]).astype(float), read(attrs["TEXCOORD_0"]).astype(float)
            for tri in read(primitive["indices"]).reshape(-1, 3):
                for a, b in ((0, 1), (1, 2)):
                    dp = float(np.linalg.norm(pos[tri[b]] - pos[tri[a]]))
                    if dp > 4.0:
                        ratios.append(float(np.linalg.norm(uv[tri[b]] - uv[tri[a]])) / dp)
    return float(np.median(ratios)) if ratios else None
