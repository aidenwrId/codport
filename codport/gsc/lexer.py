"""
GSC lexer.

The first half of "create an AST rather than performing simple text
replacement". Everything downstream depends on this being right, because the
whole point of parsing is that a translator must be able to tell these apart:

    playFx(level._effect["fire"], org);      // a call worth translating
    print("call playFx to start the fire");  // a string that must not change
    /# playFx(debugFx, org); #/              // a developer block

A regex cannot. A lexer can.

Two GSC-specific details the lexer has to get right:

  * `/# ... #/` is a **developer block**. Code inside runs only in developer
    mode, so a builtin used only there is not proof the builtin works in
    retail. The lexer keeps these as distinct tokens so the translator can
    treat their contents differently.

  * `maps\\_utility::function` uses a backslash path and a `::` qualifier.
    Backslash is a path separator here, never an escape.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass


class TokenType(enum.StrEnum):
    IDENT = "ident"
    NUMBER = "number"
    STRING = "string"
    ISTRING = "istring"
    """&"localised" -- a localisation lookup, not a plain string."""
    PATH = "path"
    """maps\\_utility -- a script path used before :: or in #include."""
    PUNCT = "punct"
    DIRECTIVE = "directive"
    """#include, #using_animtree, #animtree"""
    DEV_BLOCK_START = "dev_start"
    DEV_BLOCK_END = "dev_end"
    COMMENT = "comment"
    EOF = "eof"


#: Multi-character operators, longest first so `>>=` beats `>>` beats `>`.
OPERATORS: tuple[str, ...] = (
    "<<=", ">>=", "...",
    "==", "!=", "<=", ">=", "&&", "||", "++", "--",
    "+=", "-=", "*=", "/=", "%=", "|=", "&=", "^=", "<<", ">>", "::",
    "(", ")", "{", "}", "[", "]", ";", ",", ".", "=", "+", "-", "*", "/", "%",
    "<", ">", "!", "&", "|", "^", "~", "?", ":", "#", "@",
)

KEYWORDS: frozenset[str] = frozenset({
    "if", "else", "while", "for", "foreach", "in", "switch", "case", "default",
    "break", "continue", "return", "thread", "wait", "waittill", "waittillframeend",
    "waittillmatch", "notify", "endon", "self", "level", "game", "true", "false",
    "undefined", "size", "anim", "childthread", "breakpoint", "assert", "profilestart",
    "profilestop", "waitframe",
})


@dataclass(slots=True)
class Token:
    type: TokenType
    value: str
    line: int
    column: int
    #: True when this token sits inside a `/# ... #/` developer block.
    in_dev_block: bool = False

    def is_punct(self, *values: str) -> bool:
        return self.type is TokenType.PUNCT and self.value in values

    def is_ident(self, *values: str) -> bool:
        return self.type is TokenType.IDENT and self.value.lower() in {v.lower() for v in values}

    def is_keyword(self) -> bool:
        return self.type is TokenType.IDENT and self.value.lower() in KEYWORDS

    def __repr__(self) -> str:
        return f"{self.type}({self.value!r})@{self.line}:{self.column}"


class LexError(Exception):
    def __init__(self, message: str, line: int, column: int) -> None:
        super().__init__(f"{message} at line {line}, column {column}")
        self.line = line
        self.column = column


