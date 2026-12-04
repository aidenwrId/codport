"""
GSC translation.

    SOURCE SCRIPT -> LEXER -> PARSER -> AST -> ENGINE API ANALYSIS
                  -> BO2 API MAPPING -> CODE GENERATION -> SYNTAX VALIDATION

The translator walks the AST and rewrites only the nodes that carry
engine-specific meaning: include paths, calls whose builtin was renamed, and
calls whose builtin does not exist in Black Ops II. Everything else is
regenerated unchanged from the tree, which is why the output is always
well-formed source rather than patched text.

The rule that matters most: **an unsupported call is flagged, never replaced
with a guess.** A script that fails to compile tells you exactly what is wrong.
A script that compiles and silently does nothing costs hours. So when a builtin
has no BO2 equivalent, the translator leaves the call in place, comments it with
what it found, and raises a finding -- the user decides.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from codport.core.errors import Category, Finding, FindingLog, Severity
from codport.bo2 import ai_states
from codport.gsc import anim_loop, ast, client_fog, client_sun, run_anim, signatures
from codport.gsc.api import Availability, lookup
from codport.gsc.bootstrap import BootstrapResult
from codport.gsc.parser import parse
from codport.gsc.script_paths import conventional_candidates, remap_namespace

#: Calls whose string arguments name assets, and which argument holds the name.
#:
#: Keyed on the bare function name, so a namespaced call such as
#: `maps\\mp\\_compass::setupMiniMap` is matched too. That one is here because
#: it was missed: it is not a `precache*`, so nothing recorded the material it
#: names, and a map shipped asking for a minimap that did not exist. Black Ops
#: II's own `_compass.gsc` ends `setminimap( material, nw, se )`, which the
#: engine turns into a config string built from the material's name -- so a
#: missing one is not a blank minimap, it is an access violation at map load.
ASSET_CALLS: dict[str, tuple[str, int]] = {
    "precachemodel": ("model", 0),
    "precacheshader": ("material", 0),
    "setupminimap": ("material", 0),
    "precacheitem": ("weapon", 0),
    "precachevehicle": ("vehicle", 0),
    "loadfx": ("fx", 0),
    "playsound": ("sound", 0),
    "playloopsound": ("sound", 0),
    "playsoundatposition": ("sound", 0),
    "playsoundtoplayer": ("sound", 0),
    "setmodel": ("model", 0),
    "spawnplane": ("model", 0),
}

#: Calls whose first string argument is a sound alias. Scripts trigger audio by
#: alias, never by filename, so these are where sound substitution applies.
SOUND_CALLS: frozenset[str] = frozenset(
    {
        "playsound", "playloopsound", "playsoundatposition", "playsoundtoplayer",
        "playsoundasmaster", "stoploopsound", "playlocalsound",
    }
)

#: Calls whose first string argument is an entity targetname/script_noteworthy.
ENTITY_LOOKUP_CALLS: frozenset[str] = frozenset(
    {"getent", "getentarray", "getstruct", "getstructarray", "getnodearray", "getnode"}
)

#: Calls that place an effect in the world, naming it rather than loading it.
#:
#: A createfx script is a long list of these, each followed by the placement's
#: origin, angles and fxid::
#:
#:     ent = maps\\mp\\_utility::createOneshotEffect( "fx_mp_area51_water_drip_sm" );
#:     ent.v[ "origin" ] = ( -1275.91, 490.447, 9.6199 );
#:
#: The name refers to `level._effect[...]`, which the map's `_fx` script fills
#: with `loadfx`. If that `loadfx` names an effect Black Ops II does not have,
#: the entry is undefined and every placement using it refers to nothing.
FX_PLACEMENT_CALLS: frozenset[str] = frozenset(
    {"createoneshoteffect", "createexploder", "createloopeffect", "createfx"}
)

#: Renderer dvars a source map's `createart` script sets, which Black Ops II
#: keeps set after the map unloads.
#:
#: These all exist in Black Ops II, so setting them fails in no visible way --
#: the map is merely lit with another engine's art direction, and so is every
#: map loaded after it in the same session. That second part is what makes them
#: worth removing rather than reporting: the damage escapes the port, and stock
#: maps rendering wrong afterwards looks like a broken installation.
#:
#: The light-grid tweak trio (`r_lightGridEnableTweaks/Intensity/Contrast`) is not here. Black
#: Ops II applies it exactly as Black Ops does -- every grid colour times the intensity, raised to
#: 1 + contrast, for hero-lit models only (t6zm.exe 0x75f5a0) -- and its own maps set it from their
#: art scripts on every load (zm_transit_art, zm_nuked_art), so a port setting it is what stock
#: maps do; dropping it lit zombie_coast's zombies and players without Black Ops' 1.7x.
#:
#: Lower case; `_gate_renderer_dvar` compares case-insensitively.
SESSION_GLOBAL_RENDERER_DVARS: frozenset[str] = frozenset(
    {
        "r_lightgridsunearlyexit",
        "r_skycolortemp",
        "r_skytransition",
        "r_lighttweaksunlight",
        "r_lighttweaksundirection",
        "r_lighttweaksuncolor",
        "r_exposuretweak",
        "r_exposurevalue",
        "r_diffusecolorscale",
        "r_specularcolorscale",
    }
)


@dataclass
class TranslationResult:
    source_path: str = ""
    output: str = ""
    findings: FindingLog = field(default_factory=FindingLog)

    functions: list[str] = field(default_factory=list)
    includes_rewritten: dict[str, str] = field(default_factory=dict)
    includes_removed: list[str] = field(default_factory=list)
    includes_added: dict[str, str] = field(default_factory=dict)
    """Call name -> the include added so it resolves."""
    namespaces_moved: dict[str, str] = field(default_factory=dict)
    """Source namespace -> BO2 namespace, for references to sibling scripts."""
    bootstrap: BootstrapResult = field(default_factory=BootstrapResult)
    """What became of the source engine's framework loader call."""
    calls_total: int = 0
    calls_unsupported: list[str] = field(default_factory=list)
    calls_developer_only: list[str] = field(default_factory=list)
    calls_unverified: list[str] = field(default_factory=list)
    calls_unresolved: list[str] = field(default_factory=list)
    """
    Calls removed because Black Ops II cannot resolve them.

    Tracked apart from `calls_unsupported` because the consequence differs:
    an unsupported builtin degrades a feature, while an unresolved external
    stops the map from loading at all.
    """

    helpers_added: list[str] = field(default_factory=list)
    """Source calls that became a helper written into this script (e.g. setVolFogForClient)."""

    functions_carried: list[str] = field(default_factory=list)
    """Source library functions carried into this script (`script::name`), see `GscTranslator._carry`."""

    calls_reshaped: list[str] = field(default_factory=list)
    """Calls whose kind or arguments changed to Black Ops II's signature (codport.gsc.signatures)."""

    fx_placements_dropped: int = 0
    """Effect placements removed because the effect does not exist."""

    animtrees_removed: list[str] = field(default_factory=list)
    """
    Animtrees dropped because Black Ops II does not have them.

    Declaring an animtree the game does not know aborts the map load with
    `unknown anim tree`, so this is a load-blocking problem rather than a
    missing animation.
    """

    ai_states: list[str] = field(default_factory=list)
    """AI animations this script plays as state-machine states (codport.bo2.ai_states)."""

    animtrees_carried: list[str] = field(default_factory=list)
    """Source animtrees this script declares that the port ships itself (codport.bo2.carried_animtrees)."""

    referenced_models: list[str] = field(default_factory=list)
    referenced_materials: list[str] = field(default_factory=list)
    referenced_fx: list[str] = field(default_factory=list)
    referenced_sounds: list[str] = field(default_factory=list)
    referenced_anims: list[str] = field(default_factory=list)
    referenced_targetnames: list[str] = field(default_factory=list)
    referenced_entities: list[str] = field(default_factory=list)
    """Every entity lookup as `key=value` (`script_noteworthy=fling_angles`)."""
    fx_substituted: dict[str, str] = field(default_factory=dict)
    sound_substituted: dict[str, str] = field(default_factory=dict)

    parse_ok: bool = False
    raw_nodes: int = 0
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "parse_ok": self.parse_ok,
            "raw_nodes": self.raw_nodes,
            "confidence": round(self.confidence, 4),
            "functions": self.functions,
            "includes_rewritten": self.includes_rewritten,
            "includes_removed": self.includes_removed,
            "includes_added": self.includes_added,
            "namespaces_moved": self.namespaces_moved,
            "bootstrap": self.bootstrap.to_dict(),
            "calls_total": self.calls_total,
            "calls_unsupported": self.calls_unsupported,
            "calls_developer_only": self.calls_developer_only,
            "calls_unverified": self.calls_unverified,
            "calls_unresolved": self.calls_unresolved,
            "animtrees_removed": self.animtrees_removed,
            "animtrees_carried": self.animtrees_carried,
            "fx_placements_dropped": self.fx_placements_dropped,
            "referenced_models": self.referenced_models,
            "referenced_materials": self.referenced_materials,
            "referenced_fx": self.referenced_fx,
            "referenced_sounds": self.referenced_sounds,
            "referenced_anims": self.referenced_anims,
            "referenced_targetnames": self.referenced_targetnames,
            "fx_substituted": self.fx_substituted,
            "sound_substituted": self.sound_substituted,
        }


