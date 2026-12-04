"""
Loops that can run forever without yielding.

A GSC thread keeps the game's single script VM until it yields. A loop with nothing in it
that yields -- no `wait`, no `waittill`, no `flag_wait`, no call into something that does --
holds it for as long as the loop runs. Black Ops II notices after enough opcodes and prints
`potential infinite loop in script`; meanwhile nothing else runs, the server stops producing
frames, and a listen-server player sees "Connection Interrupted".

Measured on zombie_coast three times so far:

* a translated rain loop whose only yield, `realwait`, had been removed as a Black Ops-only
  builtin;
* stock `_zm_blockers::blocker_attack_spots()` looping on a barrier count read off a zbarrier
  entity the map did not have;
* on 2026-09-17, the moment the zone manager started and the player began playing: fourteen
  warnings and a frozen server.

This is a static check, so it is a list of candidates, not a verdict. A loop is reported when
its body contains no yield *that can be seen from the file*: a direct yield statement, a call
to a known yielding builtin or library function, or a call to a function in the same file
whose own body yields. A loop whose yield is hidden inside another script's function is still
reported; `unconditional` loops (`while ( 1 )`, `while ( true )`, `for ( ;; )`) are the ones
that genuinely hang when the guess is right.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from codport.gsc import ast
from codport.gsc.parser import parse

#: Builtins and stock library functions that always yield before returning.
YIELDING_CALLS: frozenset[str] = frozenset({
    "wait", "waittill", "waittillmatch", "waittillframeend", "waitforclient", "waitforallclients",
    "wait_network_frame", "waittill_any", "waittill_any_return", "waittill_any_array",
    "waittill_any_timeout", "waittill_either", "waittill_multiple", "waittill_notify_or_timeout",
    "waittill_string", "flag_wait", "flag_wait_any", "flag_wait_either", "flag_waitopen",
    "flag_wait_or_timeout", "flag_waitopen_or_timeout", "realwait", "waitrealtime",
    "wait_for_buildable", "waittill_player_looking_at", "waittill_dobj",
})


@dataclass
class LoopFinding:
    function: str
    line: int
    kind: str
    """`while`, `for` or `foreach`."""
    unconditional: bool
    condition: str
    calls: list[str] = field(default_factory=list)
    """Names called in the body, which is where a hidden yield would be."""
    conditional_yield: bool = False
    """The body yields on some paths but not all -- it spins once the other path is taken."""

    def to_dict(self) -> dict:
        return {
            "function": self.function, "line": self.line, "kind": self.kind,
            "unconditional": self.unconditional, "condition": self.condition,
            "calls": self.calls, "conditional_yield": self.conditional_yield,
        }


def _is_unconditional(loop: ast.Node) -> bool:
    if isinstance(loop, ast.For):
        return loop.condition is None
    if isinstance(loop, ast.While):
        text = loop.condition.render().strip().lower()
        return text in ("1", "true", "( 1 )", "( true )")
    return False


def _calls_in(node: ast.Node) -> list[ast.Call]:
    return [n for n in node.walk() if isinstance(n, ast.Call)]


def _has_direct_yield(node: ast.Node, yielding_functions: set[str]) -> bool:
    for n in node.walk():
        if isinstance(n, ast.Wait):
            return True
        if isinstance(n, ast.Call) and not n.threaded:
            name = (n.name or "").lower()
            if name in YIELDING_CALLS or (not n.namespace and name in yielding_functions):
                return True
    return False


def _statement_yields(node: ast.Node, yielding_functions: set[str]) -> bool:
    """Does this single statement yield, on its own, whenever it runs?"""
    if isinstance(node, ast.Wait):
        return True
    if isinstance(node, ast.ExprStatement) and isinstance(node.expr, ast.Call):
        call = node.expr
        name = (call.name or "").lower()
        return not call.threaded and (
            name in YIELDING_CALLS or (not call.namespace and name in yielding_functions)
        )
    if isinstance(node, ast.Assignment):
        return _has_direct_yield(node, yielding_functions)
    return False


def _yields_on_every_path(node: ast.Node | None, yielding_functions: set[str]) -> bool:
    """
    Whether every way through `node` yields before control can leave it.

    A `wait` inside one branch of an `if` does not count: that is the shape of a loop that
    yields while a lookup fails -- no zone yet, no player yet -- and spins the moment the
    lookup starts succeeding. A `continue` or `return` reached before any yield ends a path
    without one.
    """
    if node is None:
        return False
    if isinstance(node, ast.Block):
        for statement in node.statements:
            if _statement_yields(statement, yielding_functions):
                return True
            # `return` leaves the function and `break` the loop: a path ending in either
            # cannot come round again, so it is not a spinning path. Only `continue` is.
            if isinstance(statement, (ast.Return, ast.Break)):
                return True
            if isinstance(statement, ast.Continue):
                return False
            if isinstance(statement, ast.If):
                then_safe = _yields_on_every_path(statement.then_branch, yielding_functions)
                else_safe = _yields_on_every_path(statement.else_branch, yielding_functions)
                if then_safe and else_safe:
                    return True
                # A branch that yields before it continues is a normal back-off, not a spin.
                if ((not then_safe and _continues(statement.then_branch))
                        or (not else_safe and _continues(statement.else_branch))):
                    return False
            if isinstance(statement, ast.Switch):
                if _continues(statement):
                    return False
        return False
    if isinstance(node, ast.If):
        return (_yields_on_every_path(node.then_branch, yielding_functions)
                and _yields_on_every_path(node.else_branch, yielding_functions))
    if isinstance(node, (ast.Return, ast.Break)):
        return True
    return _statement_yields(node, yielding_functions)


def _continues(node: ast.Node | None) -> bool:
    """A `continue` somewhere inside that belongs to the enclosing loop, not a nested one."""
    if node is None:
        return False
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, ast.Continue):
            return True
        if isinstance(current, (ast.While, ast.For, ast.Foreach)):
            continue
        stack.extend(current.children())
    return False


def _yielding_functions(script: ast.Script) -> set[str]:
    """Functions in this file that yield, found to a fixed point so calls chain."""
    found: set[str] = set()
    changed = True
    while changed:
        changed = False
        for fn in script.functions:
            name = fn.name.lower()
            if name not in found and _has_direct_yield(fn, found):
                found.add(name)
                changed = True
    return found


def find_non_yielding_loops(source: str) -> list[LoopFinding]:
    """Every loop in `source` with no yield visible from this file."""
    result = parse(source)
    if result.script is None:
        return []
    yielding = _yielding_functions(result.script)
    findings: list[LoopFinding] = []
    for fn in result.script.functions:
        for node in fn.walk():
            if not isinstance(node, (ast.While, ast.For, ast.Foreach)):
                continue
            some_yield = _has_direct_yield(node.body, yielding)
            if some_yield and _yields_on_every_path(node.body, yielding):
                continue
            if some_yield and not _is_unconditional(node):
                # A bounded or conditioned loop that yields on some paths is ordinary code;
                # only an unconditional one that can skip its yield is a hang candidate.
                continue
            kind = {ast.While: "while", ast.For: "for", ast.Foreach: "foreach"}[type(node)]
            if isinstance(node, ast.While):
                condition = node.condition.render()
            elif isinstance(node, ast.For):
                condition = node.condition.render() if node.condition else ""
            else:
                condition = node.collection.render()
            findings.append(LoopFinding(
                function=fn.name,
                line=getattr(node, "line", 0),
                kind=kind,
                unconditional=_is_unconditional(node),
                condition=condition,
                calls=sorted({(c.name or "") for c in _calls_in(node.body)}),
                conditional_yield=some_yield,
            ))
    return findings


def unconditional_only(findings: Iterable[LoopFinding]) -> list[LoopFinding]:
    return [f for f in findings if f.unconditional]
