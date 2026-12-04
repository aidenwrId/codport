"""
The models Black Ops II's powerup script draws each powerup with.

`_zm_powerups::init_powerups()` registers every powerup with `add_zombie_powerup( name, model, ... )`,
which precaches the model and skips the powerup when the map did not `include_powerup` it. Black
Ops II ships those models in each map's own zone, not in `common_zm` or `patch_zm`, so a port has to
carry them. zombie_coast v68 included nine powerups and shipped none of their models: nothing in
the map names them, only Black Ops II's own script does, so they never entered the dependency
graph. Black Ops keeps its models under the same names (`common_zombie`), and the map's dump
already holds them.

Read from t6 `maps/mp/zombies/_zm_powerups.gsc` (patch_zm, decompiled 2026-09-26), lines 95-111.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

POWERUP_MODELS: dict[str, str] = {
    "nuke": "zombie_bomb",
    "insta_kill": "zombie_skull",
    "full_ammo": "zombie_ammocan",
    "double_points": "zombie_x2_icon",
    "carpenter": "zombie_carpenter",
    "fire_sale": "zombie_firesale",
    "bonfire_sale": "zombie_pickup_bonfire",
    "minigun": "zombie_pickup_minigun",
    "free_perk": "zombie_pickup_perk_bottle",
    "tesla": "zombie_pickup_minigun",
    "random_weapon": "zombie_pickup_minigun",
    "bonus_points_player": "zombie_z_money_icon",
    "bonus_points_team": "zombie_z_money_icon",
    "lose_points_team": "zombie_z_money_icon",
    "lose_perk": "zombie_pickup_perk_bottle",
    "empty_clip": "zombie_ammocan",
    "insta_kill_ug": "zombie_skull",
}

#: The HUD icon Black Ops II draws while a timed powerup runs (`_zm_powerups::init`, lines 27-31:
#: `precacheshader`). `common_zm` has only the insta-kill icon with its image; zombie_coast v71's
#: Death Machine drew a checkerboard. Black Ops has all five under the same names.
POWERUP_HUD_MATERIALS: dict[str, str] = {
    "double_points": "specialty_doublepoints_zombies",
    "insta_kill": "specialty_instakill_zombies",
    "fire_sale": "specialty_firesale_zombies",
    "bonfire_sale": "zom_icon_bonfire",
    "minigun": "zom_icon_minigun",
}

_INCLUDE = re.compile(r'\binclude_powerup\s*\(\s*"(\w+)"', re.I)


def included_powerups(scripts: Iterable[Path]) -> list[str]:
    """Every powerup the scripts include, in order, comments skipped."""
    names: dict[str, None] = {}
    for script in scripts:
        try:
            text = Path(script).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = re.sub(r"/\*.*?\*/", "", re.sub(r"//[^\n]*", "", text), flags=re.S)
        for name in _INCLUDE.findall(text):
            names.setdefault(name.lower(), None)
    return list(names)


def powerup_models(powerups: Iterable[str]) -> list[str]:
    """The models those powerups are drawn with, without duplicates."""
    return list(dict.fromkeys(POWERUP_MODELS[p] for p in powerups if p in POWERUP_MODELS))


def powerup_hud_materials(powerups: Iterable[str]) -> list[str]:
    """The HUD icons those powerups show while they run, without duplicates."""
    return list(dict.fromkeys(POWERUP_HUD_MATERIALS[p] for p in powerups if p in POWERUP_HUD_MATERIALS))
