"""
The source map's AI path graph, handed to the T6 world compiler.

Nothing in a ported map can walk without this. Black Ops II's AI moves between *path nodes*:
a graph of positions, the links between them, a node-to-node visibility table and a spatial
tree for "which node is nearest this point". `GameWorldMpLinker` shipped an empty one -- zero
nodes, null `pathVis`, null `nodeTree` -- so a ported zombie stood where it spawned. It is also
why path-node entities alone crashed the map at load (§3ag): the engine walked node links
against a graph that had none.

Black Ops maps carry the whole graph, and the two games declare it almost identically:

    pathnode_constant_t   same fields in the same order, except T5's `spawnflags` is 16-bit
                          against T6's 32-bit, and T5 carries `wChainId`, `wChainDepth` and
                          `wChainParent`, which T6 dropped
    pathlink_s            T5: fDist, nodeNum, disconnectCount, negotiationLink,
                          ubBadPlaceCount[4]; T6 adds `flags` and a fifth bad-place counter,
                          both runtime state
    pathbasenode_t        identical, and runtime-built in both: the zone code marks it
                          XFILE_BLOCK_RUNTIME, so it is allocated and never written
    pathnode_tree_t       identical, including the discriminator: `axis < 0` means the union
                          holds a node list rather than two children
    PathData              T5 has chain arrays T6 dropped; T6 has `originalNodeCount` and a
                          `smoothCache` T5 never had

So this is a field mapping, not a rebuild. What cannot come from the source is written as the
engine's own "absent" value rather than invented: `smoothCache` is null with `smoothBytes` 0,
link `flags` is 0, and the fifth bad-place counter is 0.

**Node names.** `targetname`, `script_linkName`, `script_noteworthy`, `target` and `animscript`
are script-string indices into the *source* zone's table and mean nothing in another zone. The
dumper resolves them to strings; they travel as strings and are interned again by the linker.

**The tree.** `PathData.nodeTree` is a pool of `pathnode_tree_t`, with `nodeTreeCount` counting
the whole pool and children pointing inside it (`set reusable u::child`). It is one tree, rooted
at entry 0: measured on Black Ops' zombie_coast, all 855 structs are reachable from entry 0, and
its 428 leaves name each of the 2,291 nodes exactly once (427 branches + 428 leaves = 855). So
the pool travels whole, with the root kept at index 0.

Layout, little-endian throughout::

    header    magic "CPPD", uint32 version, uint32 flags,
              uint32 nodeCount, uint32 linkCount, uint32 visBytes,
              uint32 treeCount, uint32 treeRootIndex, uint32 treeNodeCount,
              uint32 stringCount, 24 bytes reserved                      (64 bytes)
    strings   uint16 length + bytes, one per string                  (stringCount)
    nodes     see NODE                                              (76 each)
    links     see LINK                                              (12 each)
    vis       opaque bytes, verbatim                                   (visBytes)
    trees     see TREE, the root first                               (24 each)
    treeNodes uint16 node index                                  (treeNodeCount)
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAGIC = b"CPPD"
VERSION = 1

HEADER = struct.Struct("<4s I I I I I I I I I 24x")
#: One node. Names are indices into the string table, -1 for none.
NODE = struct.Struct("<8i 3f f 2f f f 2h H H I")
#: One link. `flags` and the fifth bad-place counter are T6-only and left at zero.
LINK = struct.Struct("<f H B B 4B")
#: One tree: axis, dist, two child indices (-1 when a leaf), and the leaf's node range.
TREE = struct.Struct("<i f i i i I")

_EXPECTED = ((HEADER, 64), (NODE, 76), (LINK, 12), (TREE, 24))
for _layout, _size in _EXPECTED:
    if _layout.size != _size:
        raise AssertionError(f"path data layout is {_layout.size} bytes, expected {_size}")

#: `pathnode_t` count the engine allocates beyond the graph's own nodes, in both games
#: (`set count nodes nodeCount + 128`). Stated here because the reader checks it.
SPARE_NODES = 128

#: Highest node index a link or tree leaf can name: `pathlink_s::nodeNum` and
#: `pathnode_tree_nodes_t::nodes` are both 16-bit.
MAX_NODES = 0xFFFF

#: Black Ops node types that are a different type in Black Ops II, by value.
#:
#: The two `nodeType` enums agree everywhere a zombie cares about -- `NODE_PATHNODE` is 1 in
#: both, and the traversal pair `NODE_NEGOTIATION_BEGIN`/`_END` is 0x11/0x12 in both -- but
#: they diverge at three values:
#:
#:     value   Black Ops                Black Ops II
#:     0x8     NODE_COVER_WIDE_RIGHT    NODE_COVER_PILLAR
#:     0x9     NODE_COVER_WIDE_LEFT     NODE_AMBUSH
#:     0xA     NODE_COVER_PILLAR        NODE_EXPOSED
#:
#: Copied as numbers, a wide-right cover node would become a pillar and a pillar would become
#: "exposed", which is a different instruction to the AI. The two wide cover types have no
#: Black Ops II counterpart and become the plain right/left cover they are a variant of;
#: pillar keeps its meaning at its new value.
T5_TO_T6_NODE_TYPE: dict[int, int] = {
    0x8: 0x6,  # COVER_WIDE_RIGHT -> COVER_RIGHT
    0x9: 0x7,  # COVER_WIDE_LEFT  -> COVER_LEFT
    0xA: 0x8,  # COVER_PILLAR     -> COVER_PILLAR
}

#: Highest `nodeType` Black Ops II understands (`NODE_NUMTYPES` is 0x15 and not a type).
MAX_NODE_TYPE = 0x14


@dataclass
class PathNode:
    type: int = 0
    spawnflags: int = 0
    names: tuple[int, int, int, int, int] = (-1, -1, -1, -1, -1)
    """targetname, script_linkName, script_noteworthy, target, animscript."""
    animscriptfunc: int = 0
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    angle: float = 0.0
    forward: tuple[float, float] = (0.0, 0.0)
    radius: float = 0.0
    min_use_dist_sq: float = 0.0
    overlap_node: tuple[int, int] = (-1, -1)
    first_link: int = 0
    link_count: int = 0


@dataclass
class PathLink:
    dist: float = 0.0
    node_num: int = 0
    disconnect_count: int = 0
    negotiation_link: int = 0
    bad_place_count: tuple[int, int, int, int] = (0, 0, 0, 0)


@dataclass
class PathTree:
    axis: int = -1
    dist: float = 0.0
    children: tuple[int, int] = (-1, -1)
    first_node: int = 0
    node_count: int = 0


@dataclass
class PathData:
    """A source path graph, converted and ready to write."""

    nodes: list[PathNode] = field(default_factory=list)
    links: list[PathLink] = field(default_factory=list)
    strings: list[str] = field(default_factory=list)
    vis: bytes = b""
    trees: list[PathTree] = field(default_factory=list)
    root_index: int = 0
    """Where the tree's root sits in `trees`. The engine starts at `nodeTree[0]`, so it is 0."""
    tree_nodes: list[int] = field(default_factory=list)
    unreachable_trees: int = 0
    """Pool entries no branch points at. Reported, not dropped: dropping would renumber."""
    notes: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        """
        Whether this graph can replace the empty one.

        Nodes alone are not enough: without the tree the engine cannot find the node nearest a
        point, and a graph it cannot query is no better than none.
        """
        return bool(self.nodes and self.trees and self.root_index == 0)

    @property
    def root_count(self) -> int:
        """The number of tree roots (1 if a tree is present, else 0)."""
        return 1 if self.trees else 0

    def summary(self) -> dict[str, Any]:
        return {
            "nodes": len(self.nodes),
            "links": len(self.links),
            "strings": len(self.strings),
            "vis_bytes": len(self.vis),
            "trees": len(self.trees),
            "tree_root_index": self.root_index,
            "tree_node_refs": len(self.tree_nodes),
            "unreachable_trees": self.unreachable_trees,
            "notes": list(self.notes),
        }


