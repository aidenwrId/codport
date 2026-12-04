"""
Treyarch-lineage source plugins: World at War (T4) and Black Ops (T5).

These are the closest relatives of the Black Ops II backend. T4 -> T5 -> T6 is
one continuous codebase, so script builtins, entity classnames and material
conventions mostly survive a port intact. What does *not* survive is namespace
organisation: Treyarch reorganised the script tree twice.

The include maps below are the reorganisations that are well established and
checkable. Everything else is deliberately left to verification against the
user's own BO2 install rather than asserted here -- `Bo2Database` learns which
includes and functions BO2 actually ships, and the translator flags anything
that is not in that set. A hardcoded guess that is wrong is worse than an
honest "this call could not be verified".
"""

from __future__ import annotations

from codport.gsc.bootstrap import TREYARCH_BOOTSTRAPS
from codport.gsc.script_paths import TREYARCH_SCRIPT_PATH_RULES
from codport.plugins.base import EngineQuirks, PluginCapabilities
from codport.plugins.oat import OatSourcePlugin

#: Script-tree reorganisation from the Black Ops era to Black Ops II.
#:
#: BO2 moved the shared libraries under `maps\mp\`, and rebuilt zombie mode
#: under `maps\mp\zombies\` with a `_zm` prefix replacing `_zombiemode`.
#: These are the renames the BO2 modding community relies on and that can be
#: confirmed against the game's own rawfiles.
TREYARCH_INCLUDE_MAP: dict[str, str] = {
    r"maps\_utility": r"maps\mp\_utility",
    r"maps\_createfx": r"maps\mp\_createfx",
    r"maps\_load": r"maps\mp\_load",
    r"maps\_music": r"maps\mp\_music",
    r"maps\_audio": r"maps\mp\_audio",
    r"maps\_fx": r"maps\mp\_fx",
    r"maps\_lights": r"maps\mp\_lights",
    r"maps\_hud_util": r"maps\mp\_hud_util",
    r"maps\_zombiemode": r"maps\mp\zombies\_zm",
    r"maps\_zombiemode_utility": r"maps\mp\zombies\_zm_utility",
    r"maps\_zombiemode_spawner": r"maps\mp\zombies\_zm_spawner",
    r"maps\_zombiemode_weapons": r"maps\mp\zombies\_zm_weapons",
    r"maps\_zombiemode_powerups": r"maps\mp\zombies\_zm_powerups",
    r"maps\_zombiemode_blockers": r"maps\mp\zombies\_zm_blockers",
    r"maps\_zombiemode_perks": r"maps\mp\zombies\_zm_perks",
    r"maps\_zombiemode_magicbox": r"maps\mp\zombies\_zm_magicbox",
    r"maps\_zombiemode_audio": r"maps\mp\zombies\_zm_audio",
    r"maps\_zombiemode_timer": r"maps\mp\zombies\_zm_timer",
    r"maps\_zombiemode_traps": r"maps\mp\zombies\_zm_traps",
    r"maps\_zombiemode_net": r"maps\mp\zombies\_zm_net",
    r"maps\_zombiemode_score": r"maps\mp\zombies\_zm_score",
    # The zone manager is not optional. Black Ops maps start it with
    # `maps\_zombiemode_zone_manager::manage_zones( init_zones )`; stock zm_nuked
    # makes the identical call as `maps\mp\zombies\_zm_zonemgr::manage_zones`.
    # Without this rename the call resolved against nothing and was removed, and
    # zombie_coast ran its first round with zones 0 and spawners 0 (measured
    # in game, 2026-09-17). Each destination below was confirmed present in the
    # Black Ops II script index before it was added.
    r"maps\_zombiemode_zone_manager": r"maps\mp\zombies\_zm_zonemgr",
    r"maps\_zombiemode_ai_dogs": r"maps\mp\zombies\_zm_ai_dogs",
    r"maps\_zombiemode_equipment": r"maps\mp\zombies\_zm_equipment",
    r"maps\_zombiemode_sidequests": r"maps\mp\zombies\_zm_sidequests",
    r"maps\_zombiemode_devgui": r"maps\mp\zombies\_zm_devgui",
    r"maps\_zombiemode_ffotd": r"maps\mp\zombies\_zm_ffotd",
    r"maps\_zombiemode_laststand": r"maps\mp\zombies\_zm_laststand",
    r"maps\_laststand": r"maps\mp\zombies\_zm_laststand",
    r"common_scripts\utility": r"common_scripts\utility",
    r"common_scripts\_createfx": r"common_scripts\_createfx",
}

#: Entity classnames that were renamed. Deliberately short: most Treyarch
#: classnames are identical across the three titles, and the database verifies
#: the rest against the user's install.
TREYARCH_ENTITY_MAP: dict[str, str] = {
    # Black Ops shipped World at War's zombie actors under their old names.
    "actor_zombie_ger_zombie": "actor_zombie",
    "actor_zombie_dog": "actor_zombie_dog",
}


