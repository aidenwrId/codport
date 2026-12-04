"""
Try a script fix in game without rebuilding the map.

The functions the map patches append to a map's server script (George's behaviour on zombie_coast:
codport/gsc/director.py GEORGE_SERVER) are compared with the ones compiled into the installed build
(its compile inputs, `scripts_src`). The changed ones go into a Plutonium loose script in the map's own
folder, `storage/t6/scripts/zm/<map>/codport_hotpatch.gsc`, which swaps them in with Plutonium's
`replacefunc` when the map loads. Plutonium compiles loose scripts on load: edit the tool, run this,
restart the map.

It is a test aid, never part of a build: a confirmed fix ships in the next real build, after which this
finds nothing changed and recycles the hot-patch script.

    python tools/dev/hotpatch.py C:/Users/iibug/Documents/codport/zombie_coast_bo2_v66
    python tools/dev/hotpatch.py <project> --remove
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

BS = chr(92)
HEAD = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*$")
CALL = re.compile(r"(?<![\w\\:])([A-Za-z_][A-Za-z0-9_]*)(\s*\()")
POINTER = re.compile(r"(?<![\w\\])::([A-Za-z_][A-Za-z0-9_]*)")
NAME = "codport_hotpatch.gsc"
#: Set-up functions the map calls once while it loads, possibly before this script's swap: run again after it.
RERUN_ONCE = frozenset({"codport_bo1_announcer", "codport_dynents"})
#: New functions the build starts from a call the hot-patch cannot swap, and the statement that starts them.
HOT_SETUP = {
    "codport_ai_stuck_watch": f"maps{BS}mp{BS}zombies{BS}_zm_spawner::add_custom_zombie_spawn_logic( ::codport_ai_stuck_watch );",
    "codport_mule_kick_collision": "level thread codport_mule_kick_collision();",
}


def functions(text: str) -> dict[str, str]:
    """name -> text for each top-level function: `name( args )` at column 0, `{`, through `}` at column 0."""
    lines = text.replace(chr(13), "").split(chr(10))
    out: dict[str, str] = {}
    i = 0
    while i < len(lines):
        m = HEAD.match(lines[i])
        if m and i + 1 < len(lines) and lines[i + 1].strip() == "{":
            j = i + 2
            while j < len(lines) and lines[j].rstrip() != "}":
                j += 1
            out[m.group(1)] = chr(10).join(lines[i:j + 1])
            i = j + 1
        else:
            i += 1
    return out


def normal(text: str) -> str:
    """A function's text without comments, blank lines or trailing spaces: what the compiler sees."""
    kept = []
    for line in text.split(chr(10)):
        code = line.split("//", 1)[0].rstrip()
        if code.strip():
            kept.append(code)
    return chr(10).join(kept)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def candidate_functions(map_name: str) -> dict[str, str]:
    """The functions the tool's current map patches append to the map's server script."""
    from codport.gsc.map_patches import MAP_PATCHES

    patches = MAP_PATCHES.get(map_name)
    if patches is None:
        return {}
    out: dict[str, str] = {}
    server = f"maps/mp/{map_name}"
    from codport.gsc.map_patches import AppendPatch

    for patch in patches.scripts:
        if isinstance(patch, AppendPatch) and patch.script.startswith(server) and patch.script.endswith(".gsc"):
            # Functions naming animations (%anim, #animtree) need their script's using_animtree: build only.
            out.update({n: t for n, t in functions(patch.text).items() if "%" not in t and "#animtree" not in t})
    # The zombies adapter's own appended functions (announcer, Mule Kick power) live in every map's server script.
    from codport.gsc import zombies_adapter

    from codport.convert import dynents

    for name, body in functions(dynents.DYNENT_SERVER).items():
        out.setdefault(name, body)
    for value in vars(zombies_adapter).values():
        if isinstance(value, str) and zombies_adapter.MARKER in value and "\n{" in value:
            for name, body in functions(value).items():
                out.setdefault(name, body)
    return out


