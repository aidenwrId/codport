"""
Black Ops' client-flag callbacks, called only on a change of the flag, as Black Ops called them.

Black Ops ran a `register_clientflag_callback` handler when an entity's flag changed (and once for an
entity that arrived with it set). Black Ops II's `clientscripts\\mp\\zombies\\_callbacks::
client_flag_callback` threads the handler every time the engine delivers the flag, and it delivers it
far more often than it changes. Black Ops' handlers assume one call per change:

* zombie_coast v48: `coast_water_frost` started a new frost thread on each delivery and the client VM
  ran out of variables 36 seconds in (4,528 threads of `coast_water_frost_retreat`, 44,230 of 65,536
  child variables);
* zombie_coast v78: "exceeded maximum number of child client script variables" in
  `zombie_coast_fx.csc`, whose blizzard callback starts a ten-second fog fade on every delivery; and
  George's lamp handler steps his lamp one state per call.

So every registration in a ported client script is pointed at a small wrapper that remembers, per
entity and local client, the last value it passed on, and passes a call on only when it differs. A
first delivery of a clear flag is not passed on: Black Ops never called a handler for a flag that
had not been set.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: `register_clientflag_callback( "<type>", <flag>, [ns]::fn )`.
_REGISTER = re.compile(
    r'register_clientflag_callback\(\s*("[^"]*")\s*,\s*([^,()]+?)\s*,\s*((?:[A-Za-z_][\w\\]*)?::\s*[A-Za-z_]\w*)\s*\)'
)

PREFIX = "codport_cf_guard_"


@dataclass
class GuardResult:
    text: str
    guarded: list[str] = field(default_factory=list)


def _wrapper(name: str, key: str, target: str) -> str:
    call = target.replace(" ", "")
    call = call[2:] if call.startswith("::") else call
    return (
        f"\n{name}( localclientnum, set, newent )\n"
        "{\n"
        "\t// codport: Black Ops called this handler on a change of the flag; Black Ops II delivers it far\n"
        "\t// more often (codport/gsc/clientflag_guard.py).\n"
        "\tif ( !isdefined( self._codport_cf ) )\n"
        "\t\tself._codport_cf = [];\n"
        f'\tkey = "{key}_" + localclientnum;\n'
        "\tif ( !isdefined( self._codport_cf[key] ) )\n"
        "\t{\n"
        "\t\tif ( !set )\n"
        "\t\t{\n"
        "\t\t\tself._codport_cf[key] = set;\n"
        "\t\t\treturn;\n"
        "\t\t}\n"
        "\t}\n"
        "\telse if ( self._codport_cf[key] == set )\n"
        "\t\treturn;\n"
        "\tself._codport_cf[key] = set;\n"
        f"\tself {call}( localclientnum, set, newent );\n"
        "}\n"
    )


#: Bits of a player's `eFlags2` that Black Ops II's own player movement writes. Client flag N is bit N
#: (`CG_UpdateClientFlags` reads `eFlags2 & 0xffff`), so a script flag on one of these fires whenever
#: the engine flips the bit. `PM_Weapon_FireWeapon` / `PM_Weapon_FinishWeaponRaise` set 0x400 when the
#: clip runs empty and clear it on the next raise; `PM_UpdateAirburstLase` sets 0x2000. zombie_coast
#: v78: the V-R11's player flag 10 turned the screen orange whenever a magazine ran dry.
ENGINE_PLAYER_FLAG_BITS: frozenset[int] = frozenset({10, 13})

_PLAYER_REGISTER = re.compile(r'register_clientflag_callback\(\s*"player"\s*,\s*level\.(\w+)', re.IGNORECASE)
_LEVEL_INT = re.compile(r"level\.(\w+)\s*=\s*(\d+)\s*;")


def plan_player_flags(sources: list[str]) -> dict[str, tuple[int, int]]:
    """
    Player client flags that land on an engine-owned bit, each with a free number to move to:
    {name: (old, new)}. The same plan is applied to server and client scripts, so both agree.
    """
    names: set[str] = set()
    values: dict[str, int] = {}
    for text in sources:
        names.update(_PLAYER_REGISTER.findall(text))
        for name, value in _LEVEL_INT.findall(text):
            values.setdefault(name, int(value))
    player = {name: values[name] for name in names if name in values}
    used = set(player.values())
    free = [n for n in range(16) if n not in used and n not in ENGINE_PLAYER_FLAG_BITS]
    plan: dict[str, tuple[int, int]] = {}
    for name in sorted(n for n, v in player.items() if v in ENGINE_PLAYER_FLAG_BITS):
        if not free:
            break
        plan[name] = (player[name], free.pop())
    return plan


def apply_player_flag_plan(text: str, plan: dict[str, tuple[int, int]]) -> tuple[str, list[str]]:
    """Rewrite each planned `level.<name> = <old>;` to the new number."""
    moved: list[str] = []
    for name, (old, new) in plan.items():
        pattern = re.compile(rf"(level\.{re.escape(name)}\s*=\s*){old}(\s*;)")
        text, count = pattern.subn(rf"\g<1>{new}\g<2>", text)
        if count:
            moved.append(f"{name} {old} -> {new}")
    return text, moved


def guard_clientflag_callbacks(text: str) -> GuardResult:
    """Point each client-flag registration in a client script at a change-only wrapper."""
    if PREFIX in text:
        return GuardResult(text)
    wrappers: list[str] = []
    guarded: list[str] = []

    def replace(match: re.Match[str]) -> str:
        index = len(wrappers)
        name = f"{PREFIX}{index}"
        wrappers.append(_wrapper(name, str(index), match.group(3)))
        guarded.append(match.group(3).replace(" ", ""))
        return f"register_clientflag_callback({match.group(1)}, {match.group(2)}, ::{name})"

    out = _REGISTER.sub(replace, text)
    if not wrappers:
        return GuardResult(text)
    return GuardResult(out.rstrip("\n") + "\n" + "".join(wrappers), guarded)