class Lexer:
    """
    Produces a token stream.

    Comments are dropped by default but developer-block markers never are: they
    carry meaning the translator needs.
    """

    def __init__(self, source: str, *, keep_comments: bool = False) -> None:
        self.source = source
        self.keep_comments = keep_comments
        self.pos = 0
        self.line = 1
        self.column = 1
        self.dev_depth = 0

    # ---- driver ----------------------------------------------------------

    def tokenize(self) -> list[Token]:
        tokens: list[Token] = []
        while True:
            token = self._next()
            if token is None:
                continue
            tokens.append(token)
            if token.type is TokenType.EOF:
                break
        return tokens

    # ---- character helpers ----------------------------------------------

    def _peek(self, offset: int = 0) -> str:
        index = self.pos + offset
        return self.source[index] if index < len(self.source) else ""

    def _advance(self, count: int = 1) -> str:
        text = self.source[self.pos:self.pos + count]
        for ch in text:
            if ch == "\n":
                self.line += 1
                self.column = 1
            else:
                self.column += 1
        self.pos += count
        return text

    def _starts_with(self, text: str) -> bool:
        return self.source.startswith(text, self.pos)

    def _make(self, type_: TokenType, value: str, line: int, column: int) -> Token:
        return Token(type_, value, line, column, in_dev_block=self.dev_depth > 0)

    # ---- scanner ---------------------------------------------------------

    def _next(self) -> Token | None:
        self._skip_whitespace()

        if self.pos >= len(self.source):
            return self._make(TokenType.EOF, "", self.line, self.column)

        line, column = self.line, self.column
        ch = self._peek()

        # Developer blocks must be checked before comments: `/#` would
        # otherwise be read as the start of nothing, and `#/` as punctuation.
        if self._starts_with("/#"):
            self._advance(2)
            self.dev_depth += 1
            return Token(TokenType.DEV_BLOCK_START, "/#", line, column, in_dev_block=True)

        if self._starts_with("#/"):
            self._advance(2)
            token = Token(TokenType.DEV_BLOCK_END, "#/", line, column, in_dev_block=True)
            self.dev_depth = max(0, self.dev_depth - 1)
            return token

        if self._starts_with("//"):
            return self._comment_line(line, column)

        if self._starts_with("/*"):
            return self._comment_block(line, column)

        if ch == '"':
            return self._string(line, column)

        if ch == "&" and self._peek(1) == '"':
            self._advance()
            token = self._string(line, column)
            return self._make(TokenType.ISTRING, token.value, line, column)

        if ch.isdigit() or (ch == "." and self._peek(1).isdigit()):
            return self._number(line, column)

        if ch.isalpha() or ch == "_":
            return self._identifier_or_path(line, column)

        if ch == "#":
            return self._directive(line, column)

        for op in OPERATORS:
            if self._starts_with(op):
                self._advance(len(op))
                return self._make(TokenType.PUNCT, op, line, column)

        raise LexError(f"unexpected character {ch!r}", line, column)

    def _skip_whitespace(self) -> None:
        while self.pos < len(self.source) and self._peek() in " \t\r\n":
            self._advance()

    def _comment_line(self, line: int, column: int) -> Token | None:
        start = self.pos
        while self.pos < len(self.source) and self._peek() != "\n":
            self._advance()
        text = self.source[start:self.pos]
        return self._make(TokenType.COMMENT, text, line, column) if self.keep_comments else None

    def _comment_block(self, line: int, column: int) -> Token | None:
        start = self.pos
        self._advance(2)
        while self.pos < len(self.source) and not self._starts_with("*/"):
            self._advance()
        if self._starts_with("*/"):
            self._advance(2)
        else:
            raise LexError("unterminated block comment", line, column)
        text = self.source[start:self.pos]
        return self._make(TokenType.COMMENT, text, line, column) if self.keep_comments else None

    def _string(self, line: int, column: int) -> Token:
        self._advance()  # opening quote
        chars: list[str] = []
        while True:
            if self.pos >= len(self.source):
                raise LexError("unterminated string", line, column)
            ch = self._peek()
            if ch == "\\":
                # Inside a string literal, backslash IS an escape -- unlike in
                # a script path, where it is a separator.
                self._advance()
                nxt = self._advance()
                chars.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
                continue
            if ch == '"':
                self._advance()
                break
            if ch == "\n":
                raise LexError("newline inside string literal", self.line, self.column)
            chars.append(self._advance())
        return self._make(TokenType.STRING, "".join(chars), line, column)

    def _number(self, line: int, column: int) -> Token:
        start = self.pos
        if self._starts_with("0x") or self._starts_with("0X"):
            self._advance(2)
            while self._peek() in "0123456789abcdefABCDEF":
                self._advance()
        else:
            seen_dot = False
            while True:
                ch = self._peek()
                if ch.isdigit():
                    self._advance()
                elif ch == "." and not seen_dot and self._peek(1) != ".":
                    seen_dot = True
                    self._advance()
                elif ch in "eE" and self._peek(1) in "+-0123456789":
                    self._advance(2)
                else:
                    break
        return self._make(TokenType.NUMBER, self.source[start:self.pos], line, column)

    def _identifier_or_path(self, line: int, column: int) -> Token:
        start = self.pos
        while True:
            ch = self._peek()
            if ch.isalnum() or ch == "_":
                self._advance()
            elif ch == "\\" and (self._peek(1).isalnum() or self._peek(1) == "_"):
                # A backslash here is a script path separator: maps\_utility.
                self._advance()
            else:
                break
        text = self.source[start:self.pos]
        kind = TokenType.PATH if "\\" in text else TokenType.IDENT
        return self._make(kind, text, line, column)

    def _directive(self, line: int, column: int) -> Token:
        start = self.pos
        self._advance()  # '#'
        while self._peek().isalnum() or self._peek() == "_":
            self._advance()
        text = self.source[start:self.pos]
        if len(text) == 1:
            # A bare '#' is punctuation (it appears in animtree syntax).
            return self._make(TokenType.PUNCT, "#", line, column)
        return self._make(TokenType.DIRECTIVE, text, line, column)


def tokenize(source: str, *, keep_comments: bool = False) -> list[Token]:
    return Lexer(source, keep_comments=keep_comments).tokenize()
