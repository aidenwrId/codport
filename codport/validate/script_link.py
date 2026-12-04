"""
Whether every script a zombies map loads will link in Black Ops II.

At map load Black Ops II resolves every include, every call into another script and every function
reference, by namespace and name, and stops at the first it cannot find::

    **** Unresolved external : "give_ballistic_knife" with 2 parameters
    in "maps/mp/zombies/_zm_powerups.gsc" at lines 1,1 ****

That one (zombie_coast v29) was not in a ported script at all. patch_zm's own `_zm_powerups` calls
`maps/mp/zombies/_zm_melee_weapon`, a script every stock zombies map carries in its own fastfile and
the port did not. So the check runs over everything the map loads: the runtime zones, then the built
map zone, which overrides them.

Only scripts the map reaches are linked: the map's own, the zombies gametype and callback scripts,
and whatever they include or name. Plutonium's patch zone carries zm_tomb scripts that never link on
another map. What stock zm_nuked itself reaches unresolved is the baseline, because the game ships
working with it -- builtins no script happens to call, for instance -- so only problems beyond it are
reported.

Scripts are disassembled with gsc-tool once per fastfile version, and the listings are cached.

Each compiled script's import table is read as well -- name, namespace, parameter count and kind, the
record the engine's linker walks -- so an unqualified call is resolved the way the game resolves it
(`codport.bo2.exe_builtins`): against the builtin tables read out of the executable first, with their
argument counts, and only then against script functions in scope. A call with fewer arguments than the
builtin's minimum, or a Black Ops method that is a function here (or the reverse), is caught; more than
the maximum is reported as a warning, since the game only ignores the extra arguments.
"""

from __future__ import annotations

import json
import re
import struct
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

CALL_RE = re.compile(
    r"^\s*OP_(ScriptFunctionCall|ScriptMethodCall|ScriptThreadCall|ScriptMethodThreadCall|"
    r"ScriptChildThreadCall|ScriptMethodChildThreadCall|GetFunction|GetResolveFunction)\s+(.+)$",
    re.MULTILINE,
)
SUB_RE = re.compile(r"^sub:(\S+)", re.MULTILINE)
INCLUDE_RE = re.compile(r"^include\s+(\S+)", re.MULTILINE)

#: Scripts the zombies engine starts from, besides the map's own and the gametype scripts.
ZOMBIES_ROOTS: tuple[str, ...] = (
    "server|maps/mp/gametypes_zm/_callbacksetup",
    "server|maps/mp/gametypes_zm/_zm_gametype",
    "server|maps/mp/zombies/_zm",
    "client|clientscripts/mp/zombies/_callbacks",
    "client|clientscripts/mp/_callbacks",
)

#: The stock zombies map whose reached problems are the baseline.
ZOMBIES_BASELINE: tuple[str, ...] = ("zm_nuked", "zm_nuked_patch")

#: Zones whose scripts reveal the engine builtins, by what they call and never define.
BUILTIN_ZONES: tuple[str, ...] = ("common_mp", "patch_mp", "common_zm", "patch_zm")

Problem = tuple[str, str, str, str]
"""
(script, kind, detail, name). kind: include, namespace, function, unqualified, disassembly -- and, from
the import tables, too_few ("<params><<min>"), call_type (how it was called: "method" or "function",
for a name the game has only as the other) and, as a warning, too_many ("<params>><max>").
"""

#: Import kinds in a T6 script's import table (flags & 0xf); 0x10 marks a developer-only import.
IMPORT_KINDS = {1: "reference", 2: "call", 3: "thread", 4: "method", 5: "method_thread"}

#: Bump when the cached per-script record changes shape.
CACHE_VERSION = 2


