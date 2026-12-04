"""
Infinity Ward-lineage source plugins: CoD4 (IW3), MW2 (IW4) and MW3 (IW5).

These share an engine ancestor with the Treyarch titles but diverged at
Call of Duty 4, so a port to Black Ops II is a genuine cross-family conversion
rather than a generational upgrade. The differences that matter for a map port:

  * The script library is organised under `maps\\_*` and `common_scripts\\*`
    with a different function set. Gameplay logic usually has to be rewritten;
    what ports cleanly is the map's own structural script (spawn setup, door
    wiring, FX placement).

  * Multiplayer maps carry IW-specific gametype entities (`mp_dom_flag`,
    `mp_ctf_spawn_*`) that have Black Ops II equivalents with different names.

  * Material and model formats are close enough that OpenAssetTools normalises
    them into the same dump layout, so the asset side of the port is as strong
    as it is for Treyarch sources.

As in the Treyarch plugins, only well-established renames are asserted here.
Everything else is verified against the user's own Black Ops II install.
"""

from __future__ import annotations

from codport.plugins.base import EngineQuirks, PluginCapabilities
from codport.plugins.oat import OatSourcePlugin

#: Shared-library renames from the Infinity Ward tree to Black Ops II.
IW_INCLUDE_MAP: dict[str, str] = {
    r"maps\_utility": r"maps\mp\_utility",
    r"maps\_createfx": r"maps\mp\_createfx",
    r"maps\_load": r"maps\mp\_load",
    r"maps\_fx": r"maps\mp\_fx",
    r"maps\_lights": r"maps\mp\_lights",
    r"maps\mp\_utility": r"maps\mp\_utility",
    r"maps\mp\gametypes\_hud_util": r"maps\mp\gametypes\_hud_util",
    r"common_scripts\utility": r"common_scripts\utility",
    r"common_scripts\_createfx": r"common_scripts\_createfx",
}

#: Multiplayer gametype entities. Black Ops II uses the same base classnames
#: for the common modes, which is why this map is small -- the objective
#: entities were kept compatible across both families.
IW_ENTITY_MAP: dict[str, str] = {
    "mp_dm_spawn": "mp_dm_spawn",
    "mp_tdm_spawn": "mp_tdm_spawn",
    "mp_sab_spawn_allies": "mp_sab_spawn_allies",
    "mp_sab_spawn_axis": "mp_sab_spawn_axis",
    "mp_dom_spawn": "mp_dom_spawn",
    "mp_ctf_spawn_allies": "mp_ctf_spawn_allies",
    "mp_ctf_spawn_axis": "mp_ctf_spawn_axis",
    "mp_global_intermission": "mp_global_intermission",
}


class _IwPlugin(OatSourcePlugin):
    """Shared behaviour for the Infinity Ward titles."""

    def capabilities(self) -> PluginCapabilities:
        caps = super().capabilities()
        caps.scripts = "partial"
        caps.notes.insert(
            0,
            "This is a cross-family port. Asset conversion (models, materials, "
            "textures, entities) is as strong as for a Treyarch source, but "
            "gameplay scripting diverged at Call of Duty 4: expect the map's "
            "structural script to translate and its gameplay logic to need "
            "hand work. Unmapped calls are flagged, never silently emitted.",
        )
        return caps

    def quirks(self) -> EngineQuirks:
        return EngineQuirks(
            notes=[
                "Infinity Ward titles share Call of Duty's world units, Z-up "
                "axes and pitch/yaw/roll angle order with Black Ops II; no "
                "geometric correction is applied."
            ]
        )

    def script_include_map(self) -> dict[str, str]:
        return dict(IW_INCLUDE_MAP)

    def entity_classname_map(self) -> dict[str, str]:
        return dict(IW_ENTITY_MAP)


class Iw3Plugin(_IwPlugin):
    """Call of Duty 4: Modern Warfare."""

    engine = "iw3"
    label = "Call of Duty 4: Modern Warfare"
    priority = 10


class Iw4Plugin(_IwPlugin):
    """Call of Duty: Modern Warfare 2."""

    engine = "iw4"
    label = "Call of Duty: Modern Warfare 2"
    priority = 12


class Iw5Plugin(_IwPlugin):
    """
    Call of Duty: Modern Warfare 3.

    Fastfile reading is verified on this machine (magic IWff0100, version 1).
    """

    engine = "iw5"
    label = "Call of Duty: Modern Warfare 3"
    priority = 14