class GscTranslator:
    """
    Translates one script at a time.

    `include_map` comes from the source plugin. `known_bo2_symbols` comes from
    the symbol tables of the user's own Black Ops II scripts, and is what turns
    "this call is not in codport's table" into either "Black Ops II uses this
    name too" or "this name appears nowhere in Black Ops II" -- a far stronger
    statement than any hand-written list could make.
    """

    def __init__(
        self,
        include_map: dict[str, str] | None = None,
        function_map: dict[str, str] | None = None,
        known_bo2_symbols: set[str] | None = None,
        known_bo2_includes: set[str] | None = None,
        fx_rewrites: dict[str, str] | None = None,
        sound_rewrites: dict[str, str] | None = None,
        fx_unresolved: set[str] | None = None,
        script_index=None,
        sibling_namespaces: set[str] | None = None,
        sibling_functions: dict[str, set[str]] | None = None,
        path_rules: tuple[tuple[str, str], ...] = (),
        bootstraps: tuple = (),
        source_library=None,
        carried_animtrees: Mapping[str, Iterable[str]] | None = None,
        sun_reference: float = 1.0,
        ai_trees: Iterable[str] = (),
        ai_animations: Iterable[str] = (),
    ) -> None:
        # The source's AI trees, and their animations the source zone carries: those become
        # animation-state-machine states (codport.bo2.ai_states) instead of being removed.
        self.ai_trees = {t.lower() for t in ai_trees}
        self.ai_animations = {a.lower() for a in ai_animations}
        # The source map's sun colour, per channel: what Black Ops' SetSunLight is relative to
        # (codport.gsc.client_sun).
        self.sun_reference = sun_reference
        # Source animtrees the port ships itself: tree -> its animations (codport.bo2.carried_animtrees).
        # Declaring one is no longer fatal, so it and the calls using it stay.
        self.carried_animtrees = {
            k.lower(): {a.lower() for a in v} for k, v in (carried_animtrees or {}).items()
        }
        # `codport.gsc.source_library.SourceLibrary`: the source game's own helper scripts. A call
        # Black Ops II cannot resolve is carried from there when its definition translates cleanly
        # (`_carry`), instead of being deleted.
        self.source_library = source_library
        self._carried: dict[str, str] = {}
        self._carried_from: dict[str, str] = {}
        self._carrying: set[str] = set()
        self._keep_carried = False
        self._source_includes: list[str] = []
        # The source engine's loader call, and what it becomes here. One entry
        # per loader; see `codport.gsc.bootstrap`.
        self.bootstraps = tuple(bootstraps)
        # Directory moves between the source script tree and Black Ops II's.
        # These have to be applied to every reference to a script travelling
        # with the port, not just to where the file is written: the map script
        # moves to `maps\mp\`, so `maps\<map>_fx::main()` inside it has to move
        # with it or the call resolves against nothing.
        self.path_rules = tuple(path_rules)
        self.include_map = {k.lower(): v for k, v in (include_map or {}).items()}
        self.function_map = {k.lower(): v for k, v in (function_map or {}).items()}
        self.known_symbols = {f.lower() for f in (known_bo2_symbols or set())}
        self.known_includes = {i.lower() for i in (known_bo2_includes or set())}
        # `codport.bo2.script_index.ScriptIndex`: every function Black Ops II
        # actually exports, read from the user's own install. Without it,
        # namespaced calls go out unchecked.
        self.script_index = script_index
        # Scripts travelling with this port. They resolve at runtime because
        # they ship in the same fastfile, so they are not in the game's index.
        # {namespace: lowered function names} the port's own scripts define. Black Ops II's index
        # knows none of them, so an unqualified call into an included sibling looked absent and was
        # cut (Five Nights, 2026-10-04: DLC3_FX() and DLC3_threadCalls2() from dlc3_code).
        self.sibling_functions = {
            k.replace("\\", "/").lower(): {n.lower() for n in v} for k, v in (sibling_functions or {}).items()
        }
        self.sibling_namespaces = {
            s.replace("\\", "/").lower() for s in (sibling_namespaces or set())
        }
        # Source effect path -> Black Ops II effect path. Applied to the string
        # argument of loadfx, which is how effects enter a map.
        self.fx_rewrites = dict(fx_rewrites or {})
        # Source sound alias -> Black Ops II alias. Applied to the first string
        # argument of the playSound family, which is how scripts trigger audio.
        self.sound_rewrites = dict(sound_rewrites or {})
        # Source effect names with no Black Ops II equivalent, full path and
        # leaf alike. Referencing one is a runtime failure, not a missing
        # visual, so these are removed rather than reported.
        self.fx_unresolved = {
            s.replace("\\", "/").lower() for s in (fx_unresolved or set())
        }
        self._fx_unresolved_leaves = {
            s.rsplit("/", 1)[-1] for s in self.fx_unresolved
        }
        self.instance = "server"
        self._includes: list = []

    # ---- entry point -----------------------------------------------------

    def translate(self, source: str, path: str = "") -> TranslationResult:
        result = TranslationResult(source_path=path)
        parsed = parse(source, path)
        result.parse_ok = parsed.ok
        result.raw_nodes = parsed.raw_nodes

        for diagnostic in parsed.diagnostics:
            result.findings.emit(
                "SCR_PARSE_" + diagnostic.severity.upper(),
                Category.SCRIPT,
                Severity.ERROR if diagnostic.severity == "error" else Severity.WARNING,
                f"{path}: {diagnostic.message}",
                source_asset=path,
                detail={"line": diagnostic.line},
            )

        script = parsed.script
        result.functions = [f.name for f in script.functions]
        if not self._keep_carried:
            self._carried = {}
            self._carried_from = {}
        # The source's own includes, before any rewrite: a carried definition is looked up in them.
        self._source_includes = [i.path for i in script.includes]

        # Which instance's builtin table applies. A `.csc` resolves against the
        # client's, and the two genuinely differ.
        self.instance = "client" if path.lower().endswith(".csc") else "server"

        # First of all, and before any namespace is touched. The bootstrap is
        # recognised by its *source* spelling, and both the rename map and the
        # structural move would have rewritten `maps\_zombiemode::main` into
        # something else by the time it ran -- the substitution would then find
        # nothing, and the call would be deleted as unresolvable, which is the
        # bug this exists to fix.
        self._substitute_bootstrap(script, result, source_path=path)

        # Now the rest. The gates compare against the destination layout, so a
        # reference left at the source path would be judged missing and deleted
        # rather than moved.
        self._move_namespaces(script, result)

        self._rewrite_includes(script, result)
        # Bound after the include rewrite, which replaces the list wholesale;
        # adding to the old one would add to something already discarded.
        self._includes = script.includes

        self._gate_animtrees(script, result, source_path=path)
        self._analyse_calls(script, result, source_path=path)
        self._drop_dead_groups(script, result)
        self._keep_loops_yielding(script, result)
        self._collect_anims(script, result)

        result.output = self._render(script, result)
        result.confidence = self._confidence(result)
        return result

    # ---- stages ----------------------------------------------------------

    def _gate_animtrees(
        self, script: ast.Script, result: TranslationResult, source_path: str
    ) -> None:
        """
        Drop an animtree Black Ops II does not have, and everything using it.

        `#using_animtree("fxanim_props_dlc4")` names a Black Ops DLC tree. Black
        Ops II ships `fxanim_props`, which is a different tree despite the
        similar name, so the declaration fails at load with `unknown anim tree`
        and the map never starts. Remapping it to `fxanim_props` would only move
        the failure: the animations the map asks for by name live in the Black
        Ops tree.

        Unless the port ships the tree itself (`carried_animtrees`): codport's
        Unlinker fork writes Black Ops animations in Black Ops II's layout, so a
        source tree whose animations the source zone carries travels with the
        map (codport.bo2.carried_animtrees) and is kept like a stock one.

        Everything that depends on a dropped tree goes with it -- `UseAnimTree`,
        `#animtree`, and any call taking a `%animref` argument. Removing only
        the declaration would leave those behind to fail individually. A
        declaration governs the functions after it, up to the next one, so only
        those functions lose their animations.
        """
        if not self.script_index or not script.animtrees:
            return

        def known(tree: ast.AnimTree) -> bool:
            return self.script_index.has_animtree(tree.name) or tree.name.lower() in self.carried_animtrees

        governing = self._governing_trees(script)
        missing = [t for t in script.animtrees if not known(t)]
        carried = sorted({t.name for t in script.animtrees
                          if t.name.lower() in self.carried_animtrees and not self.script_index.has_animtree(t.name)})
        result.animtrees_carried.extend(n for n in carried if n not in result.animtrees_carried)
        if not missing:
            self._gate_animations(script, result, source_path, governing)
            return

        names = sorted({t.name for t in missing})
        missing_ids = {id(t) for t in missing}
        script.animtrees = [t for t in script.animtrees if id(t) not in missing_ids]

        reason = f"animtree {names[0]!r} does not exist in Black Ops II"
        removed = 0
        local = {f.name.lower() for f in script.functions}
        for function in script.functions:
            if not any(id(t) in missing_ids for t in governing[id(function)]):
                continue
            # An AI tree's animations the source zone carries become state-machine states
            # (codport.bo2.ai_states) instead of being removed.
            ai = self.ai_animations and any(
                id(t) in missing_ids and t.name.lower() in self.ai_trees for t in governing[id(function)])
            for node in function.body.walk():
                # `%anim` outside a call -- typically stashed in an array for
                # later use. It only compiles against a declared animtree, so
                # it cannot simply be left behind.
                if isinstance(node, ast.AnimRef):
                    if ai and node.name.lower() in self.ai_animations:
                        node.state = ai_states.state_name(node.name)
                        if node.name not in result.ai_states:
                            result.ai_states.append(node.name)
                    else:
                        node.unresolved = reason
                    continue
                if ai and isinstance(node, ast.Call) and not node.unresolved and self._ai_call(node, local, result):
                    continue
                # `#animtree` as a value -- `level.flinger_animtree = #animtree;`
                # is how a map stashes its tree for a later `UseAnimTree`. It
                # names the declaration that was just removed, so with the
                # declaration gone it no longer compiles at all.
                if isinstance(node, ast.HashRef) and node.name.lower() == "animtree":
                    node.unresolved = reason
                    continue
                if isinstance(node, ast.Call) and not node.unresolved:
                    if self._touches_animtree(node):
                        node.unresolved = reason
                        removed += 1

        self._gate_animations(script, result, source_path, {
            key: [t for t in trees if id(t) not in missing_ids] for key, trees in governing.items()
        })
        result.animtrees_removed.extend(names)
        result.findings.emit(
            "SCR_ANIMTREE_MISSING",
            Category.SCRIPT,
            Severity.WARNING,
            f"animtree {', '.join(names)} does not exist in Black Ops II; "
            f"it and {removed} call(s) that used it were removed",
            source_asset=source_path,
            likely_cause=(
                "The source map used an animtree from its own game that the port "
                "does not ship. Declaring one Black Ops II does not have aborts "
                "the map load with 'unknown anim tree'."
            ),
            suggested_fix=(
                "An AI tree (generic_human) has no Black Ops II equivalent: Black "
                "Ops II's AI plays animation-state-machine states, not animtree "
                "animations. A prop tree is carried when the source zone holds its "
                "animations (codport.bo2.carried_animtrees)."
            ),
            detail={"animtrees": names, "calls_removed": removed},
        )

    def _ai_call(self, node: ast.Call, local: set[str], result: TranslationResult) -> bool:
        """
        A call in a function whose AI tree becomes states (codport.bo2.ai_states): True if it stays.

        Black Ops' animation calls become helpers that play the state -- also when the animation
        comes in a variable, which holds a state now; `GetAnimLength` reads the state's length. A call
        into a script function keeps its arguments, which are states now. Anything else touching the
        tree -- `UseAnimTree`, `ClearAnim( %body )` -- has no state form and is removed as before.
        """
        lowered = node.name.lower()
        if not node.namespace and not node.is_pointer and lowered in ai_states.CALLS:
            helper, keep = ai_states.CALLS[lowered]
            at = ai_states.ANIM_ARGUMENT[helper]
            if len(node.args) <= at:
                return not self._touches_animtree(node)
            anim = node.args[at]
            if isinstance(anim, ast.AnimRef) and anim.name.lower() not in self.ai_animations:
                return False
            node.args = node.args[:keep]
            node.name = helper
            if "ai_states" not in result.helpers_added:
                result.helpers_added.append("ai_states")
            return True
        if (not node.namespace and not node.is_pointer and lowered == ai_states.LENGTH_CALL
                and node.target is None and len(node.args) == 1):
            anim = node.args[0]
            if isinstance(anim, ast.AnimRef) and anim.name.lower() not in self.ai_animations:
                return False
            node.name = ai_states.LENGTH_HELPER
            node.target = ast.Identifier(name="self", line=node.line)
            if "ai_states" not in result.helpers_added:
                result.helpers_added.append("ai_states")
            return True
        if not self._touches_animtree(node):
            return True
        if node.namespace or lowered in local:
            for arg in node.args:
                for sub in arg.walk():
                    if isinstance(sub, ast.AnimRef) and sub.name.lower() not in self.ai_animations:
                        return False
                    if isinstance(sub, ast.HashRef) and sub.name.lower() == "animtree":
                        return False
            return True
        return False

    @staticmethod
    def _governing_trees(script: ast.Script) -> dict[int, list[ast.AnimTree]]:
        """
        Function (by id) -> the declarations its `%anim` references resolve against.

        `#using_animtree` governs the functions after it until the next one. Without
        line numbers (a synthesised script), every declaration is taken to govern
        every function, which is what the gates assumed before.
        """
        trees = sorted(script.animtrees, key=lambda t: t.line)
        positional = bool(trees) and all(t.line for t in trees)
        governing: dict[int, list[ast.AnimTree]] = {}
        for function in script.functions:
            if positional and function.line:
                before = [t for t in trees if t.line < function.line]
                governing[id(function)] = before[-1:]
            else:
                governing[id(function)] = list(trees)
        return governing

    def _has_tree_animation(self, tree: str, anim: str) -> bool:
        carried = self.carried_animtrees.get(tree.lower())
        if carried is not None and not self.script_index.has_animtree(tree):
            return anim.lower() in carried
        return self.script_index.has_animation(tree, anim)

    def _gate_animations(
        self, script: ast.Script, result: TranslationResult, source_path: str,
        governing: dict[int, list[ast.AnimTree]] | None = None,
    ) -> None:
        """
        Drop individual animations missing from a tree the game does have.

        The finer half of the animtree problem. A map can declare
        `fxanim_props`, which Black Ops II ships, and still ask it for an
        animation that only ever existed in the source game's copy of that
        tree. The tree name checks out; the animation does not. A carried tree
        holds only the animations the source zone carries.
        """
        governing = governing if governing is not None else self._governing_trees(script)
        missing: set[str] = set()

        for function in script.functions:
            trees = [t.name for t in governing.get(id(function), script.animtrees)]
            for node in function.body.walk():
                if not isinstance(node, ast.AnimRef) or node.unresolved or node.state:
                    continue
                if any(self._has_tree_animation(t, node.name) for t in trees):
                    continue
                node.unresolved = (
                    f"no animation {node.name!r} in "
                    f"{', '.join(trees) or 'the declared animtree'}"
                )
                missing.add(node.name)

        if not missing:
            return

        for function in script.functions:
            for node in function.body.walk():
                if isinstance(node, ast.Call) and not node.unresolved:
                    if self._has_unresolved_animref(node):
                        node.unresolved = "uses an animation Black Ops II does not have"

        result.findings.emit(
            "SCR_ANIMATION_MISSING",
            Category.SCRIPT,
            Severity.WARNING,
            f"{len(missing)} animation(s) are not in Black Ops II's animtree "
            "and were removed",
            source_asset=source_path,
            likely_cause=(
                "The animtree exists in Black Ops II but does not contain these "
                "animations; they shipped only with the source game, or the "
                "source zone does not carry them."
            ),
            suggested_fix=(
                "Carry the animation from the source zone (codport's Unlinker "
                "fork writes Black Ops XAnims in Black Ops II's layout) or "
                "substitute a stock one."
            ),
            detail={"animations": sorted(missing)[:40]},
        )

    @staticmethod
    def _has_unresolved_animref(node: ast.Call) -> bool:
        for arg in node.args:
            for sub in arg.walk():
                if isinstance(sub, ast.AnimRef) and sub.unresolved:
                    return True
        return False

    @staticmethod
    def _touches_animtree(node: ast.Call) -> bool:
        """True if this call names the animtree or an animation inside it."""
        if node.name.lower() in ("useanimtree", "setanimtree"):
            return True
        for arg in node.args:
            for sub in arg.walk():
                if isinstance(sub, ast.AnimRef):
                    return True
                if isinstance(sub, ast.HashRef) and sub.name.lower() == "animtree":
                    return True
        return False

    def _move_namespaces(self, script: ast.Script, result: TranslationResult) -> None:
        """
        Point every namespaced reference at Black Ops II's script tree.

        Two different moves, in priority order.

        An **explicit rename** wins: `maps\\_zombiemode` became
        `maps\\mp\\zombies\\_zm`, not `maps\\mp\\_zombiemode`. This was applied to
        `#include` directives and nowhere else, so `maps\\_zombiemode::foo()`
        reached the gate still spelled the Black Ops way, failed to resolve, and
        was deleted as unavailable -- the game's own replacement for it sitting
        right there under the new name.

        Otherwise the **structural move**: `maps\\zombie_coast_fx::main()` and
        `level.f = maps\\zombie_coast::func` name scripts this port also ships,
        and those files are written to `maps\\mp\\`. A reference left behind
        points at a path no fastfile contains.
        """
        for node in script.walk():
            if not isinstance(node, (ast.Call, ast.FunctionRef)):
                continue

            original = node.namespace
            if not original:
                continue

            renamed = (
                self.include_map.get(original.lower())
                or self._conventional_namespace(original, getattr(node, "name", ""))
            )
            moved = renamed or remap_namespace(original, self.path_rules)
            if moved and moved != original:
                node.namespace = moved
                result.namespaces_moved[original] = moved

    def _substitute_bootstrap(
        self, script: ast.Script, result: TranslationResult, source_path: str
    ) -> None:
        """
        Replace the source game's loader call with the destination's.

        See `codport.gsc.bootstrap` for why this is its own step rather than
        another entry in the include map: one source call becomes several
        destination calls, and they do not all belong in the same place.

        Every step is checked against the index first. A step the install does
        not confirm is reported and **nothing is substituted for that
        bootstrap** -- a half-applied bootstrap is worse than none, because it
        starts a framework it cannot finish starting.
        """
        if not self.bootstraps:
            return

        for spec in self.bootstraps:
            site = self._find_call(script, spec.namespace, spec.name)
            if site is None:
                result.bootstrap.missing.append(spec.source)
                continue

            unverified = [
                f"{step.namespace}::{step.name}"
                for step in spec.steps
                if not self._verified(step)
            ]
            if unverified:
                result.bootstrap.unverified.extend(unverified)
                result.findings.emit(
                    "SCR_BOOTSTRAP_UNVERIFIED",
                    Category.SCRIPT,
                    Severity.ERROR,
                    f"{spec.source}() has no verified Black Ops II replacement",
                    source_asset=source_path,
                    likely_cause=(
                        "The calls that start Black Ops II's framework were not "
                        f"found in this install: {', '.join(unverified)}."
                    ),
                    suggested_fix=(
                        "Without them the map loads but no game framework runs. "
                        "Rebuild the script index against a complete install."
                    ),
                    auto_repairable=False,
                    detail={"missing": unverified},
                )
                continue

            function, block, position = site
            here = [s for s in spec.steps if not s.at_end]
            later = [s for s in spec.steps if s.at_end]

            block.statements[position:position + 1] = [
                self._bootstrap_statement(step, block.statements[position].line)
                for step in here
            ]
            function.body.statements.extend(
                self._bootstrap_statement(step, 0) for step in later
            )

            names = [f"{s.namespace}::{s.name}" for s in spec.steps]
            result.bootstrap.applied.extend(names)
            result.findings.emit(
                "SCR_BOOTSTRAP_SUBSTITUTED",
                Category.SCRIPT,
                Severity.NOTE,
                f"{spec.source}() replaced with Black Ops II's {len(names)}-call "
                f"equivalent",
                source_asset=source_path,
                likely_cause=spec.note or "The two engines name their loader differently.",
                suggested_fix=(
                    "Each replacement was confirmed against the Black Ops II "
                    "install before being written."
                ),
                detail={
                    "source": spec.source,
                    "steps": [
                        {"call": f"{s.namespace}::{s.name}", "why": s.why,
                         "at_end": s.at_end}
                        for s in spec.steps
                    ],
                },
            )

    def _verified(self, step) -> bool:
        """Does this install really export the function the step calls?"""
        if not self.script_index:
            return False
        return self.script_index.has_function(step.namespace, step.name)

    @staticmethod
    def _bootstrap_statement(step, line: int) -> ast.Node:
        call = ast.Call(
            name=step.name,
            namespace=step.namespace.replace("/", "\\"),
            args=[ast.Raw(text=a) for a in step.args],
            threaded=step.threaded,
            line=line,
        )
        return ast.ExprStatement(expr=call, line=line)

    @staticmethod
    def _find_call(script: ast.Script, namespace: str, name: str):
        """
        Locate `namespace::name` in statement position.

        Returns the enclosing function, the block holding it and its index, so
        the caller can substitute several statements for the one. Only
        statement position counts: the loader's return value is never used, and
        a match inside an expression could not be replaced by a list anyway.
        """
        wanted_ns = namespace.replace("\\", "/").lower()
        wanted = name.lower()

        def search(function, block):
            for index, statement in enumerate(block.statements):
                if isinstance(statement, ast.ExprStatement):
                    expr = statement.expr
                    if (
                        isinstance(expr, ast.Call)
                        and expr.namespace.replace("\\", "/").lower() == wanted_ns
                        and expr.name.lower() == wanted
                    ):
                        return function, block, index
                for child in statement.walk():
                    if isinstance(child, ast.Block):
                        found = search(function, child)
                        if found:
                            return found
            return None

        for function in script.functions:
            found = search(function, function.body)
            if found:
                return found
        return None

    def _conventional_namespace(self, namespace: str, name: str = "") -> str:
        """
        The Black Ops II library this one became, where the game confirms it.

        `conventional_candidates` proposes; the index disposes. A candidate is
        only taken if Black Ops II really has it, and -- for a call, where the
        function name is known -- only if it really exports the function being
        called. That turns a rename convention into a checked fact.

        **Ambiguity is refused, not resolved.** `maps\\_utility` matches both
        `maps\\mp\\_utility` and `maps\\mp\\zombies\\_zm_utility`, and picking
        one by ordering would be a guess wearing a verification's clothes. Two
        survivors means no answer, and the call is reported as unresolved --
        which is the outcome a wrong guess would have hidden.
        """
        if not self.script_index or not self.path_rules:
            return ""

        candidates = [
            c for c in conventional_candidates(namespace)
            if self.script_index.has_namespace(c)
        ]
        if name:
            exporting = [
                c for c in candidates if self.script_index.has_function(c, name)
            ]
            # Falling back to the namespace-only match would defeat the check:
            # a library that exists but lacks the function is not the library
            # this call meant.
            candidates = exporting

        if len(candidates) != 1:
            return ""
        return candidates[0].replace("/", "\\") if "\\" in namespace else candidates[0]

    def _rewrite_includes(self, script: ast.Script, result: TranslationResult) -> None:
        """
        Point includes at Black Ops II's script tree.

        An include that survives unchanged but does not exist in BO2 is a
        runtime failure with a confusing message, so unmapped includes are
        checked against the game's real include set where one is available.
        """
        kept: list[ast.Include] = []
        for include in script.includes:
            original = include.path
            mapped = self.include_map.get(original.lower())

            if mapped and mapped != original:
                include.path = mapped
                result.includes_rewritten[original] = mapped
                kept.append(include)
                continue

            # No explicit rename, but the tree may still have moved -- an
            # include of a sibling map script has to follow it into `maps\mp\`
            # exactly as the calls through it do.
            #
            # This only rewrites the path; it deliberately falls through to the
            # checks below rather than accepting the result. The move is
            # structural and knows nothing about whether the destination
            # exists: `maps\_zombiemode_zone_manager` becomes
            # `maps\mp\_zombiemode_zone_manager`, which is not a script Black
            # Ops II has -- its zone manager is `maps\mp\zombies\_zm_zonemgr`.
            # Keeping an include on the strength of the move alone would ship
            # exactly the load failure the check exists to prevent.
            if not mapped:
                moved = (
                    self._conventional_namespace(original)
                    or remap_namespace(original, self.path_rules)
                )
                if moved != original:
                    include.path = moved
                    result.includes_rewritten[original] = moved
                    result.namespaces_moved[original] = moved

            # The index is definitive where the known-include set is only a
            # sample, so when it is available it decides. An include naming a
            # script the game will not load is dropped rather than warned
            # about: every call into it has already been gated, so the
            # directive contributes nothing but a chance to fail at load.
            if self.script_index:
                key = include.path.replace("\\", "/").lower()
                if key not in self.sibling_namespaces and not self.script_index.has_namespace(key):
                    result.includes_removed.append(original)
                    # An include that was moved and then dropped was not
                    # rewritten; reporting it as both would overstate the port.
                    # `namespaces_moved` is left alone -- it records call sites,
                    # which move whether or not the include survives.
                    result.includes_rewritten.pop(original, None)
                    result.findings.emit(
                        "SCR_INCLUDE_REMOVED",
                        Category.SCRIPT,
                        Severity.WARNING,
                        f"include {original!r} removed: not available to a custom map",
                        source_asset=result.source_path,
                        likely_cause=(
                            "The script is not in Black Ops II's common or patch "
                            "fastfiles, so it is not loaded when a custom map runs."
                        ),
                        suggested_fix=(
                            "Calls into it have already been removed; the include "
                            "itself only risks a load failure."
                        ),
                        detail={"include": original},
                    )
                    continue
                kept.append(include)
                continue

            kept.append(include)
            if self.known_includes and original.lower() not in self.known_includes:
                # Deliberately a warning, not an error. The known-include set is
                # learned from whichever Black Ops II fastfiles were scanned, so
                # it is a sample rather than the complete script tree. Absence
                # from it means "unconfirmed", not "does not exist", and
                # reporting it as certainty would be a false alarm on paths that
                # simply live in a zone we did not read.
                result.findings.emit(
                    "SCR_INCLUDE_UNCONFIRMED",
                    Category.SCRIPT,
                    Severity.WARNING,
                    f"include {original!r} was not found in the Black Ops II "
                    "fastfiles that were scanned",
                    source_asset=result.source_path,
                    likely_cause=(
                        "Either the path does not exist in Black Ops II, or it "
                        "lives in a fastfile the database has not read."
                    ),
                    suggested_fix=(
                        "Confirm the path against Black Ops II. If it differs, add "
                        "a script mapping override; if it is correct, no action is "
                        "needed."
                    ),
                    confidence=0.5,
                    detail={"include": original, "line": include.line},
                    auto_repairable=False,
                )

        script.includes = kept

    def _analyse_calls(
        self, script: ast.Script, result: TranslationResult, source_path: str
    ) -> None:
        # Functions this script defines itself are resolved locally and must not
        # be measured against Black Ops II's vocabulary -- a map's own helpers
        # are not supposed to exist in the base game.
        local_functions = script.function_names() if hasattr(script, "function_names") else set()
        if not local_functions:
            local_functions = {f.name.lower() for f in script.functions}

        for function in script.functions:
            for node in function.body.walk():
                if not isinstance(node, ast.Call):
                    continue

                result.calls_total += 1
                self._collect_asset_refs(node, result)

                if node.is_pointer or not node.name:
                    continue

                name = node.name
                lowered = name.lower()

                # An explicit project override always wins.
                if lowered in self.function_map:
                    replacement = self.function_map[lowered]
                    if replacement:
                        node.name = replacement
                    continue

                # Already one of codport's helpers written into this script (the animtree gate
                # turned Black Ops' AI animation calls into them, codport.bo2.ai_states).
                if not node.namespace and lowered in ai_states.HELPERS:
                    continue

                # Black Ops' traversal helper that waits out an animation: a helper reading the
                # state's length (codport.bo2.ai_states). Removed, it was the only wait in the egg
                # dancer's loop (zombie_coast `beat_break`).
                if (self.instance == "server" and node.namespace and lowered == ai_states.WAIT_CALL
                        and node.namespace.lower().replace("/", "\\").endswith("traverse\\zombie_shared")):
                    node.namespace = ""
                    node.name = ai_states.WAIT_HELPER
                    if node.target is None:
                        node.target = ast.Identifier(name="self", line=node.line)
                    if "ai_states" not in result.helpers_added:
                        result.helpers_added.append("ai_states")
                    continue

                # Black Ops' per-client fog has no single Black Ops II builtin; it becomes a
                # helper written into this script (codport.gsc.client_fog).
                if self.instance == "client" and not node.namespace and lowered == client_fog.SOURCE_NAME:
                    node.name = client_fog.HELPER_NAME
                    if client_fog.SOURCE_NAME not in result.helpers_added:
                        result.helpers_added.append(client_fog.SOURCE_NAME)
                    continue
                # Black Ops' scripted sunlight (lightning, the power coming on): Black Ops II's sun
                # dvar, through helpers written into this script (codport.gsc.client_sun).
                if self.instance == "client" and not node.namespace and lowered in client_sun.HELPERS:
                    node.name = client_sun.HELPERS[lowered]
                    if "client_sun" not in result.helpers_added:
                        result.helpers_added.append("client_sun")
                    continue
                # Black Ops' move-animation pick (the water slowdown): Black Ops II's zm_move_<speed>
                # states, through a helper written into this script (codport.gsc.run_anim).
                if self.instance == "server" and not node.namespace and lowered in run_anim.HELPERS:
                    node.name = run_anim.HELPERS[lowered]
                    if "run_anim" not in result.helpers_added:
                        result.helpers_added.append("run_anim")
                    continue
                # Black Ops' `_anim::anim_loop` on a prop (the lifeboats): setanim, through a helper
                # written into this script (codport.gsc.anim_loop). A script's own anim_loop stays.
                if (self.instance == "server" and not node.namespace and lowered in anim_loop.HELPERS
                        and lowered not in local_functions):
                    node.name = anim_loop.HELPERS[lowered]
                    if "anim_loop" not in result.helpers_added:
                        result.helpers_added.append("anim_loop")
                    continue

                # Black Ops' actor animscripted( notify, origin, angles, anim, mode, root, rate, blend )
                # outside an AI-tree function: more than five arguments is only ever that form, and
                # Black Ops II's takes ( origin, angles, state [, substate] ) -- the notify read as the
                # origin ends the thread (zombie_coast v74: the crossbow bolt's taunt). The helper
                # plays a state and does nothing with anything else (codport.bo2.ai_states).
                if (self.instance == "server" and not node.namespace and node.is_method
                        and lowered == "animscripted" and len(node.args) > 5):
                    node.args = node.args[:4]
                    node.name = "codport_animscripted"
                    if "ai_states" not in result.helpers_added:
                        result.helpers_added.append("ai_states")
                    result.calls_reshaped.append(
                        "animscripted( notify, origin, angles, anim, ... ): Black Ops' actor form -> codport_animscripted")
                    continue

                # Same name, another call shape: a Black Ops method that is a function here, or
                # arguments the builtin reads differently (codport.gsc.signatures).
                reshaped = signatures.adapt(node, self.instance)
                if reshaped:
                    result.calls_reshaped.append(reshaped)
                    if node.unresolved:
                        continue  # removed on purpose (telemetry, a debug check); nothing to resolve
                    name = node.name
                    lowered = name.lower()

                # A call into another script is checked against what Black Ops
                # II really exports. This has to happen before the API table:
                # an unresolvable external aborts the entire map load, so it is
                # never merely "unsupported".
                if node.namespace and self._gate_namespaced(node, result, source_path):
                    continue

                if self._gate_renderer_dvar(node, result, source_path):
                    continue

                entry = lookup(name)
                if entry is None:
                    self._check_unknown(node, result, local_functions)
                    continue

                if entry.availability is Availability.RENAMED and entry.bo2_name:
                    node.name = entry.bo2_name
                    # A rename can land on a gated name: Black Ops' SetSavedDvar becomes setdvar,
                    # and a createart script's renderer pokes must still be dropped.
                    self._gate_renderer_dvar(node, result, source_path)
                    continue

                if entry.availability is Availability.ABSENT:
                    result.calls_unsupported.append(name)
                    result.findings.add(
                        self._absent_finding(node, entry, source_path, function.name)
                    )
                    continue

                if entry.availability is Availability.DEVELOPER_ONLY:
                    # Inside a developer block this is expected and harmless.
                    if self._inside_dev_block(function, node):
                        continue
                    result.calls_developer_only.append(name)
                    result.findings.emit(
                        "SCR_DEVELOPER_ONLY_CALL",
                        Category.SCRIPT,
                        Severity.WARNING,
                        f"{name}() is developer-only and will not work in a retail build",
                        source_asset=source_path,
                        likely_cause=entry.note or "Usable only inside a /# ... #/ block.",
                        suggested_fix="Remove the call or guard it in a developer block.",
                        detail={
                            "function": function.name,
                            "line": node.line,
                            "evidence": entry.evidence,
                        },
                    )

        # Function references are externals too: `register_clientflag_callback(..., ns::fn)` binds
        # `ns::fn` at load exactly like a call. zombie_coast's client script shipped two into Black
        # Ops' `_zombiemode_ai_director`, which no zone provides, and only calls were gated.
        for function in script.functions:
            for node in function.body.walk():
                if isinstance(node, ast.FunctionRef) and node.namespace:
                    self._gate_function_ref(node, result, source_path)
            # A statement whose call passes a reference that cannot link is removed whole: the call
            # would otherwise register `undefined` as a callback.
            for node in function.body.walk():
                if not (isinstance(node, ast.ExprStatement) and isinstance(node.expr, ast.Call)):
                    continue
                if node.expr.unresolved:
                    continue
                dead = next(
                    (
                        ref
                        for arg in node.expr.args
                        for ref in (arg, *arg.walk())
                        if isinstance(ref, ast.FunctionRef) and ref.unresolved
                    ),
                    None,
                )
                if dead is not None:
                    node.expr.unresolved = (
                        f"it passes {dead.namespace}::{dead.name}, which Black Ops II cannot resolve"
                    )

    def _gate_function_ref(
        self, node: ast.FunctionRef, result: TranslationResult, source_path: str
    ) -> bool:
        """Neutralise a reference to a function in a script Black Ops II cannot resolve."""
        if not self.script_index:
            return False
        namespace = node.namespace.replace("\\", "/").lower()
        if namespace in self.sibling_namespaces:
            return False
        reason = self.script_index.resolve(namespace, node.name)
        if not reason:
            return False
        if self._redirect_moved(node, namespace, 0, result, source_path):
            return False
        node.unresolved = reason
        qualified = f"{node.namespace}::{node.name}"
        result.calls_unresolved.append(qualified)
        result.findings.emit(
            "SCR_UNRESOLVED_EXTERNAL",
            Category.SCRIPT,
            Severity.WARNING,
            f"reference to {qualified} removed: {reason}",
            source_asset=source_path,
            likely_cause=(
                "A function reference is linked at map load like a call. Left in place, the engine "
                "reports 'Unresolved external' and refuses to load the map."
            ),
            suggested_fix=(
                "Add a script mapping override naming the Black Ops II equivalent, if one exists."
            ),
            detail={"reference": qualified, "line": node.line},
        )
        return True

    def _redirect_moved(
        self, node: "ast.Call | ast.FunctionRef", namespace: str, passed: int,
        result: TranslationResult, source_path: str,
    ) -> bool:
        """
        Point a call at the script its function moved to, when the library survived and the function
        only changed files.

        Black Ops II split `_zombiemode_spawner` up: its namespace maps to `_zm_spawner`, but
        `find_flesh` went to `_zm_ai_basic` and `set_zombie_run_cycle` to `_zm_utility`.
        zombie_coast v68 dropped both, and without the `find_flesh()` that
        `zombie_coast_cave_slide.gsc` restarts after a zombie slides, the zombie stands idle.

        This is narrower than the guess `_gate_namespaced` refuses to make. The namespace has to
        exist (the library survived), exactly one script in the same folder has to export the name,
        and that script has to accept the arguments passed.
        """
        index = self.script_index
        if not index.has_namespace(namespace) or index.has_function(namespace, node.name):
            return False
        family = namespace.rsplit("/", 1)[0] + "/"
        candidates = []
        for ns in index.providers_of(node.name, self.instance):
            if not ns.startswith(family) or "/" in ns[len(family):]:
                continue
            declared = index.declared_parameters(ns, node.name)
            if declared is None or passed <= declared:
                candidates.append(ns)
        if len(candidates) != 1:
            return False
        before = f"{node.namespace}::{node.name}"
        node.namespace = candidates[0].replace("/", "\\")
        result.findings.emit(
            "SCR_CALL_MOVED",
            Category.SCRIPT,
            Severity.NOTE,
            f"{before} -> {node.namespace}::{node.name}: Black Ops II moved it to another script",
            source_asset=source_path,
            likely_cause="Black Ops II kept the library but moved this function into a sibling script.",
            suggested_fix="No action needed.",
            detail={"from": before, "to": f"{node.namespace}::{node.name}", "line": node.line},
        )
        return True

    def _gate_renderer_dvar(
        self, node: ast.Call, result: TranslationResult, source_path: str
    ) -> bool:
        """
        Drop a `setdvar` that retunes the renderer with source-engine values.

        A map's `createart` script is its art setup, and Black Ops writes it as
        a list of dvar pokes::

            SetDvar( "r_lightGridIntensity", 1.94 );
            SetDvar( "r_lightGridContrast", 0.25 );
            SetDvar( "r_skyColorTemp", 8228.78 );

        Those names still exist in Black Ops II, which is what makes this
        dangerous: nothing fails, the values are simply wrong for a different
        renderer, and the map comes out mis-lit.

        The reason they are removed rather than merely reported is that **a
        dvar is global and outlives the map**. Black Ops II does not restore
        them when the level unloads, so a port that sets them leaves every
        later map in the session -- including the game's own -- rendering with
        another engine's art direction. A user seeing stock maps go wrong after
        playing a port would have no reason to suspect the port.

        Grading is handled properly instead, by shipping a Black Ops II vision
        file; see `codport.convert.vision`.
        """
        if node.name.lower() != "setdvar" or node.namespace:
            return False
        if not node.args:
            return False

        first = node.args[0]
        name = getattr(first, "value", None)
        if not isinstance(name, str):
            return False
        if name.lower() not in SESSION_GLOBAL_RENDERER_DVARS:
            return False

        node.unresolved = (
            f"{name} is a global renderer setting tuned for the source engine"
        )
        node.unresolved_consequence = (
            "Black Ops II keeps this set after the map unloads, so it would "
            "also change how every later map in the session renders."
        )
        result.findings.emit(
            "SCR_RENDERER_DVAR_DROPPED",
            Category.SCRIPT,
            Severity.WARNING,
            f"setdvar({name!r}) removed: it retunes Black Ops II's renderer with "
            "Black Ops values",
            source_asset=source_path,
            likely_cause=(
                "A dvar is global and is not restored when the map unloads, so "
                "this would also change how every later map in the session "
                "renders, including Black Ops II's own."
            ),
            suggested_fix=(
                "Colour grading is carried by the map's vision file instead."
            ),
            auto_repairable=False,
            detail={"dvar": name, "line": node.line},
        )
        return True

    def _gate_namespaced(
        self, node: ast.Call, result: TranslationResult, source_path: str
    ) -> bool:
        """
        Neutralise a call into a script Black Ops II cannot resolve.

        Returns True if the call was neutralised. The engine resolves every
        external when the map loads and aborts on the first one it cannot find,
        so a call like `maps\\mp\\gametypes\\_teamset_urbanspecops::level_init()`
        -- a Black Ops faction library that Black Ops II replaced with the
        faction columns of `mp/mapstable.csv` -- does not degrade the port, it
        prevents the map from starting at all.

        Dropping it is deliberately preferred over guessing a replacement.
        Renaming it to something that merely exists would run the wrong code
        silently, whereas a dropped call is inert, reported, and easy to
        override by hand.
        """
        if not self.script_index:
            return False

        namespace = node.namespace.replace("\\", "/").lower()
        if namespace in self.sibling_namespaces:
            # Ships in the same fastfile, so it resolves at runtime.
            return False

        reason = self.script_index.resolve(namespace, node.name)
        if not reason:
            # The name resolves; the signature still has to. Black Ops II binds
            # a cross-script call by name *and* argument count, so passing more
            # than the target declares is reported as an unresolved external
            # and stops the map loading just as surely as a missing function.
            declared = self.script_index.declared_parameters(namespace, node.name)
            if declared is not None and len(node.args) > declared:
                reason = (
                    f"Black Ops II declares {node.name}() with {declared} "
                    f"parameter(s); this call passes {len(node.args)}"
                )
            else:
                return False

        if self._redirect_moved(node, namespace, len(node.args), result, source_path):
            return False

        if self._carry(node, result, self._source_scripts_for(namespace), namespaced=True):
            return True

        node.unresolved = reason
        result.calls_unresolved.append(node.qualified)
        result.findings.emit(
            "SCR_UNRESOLVED_EXTERNAL",
            Category.SCRIPT,
            Severity.WARNING,
            f"{node.qualified}() removed: {reason}",
            source_asset=source_path,
            likely_cause=(
                "The source engine had this script library; Black Ops II does "
                "not, or renamed its entry point. Left in place, the engine "
                "reports 'Unresolved external' and refuses to load the map."
            ),
            suggested_fix=(
                "Add a script mapping override naming the Black Ops II "
                "equivalent, if one exists. Otherwise the behaviour is absent."
            ),
            detail={"call": node.qualified, "line": node.line},
        )
        return True

    def _check_unknown(
        self, node: ast.Call, result: TranslationResult, local_functions: set[str]
    ) -> None:
        """
        Handle a call that is not in the API table.

        Most of these are the script's own functions or library functions, so an
        unknown call is only recorded when we have Black Ops II's own script
        vocabulary to check against and the name is absent from that too. Even
        then it is only "unverified", not an error: the script may legitimately
        be defining it itself.
        """
        lowered = node.name.lower()

        if node.namespace:
            # Namespaced calls are resolved by the include rewrite, not here.
            return

        if lowered in local_functions:
            # The script defines this itself; it travels with the script.
            return

        if self._gate_bare(node, result):
            return

        if self.known_symbols and lowered not in self.known_symbols:
            result.calls_unverified.append(node.name)

    def _gate_bare(self, node: ast.Call, result: TranslationResult) -> bool:
        """
        Resolve an unqualified call, by adding an include where one would work.

        An unqualified name resolves against the engine's builtins and the
        functions of whatever scripts are included. Black Ops II moved things
        between the two: `playloopat` was reachable without ceremony in Black
        Ops, and in Black Ops II it lives in `clientscripts/mp/_audio`, which a
        ported script has no reason to include. The result is

            Unresolved external : "playloopat" with 4 parameters
            in "clientscripts/mp/mp_area51_amb.csc"

        and the map refuses to start. Black Ops II's own `mp_hijacked_amb.csc`
        includes `_audio` for exactly this reason.

        So the repair is to add the include, not to delete the call -- the
        behaviour exists and is reachable. Deleting is reserved for names that
        exist nowhere.
        """
        index = self.script_index
        if not index or not index.builtins:
            return False

        lowered = node.name.lower()
        if index.is_builtin(lowered, self.instance):
            return False

        # Already reachable through something this script includes, or through
        # a script travelling with the port.
        reachable = set(self.sibling_namespaces)
        reachable |= {i.path.replace("\\", "/").lower() for i in self._includes}
        if any(index.has_function(ns, lowered) for ns in reachable):
            return False
        if any(lowered in self.sibling_functions.get(ns, ()) for ns in reachable):
            return False

        providers = index.providers_of(lowered, self.instance)
        if providers:
            chosen = providers[0]
            self._add_include(chosen)
            result.includes_added[node.name] = chosen
            result.findings.emit(
                "SCR_INCLUDE_ADDED",
                Category.SCRIPT,
                Severity.NOTE,
                f"added #include {chosen} so {node.name}() resolves",
                source_asset=result.source_path,
                likely_cause=(
                    "Black Ops II keeps this function in a script the source "
                    "engine did not need to include."
                ),
                suggested_fix="No action needed.",
                detail={"call": node.name, "include": chosen,
                        "alternatives": providers[1:4]},
            )
            return True

        # The builtin set is derived from what Black Ops II's own scripts call,
        # which makes it a LOWER BOUND: a builtin the game provides but none of
        # its scripts happen to use is absent from it. Absence alone is
        # therefore not proof, and acting on it deletes working code -- it
        # wrongly condemned `movez` and `setspawnerteam`, both of which the
        # database's separately-learned symbol set knows.
        #
        # So removal requires two independent sources to agree. One saying
        # "never seen" is a reason to report, not to cut.
        if self.known_symbols and lowered in self.known_symbols:
            result.calls_unverified.append(node.name)
            return True

        if self._carry(node, result):
            return True

        node.unresolved = (
            f"no script or builtin named {node.name!r} exists in Black Ops II"
        )
        result.calls_unresolved.append(node.name)
        result.findings.emit(
            "SCR_UNRESOLVED_EXTERNAL",
            Category.SCRIPT,
            Severity.WARNING,
            f"{node.name}() removed: nothing in Black Ops II provides it",
            source_asset=result.source_path,
            likely_cause=(
                "It is neither an engine builtin nor exported by any script a "
                "custom map can reach. Left in place the engine reports "
                "'Unresolved external' and refuses to load the map."
            ),
            suggested_fix=(
                "Add a script mapping override naming the Black Ops II "
                "equivalent, if there is one."
            ),
            detail={"call": node.name, "line": node.line},
        )
        return True

    def _source_scripts_for(self, namespace: str) -> list[str]:
        """The source scripts a (moved) Black Ops II namespace can have come from."""
        ns = namespace.replace("\\", "/").lower()
        out = [ns, ns.replace("/mp/", "/")]
        if ns.startswith("maps/mp/"):
            out.append(ns[len("maps/mp/"):])
        out += [source.replace("\\", "/").lower() for source, target in self.include_map.items()
                if target.replace("\\", "/").lower() == ns]
        return out

    def _carry(self, node: ast.Call, result: TranslationResult, scripts: list[str] = (),
               namespaced: bool = False) -> bool:
        """
        Keep a call Black Ops II cannot resolve by carrying the source's own definition.

        The definition comes from the source game's helper library (`codport.gsc.source_library`),
        is translated by these same rules, and is carried only if that translation removes nothing
        -- no call of its own dropped, no animation, no animtree. It is appended to this script as
        `codport_<name>` and the call is pointed at it; what it calls in turn is carried the same way.
        Anything less and the call is removed as before.

        A namespaced call names its script, so only that script's definition will do: zombie_coast's
        `mptype\\player_t5_zm_coast::precache()` was carried as `maps/_utility::precache( model )`,
        which spawns a model at the first player -- a runtime error during precache.
        """
        library = self.source_library
        if library is None:
            return False
        lowered = node.name.lower()
        wanted = {s.replace("\\", "/").lower() for s in scripts}
        if namespaced and lowered in self._carried and self._carried_from.get(lowered) not in wanted:
            return False
        carried_name = f"codport_{lowered}"
        if lowered in self._carried or lowered in self._carrying:
            node.name, node.namespace = carried_name, ""
            return True
        definition = library.definition(lowered, self.instance == "client", [*scripts, *self._source_includes])
        if definition is None or re.search(r"%\w|#animtree|#using_animtree", definition.text):
            return False
        if namespaced and definition.script.replace("\\", "/").lower() not in wanted:
            return False
        renamed = re.sub(rf"^{re.escape(definition.name)}(\s*\()", rf"{carried_name}\1", definition.text,
                         count=1, flags=re.IGNORECASE)
        sub = copy.copy(self)
        sub._keep_carried = True
        sub._carried = self._carried
        sub._carried_from = self._carried_from
        sub._carrying = self._carrying | {lowered}
        sub._includes = []
        includes = "".join(f"#include {i};\n" for i in self._source_includes)
        extension = ".csc" if self.instance == "client" else ".gsc"
        sub_result = sub.translate(includes + "\n" + renamed + "\n", f"{definition.script}{extension}")
        if (not sub_result.parse_ok or sub_result.calls_unresolved or sub_result.calls_unsupported
                or sub_result.animtrees_removed or sub_result.calls_developer_only):
            return False
        from codport.gsc.source_library import functions_in

        text = functions_in(sub_result.output).get(carried_name)
        if not text:
            return False
        self._carried[lowered] = text
        self._carried_from[lowered] = definition.script.replace("\\", "/").lower()
        # Recorded on this result as well, so a carry nested inside another carry hands its includes
        # all the way up: zombie_coast v53's createart script carried set_splitscreen_fog, which
        # carried wait_for_first_player, whose get_players() needed common_scripts\utility -- the
        # include stopped one level down and the map failed to load on an unresolved external.
        for call, namespace in sub_result.includes_added.items():
            self._add_include(namespace)
            result.includes_added.setdefault(call, namespace)
        node.name, node.namespace = carried_name, ""
        result.functions_carried += [f for f in sub_result.functions_carried if f not in result.functions_carried]
        result.functions_carried.append(f"{definition.script}::{definition.name}")
        result.findings.emit(
            "SCR_FUNCTION_CARRIED",
            Category.SCRIPT,
            Severity.NOTE,
            f"{definition.name}() kept: Black Ops II does not ship it, so the source's own definition "
            f"from {definition.script} travels with the script as {carried_name}",
            source_asset=result.source_path,
            detail={"call": node.name, "from": definition.script, "line": node.line},
        )
        return True

    @staticmethod
    def _mentions(node: ast.Node, name: str) -> bool:
        """True if `name` is read or written anywhere in this statement."""
        for sub in node.walk():
            if isinstance(sub, ast.Identifier) and sub.name.lower() == name:
                return True
        return False

    def _fx_is_dead(self, name: str) -> bool:
        """
        True if this effect has no Black Ops II equivalent.

        Matched on the full path and on the leaf, because the two halves of a
        map name effects differently: the `_fx` script loads
        `maps/mp_maps/fx_mp_area51_jet_amb` while the createfx script places
        `fx_mp_area51_jet_amb`.
        """
        lowered = name.replace("\\", "/").lower()
        if lowered in self.fx_unresolved:
            return True
        # The set holds full paths; a placement names the leaf. Comparing the
        # argument's leaf to full paths matches nothing, which is why the
        # `loadfx` calls were gated and the placements were not.
        return lowered.rsplit("/", 1)[-1] in self._fx_unresolved_leaves

    #: Engine calls that give up the thread's turn.
    _YIELDING_BUILTINS = frozenset({
        "wait", "waittill", "waittillmatch", "waittillframeend", "wait_network_frame", "waittill_any",
        "waittill_any_return", "waittill_multiple", "waittill_either", "waittill_notify_or_timeout",
        "flag_wait", "flag_wait_any", "flag_wait_all", "flag_waitopen", "trigger_wait",
    })

    def _keep_loops_yielding(self, script: ast.Script, result: TranslationResult) -> None:
        """
        A loop whose only wait was a call that cannot run gets one back.

        Removing an unresolvable call keeps the statements around it; when that call was what paused
        the loop, the loop never yields again and Black Ops II ends the thread as an infinite loop --
        or the server hangs first. zombie_coast `beat_break`, the egg's dancing human, lost its
        `zombie_shared::wait_anim_length`. A loop body with a removed call and nothing left that could
        wait -- no wait, no waiting builtin, no call into a script function -- gets `wait 0.05;`.
        """
        local = {f.name.lower() for f in script.functions}
        added = 0
        for function in script.functions:
            for node in list(function.body.walk()):
                if not isinstance(node, (ast.While, ast.For)) or not isinstance(node.body, ast.Block):
                    continue
                if isinstance(node, ast.For) and node.condition is not None:
                    continue  # a counted loop ends on its own
                inner = list(node.body.walk())
                if not any(isinstance(n, ast.Call) and n.unresolved for n in inner):
                    continue
                if any(isinstance(n, ast.Wait) for n in inner):
                    continue
                if any(isinstance(n, ast.Call) and not n.unresolved and (
                        (n.name or "").lower() in self._YIELDING_BUILTINS or n.namespace or n.is_pointer
                        or (n.name or "").lower() in local or (n.name or "").lower() == ai_states.WAIT_HELPER)
                       for n in inner):
                    continue
                node.body.statements.append(ast.Wait(duration=ast.Literal(value="0.05", kind="number")))
                added += 1
        if added:
            result.calls_reshaped.append(
                f"{added} loop(s) whose only wait was a removed call: `wait 0.05;` added (else an infinite loop)")

    def _drop_dead_groups(self, script: ast.Script, result: TranslationResult) -> None:
        """
        Remove statements left stranded by a call that cannot run.

        A createfx placement is a group: an assignment that creates the entry
        followed by lines setting its origin, angles and fxid. Rendering only
        the assignment inert would leave `ent = undefined;` and then five
        statements setting fields on undefined, which fails at runtime instead
        of at the line that caused it. The whole group goes.
        """
        dropped = 0
        for function in script.functions:
            kept: list[ast.Node] = []
            stranded = ""
            for stmt in function.body.statements:
                assigns_bare = (
                    isinstance(stmt, ast.Assignment)
                    and stmt.op == "="
                    and isinstance(stmt.target, ast.Identifier)
                )
                if assigns_bare:
                    value = stmt.value
                    if isinstance(value, ast.Call) and value.unresolved:
                        stranded = stmt.target.name.lower()
                        dropped += 1
                        continue
                    # Any other assignment to that name revives it.
                    if stmt.target.name.lower() == stranded:
                        stranded = ""

                # Only statements that actually use the stranded variable go
                # with it. Skipping blindly to the next assignment would take
                # unrelated code out -- `level.foo = 1` after a dropped call
                # has nothing to do with it.
                if stranded and self._mentions(stmt, stranded):
                    continue

                kept.append(stmt)
            function.body.statements = kept

        if dropped:
            result.fx_placements_dropped += dropped

    def _add_include(self, namespace: str) -> None:
        """Add an include once, in the backslash form Black Ops II uses."""
        path = namespace.replace("/", "\\")
        if any(i.path.lower() == path.lower() for i in self._includes):
            return
        self._includes.append(ast.Include(path=path))

    def _absent_finding(
        self, node: ast.Call, entry: Any, source_path: str, function_name: str
    ) -> Finding:
        return Finding(
            code="SCR_UNSUPPORTED_CALL",
            category=Category.SCRIPT,
            severity=Severity.ERROR,
            summary=f"{node.name}() has no Black Ops II equivalent",
            source_asset=source_path,
            likely_cause=entry.note or "This builtin does not exist in Black Ops II.",
            suggested_fix=(
                "Rewrite the surrounding logic, or add a script mapping override "
                "naming a replacement function."
            ),
            auto_repairable=False,
            detail={
                "function": function_name,
                "call": node.name,
                "line": node.line,
                "evidence": entry.evidence,
                "operation": str(entry.operation),
            },
        )

    def _inside_dev_block(self, function: ast.FunctionDef, target: ast.Call) -> bool:
        """True if `target` sits inside a `/# ... #/` block in this function."""
        for node in function.body.walk():
            if isinstance(node, ast.DevBlock):
                for inner in node.walk():
                    if inner is target:
                        return True
        return False

    def _collect_asset_refs(self, node: ast.Call, result: TranslationResult) -> None:
        """
        Record assets the script names.

        These are real dependencies: a script calling `precacheModel("x")` for a
        model that did not survive the port produces a runtime error, and the
        validator catches it before the map is ever launched.
        """
        lowered = node.name.lower()

        if lowered == "loadfx" and self.fx_rewrites:
            original = _string_arg(node, 0)
            replacement = self.fx_rewrites.get(original)
            if replacement and replacement != original and node.args:
                # Rewrite the literal in place so the generated source loads a
                # Black Ops II effect rather than one that does not exist.
                node.args[0] = ast.Literal(
                    value=replacement, kind="string", line=node.args[0].line
                )
                result.fx_substituted[original] = replacement

        if lowered in SOUND_CALLS and self.sound_rewrites and node.args:
            literal = sound_alias_arg(node)
            original = literal.value if literal is not None else ""
            replacement = self.sound_rewrites.get(original)
            if replacement and replacement != original:
                # In place, whichever argument it is (the second in a client script).
                literal.value = replacement
                result.sound_substituted[original] = replacement

        # An effect Black Ops II does not have cannot be loaded or placed. Left
        # in, `loadfx` returns undefined, every placement naming it refers to
        # nothing, and the effect system is handed a null where it expects a
        # description -- which is how a map that had finished loading still
        # died, with 24 `Could not load fx` lines ahead of it.
        if self.fx_unresolved and not node.unresolved:
            wanted = ""
            if lowered == "loadfx":
                wanted = _string_arg(node, 0)
            elif lowered in FX_PLACEMENT_CALLS:
                wanted = _string_arg(node, 0)
            if wanted and self._fx_is_dead(wanted):
                node.unresolved = (
                    f"effect {wanted!r} has no Black Ops II equivalent"
                )
                result.calls_unresolved.append(f"{node.name}({wanted})")

        if lowered in ASSET_CALLS:
            kind, index = ASSET_CALLS[lowered]
            value = _string_arg(node, index)
            if kind == "sound":
                literal = sound_alias_arg(node)
                value = literal.value if literal is not None else ""
            if value:
                bucket = {
                    "model": result.referenced_models,
                    "material": result.referenced_materials,
                    "fx": result.referenced_fx,
                    "sound": result.referenced_sounds,
                }.get(kind)
                if bucket is not None and value not in bucket:
                    bucket.append(value)

        if lowered in ENTITY_LOOKUP_CALLS:
            value = _string_arg(node, 0)
            # The key the name is looked up by: `getstruct( "fling_angles", "script_noteworthy" )`
            # finds a struct by its noteworthy, and checking it against targetnames reported it lost.
            key = (_string_arg(node, 1) or "targetname").lower()
            if value and key == "targetname" and value not in result.referenced_targetnames:
                result.referenced_targetnames.append(value)
            if value and f"{key}={value}" not in result.referenced_entities:
                result.referenced_entities.append(f"{key}={value}")

    def _collect_anims(self, script: ast.Script, result: TranslationResult) -> None:
        for node in script.walk():
            if isinstance(node, ast.AnimRef) and node.name not in result.referenced_anims:
                result.referenced_anims.append(node.name)

        if result.referenced_anims:
            removed = sorted({n.name for n in script.walk() if isinstance(n, ast.AnimRef) and n.unresolved})
            kept = [a for a in result.referenced_anims if a not in removed]
            result.findings.emit(
                "SCR_ANIM_REFERENCES",
                Category.SCRIPT,
                Severity.WARNING if removed else Severity.INFO,
                f"{len(result.referenced_anims)} animation references: {len(kept)} resolve against a "
                f"stock or carried animtree, {len(removed)} were removed",
                source_asset=result.source_path,
                likely_cause=(
                    "Animations are referenced by %name from the declared animtree. A "
                    "removed one belongs to a tree the port neither finds in Black Ops II "
                    "nor ships (see SCR_ANIMTREE_MISSING / SCR_ANIMATION_MISSING)."
                ),
                detail={"anims": kept[:40], "removed": removed[:40],
                        "animtrees_carried": result.animtrees_carried},
            )

    # ---- output ----------------------------------------------------------

    def _render(self, script: ast.Script, result: TranslationResult) -> str:
        header = [
            "// Translated to Call of Duty: Black Ops II by codport.",
            f"// Source: {result.source_path}",
        ]
        if result.includes_rewritten:
            header.append("// Includes remapped:")
            header += [f"//   {a} -> {b}" for a, b in result.includes_rewritten.items()]
        if result.calls_unsupported:
            header.append(
                "// UNSUPPORTED CALLS (left in place deliberately -- they have no "
                "Black Ops II equivalent and guessing would be worse):"
            )
            header += [f"//   {c}" for c in sorted(set(result.calls_unsupported))]
        header.append("")
        body = script.render()
        if client_fog.SOURCE_NAME in result.helpers_added:
            body = body.rstrip("\n") + "\n" + client_fog.HELPER_SOURCE
        if "client_sun" in result.helpers_added:
            body = body.rstrip("\n") + "\n" + client_sun.helper_source(self.sun_reference)
        if "run_anim" in result.helpers_added:
            body = body.rstrip("\n") + "\n" + run_anim.HELPER_SOURCE
        if "anim_loop" in result.helpers_added:
            body = body.rstrip("\n") + "\n" + anim_loop.HELPER_SOURCE
        if "ai_states" in result.helpers_added:
            body = body.rstrip("\n") + "\n" + ai_states.HELPER_SOURCE
        if self._carried and not self._keep_carried:
            body = body.rstrip("\n") + "\n\n// codport: the source's own helpers, which Black Ops II does not ship.\n"
            body += "\n\n".join(self._carried[name] for name in sorted(self._carried)) + "\n"
        return "\n".join(header) + body

    def _confidence(self, result: TranslationResult) -> float:
        """
        How much to trust this translation.

        Weighted by what actually breaks a script: a failed parse means the
        output is unreliable, an unsupported call means a specific behaviour is
        gone, and unverified calls are merely unknown.
        """
        if not result.parse_ok:
            return 0.2
        if result.calls_total == 0:
            return 0.95

        score = 1.0
        score -= min(0.6, len(set(result.calls_unsupported)) * 0.12)
        score -= min(0.2, len(set(result.calls_developer_only)) * 0.05)
        score -= min(0.2, len(set(result.calls_unverified)) / max(result.calls_total, 1) * 0.4)
        score -= min(0.2, result.raw_nodes * 0.05)
        return max(0.05, score)


