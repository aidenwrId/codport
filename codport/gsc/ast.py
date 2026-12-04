"""
GSC abstract syntax tree.

Nodes are plain dataclasses with a `children()` method, which is all the
translator needs: it walks the tree, rewrites the handful of node types that
carry engine-specific meaning (calls, includes, animtrees) and leaves the rest
untouched.

Every node keeps its source line so a finding can point at the exact call the
user needs to look at, and `render()` regenerates source from the tree so
translation output is always well-formed rather than patched text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator

#: Binary operator precedence, loosest first. The parser climbs this table; rendering reads it
#: to put back the parentheses the tree's shape implies.
PRECEDENCE: tuple[tuple[str, ...], ...] = (
    ("||",),
    ("&&",),
    ("|",),
    ("^",),
    ("&",),
    ("==", "!="),
    ("<", ">", "<=", ">="),
    ("<<", ">>"),
    ("+", "-"),
    ("*", "/", "%"),
)

_RANK: dict[str, int] = {op: rank for rank, ops in enumerate(PRECEDENCE) for op in ops}


def _grouped(text: str) -> str:
    return f"( {text} )"


def _operand(node: "Node", parent_rank: int, right: bool) -> str:
    """
    Render one side of a binary operator, parenthesised when the tree needs it.

    The parser drops a grouping's parentheses and keeps its meaning in the tree's shape, so
    rendering must restore them. It did not, and `(a + b) * c` came out as `a + b * c`. In
    zombie_coast, `(yaw < -95 || yaw > 95) && abs( z_diff ) < 50` became
    `yaw < -95 || yaw > 95 && ...`, a different condition, in a script that compiled and ran.
    A child binds looser than its parent needs parentheses. So does a right-hand child of equal
    rank, because every GSC binary operator is left-associative: `a - (b - c)` is not
    `a - b - c`.
    """
    text = node.render()
    if isinstance(node, TernaryOp):
        return _grouped(text)
    if isinstance(node, BinaryOp):
        rank = _RANK.get(node.op, len(PRECEDENCE))
        if rank < parent_rank or (right and rank == parent_rank):
            return _grouped(text)
    return text


def _postfix_target(node: "Node") -> str:
    """A target of `.field`, `[index]` or a unary operator binds tighter than any operator."""
    text = node.render()
    if isinstance(node, (BinaryOp, TernaryOp, UnaryOp)):
        return _grouped(text)
    return text


class Node:
    """Base for every AST node."""

    line: int = 0

    def children(self) -> Iterator["Node"]:
        """Direct children, in source order."""
        return iter(())

    def walk(self) -> Iterator["Node"]:
        """This node and every descendant, depth first."""
        yield self
        for child in self.children():
            yield from child.walk()

    def render(self, indent: int = 0) -> str:
        raise NotImplementedError(f"{type(self).__name__}.render")


def _pad(indent: int) -> str:
    return "\t" * indent


# ---------------------------------------------------------------------------
# expressions
# ---------------------------------------------------------------------------


#: Characters that must be re-escaped when a string literal is written back
#: out. The lexer decodes escapes into real characters, so rendering has to
#: reverse that -- emitting a raw newline inside a literal produces an
#: unterminated string and the script will not compile. Backslash must be
#: first, or it would double-escape the escapes added after it.
_STRING_ESCAPES: tuple[tuple[str, str], ...] = (
    ("\\", "\\\\"),
    ('"', '\\"'),
    ("\n", "\\n"),
    ("\r", "\\r"),
    ("\t", "\\t"),
)


def _escape_string(value: str) -> str:
    for raw, escaped in _STRING_ESCAPES:
        value = value.replace(raw, escaped)
    return value


@dataclass
class Literal(Node):
    value: str
    kind: str = "number"
    """number | string | istring | bool | undefined"""
    line: int = 0

    def render(self, indent: int = 0) -> str:
        if self.kind == "string":
            return f'"{_escape_string(self.value)}"'
        if self.kind == "istring":
            return f'&"{_escape_string(self.value)}"'
        return self.value


@dataclass
class Identifier(Node):
    name: str
    line: int = 0

    def render(self, indent: int = 0) -> str:
        return self.name


@dataclass
class Vector(Node):
    components: list[Node] = field(default_factory=list)
    line: int = 0

    def children(self) -> Iterator[Node]:
        return iter(self.components)

    def render(self, indent: int = 0) -> str:
        return "(" + ", ".join(c.render() for c in self.components) + ")"


@dataclass
class ArrayLiteral(Node):
    line: int = 0

    def render(self, indent: int = 0) -> str:
        return "[]"


@dataclass
class FieldAccess(Node):
    """`level.foo` or `self.bar`."""

    target: Node
    field_name: str
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield self.target

    def render(self, indent: int = 0) -> str:
        return f"{_postfix_target(self.target)}.{self.field_name}"


@dataclass
class IndexAccess(Node):
    """`game["key"]` or `array[0]`."""

    target: Node
    index: Node
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield self.target
        yield self.index

    def render(self, indent: int = 0) -> str:
        return f"{_postfix_target(self.target)}[{self.index.render()}]"


@dataclass
class HashRef(Node):
    """
    `#name` -- a canonical string hash, used for dvar and notify names.

    The spelling differs between engines and this is a real, checkable
    incompatibility rather than a style choice:

        Black Ops     GetDvarInt( #xblive_wagermatch )
        Black Ops II  GetDvarInt( #"xblive_wagermatch" )

    Verified with gsc-tool: the bare form is a syntax error for T6, the quoted
    form compiles. `#animtree` is exempt -- it is a directive, not a hash, and
    compiles unquoted.
    """

    name: str
    line: int = 0

    #: Directives that are values in their own right and must not be quoted.
    EXEMPT: tuple[str, ...] = ("animtree",)

    unresolved: str = ""
    """
    Why this directive cannot stand, for `#animtree` specifically.

    `#animtree` is a value meaning "the tree this script declared", so it only
    compiles where a `#using_animtree` declaration is in scope. Dropping a
    declaration Black Ops II does not have and leaving `level.x = #animtree;`
    behind turns a load-time error into a compile-time one -- gsc-tool rejects
    the file with `trying to use animtree without specified using animtree`,
    and the script is then left out of the fastfile entirely.
    """

    def render(self, indent: int = 0) -> str:
        if self.unresolved:
            return "undefined"
        if self.name.lower() in self.EXEMPT:
            return f"#{self.name}"
        return f'#"{self.name}"'


@dataclass
class AnimRef(Node):
    """
    `%animation_name` -- a reference to an animation in the loaded animtree.

    Distinct from the modulo operator despite sharing a character: `%` before
    an identifier in value position is an anim reference, and it names an XAnim
    asset. That makes these a real dependency, and a porting problem: the T6
    XAnim format cannot be written by any public tool, so an anim reference
    whose animation did not come across is reported rather than emitted as a
    call that will fail at runtime.
    """

    name: str
    line: int = 0

    unresolved: str = ""
    """
    Why this animation cannot exist in Black Ops II. Empty means it can.

    Set when the animtree holding it was dropped. `%name` only compiles against
    a declared animtree, so leaving these behind after removing the declaration
    would turn a load-time error into a compile-time one. Rendering `undefined`
    keeps assignments such as `level._fxanims["x"] = %x;` well-formed while
    making the absence explicit at runtime.
    """

    state: str = ""
    """
    The animation-state-machine state standing in for it on Black Ops II's AI
    (`codport.bo2.ai_states`): an AI animation of a tree Black Ops II does not
    have renders as the state's name, which is what Black Ops II's AI plays.
    """

    def render(self, indent: int = 0) -> str:
        if self.state:
            return f'"{self.state}"'
        if self.unresolved:
            return "undefined"
        return f"%{self.name}"


@dataclass
class FunctionRef(Node):
    """`::init` or `maps\\_utility::init` used as a value."""

    namespace: str
    name: str
    line: int = 0
    unresolved: str = ""
    """Why this reference cannot link in Black Ops II. Rendered as `undefined` when set."""

    def render(self, indent: int = 0) -> str:
        if self.unresolved:
            return "undefined"
        return f"{self.namespace}::{self.name}" if self.namespace else f"::{self.name}"


@dataclass
class Call(Node):
    """
    Any invocation.

    This is the node the translator cares about most: `namespace`, `name` and
    `is_method` together identify which engine API is being used.
    """

    name: str
    namespace: str = ""
    args: list[Node] = field(default_factory=list)
    target: Node | None = None
    """The `ent` in `ent doSomething()`."""
    threaded: bool = False
    childthread: bool = False
    is_pointer: bool = False
    """`[[ func ]]( args )` -- called through a function pointer."""
    pointer: Node | None = None
    line: int = 0

    unresolved: str = ""
    """
    Why this call cannot exist in Black Ops II. Empty means it resolves.

    A call into a namespace or function Black Ops II does not have is not a
    degraded feature, it is a map that will not load: the engine reports
    `Unresolved external` and aborts before the world is drawn, and one such
    call kills the whole map. So a call marked here is rendered inert rather
    than emitted -- as a comment in statement position, and as `undefined` in
    value position, which is what an absent function would have returned.
    """

    unresolved_consequence: str = (
        "Black Ops II has no such function; calling it aborts the map load."
    )
    """
    What leaving the call in would have done, written into the ported script.

    Not every removal is a missing function. A `setdvar` that retunes the
    renderer resolves perfectly well and does damage precisely *because* it
    runs, so stating the default reason against it would leave a lie behind in
    the source for whoever reads it next.
    """

    @property
    def is_method(self) -> bool:
        return self.target is not None

    @property
    def qualified(self) -> str:
        return f"{self.namespace}::{self.name}" if self.namespace else self.name

    def children(self) -> Iterator[Node]:
        if self.target is not None:
            yield self.target
        if self.pointer is not None:
            yield self.pointer
        yield from self.args

    def render(self, indent: int = 0) -> str:
        if self.unresolved:
            # Value position: an absent function call yields undefined anyway.
            return "undefined"

        parts: list[str] = []
        if self.target is not None:
            parts.append(self.target.render())
        if self.threaded:
            parts.append("childthread" if self.childthread else "thread")

        if self.is_pointer and self.pointer is not None:
            callee = f"[[ {self.pointer.render()} ]]"
        elif self.namespace:
            callee = f"{self.namespace}::{self.name}"
        else:
            callee = self.name

        args = ", ".join(a.render() for a in self.args)
        parts.append(f"{callee}({args})")
        return " ".join(parts)


@dataclass
class UnaryOp(Node):
    op: str
    operand: Node
    postfix: bool = False
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield self.operand

    def render(self, indent: int = 0) -> str:
        operand = self.operand.render()
        if isinstance(self.operand, (BinaryOp, TernaryOp)):
            # `!( a && b )` is not `!a && b`.
            operand = _grouped(operand)
        return f"{operand}{self.op}" if self.postfix else f"{self.op}{operand}"


@dataclass
class BinaryOp(Node):
    op: str
    left: Node
    right: Node
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield self.left
        yield self.right

    def render(self, indent: int = 0) -> str:
        rank = _RANK.get(self.op, len(PRECEDENCE))
        return f"{_operand(self.left, rank, False)} {self.op} {_operand(self.right, rank, True)}"


@dataclass
class TernaryOp(Node):
    condition: Node
    if_true: Node
    if_false: Node
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield self.condition
        yield self.if_true
        yield self.if_false

    def render(self, indent: int = 0) -> str:
        condition = self.condition.render()
        if isinstance(self.condition, TernaryOp):
            condition = _grouped(condition)
        return f"{condition} ? {self.if_true.render()} : {self.if_false.render()}"


@dataclass
class Raw(Node):
    """
    A span the parser could not model.

    Keeping unparsed source as a node rather than failing means one exotic
    construct cannot lose an entire script. Any function containing a Raw node
    is reported as partially understood.
    """

    text: str
    line: int = 0

    def render(self, indent: int = 0) -> str:
        return self.text


# ---------------------------------------------------------------------------
# statements
# ---------------------------------------------------------------------------


@dataclass
class ExprStatement(Node):
    expr: Node
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield self.expr

    def render(self, indent: int = 0) -> str:
        expr = self.expr
        if isinstance(expr, Call) and expr.unresolved:
            # Statement position: drop it entirely, but leave the original in a
            # comment so the loss is visible when reading the ported script.
            pad = _pad(indent)
            callee = f"{expr.namespace}::{expr.name}" if expr.namespace else expr.name
            return (
                f"{pad}// codport: removed {callee}() -- {expr.unresolved}\n"
                f"{pad}// {expr.unresolved_consequence}"
            )
        return f"{_pad(indent)}{expr.render()};"


@dataclass
class Assignment(Node):
    target: Node
    value: Node
    op: str = "="
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield self.target
        yield self.value

    def render(self, indent: int = 0) -> str:
        return f"{_pad(indent)}{self.target.render()} {self.op} {self.value.render()};"


@dataclass
class Block(Node):
    statements: list[Node] = field(default_factory=list)
    line: int = 0

    def children(self) -> Iterator[Node]:
        return iter(self.statements)

    def render(self, indent: int = 0) -> str:
        lines = [f"{_pad(indent)}{{"]
        lines += [s.render(indent + 1) for s in self.statements]
        lines.append(f"{_pad(indent)}}}")
        return "\n".join(lines)


@dataclass
class If(Node):
    condition: Node
    then_branch: Node
    else_branch: Node | None = None
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield self.condition
        yield self.then_branch
        if self.else_branch is not None:
            yield self.else_branch

    def render(self, indent: int = 0) -> str:
        out = [f"{_pad(indent)}if ( {self.condition.render()} )"]
        out.append(_render_body(self.then_branch, indent))
        if self.else_branch is not None:
            out.append(f"{_pad(indent)}else")
            out.append(_render_body(self.else_branch, indent))
        return "\n".join(out)


@dataclass
class While(Node):
    condition: Node
    body: Node
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield self.condition
        yield self.body

    def render(self, indent: int = 0) -> str:
        return f"{_pad(indent)}while ( {self.condition.render()} )\n" + _render_body(
            self.body, indent
        )


@dataclass
class For(Node):
    init: Node | None
    condition: Node | None
    step: Node | None
    body: Node
    line: int = 0

    def children(self) -> Iterator[Node]:
        for part in (self.init, self.condition, self.step):
            if part is not None:
                yield part
        yield self.body

    def render(self, indent: int = 0) -> str:
        init = self.init.render().strip().rstrip(";") if self.init else ""
        cond = self.condition.render() if self.condition else ""
        step = self.step.render().strip().rstrip(";") if self.step else ""
        return f"{_pad(indent)}for ( {init}; {cond}; {step} )\n" + _render_body(self.body, indent)


@dataclass
class Foreach(Node):
    value_var: str
    collection: Node
    body: Node
    key_var: str = ""
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield self.collection
        yield self.body

    def render(self, indent: int = 0) -> str:
        vars_ = f"{self.key_var}, {self.value_var}" if self.key_var else self.value_var
        return f"{_pad(indent)}foreach ( {vars_} in {self.collection.render()} )\n" + _render_body(
            self.body, indent
        )


@dataclass
class SwitchCase(Node):
    values: list[Node] = field(default_factory=list)
    """Empty means `default:`."""
    statements: list[Node] = field(default_factory=list)
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield from self.values
        yield from self.statements

    def render(self, indent: int = 0) -> str:
        out: list[str] = []
        if self.values:
            out += [f"{_pad(indent)}case {v.render()}:" for v in self.values]
        else:
            out.append(f"{_pad(indent)}default:")
        out += [s.render(indent + 1) for s in self.statements]
        return "\n".join(out)


@dataclass
class Switch(Node):
    subject: Node
    cases: list[SwitchCase] = field(default_factory=list)
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield self.subject
        yield from self.cases

    def render(self, indent: int = 0) -> str:
        out = [f"{_pad(indent)}switch ( {self.subject.render()} )", f"{_pad(indent)}{{"]
        out += [c.render(indent + 1) for c in self.cases]
        out.append(f"{_pad(indent)}}}")
        return "\n".join(out)


@dataclass
class Return(Node):
    value: Node | None = None
    line: int = 0

    def children(self) -> Iterator[Node]:
        if self.value is not None:
            yield self.value

    def render(self, indent: int = 0) -> str:
        if self.value is None:
            return f"{_pad(indent)}return;"
        return f"{_pad(indent)}return {self.value.render()};"


@dataclass
class Wait(Node):
    duration: Node | None = None
    frame: bool = False
    """True for `waittillframeend`."""
    line: int = 0

    def children(self) -> Iterator[Node]:
        if self.duration is not None:
            yield self.duration

    def render(self, indent: int = 0) -> str:
        if self.frame:
            return f"{_pad(indent)}waittillframeend;"
        value = self.duration.render() if self.duration else "0.05"
        return f"{_pad(indent)}wait {value};"


@dataclass
class Break(Node):
    line: int = 0

    def render(self, indent: int = 0) -> str:
        return f"{_pad(indent)}break;"


@dataclass
class Continue(Node):
    line: int = 0

    def render(self, indent: int = 0) -> str:
        return f"{_pad(indent)}continue;"


@dataclass
class DevBlock(Node):
    """
    `/# ... #/`.

    Preserved as its own node because code inside only runs in developer
    builds. A builtin that appears only here is not evidence that the builtin
    works in a retail game.
    """

    body: list[Node] = field(default_factory=list)
    line: int = 0

    def children(self) -> Iterator[Node]:
        return iter(self.body)

    def render(self, indent: int = 0) -> str:
        out = [f"{_pad(indent)}/#"]
        out += [s.render(indent + 1) for s in self.body]
        out.append(f"{_pad(indent)}#/")
        return "\n".join(out)


@dataclass
class RawStatement(Node):
    text: str
    line: int = 0

    def render(self, indent: int = 0) -> str:
        return f"{_pad(indent)}{self.text}"


# ---------------------------------------------------------------------------
# top level
# ---------------------------------------------------------------------------


@dataclass
class Include(Node):
    path: str
    line: int = 0

    def render(self, indent: int = 0) -> str:
        return f"#include {self.path};"


@dataclass
class AnimTree(Node):
    name: str
    directive: str = "#using_animtree"
    line: int = 0

    def render(self, indent: int = 0) -> str:
        return f'{self.directive}("{self.name}");'


@dataclass
class FunctionDef(Node):
    name: str
    parameters: list[str] = field(default_factory=list)
    body: Block = field(default_factory=Block)
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield self.body

    @property
    def is_entry_point(self) -> bool:
        """Names the engine and Plutonium call by convention."""
        return self.name.lower() in ("main", "init")

    def calls(self) -> Iterator[Call]:
        for node in self.walk():
            if isinstance(node, Call):
                yield node

    def render(self, indent: int = 0) -> str:
        params = ", ".join(self.parameters)
        return f"{self.name}({params})\n" + self.body.render(indent)


@dataclass
class Script(Node):
    """One .gsc file."""

    path: str = ""
    includes: list[Include] = field(default_factory=list)
    animtrees: list[AnimTree] = field(default_factory=list)
    functions: list[FunctionDef] = field(default_factory=list)
    line: int = 0

    def children(self) -> Iterator[Node]:
        yield from self.includes
        yield from self.animtrees
        yield from self.functions

    def function(self, name: str) -> FunctionDef | None:
        lowered = name.lower()
        for f in self.functions:
            if f.name.lower() == lowered:
                return f
        return None

    def all_calls(self) -> Iterator[Call]:
        for f in self.functions:
            yield from f.calls()

    def render(self, indent: int = 0) -> str:
        parts: list[str] = []
        if self.includes:
            parts.append("\n".join(i.render() for i in self.includes))
        # `#using_animtree` governs the functions after it, up to the next one: each
        # declaration goes back before the first function that followed it. Hoisted
        # together, the last would govern every function and a script declaring two
        # trees would resolve half its animations against the wrong one.
        pending = sorted(self.animtrees, key=lambda a: a.line)
        if not all(a.line for a in pending) or not any(f.line for f in self.functions):
            if pending:
                parts.append("\n".join(a.render() for a in pending))
            pending = []
        for f in self.functions:
            while pending and f.line and pending[0].line < f.line:
                parts.append(pending.pop(0).render())
            parts.append(f.render())
        if pending:
            parts.append("\n".join(a.render() for a in pending))
        return "\n\n".join(parts) + "\n"


def _render_body(node: Node, indent: int) -> str:
    """Braced bodies stay at the parent's indent; single statements indent in."""
    if isinstance(node, Block):
        return node.render(indent)
    text = node.render(indent + 1)
    # A lone statement that rendered to comments only (a call the target lacks, removed) would leave the
    # if/else/loop with no statement at all: `if ( x )` followed by `}` fails to compile (zombie_coast as a
    # multiplayer map: zombie_coast_amb.gsc, "syntax error, unexpected }"). It keeps an empty block.
    if all(not line.strip() or line.strip().startswith("//") for line in text.splitlines()):
        return f"{_pad(indent)}{{\n{text}\n{_pad(indent)}}}"
    return text


def count_nodes(root: Node) -> dict[str, int]:
    """Node-type histogram. Used by the script-conversion report."""
    out: dict[str, int] = {}
    for node in root.walk():
        key = type(node).__name__
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))