def baseline_functions(scripts_src: Path, map_name: str) -> dict[str, tuple[str, str]]:
    """name -> (script path as GSC names it, text) over the installed build's own server scripts."""
    out: dict[str, tuple[str, str]] = {}
    for path in sorted((scripts_src / "maps" / "mp").glob(f"{map_name}*.gsc")):
        gsc_path = BS.join(["maps", "mp", path.stem])
        text = path.read_bytes().decode("utf-8", "replace")
        for name, body in functions(text).items():
            out.setdefault(name, (gsc_path, body))
    return out


def includes(scripts_src: Path, map_name: str) -> list[str]:
    main = scripts_src / "maps" / "mp" / f"{map_name}.gsc"
    text = main.read_bytes().decode("utf-8", "replace").replace(chr(13), "")
    return [line for line in text.split(chr(10)) if line.startswith("#include")]


def qualify(body: str, local: set[str], baseline: dict[str, tuple[str, str]]) -> str:
    """Calls and pointers to the map's own functions this script does not define, by their file."""
    def call(m: re.Match) -> str:
        name = m.group(1)
        if name in local or name not in baseline:
            return m.group(0)
        return f"{baseline[name][0]}::{name}{m.group(2)}"

    def pointer(m: re.Match) -> str:
        name = m.group(1)
        if name in local or name not in baseline:
            return m.group(0)
        return f"{baseline[name][0]}::{name}"

    return POINTER.sub(pointer, CALL.sub(call, body))


def hot_script(map_name: str, changed: list[str], candidates: dict[str, str],
               baseline: dict[str, tuple[str, str]], include_lines: list[str]) -> str:
    local = set(candidates)
    swaps = [f"\treplacefunc( {baseline[n][0]}::{n}, ::{n} );" for n in changed if n in baseline]
    body = [qualify(candidates[n], local, baseline) for n in candidates]
    return chr(10).join([
        "// codport hot-patch -- a TEST AID, not part of the map (tools/dev/hotpatch.py).",
        f"// Swaps {len(swaps)} changed function(s) into the installed {map_name} build when it loads:",
        *[f"//   {n}" for n in changed],
        "// Delete this file (or run hotpatch.py --remove) to play the installed build as it is.",
        "",
        *include_lines,
        "",
        "main()",
        "{",
        f'\tif ( getdvar( "mapname" ) != "{map_name}" )',
        "\t{",
        "\t\treturn;",
        "\t}",
        *swaps,
        *[f"	level thread codport_hotpatch_rerun_{n}();" for n in changed if n in RERUN_ONCE],
        *[f"	{HOT_SETUP[n]}" for n in changed if n in HOT_SETUP and n not in baseline],
        *(["	level thread codport_hotpatch_on_spawn();"] if any(n.startswith("codport_on_spawn_") for n in candidates) else []),
        "}",
        "",
        # A codport_on_spawn_* function runs for every player as they spawn: what the build calls from a
        # function the hot-patch cannot swap (the adapter's character setup, a patched Black Ops function).
        *([chr(10).join(["codport_hotpatch_on_spawn()", "{", "	for ( ;; )", "	{",
                         "		level waittill( \"connected\", player );",
                         "		player thread codport_hotpatch_spawned();", "	}", "}", "",
                         "codport_hotpatch_spawned()", "{", "	self endon( \"disconnect\" );", "	for ( ;; )", "	{",
                         "		self waittill( \"spawned_player\" );", "		wait 0.1;",
                         *[f"		self thread {n}();" for n in candidates if n.startswith("codport_on_spawn_")],
                         "	}", "}"])]
          if any(n.startswith("codport_on_spawn_") for n in candidates) else []),
        "",
        *[chr(10).join([f"codport_hotpatch_rerun_{n}()", "{", "	flag_wait( \"start_zombie_round_logic\" );",
                        f"	{n}();", "}"]) for n in changed if n in RERUN_ONCE],
        "",
        (chr(10) * 2).join(body),
        "",
    ])


def compile_check(text: str) -> str:
    """"" when gsc-tool compiles the script for Black Ops II, else its output. Plutonium compiles it again
    on load, but a syntax error there stops the map loading."""
    import subprocess
    import tempfile

    from codport.core.toolchain import Toolchain

    tool = Toolchain.discover().gsc_tool
    if not tool.available:
        return ""
    with tempfile.TemporaryDirectory(prefix="codport_hot_") as tmp:
        source = Path(tmp) / "in" / NAME
        source.parent.mkdir(parents=True)
        source.write_bytes(text.encode("utf-8"))
        proc = subprocess.run([str(tool.path), "-m", "comp", "-g", "t6", "-s", "pc", str(source)],
                              cwd=tmp, capture_output=True, text=True)
        if (Path(tmp) / "compiled" / "t6" / NAME).is_file():
            return ""
        return (proc.stdout + proc.stderr).strip()