def sound_alias_arg(node: Any) -> Any:
    """
    The literal naming the alias in a playSound-family call, or None.

    The first argument on the server; a client script passes the local client first --
    `playsound( 0, "zmb_box_move", origin )` -- so there it is the second.
    """
    def is_string(arg: Any) -> bool:
        return isinstance(arg, ast.Literal) and arg.kind == "string" and bool(arg.value)

    if not node.args:
        return None
    first = node.args[0]
    if is_string(first):
        return first
    # Only past a local client number: a server `playsound( alias, "notify" )` names its notify second.
    client = (isinstance(first, ast.Literal) and first.kind in ("int", "integer", "number")) or (
        isinstance(first, ast.Identifier) and "clientnum" in first.name.lower())
    if client and len(node.args) > 1 and is_string(node.args[1]):
        return node.args[1]
    return None


def _string_arg(node: ast.Call, index: int) -> str:
    if index >= len(node.args):
        return ""
    arg = node.args[index]
    if isinstance(arg, ast.Literal) and arg.kind in ("string", "istring"):
        return arg.value
    return ""


# ---------------------------------------------------------------------------
# external syntax validation
# ---------------------------------------------------------------------------

_GSC_TOOL_ERROR = re.compile(r"(?P<file>[^\s:]+):(?P<line>\d+):(?P<col>\d+):\s*(?P<msg>.+)")


