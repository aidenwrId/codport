"""
Which of a zombies map's scripts a multiplayer port keeps.

A Black Ops zombies map's scripts are zombies game logic from the first line: `zombie_coast.gsc` sets up
`_zombiemode` (zones, perks, weapon tables, George, the box) and never calls `maps\\mp\\_load::main()`,
which sets a level up for every multiplayer game mode. Translated for multiplayer they named `_zm`
scripts no multiplayer game loads and failed to compile (`zombie_coast_amb.gsc`, the user's MP build of
Coast). A multiplayer port of a zombies map is the world, its effects and its spawns, so only the effects
scripts travel; the map's own entry and ambience scripts are the standard multiplayer ones
(`codport.bo2.native_world._mp_main_script`), written where these were not.
"""

from __future__ import annotations

from pathlib import PurePosixPath

#: Script folders that only place effects and lighting, and stay mode-neutral.
KEPT_FOLDERS = ("createfx", "createart")


def is_zombies_source(source_map_type: str, source_map: str = "") -> bool:
    t = (source_map_type or "").lower()
    return "zombie" in t or t == "zm" or (source_map or "").lower().startswith("zombie_")


def multiplayer_skip_reason(output_name: str, map_name: str, source_map_type: str, gamemode: str) -> str:
    """Why a zombies map's script is left out of a multiplayer port, or "" to keep it."""
    if gamemode != "mp" or not is_zombies_source(source_map_type, map_name):
        return ""
    path = PurePosixPath(output_name.lower())
    if any(part in KEPT_FOLDERS for part in path.parts[:-1]):
        return ""
    if path.stem == f"{map_name.lower()}_fx" and path.suffix in (".gsc", ".csc"):
        return ""
    return ("zombies game logic; a multiplayer port of a zombies map runs the standard multiplayer "
            "entry and keeps only the effects scripts (codport.gsc.mode_scripts)")
