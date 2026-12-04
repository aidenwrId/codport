"""
A ported character's grunts -- hurt and knife swing -- borrowed from a Black Ops II character's.

Black Ops II plays a player's exerts from `level.exert_sounds[<exert id>][<type>]`: the server's `hitmed` and
`hitlrg` when hurt (_zm_audio::playerexert), the client's `meleeswipesoundplayer` on a knife swing and
`falldamage` (clientscripts _zm_audio), the id set per player by `setexertvoice` and sent to the client as the
`charindex` field. A port sets none, so every character fell back to id 0, whose hurt sounds are "null".

Call of the Dead's bank has no hurt or knife lines for its characters (only player 3's cough), so the user chose
Black Ops II voices to stand in: Sarah Michelle Gellar (Coast's player 0) takes Misty's from Buried (its player 2,
`vox_plr_2_exert_*`, streamed in zmb_buried.english).
"""

from __future__ import annotations

#: map -> {source character index: (Black Ops II zone, its player index)}
CHARACTER_EXERTS: dict[str, dict[int, tuple[str, int]]] = {
    "zombie_coast": {0: ("zm_buried", 2)},
}

#: Black Ops II exert type -> (alias stem after `vox_plr_<n>_exert_`, variant count) on Buried's bank.
SERVER_EXERTS = {"hitmed": ("pain_medium", 4), "hitlrg": ("pain_high", 4), "burp": ("burp", 7)}
CLIENT_EXERTS = {"meleeswipesoundplayer": ("knife_swipe", 6), "falldamage": ("pain_low", 8),
                 "dtplandsoundplayer": ("pain_low", 8)}


def donors(map_name: str) -> dict[str, set[int]]:
    """zone -> the player indices whose exert aliases the port needs from it."""
    out: dict[str, set[int]] = {}
    for zone, player in CHARACTER_EXERTS.get(map_name, {}).values():
        out.setdefault(zone, set()).add(player)
    return out


def alias_filter(players: set[int]):
    """keep(name) for donor_sounds.merge_donor_aliases: only those players' exert aliases."""
    prefixes = tuple(f"vox_plr_{p}_exert_" for p in sorted(players))
    return lambda name: name.startswith(prefixes)


def _table(prefix: str, entries: dict[str, tuple[str, int]], exert_id: int, player: int) -> list[str]:
    lines = []
    for exert, (stem, count) in entries.items():
        lines.append(f'\t{prefix}level.exert_sounds[{exert_id}]["{exert}"] = [];')
        for i in range(count):
            lines.append(f'\t{prefix}level.exert_sounds[{exert_id}]["{exert}"][{i}] = "vox_plr_{player}_exert_{stem}_{i}";')
    return lines


def server_script(map_name: str) -> str:
    """The server functions: the exert table, and each character given its voice."""
    mapping = CHARACTER_EXERTS.get(map_name, {})
    body = ["codport_character_exerts()", "{", "\tif ( !isdefined( level.codport_exerts_ready ) )", "\t{",
            "\t\tlevel.codport_exerts_ready = 1;", "\t\tif ( !isdefined( level.exert_sounds ) )",
            "\t\t\tlevel.exert_sounds = [];"]
    for index, (_zone, player) in sorted(mapping.items()):
        body += _table("\t", SERVER_EXERTS, index + 1, player)
    body += ["\t}",
             "\t// Called from the map's model override, just before the adapter sets characterindex.",
             "\twaittillframeend;",
             "\tif ( !isdefined( self ) )",
             "\t\treturn;"]
    for index in sorted(mapping):
        body += [f"\tif ( isdefined( self.characterindex ) && self.characterindex == {index} )",
                 f"\t\tself maps\\mp\\zombies\\_zm_audio::setexertvoice( {index + 1} );"]
    body += ["}", "",
             "// The hot-patch's way in (tools/dev/hotpatch.py runs codport_on_spawn_* on each spawn); a build calls",
             "// codport_character_exerts from the map's model override.",
             "codport_on_spawn_character_exerts()", "{", "\tself codport_character_exerts();", "}",
             "",
             "// The same for the footstep flag the adapter sets in a build (codport_give_player_character).",
             "codport_on_spawn_footsteps()", "{", "\tself useplayerfootsteptable();", "}", ""]
    return "\n" + "\n".join(body)


def client_script(map_name: str) -> str:
    """The client's table, filled by _zm_audio's setupcustomcharacterexerts hook."""
    mapping = CHARACTER_EXERTS.get(map_name, {})
    body = ["codport_client_character_exerts()", "{"]
    for index, (_zone, player) in sorted(mapping.items()):
        body += _table("", CLIENT_EXERTS, index + 1, player)
    body += ["}", ""]
    return "\n" + "\n".join(body)
