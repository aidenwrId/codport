"""
GSC parser.

Recursive descent, producing the AST in `codport.gsc.ast`.

Two design decisions worth stating:

**Method calls drive the grammar.** GSC writes `ent setModel("x")` with no
punctuation between the receiver and the call. So after parsing any primary
expression, an identifier followed by `(` means the expression we just parsed
was a receiver. That single rule is what makes `self`, `level` and arbitrary
entity expressions all work uniformly.

**Parse errors are contained, not fatal.** If a construct cannot be modelled,
the parser consumes to the end of the statement and stores a `Raw` node rather
than abandoning the file. One exotic line must not cost the other four hundred
that translate perfectly -- but every Raw node is counted and reported, so
"partially understood" is never silently presented as "converted".
"""

from __future__ import annotations

from dataclasses import dataclass, field

from codport.gsc import ast
from codport.gsc.lexer import LexError, Token, TokenType, tokenize

#: Binary operator precedence, loosest first. Shared with rendering, which uses it to restore
#: the parentheses a parse discards.
PRECEDENCE = ast.PRECEDENCE

ASSIGN_OPS: frozenset[str] = frozenset(
    {"=", "+=", "-=", "*=", "/=", "%=", "|=", "&=", "^=", "<<=", ">>="}
)

#: Identifiers that begin a statement and are not calls.
STATEMENT_KEYWORDS: frozenset[str] = frozenset(
    {"if", "while", "for", "foreach", "switch", "return", "wait", "waittillframeend",
     "break", "continue", "waitframe"}
)

#: Keywords that cannot be a method name, so `expr KEYWORD` never starts a
#: method call.
#:
#: This is deliberately NOT the full keyword set. `waittill`, `notify` and
#: `endon` are keywords that are *also* methods called on an entity:
#:
#:     wnuen_bridge waittill( "rotatedone" );
#:
#: Treating them as unusable method names splits that into two statements --
#: `wnuen_bridge;` followed by `waittill(...)` -- which is both wrong and
#: syntactically invalid. Only genuine control flow belongs here.
METHOD_BLOCKERS: frozenset[str] = frozenset(
    {"if", "else", "while", "for", "foreach", "in", "switch", "case", "default",
     "break", "continue", "return", "wait", "waittillframeend", "waitframe"}
)


@dataclass
class ParseDiagnostic:
    message: str
    line: int
    column: int = 0
    severity: str = "error"

    def __str__(self) -> str:
        return f"line {self.line}: {self.message}"


@dataclass
class ParseResult:
    script: ast.Script
    diagnostics: list[ParseDiagnostic] = field(default_factory=list)
    raw_nodes: int = 0

    @property
    def ok(self) -> bool:
        return not any(d.severity == "error" for d in self.diagnostics)

    @property
    def fully_understood(self) -> bool:
        return self.ok and self.raw_nodes == 0


