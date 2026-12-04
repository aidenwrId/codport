"""
Build the Borderlands-style cel shading mod (codport/mods/celshade.py) and, with --install, put it in
Plutonium's mods folder as `mods/zm_celshade` (enable it from the game's Mods menu).

    python tools/mods/build_celshade.py [--install] [--out <folder>]
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from codport.core.toolchain import Toolchain  # noqa: E402
from codport.mods import celshade  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true", help="copy into Plutonium's mods folder")
    parser.add_argument("--out", type=Path, default=None, help="where the built mod folder goes")
    args = parser.parse_args()

    from codport.bo2.db import default_cache_path

    work = default_cache_path().parent / "mods" / celshade.MOD_NAME
    out = args.out or work.parent / f"{celshade.MOD_NAME}_out"
    shutil.rmtree(out, ignore_errors=True)
    result = celshade.build(Toolchain.discover(), work / "project", out)
    for message in result.messages:
        print(message)
    if not result.ok:
        print("build failed")
        return 1
    print(f"built {out}")
    if args.install:
        ok, detail = celshade.install(out)
        print(detail)
        if not ok:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
