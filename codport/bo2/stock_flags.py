"""
The flags Black Ops II's own zombies scripts initialise by name.

`common_scripts\\utility::flag_wait` loops on `level waittill( flagname )` until the flag is set, so a
script waiting on a flag nobody initialises -- or sets -- waits for good, and silently: nothing errors
in a retail build. Black Ops' `_zombiemode` initialised flags Black Ops II's `_zm` does not have
(`all_players_connected`, `all_players_spawned`); zombie_coast v71's water freeze, distance tracking,
eggs, flinger and part of its effects waited on them (codport.gsc.signatures.LIFECYCLE_FLAGS).

Read from the 147 t6 zombies scripts of common_zm and patch_zm (decompiled 2026-09-26): every literal
`flag_init( "..." )`. Zone and door flags are initialised at run time from entity keys, so a check
also takes the map's own entity values as initialised.
"""

from __future__ import annotations

import re
from typing import Iterable

STOCK_ZM_FLAGS: frozenset[str] = frozenset({
    "begin_spawning", "chest_has_been_used", "crawler_round", "createfx_saving", "dog_clips", "dog_round",
    "door_can_close", "end_round_wait", "initial_blackscreen_passed", "initial_players_connected",
    "instant_revive", "moving_chest_enabled", "moving_chest_now", "pack_machine_in_use", "power_on",
    "pregame", "scriptgen_done", "solo_game", "solo_revive", "spawn_point_override", "spawn_zombies",
    "start_encounters_match_logic", "start_zombie_round_logic", "wait_and_revive", "zombie_drop_powerups",
    "zones_initialized",
})


_FLAG_SET = re.compile(r'\bflag_set\s*\(\s*"(\w+)"', re.I)
_FLAG_INIT = re.compile(r'\bflag_init\s*\(\s*"(\w+)"', re.I)


def uninitialised_set_flags(texts: Iterable[str]) -> list[str]:
    """
    Flags the scripts set that nothing initialises: neither Black Ops II's own scripts nor these.

    The source game's framework created them -- World at War's `_zombiemode` initialises
    `electricity_on`, which Der Riese's `dlc3_code` sets and its traps and teleporters wait on; Black
    Ops II's `_zm` names its power flag `power_on` (Five Nights, 2026-10-04). Waiting on an
    uninitialised flag never returns, so these are initialised before the map starts.
    """
    texts = list(texts)
    inited = {n.lower() for t in texts for n in _FLAG_INIT.findall(t)} | STOCK_ZM_FLAGS
    found: dict[str, str] = {}
    for text in texts:
        for name in _FLAG_SET.findall(text):
            if name.lower() not in inited:
                found.setdefault(name.lower(), name)
    return sorted(found.values())


def add_flag_inits(main_source: str, flags: Iterable[str]) -> tuple[str, int]:
    """Initialise `flags` as the first statements of the map's `main()`. Returns (text, count)."""
    flags = list(flags)
    match = re.search(r"^main\s*\(\s*\)\s*(?://[^\n]*\s*)*\{[^\n]*\n", main_source, re.M)
    if match is None or not flags:
        return main_source, 0
    lines = "".join(
        f'\tcommon_scripts\\utility::flag_init( "{f}" ); // codport: the source game\'s framework initialised it\n' for f in flags
    )
    return main_source[: match.end()] + lines + main_source[match.end():], len(flags)
