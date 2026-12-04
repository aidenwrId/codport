"""
Asset dependency graph.

A map is not a bag of files, it is a graph:

    map -> xmodel -> material -> image
                             \\-> techniqueset
        -> mapents -> xmodel
        -> rawfile(gsc) -> fx -> material -> image
                        \\-> sound

Conversion order, orphan detection, missing-reference detection, circular
dependency detection and the "what breaks if this asset fails" question are all
queries on this structure, so it is built once during analysis and reused.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Iterable, Iterator


@dataclass(slots=True, frozen=True)
class NodeId:
    """An asset identity: type plus name. Names repeat across types."""

    kind: str
    name: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.name}"

    @classmethod
    def parse(cls, text: str) -> "NodeId":
        kind, _, name = text.partition(":")
        return cls(kind=kind, name=name)


@dataclass(slots=True)
class Node:
    id: NodeId
    present: bool = True
    """False when something references this asset but it was never found."""
    attrs: dict[str, object] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        return self.id.kind

    @property
    def name(self) -> str:
        return self.id.name


class DependencyGraph:
    """
    Directed graph, edge A -> B meaning "A requires B".

    Small enough to keep entirely in memory: a big BO2-era map zone tops out
    around a few thousand assets.
    """

    def __init__(self) -> None:
        self._nodes: dict[NodeId, Node] = {}
        self._out: dict[NodeId, set[NodeId]] = defaultdict(set)
        self._in: dict[NodeId, set[NodeId]] = defaultdict(set)
        self._roots: set[NodeId] = set()

    # ---- construction ----------------------------------------------------

    def add(self, kind: str, name: str, *, present: bool = True, **attrs: object) -> Node:
        nid = NodeId(kind, name)
        node = self._nodes.get(nid)
        if node is None:
            node = Node(id=nid, present=present, attrs=dict(attrs))
            self._nodes[nid] = node
        else:
            # A real definition upgrades a placeholder created by a reference.
            if present:
                node.present = True
            node.attrs.update(attrs)
        return node

    def link(self, from_kind: str, from_name: str, to_kind: str, to_name: str) -> None:
        """Record "from requires to", creating placeholder nodes as needed."""
        src = self.add(from_kind, from_name).id
        # A referenced-but-unseen asset is created as not-present; if it is
        # later added for real, `add` flips the flag.
        dst_id = NodeId(to_kind, to_name)
        if dst_id not in self._nodes:
            self._nodes[dst_id] = Node(id=dst_id, present=False)
        self._out[src].add(dst_id)
        self._in[dst_id].add(src)

    def mark_root(self, kind: str, name: str) -> None:
        """Roots are what the map actually needs at load time."""
        self._roots.add(self.add(kind, name).id)

    # ---- access ----------------------------------------------------------

    def __contains__(self, item: NodeId | tuple[str, str]) -> bool:
        nid = item if isinstance(item, NodeId) else NodeId(*item)
        return nid in self._nodes

    def __len__(self) -> int:
        return len(self._nodes)

    def __iter__(self) -> Iterator[Node]:
        return iter(self._nodes.values())

    def get(self, kind: str, name: str) -> Node | None:
        return self._nodes.get(NodeId(kind, name))

    def nodes(self, kind: str | None = None) -> list[Node]:
        if kind is None:
            return list(self._nodes.values())
        return [n for n in self._nodes.values() if n.kind == kind]

    def kinds(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for n in self._nodes.values():
            out[n.kind] = out.get(n.kind, 0) + 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    def dependencies(self, kind: str, name: str) -> list[Node]:
        return [self._nodes[i] for i in sorted(self._out.get(NodeId(kind, name), ()), key=str)]

    def dependents(self, kind: str, name: str) -> list[Node]:
        return [self._nodes[i] for i in sorted(self._in.get(NodeId(kind, name), ()), key=str)]

    # ---- analysis --------------------------------------------------------

    def missing(self) -> list[Node]:
        """Referenced but never defined. These are broken references."""
        return [n for n in self._nodes.values() if not n.present]

    def orphans(self) -> list[Node]:
        """
        Defined, but nothing requires it and it is not a root.

        Not an error -- but on a map port an orphan is usually an asset that
        got extracted from a shared zone and does not belong in the output.
        """
        return [
            n
            for n in self._nodes.values()
            if n.present and n.id not in self._roots and not self._in.get(n.id)
        ]

    def closure(self, seeds: Iterable[tuple[str, str]] | None = None) -> set[NodeId]:
        """
        Everything reachable from the roots (or from `seeds`).

        This is what actually has to go in the output zone. Shipping the full
        extracted set instead bloats the fastfile and can override stock game
        assets.
        """
        start = [NodeId(*s) for s in seeds] if seeds is not None else list(self._roots)
        seen: set[NodeId] = set()
        queue = deque(start)
        while queue:
            nid = queue.popleft()
            if nid in seen:
                continue
            seen.add(nid)
            queue.extend(self._out.get(nid, ()))
        return seen

    def cycles(self) -> list[list[NodeId]]:
        """
        All simple cycles, via iterative DFS.

        BO2's linker resolves assets depth-first; a genuine cycle in the
        converted set makes it recurse until it dies, so this must be checked
        before a build rather than after.
        """
        found: list[list[NodeId]] = []
        colour: dict[NodeId, int] = {}  # 0 = on stack, 1 = done
        for start in list(self._nodes):
            if colour.get(start) == 1:
                continue
            stack: list[tuple[NodeId, Iterator[NodeId]]] = [(start, iter(sorted(self._out.get(start, ()), key=str)))]
            path: list[NodeId] = [start]
            colour[start] = 0
            while stack:
                node, children = stack[-1]
                advanced = False
                for child in children:
                    state = colour.get(child)
                    if state == 0:
                        idx = path.index(child)
                        found.append(path[idx:] + [child])
                    elif state is None:
                        colour[child] = 0
                        path.append(child)
                        stack.append((child, iter(sorted(self._out.get(child, ()), key=str))))
                        advanced = True
                        break
                    # state == 1: already fully explored, nothing to do
                if not advanced:
                    colour[node] = 1
                    stack.pop()
                    path.pop()
        # Deduplicate rotations of the same cycle.
        unique: dict[frozenset[NodeId], list[NodeId]] = {}
        for cyc in found:
            unique.setdefault(frozenset(cyc), cyc)
        return list(unique.values())

    def build_order(self, seeds: Iterable[tuple[str, str]] | None = None) -> list[Node]:
        """
        Dependencies before dependents (Kahn), restricted to the closure.

        Converters run in this order so a material is never converted before
        the images it names have been resolved.
        """
        scope = self.closure(seeds)
        indegree = {n: len([d for d in self._out.get(n, ()) if d in scope]) for n in scope}
        ready = deque(sorted((n for n, d in indegree.items() if d == 0), key=str))
        order: list[Node] = []
        while ready:
            nid = ready.popleft()
            order.append(self._nodes[nid])
            for parent in sorted(self._in.get(nid, ()), key=str):
                if parent not in scope:
                    continue
                indegree[parent] -= 1
                if indegree[parent] == 0:
                    ready.append(parent)
        if len(order) < len(scope):
            # Cyclic remainder: append deterministically so the caller still
            # gets every node, and let `cycles()` report the problem.
            remaining = sorted(scope - {n.id for n in order}, key=str)
            order.extend(self._nodes[n] for n in remaining)
        return order

    def impact(self, kind: str, name: str) -> set[NodeId]:
        """Everything that transitively breaks if this asset is unusable."""
        seen: set[NodeId] = set()
        queue = deque([NodeId(kind, name)])
        while queue:
            nid = queue.popleft()
            for parent in self._in.get(nid, ()):
                if parent not in seen:
                    seen.add(parent)
                    queue.append(parent)
        return seen

    # ---- serialisation ---------------------------------------------------

    def to_dict(self) -> dict[str, object]:
        return {
            "nodes": [
                {
                    "id": str(n.id),
                    "kind": n.kind,
                    "name": n.name,
                    "present": n.present,
                    "attrs": n.attrs,
                }
                for n in sorted(self._nodes.values(), key=lambda x: str(x.id))
            ],
            "edges": [
                {"from": str(src), "to": str(dst)}
                for src in sorted(self._out, key=str)
                for dst in sorted(self._out[src], key=str)
            ],
            "roots": sorted(str(r) for r in self._roots),
            "stats": {
                "total": len(self._nodes),
                "missing": len(self.missing()),
                "orphans": len(self.orphans()),
                "kinds": self.kinds(),
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> "DependencyGraph":
        g = cls()
        for n in data.get("nodes", []):
            g.add(n["kind"], n["name"], present=n.get("present", True), **(n.get("attrs") or {}))
        for e in data.get("edges", []):
            src, dst = NodeId.parse(e["from"]), NodeId.parse(e["to"])
            g.link(src.kind, src.name, dst.kind, dst.name)
        for r in data.get("roots", []):
            rid = NodeId.parse(r)
            g.mark_root(rid.kind, rid.name)
        return g
