"""
A Black Ops boss's own animations on Black Ops II's zombie state machine.

Black Ops II zombies move through an animation state machine (`animstatedefs/<tree>.asd`) over an
animtree (`animtrees/<tree>.atr`); the port runs every zombie, George Romero included, on stock
zm_nuked's `zm_nuked_basic`. So George walked, swung and died as an ordinary zombie. His own
animations -- 46 `ai_zombie_boss_*` in zombie_coast.ff -- are carried by codport's Unlinker fork
(T5 XAnimParts written in Black Ops II's `.cpxa` layout, XAnimDumperT5), and this module builds
his tree: the stock state machine with the states a boss uses re-pointed at his animations, and his
set pieces (enrage, ground slam, return to the water) as states of their own for his script.

Each re-pointed state keeps its entry count and its aliases. Black Ops II's scripts pick a state's
entry by index (a zombie's move variant), so a state that shrank would be indexed past its end;
the boss's animations are cycled over the stock entries instead. States a boss never enters
(crawling, board tearing, traversals) keep the stock animations, on the same skeleton.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping

#: Stock state -> the source animation keywords that play it (first match of each keyword, in order).
#: Keywords are matched against the part of the name after the boss prefix.
STATE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "zm_idle": ("idle_a", "idle_b"),
    # Black Ops' director walks only on `walk1`, ai_zombie_boss_walk_slow_coast: its `walk2` (walk_a)
    # is commented out (_zombiemode_ai_director.gsc, director_transition). Both here, half his calm
    # walks were the fast one (v108 testers: "george is too fast").
    "zm_move_walk": ("walk_slow",),
    "zm_move_run": ("run_a", "run_b", "run_c", "run_d"),
    "zm_move_sprint": ("sprint_a", "sprint_b"),
    "zm_move_super_sprint": ("sprint_a", "sprint_b"),
    "zm_walk_melee": ("attack_swing_swipe", "attack_swing_overhead", "attack_multiswing_a", "attack_multiswing_b"),
    "zm_run_melee": ("attack_running", "attack_sprinting", "attack_swing_swipe", "attack_multiswing_a"),
    "zm_taunt": ("enrage_start_scream",),
    "zm_rise": ("emerge_from_water",),
    "zm_death": ("death_coast", "death_a"),
}

#: The boss's set pieces, as states of their own: name -> keywords.
EXTRA_STATES: dict[str, tuple[str, ...]] = {
    "zm_boss_enrage": ("enrage_start_slamground", "enrage_start_scream", "enrage_start_a", "enrage_start_coast"),
    "zm_boss_groundhit": ("run_hitground",),
    "zm_boss_submerge": ("return_to_water",),
    "zm_boss_emerge": ("emerge_from_water",),
    "zm_boss_stumble": ("stumble",),
    "zm_boss_nuke_react": ("nuke_react",),
    "zm_boss_flinger": ("flinger_flail",),
    "zm_boss_death_explode": ("death_explode",),
    "zm_boss_death_tesla": ("tesla_death",),
    # Black Ops' director_transition: calming he slows from his sprint (sprint_2_walk, whose swap_fx note
    # turns his zombified body back), angering he breaks into it (walk_2_sprint).
    "zm_boss_sprint_to_walk": ("sprint_2_walk",),
    "zm_boss_walk_to_sprint": ("walk_2_sprint",),
}

_STATE = re.compile(r"^(?P<name>\w+)\s*:(?P<flags>[^\n{]*)\n\{(?P<body>.*?)\n\}", re.S | re.M)


@dataclass
class BossTree:
    name: str
    asd: str
    atr: str
    animations: list[str] = field(default_factory=list)
    states: dict[str, list[str]] = field(default_factory=dict)


def _pick(animations: list[str], prefix: str, keywords: Iterable[str]) -> list[str]:
    chosen: list[str] = []
    for keyword in keywords:
        for anim in animations:
            tail = anim[len(prefix):] if anim.startswith(prefix) else anim
            if tail.startswith(keyword) and anim not in chosen:
                chosen.append(anim)
                break
    return chosen


def build_boss_tree(stock_asd: str, stock_atr: str, animations: Iterable[str], name: str,
                    prefix: str = "ai_zombie_boss_",
                    overrides: Mapping[str, Mapping[str, str]] | None = None) -> BossTree:
    """
    The stock state machine and tree, re-pointed at the boss's animations.

    `overrides` re-points single aliases of aliased states -- the boss's own traversals
    (`codport.bo2.traversals`): state -> alias -> animation.
    """
    animations = sorted(set(animations))
    overrides = overrides or {}
    tree = BossTree(name=name, asd="", atr="")

    def repoint(match: re.Match[str]) -> str:
        state = match.group("name")
        if state in overrides:
            lines = match.group("body").split("\n")
            own: list[str] = []
            for i, line in enumerate(lines):
                parts = line.split()
                if len(parts) == 2 and parts[0] in overrides[state]:
                    lines[i] = f"\t{parts[0]}\t{overrides[state][parts[0]]}"
                    own.append(overrides[state][parts[0]])
            if own:
                tree.states[state] = own
            return f"{state} :{match.group('flags')}\n{{" + "\n".join(lines) + "\n}"
        keywords = STATE_KEYWORDS.get(state)
        if not keywords:
            return match.group(0)
        own = _pick(animations, prefix, keywords)
        if not own:
            return match.group(0)
        lines = match.group("body").split("\n")
        entries = [i for i, line in enumerate(lines) if line.strip()]
        for n, i in enumerate(entries):
            parts = lines[i].split()
            parts[-1] = own[n % len(own)]
            lines[i] = "\t" + " ".join(parts)
        # More of his own than the stock state has entries: each extra one gets an entry like the last, for the
        # state machine's random pick. Stock's zm_idle has one, and his second idle -- the lamp slapped into his
        # hand -- never played (v178: "georges animation where he ... smacks his light on his hand ... never plays").
        if entries and len(own) > len(entries):
            template = lines[entries[-1]].split()
            for anim in own[len(entries):]:
                parts = list(template)
                parts[-1] = anim
                if len(parts) == 2:
                    parts[0] = f"{parts[0]}_{len(lines)}"
                lines.insert(entries[-1] + 1 + (own.index(anim) - len(entries)), "\t" + " ".join(parts))
        tree.states[state] = own
        return f"{state} :{match.group('flags')}\n{{" + "\n".join(lines) + "\n}"

    asd = _STATE.sub(repoint, stock_asd.replace("\r\n", "\n"))
    extra: list[str] = []
    for state, keywords in EXTRA_STATES.items():
        own = _pick(animations, prefix, keywords)
        if own:
            tree.states[state] = own
            extra.append(f"{state} : restart notify boss_anim\n{{\n" + "\n".join(f"\t{a}" for a in own) + "\n}\n")
    tree.asd = asd.rstrip("\n") + "\n\n" + "\n".join(extra)

    used = sorted({a for anims in tree.states.values() for a in anims})
    atr = stock_atr.replace("\r\n", "\n")
    if atr.rfind("}") < 0:
        raise ValueError("the stock animtree has no body")
    # Only what the base tree does not list already: the map's tree carries his set pieces as AI
    # states (codport.bo2.ai_states), and an animation listed twice fails the script link --
    # `Server script compile error: duplicate animation 'ai_zombie_boss_emerge_from_water'`
    # (zombie_coast v57, 2026-09-25).
    from codport.bo2.traversals import add_to_tree

    tree.atr = add_to_tree(atr, used)
    tree.animations = used
    return tree


def source_boss_animations(xanim_dir: Path, prefix: str = "ai_zombie_boss_") -> list[str]:
    """The boss animations the source dump carries (`.cpxa`, written by codport's Unlinker fork)."""
    folder = Path(xanim_dir)
    return sorted(p.stem for p in folder.glob(f"{prefix}*.cpxa")) if folder.is_dir() else []
