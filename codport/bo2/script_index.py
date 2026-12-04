"""
What Black Ops II's own scripts actually export.

A ported script calls into shared libraries -- `maps\\mp\\_utility::foo()`,
`clientscripts\\mp\\_load::main()`. Whether those calls survive the port is not
a matter of degree: the T6 script engine resolves every external at map load,
and a single one it cannot find aborts the whole map with

    Unresolved external : "level_init" with 0 parameters in "" at line 1

before anything is drawn. The empty filename in that message is the tell -- the
*namespace* could not be resolved, so the engine had no file to name.

Checking the namespace exists is not enough, because the failure is usually
finer than that. Black Ops II ships `clientscripts/mp/_load.csc`, so the file is
present; it just exports `main`, `parse_structs` and a handful of flag handlers,
and not the `level_init` that Black Ops called. Same path, same library, renamed
function. Only a function-level index catches that.

So the index is built from the user's own installation rather than assumed:
every `script` asset in the game's fastfiles is unlinked, disassembled with
gsc-tool, and its `sub:<name>` lines collected. That is also why this is cheap
enough to do -- disassembly just lists the subroutine table and cannot fail the
way full decompilation can.

Nothing here is hardcoded from documentation. If a user's install differs, the
index differs with it.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

#: `sub:<name>` opens each subroutine in gsc-tool's disassembly listing.
_SUB_RE = re.compile(r"^sub:(\S+)", re.MULTILINE)

#: Every call the bytecode makes by name.
#:
#: gsc-tool emits `OP_ScriptFunctionCall println` for engine builtins exactly as
#: it does for script functions -- it does not resolve builtins, the game does,
#: at load. So the compiler cannot say which names are engine-provided, but the
#: game's own scripts can: see `_builtins_from`.
_CALL_RE = re.compile(r"OP_\w*(?:Function|Method)\w*Call\w*\s+(\S+)", re.IGNORECASE)

#: Builtins Black Ops II bytecode encodes as an opcode of their own, not as a call by name.
#:
#: `_builtins_from` finds builtins as names the stock scripts call but never define, which
#: only sees calls. `gettime()` is no call in the bytecode: gsc-tool's T6 compiler turns it into
#: `OP_GetTime`, so the name never appears and the index believed nothing provided it. The
#: translator then removed `GetTime()` from zombie_coast as unavailable (5 calls, including
#: the director's spawn cooldown), along with `abs()` and `vectortoangles()`.
#:
#: Measured, not recalled: each name below was compiled with gsc-tool for T6 and disassembled,
#: and each came out as its own opcode (`OP_GetTime`, `OP_Abs`, `OP_VectorToAngles`,
#: `OP_AnglesToForward`, `OP_AnglesToRight`, `OP_AnglesToUp`, `OP_AngleClamp180`,
#: `OP_VectorScale`, `OP_FirstArrayKey`, `OP_NextArrayKey`, `OP_IsDefined`, `OP_RealWait`,
#: `OP_WaitTillFrameEnd`). Black Ops' `realwait` is not among them -- it compiles to an
#: ordinary call; Black Ops II spells it `waitrealtime`.
OPCODE_BUILTINS: frozenset[str] = frozenset({
    "gettime", "abs", "vectortoangles", "anglestoforward", "anglestoright", "anglestoup",
    "angleclamp180", "vectorscale", "getfirstarraykey", "getnextarraykey", "isdefined",
    "waitrealtime", "waittillframeend",
})

#: A subroutine's parameters, named on the line that opens its body.
#:
#: The engine binds a call by name *and* argument count, so this is the
#: difference between a call that resolves and `Unresolved external:
#: "playloopat" with 4 parameters`. A sub taking none has no such line.
_PARAMS_RE = re.compile(
    r"^sub:(\S+)\s*\n\s*OP_SafeCreateLocalVariables([^\n]*)", re.MULTILINE
)

#: Fastfiles worth indexing, by game mode.
#:
#: Deliberately the shared libraries only. A map fastfile's scripts are loaded
#: with that map and nothing else, so indexing them would be actively wrong:
#: Black Ops II ships `character/character_mp_german_shepherd.gsc`, but every
#: map that wants dogs embeds its own copy, and a call to it from a ported map
#: resolves against nothing. What matters is not whether the game contains a
#: script somewhere, but whether it is loaded when a custom map runs.
CORE_ZONES: dict[str, tuple[str, ...]] = {
    "mp": ("common_mp", "patch_mp"),
    "zm": ("common_zm", "patch_zm"),
    "sp": ("common", "patch"),
}


def namespace_of(path: str) -> str:
    """`clientscripts/mp/_load.csc` -> `clientscripts/mp/_load`."""
    p = path.replace("\\", "/").lower().lstrip("/")
    return p.rsplit(".", 1)[0]


def _parse_animtree(path: Path) -> set[str]:
    """
    Animation names out of an `.atr`.

    The format is one name per line with `//` section comments -- no header,
    no structure. Blank lines and comments are all there is to skip.
    """
    names: set[str] = set()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return names
    for line in text.splitlines():
        line = line.split("//", 1)[0].strip()
        if line:
            names.add(line.lower())
    return names


@dataclass
class ScriptIndex:
    """Namespace -> the function names Black Ops II exports from it."""

    exports: dict[str, set[str]] = field(default_factory=dict)
    animtrees: set[str] = field(default_factory=set)
    """
    Animtrees a custom map can actually use.

    `#using_animtree("fxanim_props_dlc4")` is a Black Ops DLC tree with no
    Black Ops II counterpart, and declaring it aborts the load with
    `unknown anim tree`. Black Ops II ships `fxanim_props` -- close in name,
    and not the same tree -- so this is checked by name against the game rather
    than assumed from the spelling.
    """
    builtins: dict[str, set[str]] = field(default_factory=dict)
    exe_builtins: dict[str, set[str]] = field(default_factory=dict)
    """
    Instance -> every builtin the game's own executable resolves (codport.bo2.exe_builtins), not saved:
    attached for a conversion. `builtins` is only what stock scripts happen to call, a lower bound --
    it did not know `setwaterdrops` or `jumpbuttonpressed`, and zombie_coast lost George's water drops
    and its zipline jump to it (2026-09-25).
    """
    """
    Engine-provided function names, per instance (`server` / `client`).

    Derived rather than listed: every name Black Ops II's own scripts *call* but
    none of them *define* has to come from the engine, because the game ships
    working. 799 server and 268 client names fall out of that, against a
    hand-written table that had 25 and was missing the ones that mattered.

    The two instances differ, and the difference is not cosmetic --
    `setclientfield` is a script function on the server and a builtin on the
    client, and `playloopat` is neither on the server.
    """
    arity: dict[str, dict[str, int]] = field(default_factory=dict)
    """
    Namespace -> function -> how many parameters it declares.

    Black Ops II binds a cross-script call by name **and** argument count, so a
    function that exists can still be unreachable. Black Ops' client functions
    take `localclientnum` first and Black Ops II's do not:
    `playloopat( localclientnum, alias, origin, volume )` became
    `playloopat( aliasname, origin )`. The name resolves, the call does not, and
    the map dies with `Unresolved external: "playloopat" with 4 parameters`.
    """
    animations: dict[str, set[str]] = field(default_factory=dict)
    """
    Animtree name -> the animations it contains.

    An `.atr` is a plain list of animation names, so this is read directly.
    It catches the case the tree name alone cannot: a map declaring a tree
    Black Ops II *does* have and then asking it for an animation that only
    existed in the source game.
    """
    source_zones: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.exports)

    def has_animtree(self, name: str) -> bool:
        return name.lower() in self.animtrees

    def declared_parameters(self, namespace: str, name: str) -> int | None:
        """How many parameters the target declares, or None if not indexed."""
        funcs = self.arity.get(namespace_of(namespace))
        if funcs is None:
            return None
        return funcs.get(name.lower())

    def is_builtin(self, name: str, instance: str = "server") -> bool:
        if name.lower() in OPCODE_BUILTINS:
            return True
        from codport.bo2.exe_builtins import is_exe_builtin

        if is_exe_builtin(name, instance):
            return True
        if name.lower() in self.exe_builtins.get(instance, ()):
            return True
        known = self.builtins.get(instance)
        return bool(known) and name.lower() in known

    def providers_of(self, name: str, instance: str = "server") -> list[str]:
        """
        Namespaces exporting `name`, best first.

        Scripts of the matching instance come first: an unqualified call in a
        `.csc` resolves against client scripts, so offering it a server-side
        namespace would be a repair that cannot work.
        """
        lowered = name.lower()
        client = instance == "client"
        hits = [ns for ns, funcs in self.exports.items() if lowered in funcs]

        def rank(ns: str) -> tuple[int, int, str]:
            is_client = ns.startswith("clientscripts/")
            return (0 if is_client == client else 1, ns.count("/"), ns)

        return sorted(hits, key=rank)

    def has_animation(self, tree: str, anim: str) -> bool:
        """
        True if `anim` is in `tree`.

        Unknown trees answer True: absence of evidence is not evidence here,
        and `has_animtree` is what reports a missing tree.
        """
        known = self.animations.get(tree.lower())
        if known is None:
            return True
        return anim.lower() in known

    def has_namespace(self, namespace: str) -> bool:
        return namespace_of(namespace) in self.exports

    def has_function(self, namespace: str, name: str) -> bool:
        funcs = self.exports.get(namespace_of(namespace))
        return funcs is not None and name.lower() in funcs

    def resolve(self, namespace: str, name: str) -> str:
        """
        Empty string if the call resolves, otherwise why it does not.

        The distinction matters when reporting: a missing namespace usually
        means the source engine had a library Black Ops II dropped entirely,
        while a missing function in a namespace that exists means the library
        survived but the entry point was renamed.
        """
        ns = namespace_of(namespace)
        funcs = self.exports.get(ns)
        if funcs is None:
            return (
                f"no script '{ns}' is available to a custom map -- it is not in "
                "Black Ops II's common or patch fastfiles"
            )
        if name.lower() not in funcs:
            return f"'{ns}' exists in Black Ops II but exports no '{name}'"
        return ""

    # ---- persistence -----------------------------------------------------

    def to_dict(self) -> dict[str, object]:
        return {
            "source_zones": self.source_zones,
            "animtrees": sorted(self.animtrees),
            "builtins": {k: sorted(v) for k, v in sorted(self.builtins.items())},
            "arity": {k: dict(sorted(v.items())) for k, v in sorted(self.arity.items())},
            "animations": {k: sorted(v) for k, v in sorted(self.animations.items())},
            "exports": {k: sorted(v) for k, v in sorted(self.exports.items())},
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ScriptIndex":
        raw = data.get("exports") or {}
        return cls(
            exports={k: set(v) for k, v in raw.items()},
            animtrees=set(data.get("animtrees") or []),
            builtins={k: set(v) for k, v in (data.get("builtins") or {}).items()},
            arity={k: dict(v) for k, v in (data.get("arity") or {}).items()},
            animations={k: set(v) for k, v in (data.get("animations") or {}).items()},
            source_zones=list(data.get("source_zones") or []),
        )

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "ScriptIndex | None":
        path = Path(path)
        if not path.is_file():
            return None
        try:
            return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (ValueError, OSError):
            return None


def build_index(
    toolchain,
    zones: Iterable[Path],
    *,
    progress=None,
    timeout: float = 60.0,
) -> ScriptIndex:
    """
    Unlink the given fastfiles and index every function their scripts export.

    Failures are skipped rather than raised: an index that covers most of the
    game still catches the calls that matter, whereas refusing to build one at
    all would leave every namespaced call unchecked.
    """
    index = ScriptIndex()
    if not (toolchain.unlinker.available and toolchain.gsc_tool.available):
        return index

    unlinker = toolchain.unlinker.require()
    gsc = toolchain.gsc_tool.require()

    with tempfile.TemporaryDirectory(prefix="codport_idx_") as tmp:
        tmp_path = Path(tmp)
        dump = tmp_path / "dump"
        defined: dict[str, set[str]] = {}
        called: dict[str, set[str]] = {}

        for zone in zones:
            zone = Path(zone)
            if not zone.is_file():
                continue

            # Scripts and rawfiles in one pass: the animtrees live among the
            # rawfiles, and a second unlink of the same fastfile would double
            # the slowest part of building the index.
            toolchain.runner.run(
                [unlinker, "-o", dump, "--include-assets", "script,rawfile", zone],
                timeout=max(timeout, 300.0),
                label=f"index_{zone.stem}",
            )
            index.source_zones.append(zone.name)

        for atr in (dump / "animtrees").glob("*.atr"):
            index.animtrees.add(atr.stem.lower())
            index.animations[atr.stem.lower()] = _parse_animtree(atr)

        scripts = [
            p
            for p in dump.rglob("*")
            if p.suffix.lower() in (".gsc", ".csc") and "zone_source" not in p.parts
        ]

        for i, script in enumerate(scripts):
            if progress is not None:
                progress(i, len(scripts), "indexing Black Ops II scripts")

            instance = "client" if script.suffix.lower() == ".csc" else "server"
            toolchain.runner.run(
                [gsc, "-m", "disasm", "-g", "t6", "-s", "pc", "-i", instance, script],
                cwd=tmp_path,
                timeout=timeout,
                label=f"disasm_{script.stem}",
            )

            asm = tmp_path / "disassembled" / "t6" / (script.name + "asm")
            if not asm.is_file():
                continue

            text = asm.read_text(encoding="utf-8", errors="replace")
            ns = namespace_of(script.relative_to(dump).as_posix())
            defines = {m.lower() for m in _SUB_RE.findall(text)}
            index.exports.setdefault(ns, set()).update(defines)

            # Parameter counts. A sub with no parameters has no
            # OP_SafeCreateLocalVariables line, so seed every sub at zero and
            # then correct the ones that declare any.
            params = index.arity.setdefault(ns, {})
            params.update({n: 0 for n in defines})
            for match in _PARAMS_RE.finditer(text):
                params[match.group(1).lower()] = len(match.group(2).split())

            defined.setdefault(instance, set()).update(defines)
            called.setdefault(instance, set()).update(
                m.lower() for m in _CALL_RE.findall(text)
            )
            asm.unlink(missing_ok=True)

        shutil.rmtree(tmp_path / "disassembled", ignore_errors=True)

    for instance in set(defined) | set(called):
        index.builtins[instance] = _builtins_from(
            called.get(instance, set()), defined.get(instance, set())
        )

    return index


def _builtins_from(called: set[str], defined: set[str]) -> set[str]:
    """
    Names the engine must provide.

    A stock script only calls what resolves -- the game ships working -- so a
    name called but never defined by any script comes from the engine. Calls
    that carry a namespace are script calls by construction and are excluded.
    """
    return {
        name
        for name in called - defined
        if name and "::" not in name and "/" not in name and "\\" not in name
    }


def zones_for(game_root: Path, gamemode: str) -> list[Path]:
    """The core fastfiles to index for a given gamemode, those that exist."""
    root = Path(game_root)
    names = CORE_ZONES.get(gamemode, CORE_ZONES["mp"])
    out: list[Path] = []
    for name in names:
        for rel in (f"zone/all/{name}.ff", f"zone/english/{name}.ff"):
            candidate = root / rel
            if candidate.is_file():
                out.append(candidate)
                break
    return out
