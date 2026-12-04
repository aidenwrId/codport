"""
glTF / GLB inspection and surgery.

GLB is the mesh interchange format on both ends of this pipeline:
OpenAssetTools dumps source xmodels as GLB and reads GLB back when linking a
BO2 xmodel. So models never have to be decoded into Python at all -- which is
what makes analysing a map with three million triangles fast.

Everything here works on the JSON chunk only. Vertex counts, material bindings
and bounds all live in the accessor table, so a full inventory costs one JSON
parse regardless of how big the binary chunk is.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path

from codport.codir.common import Bounds, Vec3

_GLB_MAGIC = b"glTF"
_CHUNK_JSON = b"JSON"
_CHUNK_BIN = b"BIN\x00"


@dataclass(slots=True)
class PrimitiveStats:
    """One primitive: the glTF unit that maps onto a CoD xmodel surface."""

    index: int = 0
    material: str = ""
    vertex_count: int = 0
    position_accessor: int = -1
    """The POSITION accessor. OpenAssetTools writes one vertex buffer that every surface of a
    model indexes into, so several primitives share it."""
    index_count: int = 0
    has_normals: bool = False
    has_tangents: bool = False
    has_uvs: bool = False
    has_colors: bool = False
    has_joints: bool = False
    bounds: Bounds = field(default_factory=Bounds)

    @property
    def face_count(self) -> int:
        return self.index_count // 3 if self.index_count else 0


@dataclass(slots=True)
class GlbStats:
    path: str = ""
    valid: bool = False
    error: str = ""
    generator: str = ""
    primitives: list[PrimitiveStats] = field(default_factory=list)
    materials: list[str] = field(default_factory=list)
    node_names: list[str] = field(default_factory=list)
    mesh_names: list[str] = field(default_factory=list)
    joint_count: int = 0
    bounds: Bounds = field(default_factory=Bounds)
    byte_size: int = 0

    @property
    def vertex_count(self) -> int:
        """
        Distinct vertices: a vertex buffer shared by several primitives counts once. Summed per
        primitive, Black Ops' AK-74u view model (28 surfaces on one 10,934-vertex buffer) read as
        306,152 and every multi-surface view model was refused as over the 65,535 limit (v66).
        """
        seen: set[int] = set()
        total = 0
        for p in self.primitives:
            if p.position_accessor >= 0:
                if p.position_accessor in seen:
                    continue
                seen.add(p.position_accessor)
            total += p.vertex_count
        return total

    @property
    def face_count(self) -> int:
        return sum(p.face_count for p in self.primitives)

    @property
    def is_skinned(self) -> bool:
        return self.joint_count > 0 or any(p.has_joints for p in self.primitives)

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "valid": self.valid,
            "error": self.error,
            "generator": self.generator,
            "vertex_count": self.vertex_count,
            "face_count": self.face_count,
            "primitive_count": len(self.primitives),
            "materials": self.materials,
            "joint_count": self.joint_count,
            "bounds": self.bounds.to_dict(),
            "byte_size": self.byte_size,
        }


def read_glb_json(path: str | Path) -> tuple[dict, bytes]:
    """
    Split a GLB into its JSON chunk and its binary chunk.

    Also accepts a plain .gltf, in which case the binary chunk is empty.
    """
    p = Path(path)
    if p.suffix.lower() == ".gltf":
        return json.loads(p.read_text(encoding="utf-8")), b""

    with p.open("rb") as fh:
        header = fh.read(12)
        if len(header) < 12 or header[:4] != _GLB_MAGIC:
            raise ValueError(f"{p.name} is not a GLB file")

        js: dict = {}
        binary = b""
        while True:
            chunk_header = fh.read(8)
            if len(chunk_header) < 8:
                break
            length, kind = struct.unpack("<I4s", chunk_header)
            payload = fh.read(length)
            if kind == _CHUNK_JSON:
                js = json.loads(payload.decode("utf-8"))
            elif kind == _CHUNK_BIN:
                binary = payload
    return js, binary


def read_glb_stats(path: str | Path) -> GlbStats:
    """Inventory a mesh file without touching its vertex data."""
    p = Path(path)
    stats = GlbStats(path=str(p))
    try:
        stats.byte_size = p.stat().st_size
        js, _ = read_glb_json(p)
    except Exception as exc:
        stats.error = f"{type(exc).__name__}: {exc}"
        return stats

    accessors = js.get("accessors", [])
    materials = [m.get("name", f"material_{i}") for i, m in enumerate(js.get("materials", []))]
    stats.materials = materials
    stats.generator = (js.get("asset") or {}).get("generator", "")
    stats.node_names = [n.get("name", "") for n in js.get("nodes", [])]
    stats.mesh_names = [m.get("name", "") for m in js.get("meshes", [])]
    stats.joint_count = sum(len(s.get("joints", [])) for s in js.get("skins", []))

    index = 0
    world = Bounds()
    seen_any = False

    for mesh in js.get("meshes", []):
        for prim in mesh.get("primitives", []):
            attrs = prim.get("attributes", {})
            ps = PrimitiveStats(index=index)
            index += 1

            mat_index = prim.get("material")
            if isinstance(mat_index, int) and 0 <= mat_index < len(materials):
                ps.material = materials[mat_index]

            pos_index = attrs.get("POSITION")
            if isinstance(pos_index, int) and pos_index < len(accessors):
                acc = accessors[pos_index]
                ps.vertex_count = acc.get("count", 0)
                ps.position_accessor = pos_index
                # Accessor min/max give exact bounds for free.
                lo, hi = acc.get("min"), acc.get("max")
                if lo and hi and len(lo) >= 3 and len(hi) >= 3:
                    ps.bounds = Bounds(Vec3(*lo[:3]), Vec3(*hi[:3]))
                    if not seen_any:
                        world = Bounds(ps.bounds.mins, ps.bounds.maxs)
                        seen_any = True
                    else:
                        world.expand(ps.bounds.mins)
                        world.expand(ps.bounds.maxs)

            idx_index = prim.get("indices")
            if isinstance(idx_index, int) and idx_index < len(accessors):
                ps.index_count = accessors[idx_index].get("count", 0)
            else:
                # Non-indexed geometry draws vertices in order.
                ps.index_count = ps.vertex_count

            ps.has_normals = "NORMAL" in attrs
            ps.has_tangents = "TANGENT" in attrs
            ps.has_uvs = "TEXCOORD_0" in attrs
            ps.has_colors = "COLOR_0" in attrs
            ps.has_joints = "JOINTS_0" in attrs

            stats.primitives.append(ps)

    stats.bounds = world
    stats.valid = True
    return stats


_COMPONENT_FORMATS = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
_TYPE_WIDTHS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def _read_accessor(js: dict, binary: bytes, index: int) -> list[tuple]:
    """An accessor's elements as tuples, honouring the buffer view's stride."""
    acc = js["accessors"][index]
    view = js["bufferViews"][acc["bufferView"]]
    fmt = _COMPONENT_FORMATS[acc["componentType"]]
    width = _TYPE_WIDTHS[acc["type"]]
    element = struct.Struct(f"<{width}{fmt}")
    stride = view.get("byteStride") or element.size
    start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    return [element.unpack_from(binary, start + i * stride) for i in range(acc["count"])]


def rigid_and_skinned_vertices(path: str | Path) -> tuple[int, int]:
    """
    (vertices in surfaces the linker writes rigid, vertices in surfaces it writes skinned) for one
    model file, by the rule codport's OpenAssetTools fork applies to Black Ops II (LoaderXModel,
    2026-09-26): a surface is rigid when every vertex has one non-zero weight and every triangle's
    three vertices share that bone; a mesh with no weights gets a generated root bone and is rigid.
    Anything else is skinned -- deformed -- and Black Ops II copies a deformed static model's
    vertices into a fixed per-frame cache (20 MB, 655,360 vertices) that it does not bound.

    Only meshes a node names are read, as the loader does. Vertices are counted per surface (the
    distinct indices it uses), since that is what each surface copies.
    """
    js, binary = read_glb_json(path)
    meshes = js.get("meshes") or []
    named = sorted({n["mesh"] for n in js.get("nodes") or [] if "mesh" in n})
    rigid = skinned = 0
    for m in named:
        for prim in meshes[m].get("primitives", []):
            attrs = prim.get("attributes", {})
            if "indices" in prim:
                indices = [i[0] for i in _read_accessor(js, binary, prim["indices"])]
            else:
                indices = list(range(js["accessors"][attrs["POSITION"]]["count"]))
            used = set(indices)
            if "JOINTS_0" not in attrs or "WEIGHTS_0" not in attrs:
                rigid += len(used)
                continue
            joints = _read_accessor(js, binary, attrs["JOINTS_0"])
            weights = _read_accessor(js, binary, attrs["WEIGHTS_0"])
            scale = {5121: 255.0, 5123: 65535.0}.get(js["accessors"][attrs["WEIGHTS_0"]]["componentType"], 1.0)
            bone: dict[int, int] = {}
            one_bone = True
            for v in used:
                live = [joints[v][k] for k in range(4) if abs(weights[v][k] / scale) >= 1.1920929e-07]
                if len(live) > 1:
                    one_bone = False
                    break
                bone[v] = live[0] if live else -1
            if one_bone:
                one_bone = all(bone[indices[t]] == bone[indices[t + 1]] == bone[indices[t + 2]]
                               for t in range(0, len(indices) - 2, 3))
            if one_bone:
                rigid += len(used)
            else:
                skinned += len(used)
    return rigid, skinned


def skin_joint_count(path: str | Path) -> int:
    """
    Joints the meshes a node names are weighted to: 0 when none carries JOINTS_0. OpenAssetTools'
    dumper leaves the skin off a model whose every surface is one rigid list on the root bone, so a
    one-bone prop that dumps back from a fastfile with joints was linked skinned.
    """
    js, _ = read_glb_json(path)
    meshes = js.get("meshes") or []
    weighted = any("JOINTS_0" in prim.get("attributes", {})
                   for n in js.get("nodes") or [] if "mesh" in n
                   for prim in meshes[n["mesh"]].get("primitives", []))
    if not weighted:
        return 0
    return max((len(s.get("joints") or []) for s in js.get("skins") or []), default=1)


def rewrite_glb_material(
    source: str | Path,
    dest: str | Path,
    material_name: str,
    *,
    node_name: str | None = None,
) -> None:
    """
    Point every primitive in a GLB at one named material, and optionally
    rename its nodes and meshes.

    OpenAssetTools links an xmodel surface to a CoD material by the glTF
    material *name*, so this is how a converted BO2 material gets attached to
    geometry. Meshes produced by splitting carry no material at all, so one is
    injected rather than assumed to exist.

    Chunks are re-padded to 4 bytes; a GLB with unpadded chunks is rejected by
    strict readers including OAT's.
    """
    js, binary = read_glb_json(source)

    if not js.get("materials"):
        js["materials"] = [{"name": material_name}]
    else:
        for m in js["materials"]:
            m["name"] = material_name

    for mesh in js.get("meshes", []):
        for prim in mesh.get("primitives", []):
            prim["material"] = 0

    if node_name:
        for n in js.get("nodes", []):
            n["name"] = node_name
        for m in js.get("meshes", []):
            m["name"] = node_name

    write_glb(dest, js, binary)


def glb_skeleton_signature(js: dict) -> tuple[bool, tuple[str, ...]]:
    """
    A conservative fingerprint of the skeleton an xmodel LOD will produce.

    OpenAssetTools derives an LOD's bones from a combination of its skins and its
    node hierarchy, and the exact derivation is not worth replicating: getting it
    subtly wrong produces a model that passes our check and is then refused by the
    linker, which fails the entire build. So this compares more than the loader
    does -- whether the LOD has a skin at all, plus the ordered names of every node
    that carries no mesh -- and any difference is treated as incompatible.

    Real example, `p_glo_bomb_stack` from mp_area51:

        lod0: no skin, non-mesh nodes ('p_glo_bomb_stack_lod0_skel',)
        lod1: skin,    non-mesh nodes ('p_glo_bomb_stack_lod0', 'p_glo_bomb_stack_lod1_skel')

    Renaming makes those look alike and they still are not: the loader reported
    `Index 0: root != p_glo_bomb_stack_lod0_skel` afterwards.
    """
    nodes = js.get("nodes") or []
    has_skin = bool(js.get("skins"))
    bones = tuple(str(n.get("name", "")) for n in nodes if "mesh" not in n)
    return has_skin, bones


def write_glb(dest: str | Path, js: dict, binary: bytes) -> None:
    """Write a GLB with correctly padded chunks."""
    payload = json.dumps(js, separators=(",", ":")).encode("utf-8")
    payload += b" " * ((4 - len(payload) % 4) % 4)
    binary = binary + b"\x00" * ((4 - len(binary) % 4) % 4)

    total = 12 + 8 + len(payload) + (8 + len(binary) if binary else 0)

    p = Path(dest)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("wb") as fh:
        fh.write(_GLB_MAGIC)
        fh.write(struct.pack("<II", 2, total))
        fh.write(struct.pack("<I", len(payload)) + _CHUNK_JSON + payload)
        if binary:
            fh.write(struct.pack("<I", len(binary)) + _CHUNK_BIN + binary)


def merge_primitives_by_material(path: str | Path) -> tuple[int, int]:
    """
    Merge the surfaces of a model that draw with the same material and the same vertex attributes
    into one, so a model the source split finer than Black Ops II allows (32 surfaces per LOD) fits.
    Returns (surfaces before, after); the file is rewritten only when something merged.

    Black Ops' view models split a material across surfaces (the Commando: 45 surfaces, 26
    materials); every OpenAssetTools model is one vertex buffer that each surface indexes, one mesh
    and one node per surface, so a merge is the indices of a group concatenated into the group's
    first mesh, and the other meshes of the group detached from their nodes (the loader reads
    only the meshes nodes name). A node with a transform is not merged.
    """
    js, binary = read_glb_json(path)
    meshes = js.get("meshes") or []
    nodes = js.get("nodes") or []
    owners: dict[int, list[int]] = {}
    for n, node in enumerate(nodes):
        if "mesh" in node:
            if any(k in node for k in ("translation", "rotation", "scale", "matrix")):
                return (sum(len(m.get("primitives", [])) for m in meshes),) * 2
            owners.setdefault(node["mesh"], []).append(n)
    before = sum(len(meshes[m].get("primitives", [])) for m in owners)
    groups: dict[str, list[int]] = {}
    for m in sorted(owners):
        prims = meshes[m].get("primitives", [])
        if len(prims) != 1 or "indices" not in prims[0]:
            return before, before
        p = prims[0]
        key = json.dumps([p.get("material"), p.get("attributes"), p.get("mode", 4)], sort_keys=True)
        groups.setdefault(key, []).append(m)
    if len(groups) >= before:
        return before, before

    accessors = js["accessors"]
    views = js["bufferViews"]
    blob = bytearray(binary)
    for members in groups.values():
        if len(members) < 2:
            continue
        chunks: list[bytes] = []
        count = 0
        wide = False
        for m in members:
            acc = accessors[meshes[m]["primitives"][0]["indices"]]
            wide |= acc.get("componentType") == 5125
        for m in members:
            acc = accessors[meshes[m]["primitives"][0]["indices"]]
            view = views[acc["bufferView"]]
            start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
            fmt = "I" if acc.get("componentType") == 5125 else "H"
            values = struct.unpack_from(f"<{acc['count']}{fmt}", binary, start)
            chunks.append(struct.pack(f"<{len(values)}{'I' if wide else 'H'}", *values))
            count += acc["count"]
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": sum(len(c) for c in chunks),
                      "target": 34963})
        blob.extend(b"".join(chunks))
        accessors.append({"bufferView": len(views) - 1, "componentType": 5125 if wide else 5123,
                          "count": count, "type": "SCALAR"})
        meshes[members[0]]["primitives"][0]["indices"] = len(accessors) - 1
        for m in members[1:]:
            for n in owners[m]:
                nodes[n].pop("mesh", None)
                nodes[n].pop("skin", None)
    if js.get("buffers"):
        js["buffers"][0]["byteLength"] = len(blob) + (-len(blob) % 4)
    write_glb(path, js, bytes(blob))
    return before, len(groups)


# ---------------------------------------------------------------------------
# skeleton roots
# ---------------------------------------------------------------------------


def _quat_matrix(q: list[float]) -> list[list[float]]:
    x, y, z, w = q
    return [
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
    ]


def _matrix_quat(r: list[list[float]]) -> list[float]:
    import math

    trace = r[0][0] + r[1][1] + r[2][2]
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2
        q = [(r[2][1] - r[1][2]) / s, (r[0][2] - r[2][0]) / s, (r[1][0] - r[0][1]) / s, s / 4]
    elif r[0][0] > r[1][1] and r[0][0] > r[2][2]:
        s = math.sqrt(1.0 + r[0][0] - r[1][1] - r[2][2]) * 2
        q = [s / 4, (r[0][1] + r[1][0]) / s, (r[0][2] + r[2][0]) / s, (r[2][1] - r[1][2]) / s]
    elif r[1][1] > r[2][2]:
        s = math.sqrt(1.0 + r[1][1] - r[0][0] - r[2][2]) * 2
        q = [(r[0][1] + r[1][0]) / s, s / 4, (r[1][2] + r[2][1]) / s, (r[0][2] - r[2][0]) / s]
    else:
        s = math.sqrt(1.0 + r[2][2] - r[0][0] - r[1][1]) * 2
        q = [(r[0][2] + r[2][0]) / s, (r[1][2] + r[2][1]) / s, s / 4, (r[1][0] - r[0][1]) / s]
    norm = math.sqrt(sum(c * c for c in q)) or 1.0
    return [c / norm for c in q]


def _local_matrix(node: dict) -> list[list[float]]:
    """A node's local transform as a 4x4 row-major matrix."""
    if "matrix" in node:
        m = node["matrix"]  # column-major
        return [[m[col * 4 + row] for col in range(4)] for row in range(4)]
    t = node.get("translation") or [0.0, 0.0, 0.0]
    r = _quat_matrix(node.get("rotation") or [0.0, 0.0, 0.0, 1.0])
    s = node.get("scale") or [1.0, 1.0, 1.0]
    return [
        [r[0][0] * s[0], r[0][1] * s[1], r[0][2] * s[2], t[0]],
        [r[1][0] * s[0], r[1][1] * s[1], r[1][2] * s[2], t[1]],
        [r[2][0] * s[0], r[2][1] * s[1], r[2][2] * s[2], t[2]],
        [0.0, 0.0, 0.0, 1.0],
    ]