def validate_with_gsc_tool(
    path: Any, toolchain: Any, scratch: Any = None
) -> tuple[bool, list[str]]:
    """
    Compile a translated script with gsc-tool to prove it is syntactically valid.

    A real gate and worth running, but only a *syntax* gate: gsc-tool does not
    reject unknown function names, so a clean compile is no proof that a builtin
    exists. That question is answered by the API table and by the Black Ops II
    symbol set learned from the user's install.

    The script is copied into an isolated directory to compile. gsc-tool writes
    its output next to its working directory, and compiling in place would drop
    a `t6/` folder of bytecode inside the zone project -- which is one of the
    linker's asset search paths.
    """
    import shutil
    import tempfile
    from pathlib import Path

    if not toolchain.gsc_tool.available:
        return True, ["gsc-tool not configured; syntax validated by codport's parser only"]

    script = Path(path)
    if not script.is_file():
        return False, [f"translated script not found at {script}"]

    base = Path(scratch) if scratch else Path(tempfile.gettempdir())
    base.mkdir(parents=True, exist_ok=True)

    work = Path(tempfile.mkdtemp(prefix="codport_gsc_", dir=str(base)))
    try:
        staged = work / script.name
        shutil.copy2(script, staged)

        proc = toolchain.runner.run(
            [
                toolchain.gsc_tool.require(),
                "-m", "comp", "-g", "t6", "-s", "pc", "-y",
                "-w", work, script.name,
            ],
            cwd=work,
            timeout=120,
            label=f"gsctool_{script.stem}",
        )

        output = proc.output.lower()
        # gsc-tool exits 0 even on some failures, so the output is the real
        # signal: a successful run prints "compiled <name>".
        succeeded = proc.ok and "compiled" in output and "error" not in output

        if succeeded:
            return True, []

        messages: list[str] = []
        for line in proc.lines():
            stripped = line.strip()
            if not stripped or stripped.startswith("GSC Tool"):
                continue
            m = _GSC_TOOL_ERROR.search(stripped)
            messages.append(
                f"line {m.group('line')}: {m.group('msg')}" if m else stripped
            )
        return False, messages[:20] or ["gsc-tool reported no detail"]
    finally:
        shutil.rmtree(work, ignore_errors=True)
