"""
Unqualified calls in a script that nothing in Black Ops II would resolve.

The T6 script linker resolves every unqualified call at map load against the engine's builtin tables
and the functions in scope; a name in neither stops the map with `Unresolved external`. Neither
gsc-tool nor the build's compile step knows the engine's tables, so such a call compiles and only
fails in game: the v173 hot-patch scaled the player's ice with `SetScale`, which Black Ops II's script
models do not have ("Unresolved external : "setscale" with 1 parameters").

So a script's unqualified call names are checked against what can answer them: functions the script
itself and the map define, the exports of Black Ops II's own scripts (codport.bo2.script_index) and the
builtins of the game's own executable (codport.bo2.exe_builtins).
"""

from __future__ import annotations

import re
from typing import Iterable

#: A call or method call: a name followed by `(`, not qualified by a namespace (`::`) and not a member.
CALL = re.compile(r"(?<![\w:\\.\"'])([A-Za-z_]\w*)\s*\(")
DEFINITION = re.compile(r"^([A-Za-z_]\w*)\s*\([^;{]*\)\s*$", re.M)
#: Calls T6 compiles to their own opcodes (OP_GetDvar...), so in neither builtin table, and the builtins
#: Plutonium adds to the lookups (the hot-patch's own `replacefunc`).
OPCODE_AND_PLUTONIUM = frozenset({
    "getdvar", "getdvarint", "getdvarfloat", "getdvarvector", "getdvarcolorred", "getdvarcolorgreen",
    "getdvarcolorblue", "getdvarcoloralpha", "replacefunc",
})
KEYWORDS = frozenset({
    "if", "while", "for", "foreach", "switch", "return", "wait", "thread", "childthread", "isdefined",
    "notify", "endon", "waittill", "waittillmatch", "waittillframeend", "else", "case", "assert",
})


def _strip(text: str) -> str:
    """The script without comments and string literals."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\n]*", " ", text)
    return re.sub(r'"(?:\\.|[^"\\])*"', '""', text)


def defined_functions(text: str) -> set[str]:
    return {m.group(1).lower() for m in DEFINITION.finditer(_strip(text).replace("\r", ""))}


def unknown_calls(text: str, known: Iterable[str], is_builtin) -> list[str]:
    """
    Unqualified call names in `text` that are neither defined in it, nor in `known` (functions in scope
    elsewhere: the map's scripts, Black Ops II's exports), nor builtins by `is_builtin(name)`.
    """
    body = _strip(text)
    scope = {k.lower() for k in known} | defined_functions(text)
    missing: set[str] = set()
    for m in CALL.finditer(body):
        name = m.group(1).lower()
        if name in KEYWORDS or name in OPCODE_AND_PLUTONIUM or name in scope or is_builtin(name):
            continue
        missing.add(name)
    return sorted(missing)
