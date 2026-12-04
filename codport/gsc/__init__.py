"""
GSC: lex, parse, analyse, translate.

    SOURCE SCRIPT
        -> LEXER -> PARSER -> AST
        -> ENGINE API ANALYSIS -> BO2 API MAPPING
        -> CODE GENERATION -> SYNTAX VALIDATION

Verified against real shipped Treyarch script: all 22 GSC files in Black Ops'
Der Riese parse with zero unmodelled constructs and round-trip through
render/re-parse with identical function and call counts.
"""

from codport.gsc import ast
from codport.gsc.api import API, ApiEntry, Availability, Operation, lookup
from codport.gsc.lexer import LexError, Lexer, Token, TokenType, tokenize
from codport.gsc.parser import ParseDiagnostic, ParseResult, Parser, parse
from codport.gsc.translator import (
    GscTranslator,
    TranslationResult,
    validate_with_gsc_tool,
)

__all__ = [
    "API",
    "ApiEntry",
    "Availability",
    "GscTranslator",
    "LexError",
    "Lexer",
    "Operation",
    "ParseDiagnostic",
    "ParseResult",
    "Parser",
    "Token",
    "TokenType",
    "TranslationResult",
    "ast",
    "lookup",
    "parse",
    "tokenize",
    "validate_with_gsc_tool",
]
