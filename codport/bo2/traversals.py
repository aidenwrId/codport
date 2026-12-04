r"""
The source map's zombie traversals -- jumps, climbs, mantles -- on Black Ops II's state machine.

A traversal is a negotiation node naming an animscript (`animscript "zombie_jump_down_96"`); the
AI runs `maps\mp\animscripts\traverse\<name>::main` at the node. Black Ops' scripts play one
animation per kind of zombie through `DoTraverse`; Black Ops II's (`zm_jump_down_96`, decompiled
from zm_nuked) call `dosimpletraverse( "<alias>" )`, which plays the `zm_traverse` state's alias --
`zm_traverse_crawl` and `<alias>_crawl` for a crawler. zombie_coast's 60 negotiation nodes name 13
such scripts, none of which Black Ops II ships; the game linked a stub and zombies never crossed
them (32 of the nodes are wall mantles).

So for each script the nodes name, its animations are read out of the source script by the kind of
zombie each function plays (`jump_down_zombie`, `..._crawler`, `..._director`), the zombie tree gets
an alias per traversal (several, picked at random, where the source picked at random), and a Black
Ops II traversal script is written under the source's name. Animations come from the source dump
(`.cpxa`, codport's Unlinker fork) or, by the same name, the donor's.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Mapping

from codport.gsc.source_library import functions_in

#: Kinds of zombie a Black Ops traversal function plays, by a word in its name; None: not ported.
_ROLE_WORDS: tuple[tuple[str, str | None], ...] = (
    ("director", "boss"), ("crawler", "crawl"), ("quad", None), ("monkey", None), ("dog", None),
)


@dataclass
class Traversal:
    name: str
    zombie: list[str] = field(default_factory=list)
    crawl: list[str] = field(default_factory=list)
    boss: list[str] = field(default_factory=list)

    def aliases(self) -> list[str]:
        """One alias per zombie animation (variants numbered), the source's name when there is one."""
        if len(self.zombie) <= 1:
            return [self.name]
        return [f"{self.name}_v{i}" for i in range(len(self.zombie))]


def read_traversal(name: str, source: str) -> Traversal:
    """The animations a Black Ops traversal script plays, by kind of zombie."""
    text = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    found = Traversal(name=name)
    for function, body in functions_in(text).items():
        role = "zombie"
        for word, kind in _ROLE_WORDS:
            if word in function:
                role = kind
                break
        if role is None:
            continue
        for anim in re.findall(r"%(\w+)", body):
            kind = "crawl" if role == "zombie" and "crawl" in anim.lower() else role
            target = getattr(found, kind)
            if anim not in target:
                target.append(anim)
    return found


def _height(anim: str) -> int | None:
    numbers = re.findall(r"_(\d{2,3})(?:_|$)", anim)
    return int(numbers[-1]) if numbers else None


def _nearest(anim: str, pool: Iterable[str]) -> str | None:
    """The pool animation of the same kind (jump up / down / climb) nearest in height."""
    kind = next((k for k in ("jump_down", "jump_up_2_climb", "jump_up") if k in anim), None)
    if kind is None:
        return None
    height = _height(anim) or 0
    same = [p for p in pool if kind in p and (kind != "jump_up" or "climb" not in p)]
    if not same:
        return None
    return min(same, key=lambda p: (abs((_height(p) or 0) - height), p))


@dataclass
class TraversalPlan:
    traversals: list[Traversal] = field(default_factory=list)
    zombie: dict[str, str] = field(default_factory=dict)
    """zm_traverse alias -> animation."""
    crawl: dict[str, str] = field(default_factory=dict)
    """zm_traverse_crawl alias (`<alias>_crawl`) -> animation."""
    boss: dict[str, str] = field(default_factory=dict)
    """The boss's zm_traverse alias -> his own animation."""
    missing: dict[str, str] = field(default_factory=dict)

    @property
    def animations(self) -> set[str]:
        return set(self.zombie.values()) | set(self.crawl.values()) | set(self.boss.values())


def plan_traversals(traversals: Iterable[Traversal], available: Iterable[str]) -> TraversalPlan:
    """Aliases for every traversal whose animations exist; a crawler without its own falls back."""
    have = {a.lower(): a for a in available}
    crawl_pool = [a for a in have.values() if "crawl" in a.lower() and ("jump" in a.lower())]
    plan = TraversalPlan()
    for t in traversals:
        zombie = [have[a.lower()] for a in t.zombie if a.lower() in have]
        if not zombie:
            plan.missing[t.name] = "none of its zombie animations is available"
            continue
        crawl = [have[a.lower()] for a in t.crawl if a.lower() in have]
        if not crawl:
            fallback = _nearest(zombie[0].lower(), [p.lower() for p in crawl_pool])
            crawl = [have[fallback]] if fallback else [zombie[0]]
        boss = next((have[a.lower()] for a in t.boss if a.lower() in have), None)
        if boss is None and zombie[0].lower().startswith("ai_zombie_"):
            # The boss's own version by name: his zipline rides are played by the director's script,
            # not the traversal's (ai_zombie_boss_zipline_traverse_ship beside ai_zombie_zipline_...).
            tail = zombie[0].lower()[len("ai_zombie_"):]
            boss = next((have[c] for c in (f"ai_zombie_boss_{tail}", f"ai_zombie_boss_{tail}_coast") if c in have), None)
        t = Traversal(name=t.name, zombie=zombie, crawl=crawl, boss=[boss] if boss else [])
        plan.traversals.append(t)
        for i, alias in enumerate(t.aliases()):
            plan.zombie[alias] = zombie[i]
            plan.crawl[f"{alias}_crawl"] = crawl[i % len(crawl)]
            if boss:
                plan.boss[alias] = boss
    return plan


