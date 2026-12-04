"""
Black Ops' volume group levels onto Black Ops II's.

An alias's loudness is its own volume times its volume group's level, and each group times its
parent's, up to the master (sound driver globals, code_post_gfx). The dumper gives every Black Ops
group a Black Ops II group by meaning, but the levels behind them differ: Black Ops' `event` sits at
0.447 of full, `foley` 0.501, `projectile` 0.562, where every Black Ops II zombies sound-effect group is
0.316; voice is 0.562 in both. Black Ops' zombies ran on its single-player executable (its groups' SP
levels); Black Ops II's runs on the multiplayer one (MP levels). The difference goes into the alias's
own volume, in dB, within Black Ops II's 0-100 dBSPL range (100 is unity).

Both tables are the games' own, dumped from code_post_gfx (2026-10-01).
"""

from __future__ import annotations

import math

#: Black Ops' groups: name -> effective level (SP attenuation times its parents').
T5_LEVELS: dict[str, float] = {
    "reference": 1.000000,
    "master": 0.630945,
    "voice": 0.562329,
    "voice_player": 0.501175,
    "voice_announcer": 0.354806,
    "music": 0.501175,
    "event": 0.446673,
    "wpn_plr": 0.501175,
    "wpn_npc": 0.501175,
    "reload": 0.446673,
    "shells": 0.354806,
    "projectile": 0.562329,
    "explosion": 0.501175,
    "destructable": 0.281829,
    "ambience": 0.354806,
    "vehicle": 0.446673,
    "foley": 0.501175,
    "physics": 0.446673,
    "ui": 0.199513,
    "effects": 0.199513,
    "underwater": 0.112191,
    "wpn_heavy_plr": 0.398095,
    "wpn_aslt_plr": 0.398095,
    "wpn_rfl_plr": 0.398095,
    "wpn_smg_plr": 0.398095,
    "wpn_pis_plr": 0.398095,
    "wpn_launcher_plr": 0.398095,
    "wpn_launcher_npc": 0.398095,
    "wpn_pis_npc": 0.354803,
    "wpn_smg_npc": 0.354803,
    "wpn_rfl_npc": 0.446671,
    "wpn_aslt_npc": 0.354803,
    "wpn_heavy_npc": 0.354803,
    "wpn_dist": 0.354803,
    "wpn_decay": 0.199514,
    "flashbacks": 0.354806,
}

#: Black Ops II's groups: name -> effective level (MP).
T6_LEVELS: dict[str, float] = {
    "grp_reference": 1.000000,
    "grp_master": 0.562341,
    "grp_wpn_lfe": 0.794324,
    "grp_lfe": 0.891249,
    "grp_hdrfx": 0.316227,
    "grp_music": 0.316227,
    "grp_voice": 0.562341,
    "grp_set_piece": 0.316227,
    "grp_igc": 0.316227,
    "grp_mp_game": 0.316227,
    "grp_explosion": 0.316227,
    "grp_player_impacts": 0.316227,
    "grp_scripted_moment": 0.316227,
    "grp_menu": 0.316227,
    "grp_whizby": 0.316227,
    "grp_weapon": 0.316227,
    "grp_vehicle": 0.316227,
    "grp_impacts": 0.316227,
    "grp_foley": 0.316227,
    "grp_destructible": 0.316227,
    "grp_physics": 0.316227,
    "grp_ambience": 0.316227,
    "grp_alerts": 0.316227,
    "grp_air": 0.316227,
    "grp_bink": 0.562341,
    "grp_announcer": 0.562341,
}

VOLUME_COLUMNS = ("VolMin", "VolMax")


#: The player's guns are the reference: the Black Ops II guns a map carries keep Black Ops II's own
#: levels, so the map's sounds are placed around them as Black Ops placed them around its guns. Moved
#: absolutely, every effect came up 3-5 dB and drowned the guns (v155: "gun sounds etc are so quiet over
#: the worlds audio"). Black Ops' player guns (wpn_*_plr, 0.398 under wpn_plr) sit 2 dB over Black Ops II's.
ANCHOR = ("wpn_aslt_plr", "grp_weapon")


def _absolute_db(t5_group: str, t6_group: str) -> float | None:
    a, b = T5_LEVELS.get(t5_group), T6_LEVELS.get(t6_group)
    if not a or not b:
        return None
    return 20.0 * math.log10(a / b)


def level_gain_db(t5_group: str, t6_group: str) -> float | None:
    """The dB an alias moves from Black Ops' `t5_group` to Black Ops II's `t6_group`, relative to the guns."""
    gain = _absolute_db(t5_group, t6_group)
    if gain is None:
        return None
    return gain - (_absolute_db(*ANCHOR) or 0.0)


def apply_t5_level(row: dict[str, str], t5: dict[str, object] | None) -> tuple[dict[str, str], bool]:
    """
    `row` with its volumes moved by its group's level difference; the flag says a volume met the
    100 dBSPL ceiling (Black Ops II cannot play an alias above unity) and fell short.
    """
    if not t5 or not t5.get("group"):
        return row, False
    gain = level_gain_db(str(t5["group"]), (row.get("VolumeGroup") or "").strip())
    if gain is None or abs(gain) < 0.01:
        return row, False
    out = dict(row)
    clipped = False
    for column in VOLUME_COLUMNS:
        try:
            value = float(out[column])
        except (KeyError, ValueError):
            continue
        moved = value + gain
        if moved > 100.0:
            moved, clipped = 100.0, True
        out[column] = f"{max(moved, 0.0):.4f}"
    return out, clipped
