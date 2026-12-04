"""
CODIR script.

The GSC dialect is shared in outline across every Call of Duty generation but
the *engine API* is not: builtins are added, removed and renamed, include paths
move, and whole subsystems (zombie mode, AI, HUD) are rewritten between titles.

So a script is carried as source text plus an analysis: what it defines, what
it calls, what it includes, what it touches in the world. Translation is an AST
rewrite driven by that analysis (see codport.gsc), never a text substitution --
`maps\\_zombiemode::init` and a string literal containing the same characters
must not be treated the same way, and regex cannot tell them apart.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any

from codport.codir.common import CodirAsset


class ScriptKind(enum.StrEnum):
    GSC = "gsc"
    """Server script."""
    CSC = "csc"
    """Client script. T5 and later."""
    GSH = "gsh"
    """Header / include."""
    ANIMTREE = "atr"
    RAWFILE = "rawfile"
    """Something else shipped in the rawfile asset type: csv, vision, etc."""


class ScriptDomain(enum.StrEnum):
    """
    Roughly what the script is responsible for.

    Drives how aggressively the translator is allowed to rewrite it: a map's
    own logic is worth translating, whereas a copy of the engine's zombie-mode
    library should be replaced with BO2's own version rather than ported.
    """

    MAP_LOGIC = "map_logic"
    MAP_FX = "map_fx"
    MAP_ART = "map_art"
    CREATE_FX = "create_fx"
    GAMEMODE_LIBRARY = "gamemode_library"
    ANIMSCRIPT = "animscript"
    CHARACTER = "character"
    WEAPON = "weapon"
    #: A weapon's own behaviour script, `_zombiemode_weap_<name>` (the V-R11, Scavenger, sickle,
    #: dolls, crossbow): the weapon is carried (codport.convert.t5_weapons) and Black Ops II has
    #: no script of its own for it, so it is translated like the map's own logic.
    WEAPON_LOGIC = "weapon_logic"
    CLIENT = "client"
    UNKNOWN = "unknown"


def classify_script(path: str) -> ScriptDomain:
    """
    Classify by the path convention every COD title shares.

    Client scripts are classified by their *role*, not by the fact that they
    are client scripts. `clientscripts/mp/` mirrors `maps/mp/` file for file,
    so the client half of a map's FX script is CREATE_FX just as the server
    half is, and `clientscripts/mp/_utility.csc` is a GAMEMODE_LIBRARY for the
    same reason `maps/mp/_utility.gsc` is. Returning CLIENT for every `.csc`
    loses that distinction -- and since SKIP_DOMAINS is the only thing actually
    skipped, it would embed a copy of Black Ops II's own client library and
    override it.
    """
    p = path.replace("\\", "/").lower()

    # `clientscripts/mp/x.csc` is the client half of `maps/mp/x.gsc`. Rewrite
    # to the server-side shape and fall through to the shared rules.
    if p.startswith("clientscripts/"):
        p = "maps/" + p[len("clientscripts/"):]

    stem = p.rsplit("/", 1)[-1].rsplit(".", 1)[0]

    if "/createfx/" in p:
        return ScriptDomain.CREATE_FX
    if "/createart/" in p or stem.endswith("_art"):
        return ScriptDomain.MAP_ART
    if "animscripts/" in p:
        return ScriptDomain.ANIMSCRIPT
    if "character/" in p or "/char_" in p:
        return ScriptDomain.CHARACTER
    if stem.startswith("_zombiemode_weap_"):
        return ScriptDomain.WEAPON_LOGIC
    if "/weapons/" in p or "weapon" in stem:
        return ScriptDomain.WEAPON
    # A leading underscore is the engine's marker for a shared library, on the
    # client side as much as the server side.
    if stem.startswith("_"):
        return ScriptDomain.GAMEMODE_LIBRARY
    if stem.endswith("_fx"):
        return ScriptDomain.MAP_FX
    if p.startswith("maps/"):
        return ScriptDomain.MAP_LOGIC
    return ScriptDomain.UNKNOWN


@dataclass(slots=True)
class FunctionInfo:
    """One function definition found in the script."""

    name: str
    line: int = 0
    parameters: list[str] = field(default_factory=list)
    is_entry_point: bool = False
    """main/init/Main/Init -- the engine calls these by name."""
    threaded_calls: int = 0
    wait_calls: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "line": self.line,
            "parameters": self.parameters,
            "is_entry_point": self.is_entry_point,
            "threaded_calls": self.threaded_calls,
            "wait_calls": self.wait_calls,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "FunctionInfo":
        return cls(
            name=d.get("name", ""),
            line=d.get("line", 0),
            parameters=list(d.get("parameters") or []),
            is_entry_point=d.get("is_entry_point", False),
            threaded_calls=d.get("threaded_calls", 0),
            wait_calls=d.get("wait_calls", 0),
        )


@dataclass(slots=True)
class CallInfo:
    """One call site. `namespace` is the `maps\\_foo` part of a `::` call."""

    name: str
    namespace: str = ""
    line: int = 0
    arg_count: int = 0
    is_method: bool = False
    """True for `ent doSomething()` rather than `doSomething()`."""

    @property
    def qualified(self) -> str:
        return f"{self.namespace}::{self.name}" if self.namespace else self.name

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "namespace": self.namespace,
            "line": self.line,
            "arg_count": self.arg_count,
            "is_method": self.is_method,
            "qualified": self.qualified,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "CallInfo":
        return cls(
            name=d.get("name", ""),
            namespace=d.get("namespace", ""),
            line=d.get("line", 0),
            arg_count=d.get("arg_count", 0),
            is_method=d.get("is_method", False),
        )


@dataclass
class CodirScript(CodirAsset):
    kind: str = "script"

    script_kind: ScriptKind = ScriptKind.GSC
    domain: ScriptDomain = ScriptDomain.UNKNOWN
    source: str = ""
    """The original text. Never modified in place; the translator returns a new
    string and both are kept so the diff view can show them side by side."""
    translated: str = ""

    includes: list[str] = field(default_factory=list)
    functions: list[FunctionInfo] = field(default_factory=list)
    calls: list[CallInfo] = field(default_factory=list)

    precached_models: list[str] = field(default_factory=list)
    precached_shaders: list[str] = field(default_factory=list)
    referenced_fx: list[str] = field(default_factory=list)
    referenced_sounds: list[str] = field(default_factory=list)
    referenced_targetnames: list[str] = field(default_factory=list)
    """Entity targetnames the script looks up. Cross-checked against the
    entity list so a script waiting on an entity that did not survive the
    port is caught before the map is ever launched."""

    parse_ok: bool = False
    unsupported_calls: list[str] = field(default_factory=list)
    """Builtins with no BO2 equivalent. Flagged, never silently dropped."""

    @property
    def line_count(self) -> int:
        return self.source.count("\n") + 1 if self.source else 0

    def entry_points(self) -> list[FunctionInfo]:
        return [f for f in self.functions if f.is_entry_point]

    def function_names(self) -> set[str]:
        return {f.name.lower() for f in self.functions}

    def to_dict(self) -> dict[str, Any]:
        d = self.base_dict()
        d.update(
            {
                "script_kind": str(self.script_kind),
                "domain": str(self.domain),
                "line_count": self.line_count,
                "includes": self.includes,
                "functions": [f.to_dict() for f in self.functions],
                "calls": [c.to_dict() for c in self.calls],
                "precached_models": self.precached_models,
                "precached_shaders": self.precached_shaders,
                "referenced_fx": self.referenced_fx,
                "referenced_sounds": self.referenced_sounds,
                "referenced_targetnames": self.referenced_targetnames,
                "parse_ok": self.parse_ok,
                "unsupported_calls": self.unsupported_calls,
            }
        )
        # Source text is bulky; it lives beside the json in the workspace.
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "CodirScript":
        s = cls()
        s.load_base(d)
        s.script_kind = ScriptKind(d.get("script_kind", "gsc"))
        s.domain = ScriptDomain(d.get("domain", "unknown"))
        s.includes = list(d.get("includes") or [])
        s.functions = [FunctionInfo.from_dict(f) for f in d.get("functions", [])]
        s.calls = [CallInfo.from_dict(c) for c in d.get("calls", [])]
        s.precached_models = list(d.get("precached_models") or [])
        s.precached_shaders = list(d.get("precached_shaders") or [])
        s.referenced_fx = list(d.get("referenced_fx") or [])
        s.referenced_sounds = list(d.get("referenced_sounds") or [])
        s.referenced_targetnames = list(d.get("referenced_targetnames") or [])
        s.parse_ok = d.get("parse_ok", False)
        s.unsupported_calls = list(d.get("unsupported_calls") or [])
        return s