def read_imports(blob: bytes) -> list[list]:
    """
    A compiled T6 script's imports as [namespace, name, parameter count, kind], as the linker reads them:
    header +0x20 the table's offset, +0x36 its count; each entry name u16, namespace u16, reference count
    u16, parameter count u8, flags u8, then one u32 per reference.
    """
    if blob[:4] != b"\x80GSC":
        raise ValueError("not a compiled T6 script")

    def text(at: int) -> str:
        end = blob.find(b"\0", at)
        return blob[at:end].decode("latin-1").lower()

    at = struct.unpack_from("<I", blob, 0x20)[0]
    out: list[list] = []
    for _ in range(struct.unpack_from("<H", blob, 0x36)[0]):
        name, namespace, refs, params, flags = struct.unpack_from("<HHHBB", blob, at)
        out.append([text(namespace), text(name), params, IMPORT_KINDS.get(flags & 0xF, str(flags & 0xF))])
        at += 8 + 4 * refs
    return out


def parse_disassembly(text: str) -> dict[str, Any]:
    """Includes, defined subs and named calls/references out of a gsc-tool T6 listing."""
    calls: list[list[str]] = []
    for _op, operand in CALL_RE.findall(text):
        parts = operand.split()
        if len(parts) >= 2:
            calls.append([parts[0].lower(), parts[1].lower()])
        elif parts:
            calls.append(["", parts[0].lower()])
    return {
        "includes": [i.lower() for i in INCLUDE_RE.findall(text)],
        "subs": sorted({s.lower() for s in SUB_RE.findall(text)}),
        "calls": calls,
    }


def zone_scripts(ff: Path, *, unlinker: Path, gsc_tool: Path, runner: Any, cache_dir: Path) -> dict[str, dict]:
    """Every script in `ff`, keyed `instance|namespace`, parsed from its disassembly (cached)."""
    ff = Path(ff)
    try:
        stat = ff.stat()
    except OSError:
        return {}
    cache = Path(cache_dir) / f"v{CACHE_VERSION}_{ff.stem}_{stat.st_size}_{stat.st_mtime_ns}.json"
    if cache.is_file():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

    scripts: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="codport_link_") as tmp:
        work = Path(tmp)
        dump = work / "dump"
        runner.run([unlinker, "-o", dump, "--include-assets", "script", ff], timeout=900, label=f"link_unlink_{ff.stem}")
        for path in sorted(p for p in dump.rglob("*") if p.suffix.lower() in (".gsc", ".csc")):
            instance = "client" if path.suffix.lower() == ".csc" else "server"
            key = f"{instance}|{path.relative_to(dump).as_posix().lower().rsplit('.', 1)[0]}"
            listing = work / "disassembled" / "t6" / (path.name + "asm")
            runner.run(
                [gsc_tool, "-m", "disasm", "-g", "t6", "-s", "pc", "-i", instance, path],
                cwd=work, timeout=120, label=f"link_disasm_{path.stem}",
            )
            if not listing.is_file():
                scripts[key] = {"error": "disassembly failed"}
                continue
            scripts[key] = parse_disassembly(listing.read_text(encoding="utf-8", errors="replace"))
            listing.unlink(missing_ok=True)
            try:
                scripts[key]["imports"] = read_imports(path.read_bytes())
            except (OSError, ValueError, struct.error):
                pass

    if scripts:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(scripts), encoding="utf-8")
    return scripts


def builtins_from(zone_sets: Iterable[dict], min_callers: int = 1) -> dict[str, set[str]]:
    """
    Names stock scripts call unqualified but none defines, per instance: the engine's builtins.

    With `min_callers`, a name counts only when that many different stock scripts call it. One caller
    is no evidence for a map's own script: `check_point_in_active_zone` is called unqualified by
    common_zm's `_zm_weap_cymbal_monkey` alone and defined by no indexed script, this check passed it
    as a builtin, and zombie_coast v31 stopped at load on it.
    """
    defined: dict[str, set[str]] = defaultdict(set)
    callers: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for scripts in zone_sets:
        for key, info in scripts.items():
            if "subs" not in info:
                continue
            instance = key.split("|", 1)[0]
            defined[instance].update(info["subs"])
            for ns, name in info["calls"]:
                if not ns:
                    callers[instance][name].add(key)
    return {
        instance: {name for name, who in names.items() if len(who) >= min_callers and name not in defined[instance]}
        for instance, names in callers.items()
    }