def collect_path_data(package: Any) -> PathData:
    """
    Read and convert the path graph out of a decoded world package.

    Returns an unusable graph rather than raising when the source has none: plenty of maps
    ship without one, and the caller keeps the empty graph in that case.
    """
    data = PathData()
    directory = Path(package.directory)
    manifest_path = directory / "gameworld.json"
    if not manifest_path.is_file():
        return data

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    node_count = int(manifest.get("nodeCount") or 0)
    if node_count == 0:
        data.notes.append("the source game world has no path nodes")
        return data
    if node_count > MAX_NODES:
        data.notes.append(
            f"{node_count} path nodes exceeds the 16-bit node index limit of {MAX_NODES}; "
            "the graph was left empty rather than truncated"
        )
        return data

    data.strings = [str(s) for s in (manifest.get("strings") or [])]
    from_black_ops = str(manifest.get("sourceGame") or "").upper() == "T5"
    if from_black_ops:
        data.notes.append("node types were translated from Black Ops' nodeType enum")

    def _blob(section: str, stride: int) -> bytes:
        info = manifest.get(section) or {}
        count = int(info.get("count") or 0)
        if count == 0:
            return b""
        path = directory / str(info.get("file") or "")
        if not path.is_file():
            data.notes.append(f"{section}: {path.name} is missing from the package")
            return b""
        raw = path.read_bytes()
        expected = count * stride
        if len(raw) < expected:
            data.notes.append(
                f"{section}: {path.name} holds {len(raw)} bytes, expected {expected}"
            )
            return b""
        return raw[:expected]

    # The dump's node record is the same 76-byte layout this module writes.
    node_bytes = _blob("nodes", NODE.size)
    if len(node_bytes) != node_count * NODE.size:
        data.notes.append("the node blob does not match nodeCount; the graph was left empty")
        return PathData(notes=data.notes)

    link_bytes = _blob("links", LINK.size)
    link_count = len(link_bytes) // LINK.size

    for index in range(node_count):
        (
            node_type, spawnflags, targetname, link_name, noteworthy, target, animscript,
            animscriptfunc, ox, oy, oz, angle, fx, fy, radius, min_use_dist_sq,
            overlap0, overlap1, count, _pad, first,
        ) = NODE.unpack_from(node_bytes, index * NODE.size)

        if count and first + count > link_count:
            data.notes.append(
                f"node {index} names links {first}..{first + count - 1} but the package holds "
                f"{link_count}; the graph was left empty"
            )
            return PathData(notes=data.notes)

        for name in (targetname, link_name, noteworthy, target, animscript):
            if name >= len(data.strings):
                data.notes.append(
                    f"node {index} names string {name} but the package holds "
                    f"{len(data.strings)}; the graph was left empty"
                )
                return PathData(notes=data.notes)

        if from_black_ops:
            node_type = T5_TO_T6_NODE_TYPE.get(node_type, node_type)
        if not 0 <= node_type <= MAX_NODE_TYPE:
            data.notes.append(
                f"node {index} has type {node_type}, which Black Ops II has no equivalent for; "
                "the graph was left empty"
            )
            return PathData(notes=data.notes)

        data.nodes.append(PathNode(
            type=node_type, spawnflags=spawnflags,
            names=(targetname, link_name, noteworthy, target, animscript),
            animscriptfunc=animscriptfunc, origin=(ox, oy, oz), angle=angle,
            forward=(fx, fy), radius=radius, min_use_dist_sq=min_use_dist_sq,
            overlap_node=(overlap0, overlap1), first_link=first, link_count=count,
        ))

    for index in range(link_count):
        dist, node_num, disconnect, negotiation, b0, b1, b2, b3 = LINK.unpack_from(
            link_bytes, index * LINK.size
        )
        if node_num >= node_count:
            data.notes.append(
                f"link {index} points at node {node_num} of {node_count}; "
                "the graph was left empty"
            )
            return PathData(notes=data.notes)
        data.links.append(PathLink(
            dist=dist, node_num=node_num, disconnect_count=disconnect,
            negotiation_link=negotiation, bad_place_count=(b0, b1, b2, b3),
        ))

    data.vis = _blob("pathVis", 1)
    vis_bytes = int(manifest.get("visBytes") or 0)
    if vis_bytes and len(data.vis) != vis_bytes:
        data.notes.append(
            f"the visibility table is {len(data.vis)} bytes, the manifest says {vis_bytes}; "
            "it was dropped and the engine will treat every node pair as visible"
        )
        data.vis = b""

    data.trees, data.tree_nodes, data.unreachable_trees, tree_notes = _convert_trees(
        manifest, len(data.nodes)
    )
    data.notes += tree_notes
    if not data.trees:
        return PathData(notes=data.notes)

    return data