class Parser:
    def __init__(self, tokens: list[Token], path: str = "") -> None:
        self.tokens = tokens
        self.pos = 0
        self.path = path
        self.diagnostics: list[ParseDiagnostic] = []
        self.raw_nodes = 0

    # ---- token helpers ---------------------------------------------------

    @property
    def current(self) -> Token:
        return self.tokens[self.pos]

    def peek(self, offset: int = 1) -> Token:
        index = min(self.pos + offset, len(self.tokens) - 1)
        return self.tokens[index]

    def at_end(self) -> bool:
        return self.current.type is TokenType.EOF

    def advance(self) -> Token:
        token = self.current
        if not self.at_end():
            self.pos += 1
        return token

    def accept_punct(self, *values: str) -> Token | None:
        if self.current.is_punct(*values):
            return self.advance()
        return None

    def expect_punct(self, value: str) -> Token:
        if self.current.is_punct(value):
            return self.advance()
        self.error(f"expected {value!r}, found {self.current.value!r}")
        return self.current

    def accept_ident(self, *values: str) -> Token | None:
        if self.current.is_ident(*values):
            return self.advance()
        return None

    def error(self, message: str, severity: str = "error") -> None:
        self.diagnostics.append(
            ParseDiagnostic(message, self.current.line, self.current.column, severity)
        )

    # ---- entry point -----------------------------------------------------

    def parse(self) -> ParseResult:
        script = ast.Script(path=self.path)

        while not self.at_end():
            token = self.current

            if token.type is TokenType.DIRECTIVE:
                self._directive(script)
                continue

            if token.type is TokenType.DEV_BLOCK_START:
                # A developer block at file scope wraps whole functions.
                self.advance()
                continue
            if token.type is TokenType.DEV_BLOCK_END:
                self.advance()
                continue

            if token.type is TokenType.IDENT and self.peek().is_punct("("):
                func = self._function_def()
                if func is not None:
                    script.functions.append(func)
                continue

            # Anything else at file scope is unexpected; skip it but say so.
            self.error(f"unexpected {token.value!r} at file scope", severity="warning")
            self.advance()

        return ParseResult(script=script, diagnostics=self.diagnostics, raw_nodes=self.raw_nodes)

    def _directive(self, script: ast.Script) -> None:
        token = self.advance()
        name = token.value.lower()

        if name == "#include":
            path = self.advance()
            self.accept_punct(";")
            script.includes.append(ast.Include(path=path.value, line=token.line))
            return

        if name in ("#using_animtree", "#animtree"):
            self.accept_punct("(")
            value = self.advance()
            self.accept_punct(")")
            self.accept_punct(";")
            script.animtrees.append(
                ast.AnimTree(name=value.value, directive=name, line=token.line)
            )
            return

        self.error(f"unknown directive {token.value!r}", severity="warning")
        while not self.at_end() and not self.current.is_punct(";"):
            self.advance()
        self.accept_punct(";")

    def _function_def(self) -> ast.FunctionDef | None:
        name_token = self.advance()
        self.expect_punct("(")

        parameters: list[str] = []
        if not self.current.is_punct(")"):
            while True:
                if self.current.type is TokenType.IDENT:
                    parameters.append(self.advance().value)
                else:
                    self.error(f"expected parameter name, found {self.current.value!r}")
                    self.advance()
                if not self.accept_punct(","):
                    break
        self.expect_punct(")")

        if not self.current.is_punct("{"):
            self.error(f"expected function body for {name_token.value!r}")
            return None

        body = self._block()
        return ast.FunctionDef(
            name=name_token.value, parameters=parameters, body=body, line=name_token.line
        )

    # ---- statements ------------------------------------------------------

    def _block(self) -> ast.Block:
        start = self.expect_punct("{")
        block = ast.Block(line=start.line)
        while not self.at_end() and not self.current.is_punct("}"):
            statement = self._statement()
            if statement is not None:
                block.statements.append(statement)
        self.expect_punct("}")
        return block

    def _statement(self) -> ast.Node | None:
        token = self.current

        if token.is_punct("{"):
            return self._block()
        if token.is_punct(";"):
            self.advance()
            return None
        if token.type is TokenType.DEV_BLOCK_START:
            return self._dev_block()
        if token.type is TokenType.DEV_BLOCK_END:
            self.advance()
            return None

        if token.type is TokenType.IDENT:
            lowered = token.value.lower()
            if lowered == "if":
                return self._if()
            if lowered == "while":
                return self._while()
            if lowered == "for":
                return self._for()
            if lowered == "foreach":
                return self._foreach()
            if lowered == "switch":
                return self._switch()
            if lowered == "return":
                return self._return()
            if lowered in ("wait", "waitframe"):
                return self._wait()
            if lowered == "waittillframeend":
                self.advance()
                self.accept_punct(";")
                return ast.Wait(frame=True, line=token.line)
            if lowered == "break":
                self.advance()
                self.accept_punct(";")
                return ast.Break(line=token.line)
            if lowered == "continue":
                self.advance()
                self.accept_punct(";")
                return ast.Continue(line=token.line)
            if lowered in ("case", "default"):
                # Reached only when a switch body is malformed.
                self.error("case outside switch", severity="warning")
                self.advance()
                return None

        return self._expression_statement()

    def _dev_block(self) -> ast.DevBlock:
        start = self.advance()
        block = ast.DevBlock(line=start.line)
        while not self.at_end() and self.current.type is not TokenType.DEV_BLOCK_END:
            statement = self._statement()
            if statement is not None:
                block.body.append(statement)
        if self.current.type is TokenType.DEV_BLOCK_END:
            self.advance()
        return block

    def _if(self) -> ast.Node:
        start = self.advance()
        self.expect_punct("(")
        condition = self._expression()
        self.expect_punct(")")
        then_branch = self._statement() or ast.Block()
        else_branch = None
        if self.accept_ident("else"):
            else_branch = self._statement() or ast.Block()
        return ast.If(
            condition=condition, then_branch=then_branch, else_branch=else_branch, line=start.line
        )

    def _while(self) -> ast.Node:
        start = self.advance()
        self.expect_punct("(")
        condition = self._expression()
        self.expect_punct(")")
        body = self._statement() or ast.Block()
        return ast.While(condition=condition, body=body, line=start.line)

    def _for(self) -> ast.Node:
        start = self.advance()
        self.expect_punct("(")

        init = None if self.current.is_punct(";") else self._simple_statement()
        self.accept_punct(";")

        condition = None if self.current.is_punct(";") else self._expression()
        self.expect_punct(";")

        step = None if self.current.is_punct(")") else self._simple_statement()
        self.expect_punct(")")

        body = self._statement() or ast.Block()
        return ast.For(init=init, condition=condition, step=step, body=body, line=start.line)

    def _foreach(self) -> ast.Node:
        start = self.advance()
        self.expect_punct("(")

        first = self.advance().value
        key_var = ""
        value_var = first
        if self.accept_punct(","):
            key_var = first
            value_var = self.advance().value

        if not self.accept_ident("in"):
            self.error("expected 'in' in foreach")
        collection = self._expression()
        self.expect_punct(")")
        body = self._statement() or ast.Block()
        return ast.Foreach(
            value_var=value_var,
            key_var=key_var,
            collection=collection,
            body=body,
            line=start.line,
        )

    def _switch(self) -> ast.Node:
        start = self.advance()
        self.expect_punct("(")
        subject = self._expression()
        self.expect_punct(")")
        self.expect_punct("{")

        node = ast.Switch(subject=subject, line=start.line)
        current: ast.SwitchCase | None = None

        while not self.at_end() and not self.current.is_punct("}"):
            if self.current.is_ident("case"):
                label = self.advance()
                value = self._expression()
                self.expect_punct(":")
                # Consecutive labels share one body: `case 1: case 2: ...`
                if current is not None and not current.statements:
                    current.values.append(value)
                else:
                    current = ast.SwitchCase(values=[value], line=label.line)
                    node.cases.append(current)
                continue

            if self.current.is_ident("default"):
                label = self.advance()
                self.expect_punct(":")
                current = ast.SwitchCase(values=[], line=label.line)
                node.cases.append(current)
                continue

            statement = self._statement()
            if statement is None:
                continue
            if current is None:
                self.error("statement before first case label", severity="warning")
                current = ast.SwitchCase(values=[], line=statement.line)
                node.cases.append(current)
            current.statements.append(statement)

        self.expect_punct("}")
        return node

    def _return(self) -> ast.Node:
        start = self.advance()
        if self.accept_punct(";"):
            return ast.Return(line=start.line)
        value = self._expression()
        self.accept_punct(";")
        return ast.Return(value=value, line=start.line)

    def _wait(self) -> ast.Node:
        start = self.advance()
        if self.current.is_punct(";"):
            self.advance()
            return ast.Wait(line=start.line)
        duration = self._expression()
        self.accept_punct(";")
        return ast.Wait(duration=duration, line=start.line)

    def _expression_statement(self) -> ast.Node | None:
        start_pos = self.pos
        try:
            node = self._simple_statement()
        except _Unparseable:
            return self._recover(start_pos)
        self.accept_punct(";")
        return node

    def _simple_statement(self) -> ast.Node:
        """An assignment or a bare expression, without the trailing semicolon."""
        line = self.current.line
        expr = self._expression()

        if self.current.type is TokenType.PUNCT and self.current.value in ASSIGN_OPS:
            op = self.advance().value
            value = self._expression()
            return ast.Assignment(target=expr, value=value, op=op, line=line)

        return ast.ExprStatement(expr=expr, line=line)

    def _recover(self, start_pos: int) -> ast.Node:
        """
        Salvage an unparseable statement as raw text.

        Consumes to the next `;` at brace depth zero so the parser resynchronises
        at a statement boundary rather than mid-expression.
        """
        self.pos = start_pos
        line = self.current.line
        pieces: list[str] = []
        depth = 0

        while not self.at_end():
            token = self.current
            if token.is_punct("{", "(", "["):
                depth += 1
            elif token.is_punct("}", ")", "]"):
                if depth == 0:
                    break
                depth -= 1
            elif token.is_punct(";") and depth == 0:
                self.advance()
                break
            pieces.append(token.value)
            self.advance()

        self.raw_nodes += 1
        self.error(
            "statement could not be parsed and was preserved verbatim", severity="warning"
        )
        return ast.RawStatement(text=" ".join(pieces) + ";", line=line)

    # ---- expressions -----------------------------------------------------

    def _expression(self) -> ast.Node:
        return self._ternary()

    def _ternary(self) -> ast.Node:
        condition = self._binary(0)
        if self.accept_punct("?"):
            if_true = self._expression()
            self.expect_punct(":")
            if_false = self._expression()
            return ast.TernaryOp(
                condition=condition, if_true=if_true, if_false=if_false, line=condition.line
            )
        return condition

    def _binary(self, level: int) -> ast.Node:
        if level >= len(PRECEDENCE):
            return self._unary()

        left = self._binary(level + 1)
        while self.current.type is TokenType.PUNCT and self.current.value in PRECEDENCE[level]:
            op = self.advance().value
            right = self._binary(level + 1)
            left = ast.BinaryOp(op=op, left=left, right=right, line=left.line)
        return left

    def _unary(self) -> ast.Node:
        token = self.current
        if token.is_punct("!", "-", "~", "++", "--"):
            op = self.advance().value
            operand = self._unary()
            return ast.UnaryOp(op=op, operand=operand, line=token.line)
        return self._postfix()

    def _postfix(self) -> ast.Node:
        node = self._primary()

        while True:
            token = self.current

            if token.is_punct("."):
                self.advance()
                name = self.advance().value
                node = ast.FieldAccess(target=node, field_name=name, line=token.line)
                continue

            if token.is_punct("["):
                # `[[` is a function-pointer call, not an index.
                if self.peek().is_punct("["):
                    node = self._pointer_call(node)
                    continue
                self.advance()
                index = self._expression()
                self.expect_punct("]")
                node = ast.IndexAccess(target=node, index=index, line=token.line)
                continue

            if token.is_punct("++", "--"):
                self.advance()
                node = ast.UnaryOp(op=token.value, operand=node, postfix=True, line=token.line)
                continue

            # Method call: `ent doThing()` / `ent waittill("x")`.
            if (
                token.type in (TokenType.IDENT, TokenType.PATH)
                and token.value.lower() not in METHOD_BLOCKERS
            ):
                call = self._try_call_after(node)
                if call is not None:
                    node = call
                    continue

            if token.is_ident("thread", "childthread"):
                call = self._try_call_after(node)
                if call is not None:
                    node = call
                    continue

            break

        return node

    def _try_call_after(self, receiver: ast.Node) -> ast.Node | None:
        """
        Parse `receiver name(args)` if that is what follows.

        Returns None and rewinds when it is not, so an ordinary expression
        followed by an unrelated identifier is left alone.
        """
        saved = self.pos
        threaded = False
        childthread = False

        if self.current.is_ident("thread"):
            self.advance()
            threaded = True
        elif self.current.is_ident("childthread"):
            self.advance()
            threaded = childthread = True

        if self.current.is_punct("[") and self.peek().is_punct("["):
            call = self._pointer_call(receiver)
            call.threaded = threaded
            call.childthread = childthread
            return call

        if self.current.type not in (TokenType.IDENT, TokenType.PATH):
            self.pos = saved
            return None

        name_token = self.advance()
        namespace = ""
        name = name_token.value

        if self.accept_punct("::"):
            namespace = name
            name = self.advance().value

        if not self.current.is_punct("("):
            self.pos = saved
            return None

        args = self._arguments()
        return ast.Call(
            name=name,
            namespace=namespace,
            args=args,
            target=receiver,
            threaded=threaded,
            childthread=childthread,
            line=name_token.line,
        )

    def _pointer_call(self, receiver: ast.Node | None) -> ast.Call:
        line = self.current.line
        self.expect_punct("[")
        self.expect_punct("[")
        pointer = self._expression()
        self.expect_punct("]")
        self.expect_punct("]")
        args = self._arguments() if self.current.is_punct("(") else []
        return ast.Call(
            name="",
            args=args,
            target=receiver,
            is_pointer=True,
            pointer=pointer,
            line=line,
        )

    def _arguments(self) -> list[ast.Node]:
        self.expect_punct("(")
        args: list[ast.Node] = []
        if not self.current.is_punct(")"):
            while True:
                args.append(self._expression())
                if not self.accept_punct(","):
                    break
        self.expect_punct(")")
        return args

    def _primary(self) -> ast.Node:
        token = self.current

        if token.type is TokenType.NUMBER:
            self.advance()
            return ast.Literal(value=token.value, kind="number", line=token.line)

        if token.type is TokenType.STRING:
            self.advance()
            return ast.Literal(value=token.value, kind="string", line=token.line)

        if token.type is TokenType.ISTRING:
            self.advance()
            return ast.Literal(value=token.value, kind="istring", line=token.line)

        if token.is_punct("("):
            return self._paren_or_vector()

        if token.is_punct("["):
            if self.peek().is_punct("]"):
                self.advance()
                self.advance()
                return ast.ArrayLiteral(line=token.line)
            if self.peek().is_punct("["):
                return self._pointer_call(None)
            self.error("unexpected '[' in expression")
            self.advance()
            return ast.Raw(text="[", line=token.line)

        if token.is_punct("::"):
            self.advance()
            name = self.advance().value
            return ast.FunctionRef(namespace="", name=name, line=token.line)

        # `%anim_name` is an animtree reference, not modulo. Only valid here in
        # value position; `a % b` still reaches the binary-operator rule.
        if token.is_punct("%") and self.peek().type in (TokenType.IDENT, TokenType.PATH):
            self.advance()
            name = self.advance().value
            return ast.AnimRef(name=name, line=token.line)

        if token.type in (TokenType.IDENT, TokenType.PATH):
            return self._identifier_expression()

        # `#name` in value position is a canonical string hash (a dvar or
        # notify name), except `#animtree` which is a directive used as a
        # value. Both arrive here as DIRECTIVE tokens; HashRef decides how to
        # spell each one for the destination engine.
        if token.type is TokenType.DIRECTIVE:
            self.advance()
            return ast.HashRef(name=token.value.lstrip("#"), line=token.line)

        # `#"name"` is the quoted hash form. The lexer emits it as PUNCT '#'
        # followed by a STRING, because the '#' has no identifier directly
        # after it. Rebuilding it as a bare `#name` silently dropped the
        # quotes and produced GSC that would not compile.
        if token.is_punct("#"):
            self.advance()
            if self.current.type is TokenType.STRING:
                name = self.advance().value
                return ast.HashRef(name=name, line=token.line)
            name = self.advance().value if not self.at_end() else ""
            return ast.HashRef(name=name, line=token.line)

        self.error(f"unexpected token {token.value!r} in expression")
        raise _Unparseable()

    def _paren_or_vector(self) -> ast.Node:
        start = self.advance()
        first = self._expression()

        if self.accept_punct(","):
            components = [first, self._expression()]
            if self.accept_punct(","):
                components.append(self._expression())
            self.expect_punct(")")
            return ast.Vector(components=components, line=start.line)

        self.expect_punct(")")
        return first

    def _identifier_expression(self) -> ast.Node:
        token = self.advance()
        name = token.value
        namespace = ""

        if self.accept_punct("::"):
            namespace = name
            name = self.advance().value
            if self.current.is_punct("("):
                return ast.Call(
                    name=name,
                    namespace=namespace,
                    args=self._arguments(),
                    line=token.line,
                )
            return ast.FunctionRef(namespace=namespace, name=name, line=token.line)

        if self.current.is_punct("("):
            return ast.Call(name=name, args=self._arguments(), line=token.line)

        # `thread foo()` with no receiver.
        if name.lower() in ("thread", "childthread"):
            call = self._try_call_after(None)
            if call is not None:
                call.threaded = True
                call.childthread = name.lower() == "childthread"
                call.target = None
                return call

        lowered = name.lower()
        if lowered in ("true", "false"):
            return ast.Literal(value=lowered, kind="bool", line=token.line)
        if lowered == "undefined":
            return ast.Literal(value="undefined", kind="undefined", line=token.line)

        return ast.Identifier(name=name, line=token.line)


class _Unparseable(Exception):
    """Internal signal that the current statement needs raw recovery."""


def parse(source: str, path: str = "") -> ParseResult:
    """Parse GSC source. Never raises on malformed input."""
    try:
        tokens = tokenize(source.rstrip("\x00\r\n\t "))
    except LexError as exc:
        return ParseResult(
            script=ast.Script(path=path),
            diagnostics=[ParseDiagnostic(str(exc), exc.line, exc.column)],
        )
    return Parser(tokens, path=path).parse()