def add_aliases(asd: str, state: str, aliases: Mapping[str, str]) -> str:
    """The state machine with `aliases` appended to `state`'s entries (which must be aliased)."""
    if not aliases:
        return asd
    text = asd.replace("\r\n", "\n")
    match = re.search(rf"^{re.escape(state)} :[^\n]*\n\{{(.*?)\n\}}", text, re.S | re.M)
    if not match:
        raise ValueError(f"the state machine has no {state} state")
    lines = "".join(f"\n\t{alias}\t{anim}" for alias, anim in aliases.items())
    return text[:match.end(1)] + lines + text[match.end(1):]


def add_to_tree(atr: str, animations: Iterable[str]) -> str:
    """The animtree with `animations` added to its body (those it already names are not repeated)."""
    text = atr.replace("\r\n", "\n")
    # Without regard to case: the game rejects an animation listed twice ("duplicate animation").
    present = {n.lower() for n in re.findall(r"^\s*(\w+)\s*$", text, re.M)}
    new: list[str] = []
    for a in sorted(set(animations)):
        if a.lower() not in present:
            present.add(a.lower())
            new.append(a)
    if not new:
        return text
    close = text.rfind("}")
    if close < 0:
        raise ValueError("the animtree has no body")
    return text[:close].rstrip("\n") + "\n\n" + "\n".join(f"\t{a}" for a in new) + "\n" + text[close:]


TRAVERSE_ROOT = "maps/mp/animscripts/traverse/"

#: The longest script path, without `.gsc`, the game builds for a node's animscript: it cut
#: zombie_coast's `zombie_jump_up_to_climb_reverse_coast` to `..._reverse_co` (29 + 34 characters)
#: and linked a stub (Plutonium r5346, 2026-09-25).
MAX_SCRIPT_PATH = 63


def traversal_script_path(name: str) -> str:
    """Where the game looks for a node's animscript, as the game truncates it."""
    return (TRAVERSE_ROOT + name)[:MAX_SCRIPT_PATH] + ".gsc"


def traversal_script(t: Traversal) -> str:
    """A Black Ops II traversal script under the source's name, as stock zm_nuked writes them."""
    aliases = t.aliases()
    if len(aliases) == 1:
        play = f'dosimpletraverse( "{aliases[0]}" );'
    else:
        play = f'dosimpletraverse( "{t.name}_v" + randomint( {len(aliases)} ) );'
    # The boss plays a zombie's animation where the traversal has none of his own: lifted (LIFT_FUNCTION).
    lift = "" if t.boss else (
        "\tif ( IsDefined( self.codport_traverse_lift ) )\n"
        "\t{\n\t\tself thread codport_traverse_lift( self.codport_traverse_lift );\n\t}\n"
    )
    return (
        f"// codport: Black Ops' {t.name} traversal on Black Ops II's zm_traverse state "
        "(codport/bo2/traversals.py).\n"
        "#include maps\\mp\\animscripts\\traverse\\shared;\n"
        "#include maps\\mp\\animscripts\\traverse\\zm_shared;\n\n"
        "main()\n{\n"
        f"{lift}"
        f"\t{play}\n"
        "}\n"
        + ("" if t.boss else LIFT_FUNCTION)
    )


#: A bigger actor on a zombie's traversal animation: the animation drives the pelvis to a zombie's
#: height, so a taller skeleton's legs end up inside what it climbs (George Romero's pelvis stands 49.6
#: units up to a zombie's 37.2: through the sandbags at the lighthouse gate, v152). Black Ops II's own
#: traversals realign an actor the same way, by small teleports while the animation plays
#: (zm_shared::teleportthreadex); this raises it by the difference over the animation's first frames.
LIFT_FUNCTION = (
    "\ncodport_traverse_lift( amount )\n{\n"
    "\tself endon( \"killanimscript\" );\n"
    "\tself endon( \"death\" );\n"
    "\twait 0.05;\n"
    "\tsteps = 4;\n"
    "\tfor ( i = 0; i < steps; i++ )\n\t{\n"
    "\t\tself teleport( self.origin + ( 0, 0, amount / steps ) );\n"
    "\t\twait 0.05;\n\t}\n}\n"
)
