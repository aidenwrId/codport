"""
Check that every call in codport_debug.gsc resolves in Black Ops II zombies.

Plutonium compiles loose scripts at load and fails the load on a function that does not exist, so
each call must be a server builtin of t6zm.exe, a function of a stock script it names, or a function
of one of its #include-d stock scripts.

    python tools/debug_menu/check_calls.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from codport.bo2.exe_builtins import game_executable, read_builtin_tables  # noqa: E402
from codport.bo2.script_index import ScriptIndex  # noqa: E402

KEYWORDS = {"if", "for", "while", "switch", "return", "wait", "isdefined", "thread", "foreach", "case",
            "endon", "notify", "waittill", "waittillmatch", "waittillframeend"}
#: The dvar readers are compiled as their own opcodes, not looked up in the builtin tables (the
#: shipped zombie_coast.gsc calls GetDvarInt and runs).
OPCODE_BUILTINS = {"getdvar", "getdvarint", "getdvarfloat", "getdvarvector"}


def main() -> int:
    source = (Path(__file__).parent / "codport_debug.gsc").read_text(encoding="utf-8")
    body = re.sub(r'"[^"\n]*"', '""', re.sub(r"//[^\n]*", "", source))
    includes = [i.replace("\\", "/") for i in re.findall(r"#include\s+([\w\\]+)\s*;", body)]
    index = ScriptIndex.load(Path.home() / "Documents" / "codport" / "bo2_script_index_zm.json")
    storage = Path.home() / "AppData" / "Local" / "Plutonium" / "storage" / "t6"
    tables = read_builtin_tables(game_executable(storage, "zm")) or {}
    builtins = {name for key, table in tables.items() if key.startswith("server")
                for name, b in table.items() if not b.developer and b.max_args >= 0}
    local = set(re.findall(r"^(\w+)\s*\(", body, re.M))

    problems = []
    for namespace, name in re.findall(r"([\w\\]+)::(\w+)\s*\(", body):
        if not index.has_function(namespace.replace("\\", "/"), name):
            problems.append(f"{namespace}::{name}")
    for name in sorted(set(re.findall(r"(?<![:\w])(\w+)\s*\(", body))):
        if name.lower() in KEYWORDS or name.lower() in OPCODE_BUILTINS or name in local:
            continue
        if name.lower() in builtins or index.is_builtin(name.lower(), "server"):
            continue
        if any(index.has_function(i, name) for i in includes):
            continue
        problems.append(name)
    print(f"{len(local)} local functions; unresolved: {problems or 'none'}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