class T4Plugin(OatSourcePlugin):
    """
    Call of Duty: World at War.

    Marked experimental: unlike T5 and T6, WaW fastfile support has not been
    verified on this machine. Extraction is attempted and reports honestly if
    OpenAssetTools cannot read the file, rather than claiming support it may
    not have.
    """

    engine = "t4"
    label = "Call of Duty: World at War"
    priority = 10

    def capabilities(self) -> PluginCapabilities:
        caps = super().capabilities()
        caps.notes.insert(
            0,
            "World at War fastfile support is EXPERIMENTAL and has not been "
            "verified. If extraction fails, extract the map with a World at War "
            "specific tool and point codport at the resulting folder.",
        )
        return caps

    def _source_unlinker(self, tc):
        """
        The World at War Unlinker (tools/oat-t4): upstream OpenAssetTools reads T4 zones, and its world package
        dumpers (ported from the T5 ones) write the same package a Black Ops map gives, so the rest of the port
        is Black Ops' path. The stock and T5 builds cannot open a T4 zone.
        """
        return tc.t4_unlinker if tc.t4_unlinker.available else None

    def _list_unlinker(self, tc):
        """Only the World at War build can list a T4 zone."""
        return tc.t4_unlinker

    def _satellite_zones(self, context):
        """
        World at War's shared zones, then its zombies maps. A custom zombies map's stock assets come mostly from
        Treyarch's own zombies levels -- Der Riese's zapper and cage lights, the subway lamps -- which live in
        nazi_zombie_*.ff, not in a common zone (Five Nights, 2026-10-04: 10 precached models).
        """
        game = context.toolchain.games.get(self.engine)
        if game is None:
            return []
        found = {}
        for directory in game.zone_dirs:
            for pattern in ("common*.ff", "patch*.ff", "code_post_gfx*.ff", "nazi_zombie_*.ff"):
                for path in sorted(directory.rglob(pattern)):
                    if "_load" not in path.stem and "localized" not in path.stem:
                        found.setdefault(path.name, path)
        # Der Riese (factory) first: it is the zombies level custom maps borrow from most.
        def order(path):
            name = path.stem.lower()
            return (0 if "factory" in name else 1 if name.startswith("nazi_zombie") else 2, -path.stat().st_size)
        return sorted(found.values(), key=order)[:10]

    def script_include_map(self) -> dict[str, str]:
        return dict(TREYARCH_INCLUDE_MAP)

    def script_path_rules(self) -> tuple[tuple[str, str], ...]:
        return TREYARCH_SCRIPT_PATH_RULES

    def script_bootstraps(self, gamemode: str) -> tuple:
        from codport.gsc.bootstrap import WAW_CLIENT_BOOTSTRAPS

        return TREYARCH_BOOTSTRAPS.get(gamemode, ()) + WAW_CLIENT_BOOTSTRAPS.get(gamemode, ())

    def entity_classname_map(self) -> dict[str, str]:
        return dict(TREYARCH_ENTITY_MAP)


class T5Plugin(OatSourcePlugin):
    """
    Call of Duty: Black Ops.

    The best-supported source for a BO2 port: one engine generation apart,
    same studio, same script dialect, and fastfile reading is verified.
    """

    engine = "t5"
    label = "Call of Duty: Black Ops"
    priority = 20

    def capabilities(self) -> PluginCapabilities:
        caps = super().capabilities()
        caps.notes.insert(
            0,
            "Black Ops is the closest supported source to Black Ops II: the same "
            "script dialect, the same entity classes and a compatible material "
            "system, so entity and script fidelity are unusually high.",
        )
        return caps

    def quirks(self) -> EngineQuirks:
        return EngineQuirks(
            notes=[
                "Black Ops shares Black Ops II's units, axes and angle order; "
                "no geometric correction is applied."
            ]
        )

    def script_include_map(self) -> dict[str, str]:
        return dict(TREYARCH_INCLUDE_MAP)

    def script_path_rules(self) -> tuple[tuple[str, str], ...]:
        return TREYARCH_SCRIPT_PATH_RULES

    def script_bootstraps(self, gamemode: str) -> tuple:
        return TREYARCH_BOOTSTRAPS.get(gamemode, ())

    def entity_classname_map(self) -> dict[str, str]:
        return dict(TREYARCH_ENTITY_MAP)


class T6Plugin(OatSourcePlugin):
    """
    Call of Duty: Black Ops II as a *source*.

    Same-engine work is a legitimate and common case: rebuilding a stock BO2
    map into a loadable mod, merging maps, or repairing an existing port.
    Because source and destination agree, conversion is close to lossless and
    the pipeline mostly does validation and repackaging.
    """

    engine = "t6"
    label = "Call of Duty: Black Ops II"
    priority = 30

    def capabilities(self) -> PluginCapabilities:
        caps = super().capabilities()
        caps.notes.insert(
            0,
            "Source and destination are the same engine, so materials, models "
            "and scripts pass through without translation. The pipeline "
            "validates, repacks and rebuilds rather than converting.",
        )
        return caps

    def script_include_map(self) -> dict[str, str]:
        return {}

    def entity_classname_map(self) -> dict[str, str]:
        return {}
