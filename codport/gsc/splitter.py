"""
Split a script that compiles too large to name itself.

A compiled T6 script carries its own asset name, and the pointer to it is
16-bit, so the name has to sit below 64 KiB. Black Ops II's own compiler puts
it first, at offset 64, where the pointer always fits -- and never ships a
script big enough for that to be a question: **0 of the 315 scripts in the
game's shared fastfiles reach 64 KiB.** The limit is the format's, not ours.

Ported maps do reach it. A `createfx` script is machine-generated: one function
holding thousands of independent effect placements, which is exactly the shape
that compiles past 64 KiB and exactly the shape that divides cleanly.

    main()
    {
        ent = createOneshotEffect( "fx_smoke" );   <- a group starts here
        ent.v[ "origin" ] = ( 128, 64, 8 );
        ent.v[ "angles" ] = ( 0, 0, 0 );
        ent = createOneshotEffect( "fx_sparks" );  <- and here
        ...
    }

Each group opens by assigning a bare local and then only reads what it just
assigned, so a cut between groups carries nothing across. Cutting anywhere else
would strip a variable from the statements that use it, so this module refuses
rather than guesses: a script whose statements are not provably independent is
reported, not split.
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from codport.gsc import ast
from codport.gsc.parser import parse

#: Names that are the engine's, not locals, so they never tie two groups
#: together.
AMBIENT: frozenset[str] = frozenset({"level", "self", "game", "anim", "world"})


@dataclass
class ScriptPart:
    """One piece of a split script."""

    name: str
    """Asset name, e.g. `maps/mp/createfx/mp_area51_fx_part1.gsc`."""
    source: str
    is_root: bool = False
    """True for the piece that keeps the original name and calls the others."""


@dataclass
class SplitResult:
    parts: list[ScriptPart] = field(default_factory=list)
    reason: str = ""
    """Why the split did not happen, when `parts` is empty."""

    @property
    def ok(self) -> bool:
        return bool(self.parts)


def _assigned_name(node: ast.Node) -> str:
    """The bare local a statement assigns, or "" if it assigns none."""
    if isinstance(node, ast.Assignment) and node.op == "=":
        if isinstance(node.target, ast.Identifier):
            return node.target.name.lower()
    return ""


def _names_read(node: ast.Node, skip_target: bool = True) -> set[str]:
    """Identifiers a statement reads."""
    out: set[str] = set()
    root = node
    if skip_target and isinstance(node, ast.Assignment):
        root = node.value
        # `a.b = c` still reads `a`.
        if not isinstance(node.target, ast.Identifier):
            for sub in node.target.walk():
                if isinstance(sub, ast.Identifier):
                    out.add(sub.name.lower())
    for sub in root.walk():
        if isinstance(sub, ast.Identifier):
            out.add(sub.name.lower())
    return out - AMBIENT


def _group(statements: list[ast.Node]) -> list[list[ast.Node]] | None:
    """
    Break a flat statement list into self-contained groups.

    A group opens on an assignment to a bare local and continues while the
    statements only read names that group has already assigned. Anything that
    reads a name from an earlier group means the list is not separable, and
    None is returned rather than a cut that would lose a variable.
    """
    groups: list[list[ast.Node]] = []
    current: list[ast.Node] = []
    assigned: set[str] = set()

    for stmt in statements:
        target = _assigned_name(stmt)
        reads = _names_read(stmt)

        # A group may only open on a statement that reads nothing local. Were
        # it merely required to read nothing *outstanding*, `total = total + 1`
        # would qualify -- `total` is assigned, just in the group before -- and
        # the cut would take the variable away from the statement using it.
        if target and not reads and current:
            groups.append(current)
            current = [stmt]
            assigned = {target}
            continue

        if reads - assigned:
            # Reaches back past the start of this group, so there is no cut
            # here that keeps the code intact.
            return None

        current.append(stmt)
        if target:
            assigned.add(target)

    if current:
        groups.append(current)
    return groups


def _part_name(name: str, index: int) -> str:
    p = Path(name)
    return p.with_name(f"{p.stem}_part{index}{p.suffix}").as_posix()


def _namespace(name: str) -> str:
    return Path(name).with_suffix("").as_posix().replace("/", "\\")


def split_script(
    source: str,
    name: str,
    *,
    parts: int,
    includes: Iterable[str] = (),
) -> SplitResult:
    """
    Divide `source` into `parts` sibling scripts plus a root that calls them.

    The root keeps the original asset name so nothing that references the
    script has to change.
    """
    if parts < 2:
        return SplitResult(reason="nothing to do")

    parsed = parse(source, name)
    script = parsed.script
    if not parsed.ok or not script.functions:
        return SplitResult(reason="the script could not be parsed for splitting")

    # Only the one oversized function is worth dividing; in a createfx script
    # that is the whole file.
    biggest = max(script.functions, key=lambda f: len(f.render()))
    if len(script.functions) > 1 and len(biggest.render()) < len(source) // 2:
        return SplitResult(
            reason="no single function dominates the script, so splitting it "
                   "would not bring any part under the limit"
        )
    if biggest.parameters:
        return SplitResult(
            reason=f"{biggest.name}() takes parameters, so its body cannot be "
                   "moved into separate scripts"
        )

    groups = _group(biggest.body.statements)
    if groups is None:
        return SplitResult(
            reason=f"{biggest.name}() shares local variables across its "
                   "statements, so there is no safe place to divide it"
        )
    if len(groups) < parts:
        return SplitResult(
            reason=f"{biggest.name}() has only {len(groups)} independent "
                   f"group(s); it cannot be divided into {parts}"
        )

    header = [f"#include {i};" for i in includes]
    per = -(-len(groups) // parts)  # ceiling
    chunks = [groups[i:i + per] for i in range(0, len(groups), per)]

    result = SplitResult()
    calls: list[str] = []

    for index, chunk in enumerate(chunks, start=1):
        part = _part_name(name, index)
        body = [s for group in chunk for s in group]
        lines = [
            "// Generated by codport: one piece of a script too large to ship whole.",
            "//",
            "// A compiled Black Ops II script stores its own name behind a 16-bit",
            "// pointer, so it must stay under 64 KiB. No script the game itself",
            f"// ships reaches that. Original: {name}",
            "",
        ]
        lines += header
        if header:
            lines.append("")
        lines.append(f"{biggest.name}()")
        lines.append("{")
        lines += [s.render(1) for s in body]
        lines.append("}")
        result.parts.append(ScriptPart(name=part, source="\n".join(lines) + "\n"))
        calls.append(f"    {_namespace(part)}::{biggest.name}();")

    # The root keeps the original name and every other function.
    others = [f for f in script.functions if f is not biggest]
    root_lines = [
        "// Generated by codport.",
        "//",
        f"// {biggest.name}() was divided across {len(chunks)} scripts: compiled whole",
        "// it exceeded the 64 KiB a Black Ops II script may occupy.",
        "",
    ]
    root_lines += header
    if header:
        root_lines.append("")
    root_lines.append(f"{biggest.name}()")
    root_lines.append("{")
    root_lines += calls
    root_lines.append("}")
    for fn in others:
        root_lines.append("")
        root_lines.append(fn.render())

    result.parts.append(
        ScriptPart(name=name, source="\n".join(root_lines) + "\n", is_root=True)
    )
    return result


# ---------------------------------------------------------------------------
# whole functions moved to a companion script
# ---------------------------------------------------------------------------

#: Functions the engine binds by name in the script it loads, which must stay in the root.
ROOT_BOUND: frozenset[str] = frozenset({"main", "init", "gamemode_callback_setup", "autoexec"})

_FUNC_HEAD = re.compile(r"^([A-Za-z_]\w*)\s*\(([^)]*)\)\s*$", re.M)


def _segments(text: str) -> list[tuple[bool, str]]:
    """(is_code, text) pieces: string literals and comments are not code."""
    out: list[tuple[bool, str]] = []
    i, start, n = 0, 0, len(text)
    while i < n:
        c = text[i]
        two = text[i:i + 2]
        end = None
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            end = min(n, j + 1)
        elif two == "//":
            j = text.find("\n", i)
            end = n if j < 0 else j
        elif two == "/*":
            j = text.find("*/", i + 2)
            end = n if j < 0 else j + 2
        if end is None:
            i += 1
            continue
        if start < i:
            out.append((True, text[start:i]))
        out.append((False, text[i:end]))
        start = i = end
    if start < n:
        out.append((True, text[start:]))
    return out


def _function_spans(text: str) -> list[tuple[str, int, int]]:
    """(name, start, end) of each top-level function, end just after its closing brace."""
    code = "".join(t if is_code else " " * len(t) for is_code, t in _segments(text))
    spans: list[tuple[str, int, int]] = []
    for m in _FUNC_HEAD.finditer(code):
        brace = code.find("{", m.end())
        if brace < 0 or code[m.end():brace].strip():
            continue
        depth, j = 0, brace
        while j < len(code):
            if code[j] == "{":
                depth += 1
            elif code[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if spans and m.start() < spans[-1][2]:
            continue
        spans.append((m.group(1), m.start(), j + 1))
    return spans


def _qualify(text: str, names: set[str], namespace: str) -> str:
    """Point calls of and pointers to `names` at `namespace`, outside strings and comments."""
    if not names:
        return text
    alt = "|".join(sorted((re.escape(n) for n in names), key=len, reverse=True))
    call = re.compile(rf"(?<![\w\\.:])({alt})(\s*\()")
    pointer = re.compile(rf"(?<![\w\\])::({alt})\b")
    out = []
    for is_code, piece in _segments(text):
        if is_code:
            piece = pointer.sub(lambda m: f"{namespace}::{m.group(1)}", piece)
            piece = call.sub(lambda m: f"{namespace}::{m.group(1)}{m.group(2)}", piece)
        out.append(piece)
    return "".join(out)


def split_by_functions(text: str, name: str, keep_fraction: float = 0.5) -> SplitResult:
    """
    Move whole functions -- the last ones first, never `main` or another engine-bound entry -- into
    `<name>_part1`, until the root keeps about `keep_fraction` of the source; every call and `::`
    pointer that crosses between the two is written with the other's path.

    For an ordinary map script: zombie_coast.gsc reached 66,768 compiled bytes (v84) once George, the
    ziplines and the weapon choice were carried, and it is not a createfx script.
    """
    spans = _function_spans(text)
    if len(spans) < 2:
        return SplitResult(reason="fewer than two functions to divide")
    header_end = spans[0][1]
    header = [line for line in text[:header_end].splitlines() if line.lstrip().startswith("#")]
    body_size = len(text) - header_end
    moved: list[tuple[str, int, int]] = []
    kept_size = body_size
    for span in reversed(spans):
        if kept_size <= body_size * keep_fraction:
            break
        if span[0] in ROOT_BOUND:
            continue
        moved.append(span)
        kept_size -= span[2] - span[1]
    if not moved:
        return SplitResult(reason="no function can move")
    moved.sort(key=lambda s: s[1])
    moved_names = {s[0] for s in moved}
    kept_names = {s[0] for s in spans} - moved_names
    part = _part_name(name, 1)
    root_ns, part_ns = _namespace(name), _namespace(part)

    root_text, at = [], 0
    for _, start, end in moved:
        root_text.append(text[at:start])
        at = end
    root_text.append(text[at:])
    root = _qualify("".join(root_text), moved_names, part_ns)

    # `#using_animtree( ... )` may stand between functions and holds for those after it: each moved
    # function keeps the one in force where it was.
    header = [line for line in header if not line.lstrip().startswith("#using_animtree")]
    trees = [(m.start(), m.group(0)) for m in re.finditer(r"^\s*#using_animtree\s*\([^)]*\)\s*;", text, re.M)]
    pieces: list[str] = []
    current = None
    for _, start, end in moved:
        tree = None
        for position, directive in trees:
            if position < start:
                tree = directive.strip()
        if tree is not None and tree != current:
            pieces.append(tree)
            current = tree
        pieces.append(text[start:end])
    moved_text = "\n\n".join(pieces)
    part_source = "\n".join(
        ["// Generated by codport: functions moved out of " + name + " (64 KiB script limit).", ""]
        + header + [""] + [_qualify(moved_text, kept_names, root_ns)]) + "\n"
    root = ("// codport: " + str(len(moved)) + " functions moved to " + part
            + " (64 KiB script limit).\n" + root)
    result = SplitResult()
    result.parts.append(ScriptPart(name=part, source=part_source))
    result.parts.append(ScriptPart(name=name, source=root, is_root=True))
    return result
