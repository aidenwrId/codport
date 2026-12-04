"""
Black Ops builtins Black Ops II has under another call shape.

The name is the same, so no rename table catches them, but the linker resolves an unqualified call by
kind and argument count (codport.bo2.exe_builtins): a Black Ops method that is a function here, or a
call below the builtin's minimum, is an `Unresolved external` and the map is dropped at load. A call
above the maximum links, and the extra arguments are ignored -- which loses whatever Black Ops did
with them.

Each rule is read off both executables: Black Ops' handler (t5sp.exe) for what the call did, Black
Ops II's builtin table (t6zm.exe) for what it takes now.

* `player IsSpectating()` -- a Black Ops client method (zombie_coast.csc, 8 calls;
  zombie_coast_player_zipline.csc, 1: v44 stopped at load on it). Black Ops II has the client
  function `isspectating( localclientnum [, flag] )`, 1 to 2 arguments (handler 0x479cf0: the local
  client's spectator state; the flag only narrows one case, and stock scripts pass 0 or 1). The
  caller is a local player, so `isspectating( player getlocalclientnumber() )`.
* `ent PlaySound( alias, notify )` -- Black Ops' server entity method reads a second argument as the
  notify sent when the sound ends (t5sp.exe 0x7f45d0: numparams >= 2 -> the notify string), and
  scripts wait on it (`ent waittill( "sounddone_skit" )`). Black Ops II's `playsound` takes one
  argument; `playsoundwithnotify( alias, notify )` (1 to 2) is the same call with the notify.
* `ent CalcWeaponOptions( camo )` -- Black Ops' server method takes the camo alone. Black Ops II's
  (t6zm.exe 0x820a90) reads exactly two arguments as a *multiplayer class and slot* and looks the camo
  up in the player's `customClass` stats, which a zombies game does not have: the nesting dolls
  crashed taking them from the box (zombie_coast v73, AV at 0x67bcaf under 0x794780), after v67 had
  padded `( camo )` to `( camo, 0 )`. Three to five arguments are camo, lens, reticle, ... as given
  (camo in 7 bits: the dolls' 16..19 fit), one is an error. So one or two become the four zombies'
  own `_zm_weapons` passes: `( camo, lens, 0, 0 )`.
* `bbPrint( "zombie_uses: playername %s ...", ... )` -- Black Ops' telemetry takes the table and the
  format as one string; Black Ops II's `bbprint( "zombie_uses", "playername %s ...", ... )` takes them
  apart. The sickle's arguments also read `level.team_pool[ player.team_num ].score`, which Black
  Ops II never sets: the purchase would stop on a script error after taking the points. The record
  only ever went to Treyarch's servers, so the call is removed.
* `RandomFloat( a, b )` -- both games' `randomfloat` read only the first argument (t5sp.exe client
  0x784130, server 0x7f88f0), so Black Ops returned 0..a and ignored b. Black Ops II would too, but
  says so on every load; a literal or plain variable is dropped, which changes nothing.
"""

from __future__ import annotations

from codport.gsc import ast

#: Arguments that can be dropped without changing what the script does: no call, no assignment.
_PURE = (ast.Literal, ast.Identifier, ast.Vector, ast.FieldAccess, ast.HashRef)


def _pure(node: ast.Node) -> bool:
    if isinstance(node, _PURE):
        return all(_pure(child) for child in node.children())
    return False


