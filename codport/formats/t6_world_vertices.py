"""
Black Ops II world vertices, decoded the way the game binds them.

A Black Ops II GfxWorld keeps its vertices in one stream (`vd0`) of 36-byte packed vertices, but the stream is
a run of blocks, and each surface's block starts at its own byte offset, `srfTriangles_t.vertexDataOffset0`:
the renderer binds the stream at that offset and the surface's indices count from there. Blocks are not
contiguous (gaps of 4-12 bytes between them), so reading the stream as one array of 36-byte vertices -- what
the world Unlinker's records do, indexed by `firstVertex` -- lands a third of all vertices mid-record: stock
zm_nuked came out with 69,634 of 195,091 at NaN positions, la_2 with 103,132 of 289,311, and the geometry
built from them was garbage. `srfTriangles_t.vertexCount` is 0 on most surfaces, so a block's length is the
highest index its surfaces use, + 1.

The world Unlinker also writes the raw stream (`gfx_vd0.bin`). `repack` decodes every surface's block from it
and rewrites the package's `gfx_verts.bin` and `gfx_surfaces.bin` so that each surface's `firstVertex` and
`vertexCount` address the rewritten records -- and everything downstream reads a Black Ops II world exactly as
it reads a Black Ops one.

Packed vertex (T6 GfxPackedWorldVertex, 36 bytes):
    0  xyz            3 x float
    12 binormalSign   float
    16 color          4 x uint8 (R, G, B, A)
    20 texCoord       2 x half float (u low, v high)
    24 normal         10:10:10 "third-based" unit vector
    28 tangent        likewise
    32 lmapCoord      2 x uint16 / 65535
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

PACKED_STRIDE = 36
MARKER = "codportRepacked"


def _unit_vectors(packed: np.ndarray) -> np.ndarray:
    """pack32::Vec3UnpackUnitVecThirdBased, over an array of uint32."""
    out = np.empty(packed.shape + (3,), dtype=np.float32)
    for axis, shift in enumerate((0, 10, 20)):
        v = ((packed >> shift) & 0x3FF).astype(np.int64)
        bits = (v - 2 * (v & 0x200) + 0x40400000) & 0xFFFFFFFF
        out[:, axis] = (bits.astype(np.uint32).view(np.float32) - 3.0) * 8208.0312
    return out


def decode(raw: bytes) -> np.ndarray:
    """36-byte packed vertices -> the world package's 60-byte records, as a structured array."""
    rows = np.frombuffer(raw, dtype=np.uint8).reshape(-1, PACKED_STRIDE)
    n = len(rows)
    record = np.dtype([("pos", "<f4", 3), ("normal", "<f4", 3), ("tangent", "<f4", 3), ("binormal", "<f4"),
                       ("color", "u1", 4), ("uv", "<f4", 2), ("lmap", "<f4", 2)])
    out = np.zeros(n, dtype=record)
    words = rows.copy().view("<u4")
    out["pos"] = rows[:, 0:12].copy().view("<f4").reshape(n, 3)
    out["binormal"] = rows[:, 12:16].copy().view("<f4").ravel()
    out["color"] = rows[:, 16:20]
    out["uv"] = rows[:, 20:24].copy().view("<f2").reshape(n, 2).astype(np.float32)
    out["normal"] = _unit_vectors(words[:, 6])
    out["tangent"] = _unit_vectors(words[:, 7])
    lmap = rows[:, 32:36].copy().view("<u2").reshape(n, 2).astype(np.float32) / 65535.0
    out["lmap"] = lmap
    return out


def repack(directory: Path) -> dict | None:
    """
    Rewrite a Black Ops II world package's vertices from its raw stream. Returns what was done, or None when
    there is nothing to do (not Black Ops II, no raw stream, or already repacked).
    """
    from codport.formats.worldpkg import SURFACE

    directory = Path(directory)
    manifest_path = directory / "gfxworld.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    vertices = manifest.get("vertices") or {}
    raw_info = (vertices.get("raw") or {}).get("vd0") or {}
    if manifest.get(MARKER) or not raw_info:
        return None
    surfaces_info = manifest.get("surfaces") or {}
    indices_info = manifest.get("indices") or {}
    raw_path = directory / str(raw_info.get("file") or "gfx_vd0.bin")
    surf_path = directory / str(surfaces_info.get("file") or "gfx_surfaces.bin")
    index_path = directory / str(indices_info.get("file") or "gfx_indices.bin")
    vert_path = directory / str(vertices.get("file") or "gfx_verts.bin")
    if not (raw_path.is_file() and surf_path.is_file() and index_path.is_file()):
        return None

    raw = raw_path.read_bytes()
    indices = np.frombuffer(index_path.read_bytes(), dtype="<u2")
    surf_bytes = bytearray(surf_path.read_bytes())
    count = len(surf_bytes) // SURFACE.size
    records = [list(SURFACE.unpack_from(surf_bytes, i * SURFACE.size)) for i in range(count)]

    # Each block's length: the highest index any of its surfaces uses, + 1.
    lengths: dict[int, int] = {}
    for rec in records:
        tri_count, base, offset = int(rec[3]), int(rec[4]), int(rec[10])
        if tri_count <= 0 or base < 0 or base + tri_count * 3 > len(indices) or offset < 0:
            continue
        used = int(indices[base:base + tri_count * 3].max()) + 1
        if offset + used * PACKED_STRIDE <= len(raw):
            lengths[offset] = max(lengths.get(offset, 0), used)

    starts: dict[int, int] = {}
    chunks: list[bytes] = []
    total = 0
    for offset in sorted(lengths):
        starts[offset] = total
        chunks.append(raw[offset:offset + lengths[offset] * PACKED_STRIDE])
        total += lengths[offset]
    decoded = decode(b"".join(chunks)) if chunks else decode(b"")

    orphaned = 0
    for i, rec in enumerate(records):
        offset = int(rec[10])
        if offset in starts:
            rec[1] = starts[offset]
            rec[2] = min(lengths[offset], 0xFFFF)
        else:
            orphaned += 1
            rec[2] = 0                    # left for the grouping to drop (no triangles to draw)
        SURFACE.pack_into(surf_bytes, i * SURFACE.size, *rec)

    # The dumper's own files are kept beside the rewritten ones.
    for path in (vert_path, surf_path):
        backup = path.with_name(path.stem + ".dumper" + path.suffix)
        if not backup.exists():
            path.replace(backup)
    vert_path.write_bytes(decoded.tobytes())
    surf_path.write_bytes(bytes(surf_bytes))

    finite = np.isfinite(decoded["pos"]).all(1) if len(decoded) else np.array([True])
    vertices["count"] = int(len(decoded))
    manifest["vertices"] = vertices
    manifest[MARKER] = {"blocks": len(lengths), "vertices": int(len(decoded)), "orphaned_surfaces": orphaned,
                        "nonfinite_vertices": int((~finite).sum())}
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest[MARKER]