def _mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _affine_inverse(m: list[list[float]]) -> list[list[float]]:
    a = [row[:3] for row in m[:3]]
    det = (
        a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1])
        - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
        + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0])
    )
    inv = [
        [(a[1][1] * a[2][2] - a[1][2] * a[2][1]) / det, (a[0][2] * a[2][1] - a[0][1] * a[2][2]) / det,
         (a[0][1] * a[1][2] - a[0][2] * a[1][1]) / det],
        [(a[1][2] * a[2][0] - a[1][0] * a[2][2]) / det, (a[0][0] * a[2][2] - a[0][2] * a[2][0]) / det,
         (a[0][2] * a[1][0] - a[0][0] * a[1][2]) / det],
        [(a[1][0] * a[2][1] - a[1][1] * a[2][0]) / det, (a[0][1] * a[2][0] - a[0][0] * a[2][1]) / det,
         (a[0][0] * a[1][1] - a[0][1] * a[1][0]) / det],
    ]
    t = [m[0][3], m[1][3], m[2][3]]
    moved = [-sum(inv[i][k] * t[k] for k in range(3)) for i in range(3)]
    return [inv[0] + [moved[0]], inv[1] + [moved[1]], inv[2] + [moved[2]], [0.0, 0.0, 0.0, 1.0]]