def adapt(call: ast.Call, instance: str) -> str:
    """
    Reshape one call for Black Ops II if a rule covers it. Returns what was done ("" when nothing),
    for the translation result.
    """
    if call.is_pointer or call.namespace or not call.name:
        return ""
    name = call.name.lower()

    if instance == "client" and name == "isspectating" and call.is_method and not call.args:
        player = call.target
        call.target = None
        call.name = "isspectating"
        call.args = [ast.Call(name="getlocalclientnumber", target=player, line=call.line)]
        return "isspectating: Black Ops' client method -> isspectating( <player> getlocalclientnumber() )"

    if instance == "server" and name == "visionsetnaked" and call.is_method and 1 <= len(call.args) <= 2:
        # World at War's per-player VisionSetNaked (Nuketown's d2p: `self VisionSetNaked( "cheat_contrast",
        # 0.2 )`). Black Ops II has visionsetnaked only as a function, so the map was dropped at load
        # (Unresolved external); its per-player form is setvisionsetforplayer( name[, time] ).
        call.name = "setvisionsetforplayer"
        return "<player> visionsetnaked( name, time ) -> <player> setvisionsetforplayer( name, time )"

    if instance == "server" and name == "playsound" and call.is_method and len(call.args) == 2:
        call.name = "playsoundwithnotify"
        return "playsound( alias, notify ) -> playsoundwithnotify( alias, notify )"

    if (instance == "client" and name == "set_filter_pass_material" and call.is_method and len(call.args) > 3
            and all(_pure(a) for a in call.args[3:])):
        call.args = call.args[:3]
        return ("set_filter_pass_material: Black Ops' render-target arguments dropped; Black Ops II "
                "takes ( filter, pass, material ) and chooses the targets itself")

    if name == "randomfloat" and not call.is_method and len(call.args) > 1 and all(_pure(a) for a in call.args[1:]):
        call.args = call.args[:1]
        return "randomfloat: arguments after the first were ignored by Black Ops too; dropped"

    if instance == "server" and name == "calcweaponoptions" and call.is_method and len(call.args) in (1, 2):
        pad = 4 - len(call.args)
        call.args = [*call.args, *(ast.Literal(value="0", kind="number", line=call.line) for _ in range(pad))]
        return ("calcweaponoptions( camo[, lens] ) -> calcweaponoptions( camo, lens, 0, 0 ): Black Ops II reads "
                "two arguments as a multiplayer class and slot")

    lifecycle = _lifecycle(call, name)
    if lifecycle:
        return lifecycle

    if name in _ASSERTS and not call.is_method:
        call.unresolved = "a debug check"
        call.unresolved_consequence = (
            "Black Ops ran asserts only in developer builds; Black Ops II has no assertex, and its "
            "assert and assertmsg are developer builtins."
        )
        return f"{name}: debug check removed, as a retail build compiles it out"

    if name == "bbprint" and not call.is_method and call.args and _black_ops_bbprint(call.args[0]):
        call.unresolved = "Black Ops' bbPrint( \"table: format\", ... ) telemetry"
        call.unresolved_consequence = (
            "Black Ops II's bbprint takes the table and the format apart, and these arguments read "
            "Black Ops fields (level.team_pool) it never sets; the record went to Treyarch's servers."
        )
        return "bbprint: Black Ops' one-string telemetry call removed"

    return ""


#: Black Ops' start-up events, and the Black Ops II flag set at the same point. Black Ops II's `_zm` has
#: none of the Black Ops names -- no flag_init, no notify (147 t6 zombies scripts read) -- so a script
#: waiting on one waited for good. zombie_coast v71: the water freeze (`level waittill(
#: "all_players_connected" )`), distance tracking, part of the effects, the eggs and the flinger never
#: started. Black Ops II sets `initial_players_connected` once everyone is in and
#: `initial_blackscreen_passed` when the intro fade ends (`_zm::onallplayersready`).
LIFECYCLE_FLAGS: dict[str, str] = {
    "all_players_connected": "initial_players_connected",
    "first_player_ready": "initial_players_connected",
    "all_players_spawned": "initial_blackscreen_passed",
    "fade_introblack": "initial_blackscreen_passed",
    "fade_in_complete": "initial_blackscreen_passed",
}

_FLAG_CALLS = frozenset({"flag", "flag_wait", "flag_waitopen", "flag_wait_any", "flag_wait_all"})


def _lifecycle(call: ast.Call, name: str) -> str:
    """Black Ops' start-up events as Black Ops II's flags (LIFECYCLE_FLAGS)."""
    if name in _FLAG_CALLS and not call.is_method:
        renamed = []
        for arg in call.args:
            if isinstance(arg, ast.Literal) and arg.kind == "string" and arg.value.lower() in LIFECYCLE_FLAGS:
                renamed.append(arg.value)
                arg.value = LIFECYCLE_FLAGS[arg.value.lower()]
        if renamed:
            return f"{name}: Black Ops' {', '.join(renamed)} is Black Ops II's {LIFECYCLE_FLAGS[renamed[0].lower()]}"
        return ""
    if (name == "waittill" and isinstance(call.target, ast.Identifier) and call.target.name.lower() == "level"
            and len(call.args) == 1 and isinstance(call.args[0], ast.Literal) and call.args[0].kind == "string"
            and call.args[0].value.lower() in LIFECYCLE_FLAGS):
        event = call.args[0].value
        # A flag, not a notify: it has usually been set before the script gets to wait.
        call.target = None
        call.name = "flag_wait"
        call.args = [ast.Literal(value=LIFECYCLE_FLAGS[event.lower()], kind="string", line=call.line)]
        return f"level waittill( {event} ) -> flag_wait( {LIFECYCLE_FLAGS[event.lower()]} )"
    return ""


#: Debug checks: `assertex( cond, msg )` is Black Ops' and nowhere in Black Ops II; `assert` and
#: `assertmsg` are Black Ops II developer builtins (t6zm table, dev flag set). Left in, the first
#: was removed as unresolved and the others reported developer-only -- and either stopped the
#: source helper around them from being carried (`_utility::disable_pain` opens with an assertex,
#: so zombie_coast's lighthouse egg lost it).
_ASSERTS: frozenset[str] = frozenset({"assertex", "assert", "assertmsg"})


def _black_ops_bbprint(first: ast.Node) -> bool:
    """Black Ops passes `"zombie_uses: playername %s ..."`; Black Ops II passes the table name alone."""
    return isinstance(first, ast.Literal) and first.kind == "string" and " " in first.value