def _convert_trees(
    manifest: dict, node_count: int
) -> tuple[list[PathTree], list[int], int, list[str]]:
    """
    The flattened tree pool from the dump, with the root at index 0.

    The dumper walks the source pool from `nodeTree[0]` and emits each struct once, so the
    root is already first and children are indices into the emitted order. This checks that,
    rather than assuming it, and reports pool entries nothing points at.
    """
    notes: list[str] = []
    source = list(manifest.get("trees") or [])
    roots = [int(r) for r in (manifest.get("treeRoots") or [])]
    if not source:
        notes.append("the source game world has no path node tree")
        return [], [], 0, notes
    if not roots or roots[0] != 0:
        notes.append(
            "the dumped tree pool does not start at the engine's root (nodeTree[0]); "
            "the graph was left empty"
        )
        return [], [], 0, notes

    trees: list[PathTree] = []
    tree_nodes: list[int] = []
    for index, entry in enumerate(source):
        axis = int(entry.get("axis", -1))
        tree = PathTree(axis=axis, dist=float(entry.get("dist", 0.0)))
        if axis < 0:
            nodes = [int(n) for n in (entry.get("nodes") or [])]
            if any(n < 0 or n >= node_count for n in nodes):
                notes.append(
                    "a tree leaf names a node outside the graph; the graph was left empty"
                )
                return [], [], 0, notes
            tree.first_node = len(tree_nodes)
            tree.node_count = len(nodes)
            tree_nodes += nodes
        else:
            children = [int(c) for c in (entry.get("children") or [-1, -1])]
            if len(children) != 2 or any(c < 0 or c >= len(source) for c in children):
                notes.append(
                    "a tree branch has a child outside the tree pool; the graph was left empty"
                )
                return [], [], 0, notes
            tree.children = (children[0], children[1])
        trees.append(tree)

    # Everything the engine can reach walking from the root. An entry nothing points at is
    # dead weight rather than a fault, so it is reported and carried.
    reachable: set[int] = set()
    stack = [0]
    while stack:
        current = stack.pop()
        if current in reachable:
            continue
        reachable.add(current)
        if trees[current].axis >= 0:
            stack.extend(trees[current].children)
    unreachable = len(trees) - len(reachable)
    if unreachable:
        notes.append(f"{unreachable} tree pool entries are not reachable from the root")

    return trees, tree_nodes, unreachable, notes