def _parents(js: dict) -> dict[int, int]:
    return {child: i for i, node in enumerate(js.get("nodes") or []) for child in node.get("children") or []}


def node_world_matrices(js: dict) -> list[list[list[float]]]:
    """Every node's world transform (row-major 4x4), composed through its parents."""
    nodes = js.get("nodes") or []
    parents = _parents(js)
    cache: dict[int, list[list[float]]] = {}

    def world(i: int, depth: int = 0) -> list[list[float]]:
        if i not in cache:
            local = _local_matrix(nodes[i])
            parent = parents.get(i)
            cache[i] = local if parent is None or depth > len(nodes) else _mul(world(parent, depth + 1), local)
        return cache[i]

    return [world(i) for i in range(len(nodes))]


def join_skin_roots(js: dict) -> int:
    """
    Give every skin exactly one root joint, keeping each joint's world transform.

    Black Ops models can have several root bones. OpenAssetTools' T5 dumper writes each as a separate
    root, and its T6 loader refuses the result: `Failed to load GLTF: Skins must have exactly one
    common root node`. mp_kowloon's `anim_int_interrogation_chair_ui` has the chair's `lod0` bone
    and a separate `tag_origin` -> `origin_animate_jnt` chain, and failed the whole map's link.

    Each extra root is re-parented under the first (the skin's `skeleton` where that is a root). Its
    local transform becomes `inverse(world(first)) * world(extra)`, so no joint moves and the
    inverse bind matrices stay valid. Bone names and order are untouched.

    Returns the number of roots re-parented.
    """
    nodes = js.get("nodes") or []
    joined = 0
    for skin in js.get("skins") or []:
        joints = [j for j in skin.get("joints") or [] if isinstance(j, int) and 0 <= j < len(nodes)]
        parents = _parents(js)
        members = set(joints)
        roots = [j for j in joints if parents.get(j) not in members]
        if len(roots) <= 1:
            continue
        primary = skin.get("skeleton") if skin.get("skeleton") in roots else roots[0]
        worlds = node_world_matrices(js)
        for extra in roots:
            if extra == primary:
                continue
            ancestor, seen = parents.get(primary), set()
            while ancestor is not None and ancestor not in seen:
                seen.add(ancestor)
                if ancestor == extra:
                    break
                ancestor = parents.get(ancestor)
            if ancestor == extra:
                continue  # would create a cycle
            local = _mul(_affine_inverse(worlds[primary]), worlds[extra])
            basis = [[local[r][c] for c in range(3)] for r in range(3)]
            scale = [sum(basis[r][c] ** 2 for r in range(3)) ** 0.5 or 1.0 for c in range(3)]
            rotation = [[basis[r][c] / scale[c] for c in range(3)] for r in range(3)]
            node = nodes[extra]
            node.pop("matrix", None)
            node["translation"] = [local[0][3], local[1][3], local[2][3]]
            node["rotation"] = _matrix_quat(rotation)
            if any(abs(s - 1.0) > 1e-6 for s in scale):
                node["scale"] = scale
            else:
                node.pop("scale", None)
            old_parent = parents.get(extra)
            if old_parent is not None:
                nodes[old_parent]["children"] = [c for c in nodes[old_parent].get("children", []) if c != extra]
            for scene in js.get("scenes") or []:
                if extra in scene.get("nodes", []):
                    scene["nodes"] = [n for n in scene["nodes"] if n != extra]
            nodes[primary].setdefault("children", []).append(extra)
            joined += 1
    return joined


