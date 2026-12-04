"""
Script functions that share a name with a Black Ops II builtin.

A World at War or Black Ops script may define a function whose name Black Ops II gives to a builtin:
World at War's dlc3_code.gsc (Der Riese's code, carried by many custom maps) defines `spawnFX()`. Black Ops
II resolves an unqualified call to the builtin first, so the map's own `spawnFX();` became a call to the
`spawnfx( effect, origin )` builtin with no arguments (Five Nights, 2026-10-04: SCRIPT_UNRESOLVED_EXTERNAL).

Such a function is renamed `codport_<name>`: its definition, the unqualified calls in the file that defines
it, and every `path::name` reference to it in any script. Unqualified calls in files that do not define it
still mean the builtin and are left alone.
"""

from __future__ import annotations

import re
from typing import Iterable

PREFIX = "codport_"
#: A definition: a name and parameter list at column 0 followed by its body's brace. World at War scripts also
#: put plain statements at column 0 (`println( ... );` in dlc3_code.csc), which a name-and-paren match took
#: for definitions.
_DEF = re.compile(r"^([A-Za-z_]\w*)\s*\([^;{}]*\)\s*(?://[^\n]*\s*)*\{", re.M)


def defined_functions(source: str) -> set[str]:
    """Names of the functions a script defines (at column 0, as GSC definitions are written)."""
    return {m.group(1) for m in _DEF.finditer(source)}


def shadowing(sources: Iterable[tuple[str, str]], builtins: set[str]) -> dict[str, set[str]]:
    """{script path: names it defines that are Black Ops II builtins} (names as the script spells them)."""
    lowered = {b.lower() for b in builtins}
    found: dict[str, set[str]] = {}
    for path, source in sources:
        names = {n for n in defined_functions(source) if n.lower() in lowered}
        if names:
            found[path] = names
    return found


def rename(source: str, own: set[str], everywhere: set[str]) -> tuple[str, int]:
    """
    Rename this script's own shadowing functions (definition and unqualified calls) and every qualified
    `::name` reference to a shadowing function of any script. Returns (text, renames).
    """
    count = 0

    def sub(pattern: str, replacement, text: str) -> str:
        nonlocal count
        new, n = re.subn(pattern, replacement, text, flags=re.I)
        count += n
        return new

    for name in sorted(everywhere, key=len, reverse=True):
        source = sub(rf"::\s*{re.escape(name)}\b", f"::{PREFIX}{name}", source)
    for name in sorted(own, key=len, reverse=True):
        # Definitions and unqualified calls / function pointers, never a member or a qualified reference
        # (already handled above) and never a name that is already prefixed.
        source = sub(rf"(?<![\w:.]){re.escape(name)}(?=\s*\()", f"{PREFIX}{name}", source)
    return source, count
