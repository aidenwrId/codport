"""
The players' voice lines of a Black Ops zombies map, spoken through Black Ops II's dialogue system.

Black Ops II's `_zm_audio::create_and_play_dialog( category, type )` speaks only for a registered
speaker -- `self.zmbvoxid`, set by `level.vox zmbvoxinitspeaker( "player", "vox_plr_", self )`,
which every stock map's character setup calls -- and only a (category, type) the speaker's table
names (`level.vox zmbvoxadd( "player", category, type, alias_suffix )`). The line played is
`vox_plr_<characterindex>_<alias_suffix>`. The port's character setup called neither, so no player
ever spoke (zombie_coast v86: "not the voice lines").

Black Ops kept its table in the common `_zombiemode_audio` script, which is not in a map's
fastfile. The map's own calls are what it needs: each (category, type) its scripts ask for is
matched to an alias suffix its sound bank carries (`vox_plr_0_<suffix>`), by Black Ops' naming
patterns. Black Ops II's own table already covers the shared lines (kills, perks, powerups, revives)
under the same suffixes.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Iterable

DIALOG_CALL = re.compile(r'create_and_play_dialog\(\s*"(\w+)"\s*,\s*"(\w+)"', re.I)
PLAYER_ALIAS = re.compile(r"^vox_plr_0_([a-z0-9_]+?)(?:_\d+)?$", re.I)


def dialog_calls(texts: Iterable[str]) -> set[tuple[str, str]]:
    """Every (category, type) the scripts ask a speaker for."""
    found: set[tuple[str, str]] = set()
    for text in texts:
        found.update((c.lower(), t.lower()) for c, t in DIALOG_CALL.findall(text))
    return found


def alias_suffixes(tables: Iterable[Path]) -> set[str]:
    """The suffixes of the first player's lines (`vox_plr_0_<suffix>`) the alias tables carry."""
    suffixes: set[str] = set()
    for table in tables:
        try:
            rows = csv.reader(Path(table).read_text(encoding="utf-8", errors="replace").splitlines())
        except OSError:
            continue
        for row in rows:
            if row:
                m = PLAYER_ALIAS.match(row[0].strip())
                if m:
                    suffixes.add(m.group(1).lower())
    return suffixes


def suffix_for(category: str, kind: str, suffixes: set[str]) -> str | None:
    """The alias suffix Black Ops' naming gives (category, type), when the bank has it."""
    last = kind.split("_")[-1]
    candidates = [
        kind,
        f"{category}_{kind}",
        kind.replace("_", ""),                                  # no_money -> nomoney
        f"damage_{kind[len('water_'):]}" if kind.startswith("water_") else "",   # water_frozen -> damage_frozen
        f"wpck_{kind}" if category == "weapon_pickup" else "",  # weapon_pickup sickle -> wpck_sickle
        f"{category.rstrip('s')}_{last}",                       # eggs coast_response -> egg_response
    ]
    return next((c for c in candidates if c and c in suffixes), None)


def player_vox_table(texts: Iterable[str], tables: Iterable[Path]) -> list[tuple[str, str, str]]:
    """(category, type, alias suffix) for every call the bank can answer."""
    suffixes = alias_suffixes(tables)
    rows = []
    for category, kind in sorted(dialog_calls(texts)):
        suffix = suffix_for(category, kind, suffixes)
        if suffix:
            rows.append((category, kind, suffix))
    return rows


def vox_function(rows: Iterable[tuple[str, str, str]]) -> str:
    """`codport_register_player_vox()`: the map's own lines added to the player speaker's table, once."""
    lines = [
        "codport_register_player_vox()",
        "{",
        "\tif ( isdefined( level.codport_player_vox ) || !isdefined( level.vox ) )",
        "\t\treturn;",
        "\tlevel.codport_player_vox = 1;",
    ]
    lines += [f'\tlevel.vox maps\\mp\\zombies\\_zm_audio::zmbvoxadd( "player", "{c}", "{t}", "{s}" );'
              for c, t, s in rows]
    lines.append("}")
    return "\n".join(lines) + "\n"
