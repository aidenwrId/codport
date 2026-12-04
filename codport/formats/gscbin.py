"""
Compiled Black Ops II script symbols.

Black Ops II does not ship GSC source. Its `script` assets are compiled
bytecode beginning with the magic `\\x80GSC\\r`, and OpenAssetTools dumps them
verbatim under a `.gsc` name -- which is why feeding them to a GSC parser fails.

They are still useful. A compiled T6 script carries a plaintext symbol table:
every function name it defines or calls, every include path, and every string
literal, stored as consecutive NUL-terminated ASCII. Reading that table answers
the question the script translator actually needs to ask:

    "Is this name part of Black Ops II's script vocabulary at all?"

which is far stronger evidence than any hand-written table, because it comes
from the user's own copy of the game.

This is symbol extraction, not decompilation. No control flow is recovered and
none is needed. The names it yields are a mixture of definitions, call sites
and string literals, so the set means "known to Black Ops II", not "defined by
Black Ops II" -- and the callers treat it that way.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

GSC_MAGIC = b"\x80GSC"

#: Symbol names are C identifiers. Two characters is too short to be
#: discriminating, and anything past 64 is a string literal, not a name.
_IDENTIFIER = re.compile(rb"^[A-Za-z_][A-Za-z0-9_]{2,63}$")

#: An include is stored with forward slashes and a .gsc/.csc suffix.
_INCLUDE = re.compile(rb"^[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)+\.(?:gsc|csc)$")

#: Minimum run length for a plausible NUL-terminated string.
_MIN_LEN = 3


@dataclass
class ScriptSymbols:
    path: str = ""
    is_compiled: bool = False
    identifiers: set[str] = field(default_factory=set)
    includes: set[str] = field(default_factory=set)
    strings: set[str] = field(default_factory=set)
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.is_compiled and not self.error

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "is_compiled": self.is_compiled,
            "identifiers": len(self.identifiers),
            "includes": len(self.includes),
            "strings": len(self.strings),
            "error": self.error,
        }


def is_compiled_script(path: str | Path) -> bool:
    """Cheap magic check, so callers can route source and bytecode apart."""
    try:
        with Path(path).open("rb") as fh:
            return fh.read(4) == GSC_MAGIC
    except OSError:
        return False


def read_script_symbols(path: str | Path, *, max_bytes: int = 8_000_000) -> ScriptSymbols:
    """
    Extract the symbol table from a compiled T6 script. Never raises.

    `max_bytes` guards against pathological inputs; real T6 scripts are well
    under a megabyte.
    """
    p = Path(path)
    out = ScriptSymbols(path=str(p))

    try:
        blob = p.read_bytes()[:max_bytes]
    except OSError as exc:
        out.error = str(exc)
        return out

    if not blob.startswith(GSC_MAGIC):
        out.error = "not a compiled T6 script"
        return out

    out.is_compiled = True

    for raw in blob.split(b"\x00"):
        if len(raw) < _MIN_LEN:
            continue
        # Trim any leading bytecode noise: the table is NUL separated but the
        # first fragment of each run can carry preceding opcode bytes.
        raw = raw[max(0, _last_nonprintable(raw) + 1):]
        if len(raw) < _MIN_LEN:
            continue

        if _INCLUDE.match(raw):
            out.includes.add(raw.decode("ascii").lower())
            continue

        if _IDENTIFIER.match(raw):
            out.identifiers.add(raw.decode("ascii").lower())
            continue

        try:
            text = raw.decode("ascii")
        except UnicodeDecodeError:
            continue
        if text.isprintable():
            out.strings.add(text)

    return out


def _last_nonprintable(raw: bytes) -> int:
    """Index of the last byte that cannot be part of an ASCII symbol."""
    for i in range(len(raw) - 1, -1, -1):
        c = raw[i]
        if not (0x20 <= c < 0x7F):
            return i
    return -1


def scan_directory(root: str | Path) -> ScriptSymbols:
    """
    Merge symbols from every compiled script under `root`.

    Returns one combined set; which file a name came from does not matter for
    the "is this known to Black Ops II" question.
    """
    combined = ScriptSymbols(path=str(root), is_compiled=True)
    for candidate in Path(root).rglob("*"):
        if not candidate.is_file():
            continue
        if candidate.suffix.lower() not in (".gsc", ".csc", ".gsh"):
            continue
        symbols = read_script_symbols(candidate)
        if symbols.ok:
            combined.identifiers |= symbols.identifiers
            combined.includes |= symbols.includes
    return combined


def include_to_script_path(include: str) -> str:
    """
    `maps/mp/zombies/_zm.gsc` -> `maps\\mp\\zombies\\_zm`

    The form a `#include` directive uses: backslashes, no suffix.
    """
    return include.rsplit(".", 1)[0].replace("/", "\\").lower()