def reachable(loaded: dict[str, dict], roots: Iterable[str]) -> set[str]:
    """Scripts linked from `roots`, following includes and namespaced calls and references."""
    seen: set[str] = set()
    stack = [root for root in roots if root in loaded]
    while stack:
        key = stack.pop()
        if key in seen:
            continue
        seen.add(key)
        info = loaded[key]
        if "subs" not in info:
            continue
        instance = key.split("|", 1)[0]
        for ns in [*info["includes"], *(ns for ns, _name in info["calls"] if ns)]:
            target = f"{instance}|{ns}"
            if target in loaded and target not in seen:
                stack.append(target)
    return seen


def problems(
    loaded: dict[str, dict],
    keys: Iterable[str],
    builtins: dict[str, set[str]],
    *,
    strict: dict[str, set[str]] | None = None,
    own: Iterable[str] = (),
    tables: Any = None,
    warnings: set[Problem] | None = None,
) -> set[Problem]:
    """
    Every include, call and reference in `keys` that resolves nowhere in `loaded`.

    Unqualified names in the scripts listed in `own` -- the map's own -- are judged against `strict`,
    the builtins at least two stock scripts call, when it is given. With the executable's builtin
    `tables` and a script's import table, its unqualified imports are resolved as the linker does
    (`_resolve_import`); calls with more arguments than a builtin takes go to `warnings`.
    """
    out: set[Problem] = set()
    own = set(own)
    for key in keys:
        info = loaded[key]
        if "subs" not in info:
            out.add((key, "disassembly", "", ""))
            continue
        instance = key.split("|", 1)[0]
        pool = strict if (strict is not None and key in own) else builtins
        scope = set(info["subs"])
        for include in info["includes"]:
            target = loaded.get(f"{instance}|{include}")
            if target is None:
                out.add((key, "include", include, ""))
            elif "subs" in target:
                scope.update(target["subs"])
        exact = tables is not None and "imports" in info
        for ns, name in info["calls"]:
            if ns:
                target = loaded.get(f"{instance}|{ns}")
                if target is None:
                    out.add((key, "namespace", ns, name))
                elif "subs" in target and name not in target["subs"]:
                    out.add((key, "function", ns, name))
            elif not exact and name not in scope and name not in (pool or {}).get(instance, set()):
                out.add((key, "unqualified", "", name))
        if exact:
            for ns, name, params, kind in info["imports"]:
                if ns:
                    continue
                found = _resolve_import(tables, instance, name, params, kind, scope)
                if found is None:
                    continue
                if found[0] == "too_many":
                    if warnings is not None:
                        warnings.add((key, *found))
                else:
                    out.add((key, *found))
    return out


def _resolve_import(
    tables: Any, instance: str, name: str, params: int, kind: str, scope: set[str]
) -> tuple[str, str, str] | None:
    """
    One unqualified import, resolved in the linker's order (t6zm.exe 0x4f03e0): a call, function
    reference or method call is looked up in the builtin tables first -- and then its argument count
    decides -- and only when no builtin has the name, among the script functions in scope. Threads
    only ever resolve to script functions. None when it links; otherwise (kind, detail, name).
    """
    as_method = kind in ("method", "method_thread")
    if kind in ("call", "reference", "method"):
        builtin = tables.get(f"{instance}|{'method' if as_method else 'function'}", {}).get(name)
        if builtin is not None:
            if params < builtin.min_args:
                return ("too_few", f"{params}<{builtin.min_args}", name)
            if params > builtin.max_args:
                return ("too_many", f"{params}>{builtin.max_args}", name)
            return None
    if name in scope:
        return None
    other = tables.get(f"{instance}|{'function' if as_method else 'method'}", {}).get(name)
    if other is not None and kind in ("call", "method"):
        return ("call_type", "method" if as_method else "function", name)
    return ("unqualified", "", name)