def fix_glb_skin_roots(path: str | Path) -> int:
    """`join_skin_roots` on a GLB file, rewritten in place only when something changed."""
    js, binary = read_glb_json(path)
    joined = join_skin_roots(js)
    if joined:
        write_glb(path, js, binary)
    return joined


def _node_is_identity(node: dict) -> bool:
    if "matrix" in node:
        m = node["matrix"]
        return all(abs(m[i] - (1.0 if i in (0, 5, 10, 15) else 0.0)) < 1e-5 for i in range(16))
    t = node.get("translation", [0, 0, 0])
    r = node.get("rotation", [0, 0, 0, 1])
    s = node.get("scale", [1, 1, 1])
    return (all(abs(v) < 1e-4 for v in t) and all(abs(a - b) < 1e-5 for a, b in zip(r, (0, 0, 0, 1)))
            and all(abs(v - 1) < 1e-5 for v in s))


def _single_joint_binds_at_identity(js: dict, binary: bytes) -> bool:
    """True when the one-joint skin's joint world matrix times its inverse bind matrix is identity."""
    import numpy as np

    skin = js["skins"][0]
    joint = js["nodes"][skin["joints"][0]]
    if "inverseBindMatrices" not in skin:
        return _node_is_identity(joint)
    acc = js["accessors"][skin["inverseBindMatrices"]]
    view = js["bufferViews"][acc["bufferView"]]
    ibm = np.array(struct.unpack_from("<16f", binary, view.get("byteOffset", 0) + acc.get("byteOffset", 0)))
    ibm = ibm.reshape(4, 4).T
    x, y, z, w = joint.get("rotation", [0, 0, 0, 1])
    world = np.eye(4)
    world[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    world[:3, 3] = joint.get("translation", [0, 0, 0])
    if "scale" in joint or "matrix" in joint:
        return False
    return bool(np.allclose(world @ ibm, np.eye(4), atol=1e-4))


def _simple_lod_shape(js: dict, binary: bytes) -> bool:
    """A LOD codport can restructure: at most one one-joint skin binding at identity, and every
    node other than that joint without a transform."""
    skins = js.get("skins") or []
    if len(skins) > 1 or (skins and len(skins[0].get("joints", [])) != 1):
        return False
    joint = skins[0]["joints"][0] if skins else None
    for i, node in enumerate(js.get("nodes") or []):
        if i != joint and not _node_is_identity(node):
            return False
    return not skins or _single_joint_binds_at_identity(js, binary)


def conform_lod_to_base(base: dict, base_binary: bytes, js: dict, binary: bytes) -> tuple[dict, bytes] | None:
    """
    A distant LOD rebuilt on LOD 0's skeleton, or None when either is not a simple shape.

    Black Ops II refuses a model whose LODs' skeletons differ, and Black Ops' LODs often do by
    structure alone: LOD 0 of a gib piece skinned to one `tag_origin` joint and LOD 1 rigid, a
    hat rigid at LOD 0 and skinned to `j_head` at LOD 3, a far prop's surfaces without the
    `_skel` node the others hang from (zombie_coast: 109 LODs dropped for these). When each is at
    most one joint binding at identity, every vertex is already where LOD 0's skeleton puts it,
    so the LOD takes LOD 0's nodes and skin as they are -- its own surfaces, skinned to LOD 0's
    joint (weight 1) or rigid, as LOD 0 is.
    """
    import copy

    if not (_simple_lod_shape(base, base_binary) and _simple_lod_shape(js, binary)):
        return None
    out = copy.deepcopy(js)
    binary = bytearray(binary)
    lod_meshes = [n for n in out.get("nodes") or [] if "mesh" in n]
    if not lod_meshes:
        return None
    base_nodes = base.get("nodes") or []
    base_mesh_idx = [i for i, n in enumerate(base_nodes) if "mesh" in n]
    base_other = [i for i, n in enumerate(base_nodes) if "mesh" not in n]
    # New order: this LOD's surfaces, then LOD 0's other nodes in LOD 0's order.
    mapping = {old: len(lod_meshes) + k for k, old in enumerate(base_other)}
    new_nodes = [{"name": n.get("name", f"surf{i}"), "mesh": n["mesh"]} for i, n in enumerate(lod_meshes)]
    for old in base_other:
        node = {k: v for k, v in base_nodes[old].items() if k not in ("children", "mesh", "skin")}
        children = []
        placed = False
        for c in base_nodes[old].get("children") or []:
            if c in base_mesh_idx:
                if not placed:
                    children += list(range(len(lod_meshes)))
                    placed = True
            elif c in mapping:
                children.append(mapping[c])
        if children:
            node["children"] = children
        new_nodes.append(node)
    # LOD 0 may be bare surfaces with no skeleton node at all (a prop's single mesh): then so is this.
    if not base_other:
        out["nodes"] = new_nodes
        out["scenes"] = [{"nodes": list(range(len(lod_meshes)))}]
        out["scene"] = 0
        out.pop("skins", None)
        for mesh in out.get("meshes") or []:
            for prim in mesh.get("primitives") or []:
                prim["attributes"].pop("JOINTS_0", None)
                prim["attributes"].pop("WEIGHTS_0", None)
        return (out, bytes(binary)) if glb_skeleton_signature(out) == glb_skeleton_signature(base) else None
    # Surfaces LOD 0 hangs from no node of its own become children of LOD 0's root.
    if not any(set(range(len(lod_meshes))) & set(n.get("children", [])) for n in new_nodes):
        roots = [mapping[r] for r in (base.get("scenes") or [{}])[0].get("nodes", []) if r in mapping]
        if not roots:
            return None
        new_nodes[roots[0]].setdefault("children", [])[:0] = list(range(len(lod_meshes)))
    out["nodes"] = new_nodes
    out["scenes"] = [{"nodes": [mapping[r] for r in (base.get("scenes") or [{}])[0].get("nodes", [])
                                if r in mapping] or [len(lod_meshes)]}]
    out["scene"] = 0

    def add(data: bytes, component: int, kind: str, count: int, target: int | None = None) -> int:
        while len(binary) % 4:
            binary.append(0)
        view = {"buffer": 0, "byteOffset": len(binary), "byteLength": len(data)}
        if target is not None:
            view["target"] = target
        binary.extend(data)
        out["bufferViews"].append(view)
        out["accessors"].append({"bufferView": len(out["bufferViews"]) - 1, "componentType": component,
                                 "count": count, "type": kind})
        return len(out["accessors"]) - 1

    base_skins = base.get("skins") or []
    if base_skins:
        skin = base_skins[0]
        acc = base["accessors"][skin["inverseBindMatrices"]] if "inverseBindMatrices" in skin else None
        new_skin = {"joints": [mapping[skin["joints"][0]]]}
        if acc is not None:
            view = base["bufferViews"][acc["bufferView"]]
            start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
            new_skin["inverseBindMatrices"] = add(bytes(base_binary[start:start + 64]), 5126, "MAT4", 1)
        if "skeleton" in skin and skin["skeleton"] in mapping:
            new_skin["skeleton"] = mapping[skin["skeleton"]]
        out["skins"] = [new_skin]
        for node in new_nodes[:len(lod_meshes)]:
            node["skin"] = 0
        done: set[int] = set()
        for node in new_nodes[:len(lod_meshes)]:
            if node["mesh"] in done:
                continue
            done.add(node["mesh"])
            for prim in out["meshes"][node["mesh"]]["primitives"]:
                count = out["accessors"][prim["attributes"]["POSITION"]]["count"]
                prim["attributes"]["JOINTS_0"] = add(bytes(4 * count), 5121, "VEC4", count, 34962)
                prim["attributes"]["WEIGHTS_0"] = add(struct.pack("<4f", 1, 0, 0, 0) * count, 5126, "VEC4",
                                                      count, 34962)
    else:
        out.pop("skins", None)
        for mesh in out.get("meshes") or []:
            for prim in mesh.get("primitives") or []:
                prim["attributes"].pop("JOINTS_0", None)
                prim["attributes"].pop("WEIGHTS_0", None)
    out["buffers"][0]["byteLength"] = len(binary)
    if glb_skeleton_signature(out) != glb_skeleton_signature(base):
        return None
    return out, bytes(binary)
