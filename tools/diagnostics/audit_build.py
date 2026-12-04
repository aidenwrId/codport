"""
Audit a built codport project's fastfile, and optionally an installed copy.

    python tools/diagnostics/audit_build.py <project dir> [--installed <ff>] [--max-pairs N]

Writes `<project>/reports/output_audit.json` and prints the blocking problems.
Offline only: it runs the world Unlinker on the fastfile and never starts the game.
Exit code 0 when nothing blocking was found, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from codport.core.toolchain import Toolchain  # noqa: E402
from codport.core.workspace import Workspace  # noqa: E402
from codport.validate.output_audit import audit_output, verify_installed  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("project", type=Path)
    ap.add_argument("--fastfile", type=Path)
    ap.add_argument("--installed", type=Path)
    ap.add_argument("--source-package", type=Path)
    ap.add_argument("--max-pairs", type=int, default=1500)
    args = ap.parse_args(argv)

    ws = Workspace.open(args.project)
    cfg = ws.config
    zone = cfg.effective_zone_name()
    fastfile = args.fastfile or ws.bo2 / "zone_out" / zone / f"{zone}.ff"
    zone_file = ws.zone_source / f"{zone}.zone"

    source_pkg = args.source_package
    if source_pkg is None:
        found = sorted((ws.root / "extracted" / "worldpkg").glob("*/clipmap.json"))
        source_pkg = found[0].parent if found else None

    tc = Toolchain.discover()
    game = tc.games.get("t6")
    local = Path(os.path.expandvars(r"%LOCALAPPDATA%\codport"))

    # A zombies map links its core weapons from a stock zone dump; its technique sets are checked
    # against that dump, the same folder the pipeline passed to the linker.
    donor_roots: list[Path] = []
    if cfg.gamemode() == "zm":
        from codport.bo2.db import default_cache_path
        from codport.bo2.zombies_weapons import donor_folder, donor_ready

        folder = donor_folder(default_cache_path().parent)
        if donor_ready(folder):
            donor_roots.append(folder)

    report = audit_output(
        fastfile,
        zone_file=zone_file,
        zone_raw=ws.zone_raw,
        unlinker=tc.world_unlinker.require(),
        runner=tc.runner,
        game_root=game.root if game else None,
        gamemode=cfg.gamemode(),
        plutonium_storage=tc.plutonium_storage,
        source_package_dir=source_pkg,
        work_root=local / "audit",
        index_cache=local / "zone_index_t6.json",
        tools={"linker": tc.world_linker.path, "unlinker": tc.world_unlinker.path, "image_converter": tc.image_converter.path},
        max_pairs=args.max_pairs,
        donor_roots=donor_roots,
        gsc_tool=tc.gsc_tool.path if tc.gsc_tool.available else None,
        # Every Black Ops II dump on disk, against the source's own images (output_audit.check_image_name_collisions).
        image_donor_roots=sorted(p for p in (local / "donors").glob("*") if (p / "images").is_dir()),
        source_image_roots=[ws.root / "extracted" / "images", ws.root / "recovered_images"],
    )
    if args.installed:
        report["installed"] = verify_installed(report, args.installed)
        if not report["installed"]["matches"]:
            report["blocking"].append("the installed fastfile is not the audited build")
            report["ok"] = False

    out = ws.root / "reports" / "output_audit.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"audit written to {out}")
    print(f"fastfile sha256 {report['sha256']}  ok={report['ok']}")
    for problem in report["blocking"]:
        print(f"  BLOCKING: {problem}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
