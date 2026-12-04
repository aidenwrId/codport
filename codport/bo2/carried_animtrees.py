"""
The source map's own animtrees, shipped with the port.

A Black Ops map declares trees Black Ops II does not have -- zombie_coast's `fxanim_props_dlc3`
(the crane hook and the lifeboats) and `zombie_coast` (the player's body flailing in the flinger and
riding the ziplines). The translator used to delete every call that touched one: the tree could not
be declared, and its animations could not be written. codport's Unlinker fork now writes Black Ops
animations in Black Ops II's `.cpxa` layout (XAnimDumperT5), so a tree whose animations the source
zone carries can travel with the map instead: its `.atr` rawfile, cut down to the animations the
port actually ships (a tree naming an XAnim the zone does not contain fails to load), and the
animations themselves.

Not carried: a tree Black Ops II already has (the stock one wins), and a tree the source's AI types
run on (`generic_human`). Black Ops II's AI does not play animtree animations from script; it plays
states of its animation state machine (`codport.bo2.boss_tree`, `codport.bo2.traversals`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

_USING = re.compile(r'#using_animtree\s*\(\s*"(\w+)"\s*\)', re.I)
_NAME = re.compile(r"^\s*(\w+)\s*(\{)?\s*(?://.*)?$")


@dataclass
class CarriedTree:
    name: str
    text: str
    """The source tree with the animations the port does not ship removed."""
    animations: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    """Animations the source tree names that the source zone does not carry."""


def tree_leaves(text: str) -> list[tuple[int, str]]:
    """(line index, name) of each animation in an `.atr`; a name opening a `{` block is a node, not one."""
    lines = text.replace("\r\n", "\n").split("\n")
    leaves: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        match = _NAME.match(line)
        if not match:
            continue
        opens = match.group(2) is not None
        if not opens:
            following = next((l.strip() for l in lines[i + 1:] if l.strip() and not l.strip().startswith("//")), "")
            opens = following.startswith("{")
        if not opens:
            leaves.append((i, match.group(1)))
    return leaves


def filter_tree(text: str, keep: Iterable[str]) -> str:
    """The tree without the animations not in `keep` (case-insensitive); its structure stays."""
    wanted = {k.lower() for k in keep}
    lines = text.replace("\r\n", "\n").split("\n")
    drop = {i for i, name in tree_leaves(text) if name.lower() not in wanted}
    return "\n".join(line for i, line in enumerate(lines) if i not in drop).rstrip("\n") + "\n"


def ai_trees(aitype_dir: Path | None) -> set[str]:
    """The trees the source's AI types declare (lower case)."""
    found: set[str] = set()
    folder = Path(aitype_dir) if aitype_dir else None
    if folder is None or not folder.is_dir():
        return found
    for path in folder.glob("*.gsc"):
        found |= {m.lower() for m in _USING.findall(path.read_text(encoding="utf-8", errors="replace"))}
    return found


def plan_carried_trees(animtree_dir: Path | None, xanim_dir: Path | None,
                       stock_has_tree: Callable[[str], bool],
                       exclude: Iterable[str] = ()) -> dict[str, CarriedTree]:
    """Tree name (lower case) -> the tree to ship, for every source tree with an animation to carry."""
    trees: dict[str, CarriedTree] = {}
    folder = Path(animtree_dir) if animtree_dir else None
    if folder is None or not folder.is_dir():
        return trees
    xanims = {p.stem.lower(): p.stem for p in Path(xanim_dir).glob("*.cpxa")} if xanim_dir and Path(xanim_dir).is_dir() else {}
    skip = {e.lower() for e in exclude}
    for path in sorted(folder.glob("*.atr")):
        name = path.stem.lower()
        if name in skip or stock_has_tree(name):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        leaves = [n for _, n in tree_leaves(text)]
        kept = [xanims[n.lower()] for n in leaves if n.lower() in xanims]
        if not kept:
            continue
        trees[name] = CarriedTree(
            name=path.stem, text=filter_tree(text, kept), animations=kept,
            dropped=[n for n in leaves if n.lower() not in xanims],
        )
    return trees


#: The `.cpxa` header up to the flags (XAnimDumperT5): magic, version, name (length + bytes), five data
#: counts (uint16) and numframes (uint16), then bLoop, bDelta.
_CPXA_COUNTS = 5 * 2 + 2


def without_delta(data: bytes) -> bytes:
    """
    A `.cpxa` with its delta flag cleared.

    Black Ops' fxanim props (zombie_coast's lifeboats and crane hooks, `fxanim_props_dlc3`) are delta
    animations of a single joint; Black Ops played them on the client's fxanim system, which moved the joint.
    On Black Ops II a script model playing them stayed still -- the joint's motion is taken as the entity's
    delta, which a script model never applies (2026-10-06: "neither of them move", every prop playing its
    animation by codport_debug_props). A prop never moves its entity by its animation, so the flag goes.
    """
    if len(data) < 12 or data[:4] != b"CPXA":
        return data
    name_length = int.from_bytes(data[8:12], "little")
    at = 12 + name_length + _CPXA_COUNTS + 1
    if at >= len(data):
        return data
    out = bytearray(data)
    out[at] = 0
    return bytes(out)


def is_prop_tree(name: str) -> bool:
    """An fxanim prop tree: its animations drive script models, never an entity's own movement."""
    return name.lower().startswith("fxanim")