def link_check(
    map_scripts: dict[str, dict],
    runtime_scripts: list[dict[str, dict]],
    *,
    baseline_scripts: dict[str, dict] | None,
    builtin_sets: list[dict[str, dict]],
    roots: Iterable[str] = ZOMBIES_ROOTS,
    tables: Any = None,
) -> dict[str, Any]:
    """
    The problems `map_scripts` reach beyond what the stock baseline map reaches.

    Unqualified names are judged leniently: any name a stock script calls and none defines counts as a
    builtin. Requiring two callers instead flagged `hasdobj`, `precacherumble`, `useweaponhidetags`,
    `setplayercollision` and `clearalternateaimparams` -- all real engine functions -- on
    zombie_coast v32, and would not have caught the one that mattered on merit:
    `check_point_in_active_zone` has a stock caller too, reached when stock zm_nuked loads.

    What separated them is the parameter count, which the game reports ("with 1 parameters"). gsc-tool's
    listing does not give it, but each script's import table does, and with the executable's builtin
    `tables` (codport.bo2.exe_builtins) unqualified calls are resolved exactly as the linker resolves
    them: zombie_coast v44's `self isspectating()` -- a Black Ops client method, a client function
    taking 1 to 2 arguments here -- is a `call_type` problem. Without tables, the lenient name rule.
    """
    builtins = builtins_from(builtin_sets)
    # Builtins read out of the executable, which no stock script happens to call (exe_builtins).
    from codport.bo2.exe_builtins import EXE_BUILTINS

    for instance, names in EXE_BUILTINS.items():
        builtins.setdefault(instance, set()).update(names)
    roots = tuple(roots)

    def run(own: dict[str, dict]) -> tuple[set[str], set[Problem], set[Problem]]:
        loaded: dict[str, dict] = {}
        for scripts in runtime_scripts:
            loaded.update(scripts)
        loaded.update(own)
        gametypes = {k for k in loaded if k.startswith("server|maps/mp/gametypes_zm/z")}
        keys = reachable(loaded, set(own) | set(roots) | gametypes)
        warned: set[Problem] = set()
        return keys, problems(loaded, keys, builtins, tables=tables, warnings=warned), warned

    stock, stock_warned = run(baseline_scripts)[1:] if baseline_scripts else (set(), set())
    stock_signatures = {(kind, ns, name) for _key, kind, ns, name in stock | stock_warned}
    keys, found, warned = run(map_scripts)
    new = sorted(p for p in found if (p[1], p[2], p[3]) not in stock_signatures)
    return {
        "map_scripts": len(map_scripts),
        "reached": len(keys),
        "baseline_problems": len(stock),
        "exact": tables is not None,
        "problems": [list(p) for p in new],
        "warnings": [list(p) for p in sorted(w for w in warned if (w[1], w[2], w[3]) not in stock_signatures)],
        "ok": bool(map_scripts) and not new,
    }


def check_zombies_map(
    fastfile: Path,
    runtime_zones: list[Path],
    game_root: Path,
    *,
    unlinker: Path,
    gsc_tool: Path,
    runner: Any,
    cache_dir: Path,
    exe: Path | None = None,
) -> dict[str, Any]:
    """
    Link-check a built zombies fastfile against the zones loaded with it and stock zm_nuked, resolving
    builtins against `exe`'s own tables when it is a build codport knows.
    """
    options = dict(unlinker=unlinker, gsc_tool=gsc_tool, runner=runner, cache_dir=cache_dir)
    zone_dir = Path(game_root) / "zone" / "all"
    runtime = [zone_scripts(zone, **options) for zone in runtime_zones]
    baseline: dict[str, dict] = {}
    for name in ZOMBIES_BASELINE:
        baseline.update(zone_scripts(zone_dir / f"{name}.ff", **options))
    builtin_sets = [*runtime, baseline, *(zone_scripts(zone_dir / f"{name}.ff", **options) for name in BUILTIN_ZONES)]
    tables = None
    if exe is not None:
        from codport.bo2.exe_builtins import read_builtin_tables

        tables = read_builtin_tables(Path(exe), cache_dir=cache_dir)
    result = link_check(
        zone_scripts(fastfile, **options), runtime, baseline_scripts=baseline, builtin_sets=builtin_sets,
        tables=tables,
    )
    result["baseline"] = list(ZOMBIES_BASELINE)
    return result