def link_check(text: str, scripts_src: Path, storage: Path, project: Path) -> list[str]:
    """
    Unqualified calls nothing in Black Ops II resolves (codport.gsc.call_check): the v173 hot-patch's
    `SetScale` compiled and stopped the map at load. Empty when the game's tables cannot be read.
    """
    from codport.bo2.exe_builtins import game_executable, read_builtin_tables
    from codport.bo2.script_index import ScriptIndex
    from codport.gsc.call_check import defined_functions, unknown_calls

    exe = game_executable(storage, "zm")
    tables = read_builtin_tables(exe) if exe else None
    if not tables:
        print("warning: Black Ops II's builtin tables could not be read; calls not checked", file=sys.stderr)
        return []
    builtins = {name for key, table in tables.items() if key.startswith("server|") for name in table}
    index = ScriptIndex.load(project.parent / "bo2_script_index_zm.json")
    known: set[str] = set()
    if index:
        known |= {name for names in index.exports.values() for name in names}
    for path in scripts_src.rglob("*.gsc"):
        known |= defined_functions(path.read_bytes().decode("utf-8", "replace"))
    return unknown_calls(text, known, lambda name: name in builtins or (index and index.is_builtin(name)))


def recycle(path: Path) -> None:
    import subprocess

    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName Microsoft.VisualBasic; "
                    f"[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile('{path}', 'OnlyErrorDialogs', 'SendToRecycleBin')"],
                   check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split(chr(10) * 2)[0])
    parser.add_argument("project", type=Path)
    parser.add_argument("--map", default="zombie_coast")
    parser.add_argument("--remove", action="store_true", help="recycle the hot-patch script")
    args = parser.parse_args()

    storage = Path(os.path.expandvars(r"%LOCALAPPDATA%")) / "Plutonium" / "storage" / "t6"
    target = storage / "scripts" / "zm" / args.map / NAME
    if args.remove:
        if target.is_file():
            recycle(target)
            print(f"recycled {target}")
        else:
            print("no hot-patch installed")
        return 0

    # The comparison is against what the game actually runs: the project's last build must be the
    # installed one, or "changed" would be measured against the wrong scripts.
    built = args.project / "bo2" / "zone_out" / args.map / f"{args.map}.ff"
    installed = storage / "usermaps" / args.map / f"{args.map}.ff"
    if not built.is_file() or not installed.is_file() or sha256(built) != sha256(installed):
        print("the installed map is not this project's last build; rebuild and install first", file=sys.stderr)
        return 2

    scripts_src = args.project / "scripts_src"
    candidates = candidate_functions(args.map)
    if not candidates:
        print(f"no map patches append functions to {args.map}'s server script", file=sys.stderr)
        return 2
    baseline = baseline_functions(scripts_src, args.map)
    changed = [n for n, body in candidates.items()
               if n not in baseline or normal(body) != normal(baseline[n][1])]
    if not [n for n in changed if n in baseline or n in HOT_SETUP]:
        if target.is_file():
            recycle(target)
            print(f"nothing changed against the installed build; recycled {target}")
        else:
            print("nothing changed against the installed build")
        return 0

    text = hot_script(args.map, changed, candidates, baseline, includes(scripts_src, args.map))
    problem = compile_check(text)
    if problem:
        print("the hot-patch does not compile, not installing it:" + chr(10) + problem, file=sys.stderr)
        return 1
    unknown = link_check(text, scripts_src, storage, args.project)
    if unknown:
        print("the hot-patch calls what Black Ops II does not have (Unresolved external at load), not "
              "installing it: " + ", ".join(unknown), file=sys.stderr)
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode("utf-8"))
    print(f"wrote {target}")
    for name in changed:
        print(f"  {'swapped' if name in baseline else 'new    '}  {name}")
    print("restart the map (or load it) to run the patched functions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