def write_path_data(data: PathData, path: Path) -> Path | None:
    """Write the side-car the world compiler reads, or nothing when there is no usable graph."""
    path = Path(path)
    if not data.usable:
        return None

    chunks = [HEADER.pack(
        MAGIC, VERSION, 0, len(data.nodes), len(data.links), len(data.vis),
        len(data.trees), data.root_index, len(data.tree_nodes), len(data.strings),
    )]
    for value in data.strings:
        encoded = value.encode("utf-8")[:0xFFFF]
        chunks.append(struct.pack("<H", len(encoded)) + encoded)
    for node in data.nodes:
        chunks.append(NODE.pack(
            node.type, node.spawnflags, *node.names, node.animscriptfunc,
            *node.origin, node.angle, *node.forward, node.radius, node.min_use_dist_sq,
            *node.overlap_node, node.link_count, 0, node.first_link,
        ))
    for link in data.links:
        chunks.append(LINK.pack(
            link.dist, link.node_num, link.disconnect_count, link.negotiation_link,
            *link.bad_place_count,
        ))
    chunks.append(data.vis)
    for tree in data.trees:
        chunks.append(TREE.pack(
            tree.axis, tree.dist, tree.children[0], tree.children[1],
            tree.node_count, tree.first_node,
        ))
    for index in data.tree_nodes:
        chunks.append(struct.pack("<H", index))

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(chunks))
    return path


def read_path_data(path: Path) -> PathData:
    """Read a side-car back, for tests and for verifying an installed build."""
    raw = Path(path).read_bytes()
    magic, version, _flags, node_count, link_count, vis_bytes, tree_count, root_index, \
        tree_node_count, string_count = HEADER.unpack_from(raw, 0)
    if magic != MAGIC:
        raise ValueError(f"not a path data side-car: {magic!r}")
    if version != VERSION:
        raise ValueError(f"path data side-car version {version}, expected {VERSION}")

    data = PathData(root_index=root_index)
    offset = HEADER.size
    for _ in range(string_count):
        (length,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        data.strings.append(raw[offset:offset + length].decode("utf-8"))
        offset += length

    for _ in range(node_count):
        fields = NODE.unpack_from(raw, offset)
        offset += NODE.size
        data.nodes.append(PathNode(
            type=fields[0], spawnflags=fields[1], names=tuple(fields[2:7]),
            animscriptfunc=fields[7], origin=tuple(fields[8:11]), angle=fields[11],
            forward=tuple(fields[12:14]), radius=fields[14], min_use_dist_sq=fields[15],
            overlap_node=tuple(fields[16:18]), link_count=fields[18], first_link=fields[20],
        ))
    for _ in range(link_count):
        dist, node_num, disconnect, negotiation, b0, b1, b2, b3 = LINK.unpack_from(raw, offset)
        offset += LINK.size
        data.links.append(PathLink(
            dist=dist, node_num=node_num, disconnect_count=disconnect,
            negotiation_link=negotiation, bad_place_count=(b0, b1, b2, b3),
        ))
    data.vis = raw[offset:offset + vis_bytes]
    offset += vis_bytes
    for _ in range(tree_count):
        axis, dist, child0, child1, count, first = TREE.unpack_from(raw, offset)
        offset += TREE.size
        data.trees.append(PathTree(
            axis=axis, dist=dist, children=(child0, child1),
            first_node=first, node_count=count,
        ))
    for _ in range(tree_node_count):
        (index,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        data.tree_nodes.append(index)
    return data
