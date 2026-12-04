"""
Command line interface.

    codport analyze  <source>                 non-destructive analysis only
    codport convert  <source> --target bo2    analyse + convert + build
    codport validate <project>                re-run validation on a project
    codport build    <project>                build (or rebuild) the fastfile
    codport compare  <project>                source-versus-port differential
    codport report   <project>                print the fidelity report
    codport install  <project>                copy the mod into Plutonium
    codport registry                          rebuild the shared map-registry mod
    codport doctor                            show the toolchain and capabilities
    codport db --rebuild                      rebuild the BO2 database

Every command exits non-zero if anything blocking remains, so a batch script
can tell a partial port from a finished one.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

from codport.core.errors import Severity
from codport.core.toolchain import Toolchain, settings_path
from codport.core.workspace import (
    Profile,
    ProjectConfig,
    Workspace,
    default_project_root,
)
from codport.version import APP_NAME, __version__

EXIT_OK = 0
EXIT_PROBLEMS = 1
EXIT_USAGE = 2
EXIT_FAILED = 3


class ConsoleProgress:
    """Progress sink that prints. Quiet mode silences everything but errors."""

    def __init__(self, quiet: bool = False, verbose: bool = False) -> None:
        self.quiet = quiet
        self.verbose = verbose
        self._last_stage = ""
        self._start = time.monotonic()

    def stage(self, name: str, detail: str = "") -> None:
        if self.quiet:
            return
        self._last_stage = name
        suffix = f"  {detail}" if detail else ""
        # Minutes since the run began, so a slow step shows in any log.
        elapsed = (time.monotonic() - self._start) / 60
        print(f"\n>> [{elapsed:5.1f}m] {name}{suffix}", flush=True)

    def progress(self, done: int, total: int, detail: str = "") -> None:
        if self.quiet or not self.verbose or not total:
            return
        if done % max(1, total // 10) == 0:
            print(f"   {detail} {done}/{total}", flush=True)

    def message(self, text: str, level: str = "info") -> None:
        if self.quiet and level not in ("error", "warning"):
            return
        prefix = {"error": "!!", "warning": " !", "info": "  "}.get(level, "  ")
        print(f"{prefix} {text}", flush=True)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _toolchain(args: argparse.Namespace) -> Toolchain:
    tc = Toolchain.load(settings_path())
    if getattr(args, "oat", None):
        tc.find_oat([args.oat])
    if getattr(args, "gsc_tool", None):
        tc.find_gsc_tool([args.gsc_tool])
    if getattr(args, "bo2", None):
        from codport.core.toolchain import ENGINE_LABELS, GameInstall

        root = Path(args.bo2)
        if root.is_dir():
            tc.games["t6"] = GameInstall(
                engine="t6",
                label=ENGINE_LABELS["t6"],
                root=root,
                zone_dirs=[d for d in (root / "zone", root / "main") if d.is_dir()],
            )
    return tc


def _open_workspace(path: str) -> Workspace:
    root = Path(path)
    if not Workspace.is_workspace(root):
        raise SystemExit(f"not a codport project: {root} (no project.json)")
    return Workspace.open(root)


def _print_findings(findings, minimum: Severity, limit: int = 40) -> None:
    selected = findings.by_severity(minimum)
    if not selected:
        print("\nNo findings at or above", minimum.label)
        return

    print(f"\nFindings ({len(selected)} at or above {minimum.label}):")
    order = sorted(selected, key=lambda f: (-f.severity, f.code))
    for finding in order[:limit]:
        mark = "fixed" if finding.repaired else ("auto" if finding.auto_repairable else "    ")
        print(f"  [{finding.severity.label:<7}] [{mark}] {finding.code}: {finding.summary}")
        if finding.suggested_fix and finding.severity >= Severity.ERROR:
            print(f"            -> {finding.suggested_fix}")
    if len(order) > limit:
        print(f"  ... and {len(order) - limit} more (see reports/findings.json)")


def _exit_code(result) -> int:
    if result.findings.by_severity(Severity.FATAL):
        return EXIT_FAILED
    return EXIT_PROBLEMS if result.findings.blocking() else EXIT_OK


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------


def cmd_analyze(args: argparse.Namespace) -> int:
    from codport.convert.pipeline import Pipeline
    from codport.detect.detector import detect

    source = Path(args.source)
    detection = detect(source)
    print(detection.render())

    if args.detect_only:
        return EXIT_OK if detection.engine else EXIT_FAILED

    workspace = _workspace_for(args, detection)
    pipeline = Pipeline(workspace, _toolchain(args), ConsoleProgress(args.quiet, args.verbose))
    result = pipeline.analyse(source)

    package = pipeline.context.package
    if package is not None:
        print("\nNormalised:")
        for kind, count in package.counts().items():
            if count:
                print(f"  {kind:<14} {count}")

        graph = pipeline.context.graph
        if graph is not None:
            print(f"\nDependency graph: {len(graph)} nodes, "
                  f"{len(graph.missing())} missing references, "
                  f"{len(graph.cycles())} cycles")

    _print_findings(result.findings, Severity.WARNING)
    print(f"\nProject: {workspace.root}")
    return _exit_code(result)


def cmd_convert(args: argparse.Namespace) -> int:
    from codport.convert.pipeline import Pipeline
    from codport.detect.detector import detect
    from codport.report.fidelity import render_fidelity

    if args.target.lower() not in ("bo2", "t6"):
        print(f"unsupported target {args.target!r}: Black Ops II is the only "
              "destination backend", file=sys.stderr)
        return EXIT_USAGE

    source = Path(args.source)
    detection = detect(source)
    workspace = _workspace_for(args, detection)

    if args.profile:
        workspace.config.profile = args.profile
    if args.zone_name:
        workspace.config.build.zone_name = args.zone_name
    if args.map_name:
        import re as _re

        if not _re.fullmatch(r"[a-z0-9_]+", args.map_name):
            print("--map-name takes lower-case letters, digits and underscores only", file=sys.stderr)
            return 2
        workspace.config.build.output_map = args.map_name
    workspace.config.build.max_repair_iterations = args.max_iterations
    workspace.save()

    progress = ConsoleProgress(args.quiet, args.verbose)
    pipeline = Pipeline(workspace, _toolchain(args), progress)

    pipeline.analyse(source)
    if pipeline.result.findings.by_severity(Severity.FATAL):
        _print_findings(pipeline.result.findings, Severity.ERROR)
        pipeline.finish()
        return EXIT_FAILED

    if args.world_mesh:
        from codport.formats.worldmesh import read_world_mesh
        package = pipeline.context.package
        package.world.extras['world_mesh'] = read_world_mesh(Path(args.world_mesh))
        package.world.readable = True
        pipeline.context.graph = package.build_graph()
        package.save(workspace.normalized)
    pipeline.load_database(force=args.rebuild_db)
    pipeline.convert()

    if not args.no_build:
        pipeline.repair_loop()

    result = pipeline.finish()

    print()
    print(render_fidelity(result.fidelity))
    _print_findings(result.findings, Severity.WARNING)

    if result.link and result.link.fastfile:
        size = result.link.byte_size / 1048576.0
        print(f"\nFastfile: {result.link.fastfile}  ({size:.2f} MB)")
    print(f"Project:  {workspace.root}")
    print(f"Reports:  {workspace.reports}")
    if result.stop_reason:
        print(f"Stopped after {result.iterations} pass(es): {result.stop_reason}")

    return _exit_code(result)


def cmd_build(args: argparse.Namespace) -> int:
    from codport.convert.pipeline import Pipeline

    workspace = _open_workspace(args.project)
    pipeline = Pipeline(workspace, _toolchain(args), ConsoleProgress(args.quiet, args.verbose))
    link = pipeline.build()

    if link.fastfile:
        print(f"\nBuilt {link.fastfile} ({link.byte_size / 1048576.0:.2f} MB)")
    else:
        print("\nNo fastfile was produced.")
    _print_findings(link.findings, Severity.WARNING)
    return EXIT_OK if link.ok else EXIT_PROBLEMS


def cmd_validate(args: argparse.Namespace) -> int:
    from codport.bo2 import db as bo2db_module
    from codport.codir.asset import CodirPackage
    from codport.convert.pipeline import Pipeline
    from codport.core.errors import FindingLog
    from codport.validate.validators import run_validators

    workspace = _open_workspace(args.project)
    pipeline = Pipeline(workspace, _toolchain(args), ConsoleProgress(args.quiet, args.verbose))

    if workspace.normalized.is_dir():
        package = CodirPackage.load(workspace.normalized)
        pipeline.context.package = package
        pipeline.context.graph = package.build_graph()

    pipeline.context.bo2db = bo2db_module.load_or_build(
        pipeline.toolchain, workspace.converted / "_dbwork"
    )

    findings = FindingLog(run_validators(pipeline.context))
    print(f"Validation of {workspace.root}")
    print(f"  {findings.counts()}")
    _print_findings(findings, Severity.NOTE)
    findings.write_json(workspace.reports / "validation.json")
    return EXIT_PROBLEMS if findings.blocking() else EXIT_OK


def cmd_compare(args: argparse.Namespace) -> int:
    from codport.report.diff import render_diff

    workspace = _open_workspace(args.project)
    report = workspace.read_report("diff.json")
    if report is None:
        print("No differential report. Run `codport convert` first.", file=sys.stderr)
        return EXIT_USAGE

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(render_diff(report))
    return EXIT_OK


def cmd_report(args: argparse.Namespace) -> int:
    from codport.report.fidelity import render_fidelity

    workspace = _open_workspace(args.project)
    report = workspace.read_report("fidelity.json")
    if report is None:
        print("No fidelity report. Run `codport convert` first.", file=sys.stderr)
        return EXIT_USAGE

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(render_fidelity(report))

    findings = workspace.read_report("findings.json")
    if findings and not args.json:
        print(f"\nFindings: {findings.get('counts')}")
    return EXIT_OK if report.get("complete") else EXIT_PROBLEMS


def cmd_install(args: argparse.Namespace) -> int:
    from codport.bo2.linker import install_to_plutonium

    workspace = _open_workspace(args.project)
    toolchain = _toolchain(args)

    if not workspace.fastfile.is_file():
        print(f"No fastfile at {workspace.fastfile}. Build first.", file=sys.stderr)
        return EXIT_USAGE

    name = args.name or workspace.config.build.mod_folder_name or workspace.config.name
    ok, detail = install_to_plutonium(
        workspace.fastfile,
        toolchain,
        name,
        loose_iwi=workspace.bo2 / "textures",
    )
    print(detail)
    return EXIT_OK if ok else EXIT_FAILED


def cmd_registry(args: argparse.Namespace) -> int:
    """
    Rebuild the shared mod that registers ported maps with the front end.

    Deliberately not part of `install`, because it is not per-map: every ported
    map's loading screen goes into one mod, so it has to be built from all of
    them at once or installing a second map would drop the first one's.
    """
    from codport.bo2.registry import build_registry_mod, discover_maps
    from codport.core.errors import FindingLog

    toolchain = _toolchain(args)
    projects = [Path(p) for p in (args.projects or [])]
    if not projects:
        root = Path(args.search) if args.search else default_project_root("").parent
        projects = sorted(p for p in root.glob("*") if (p / "project.json").is_file())

    maps = discover_maps(projects)
    if not maps:
        print("No converted projects found.", file=sys.stderr)
        return EXIT_USAGE

    findings = FindingLog()
    work = Path(args.work) if args.work else default_project_root("").parent / "_registry"
    result = build_registry_mod(toolchain, maps, work, findings)

    for finding in findings:
        print(f"  [{finding.severity}] {finding.summary}")

    if not result.ok or result.fastfile is None:
        print("registry mod: FAILED", file=sys.stderr)
        return EXIT_FAILED

    destination = Path(args.output) if args.output else None
    if destination is None and toolchain.plutonium_storage:
        destination = toolchain.plutonium_storage / "mods" / "codport_maps" / "mod.ff"

    if destination is not None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(result.fastfile, destination)

        # The fastfile carries image headers only; the pixels have to sit
        # beside it or the loading screen stays a checkerboard.
        images = destination.parent / "images"
        images.mkdir(parents=True, exist_ok=True)
        staged = result.fastfile.parent.parent.parent / "zone_raw" / "mod" / "images"
        copied = 0
        for iwi in sorted(staged.glob("*.iwi")) if staged.is_dir() else []:
            shutil.copy2(iwi, images / iwi.name)
            copied += 1
        print(f"registry mod -> {destination}  ({copied} loose texture(s))")

    print(
        f"registered {len(result.maps)} map(s); "
        f"{len(result.with_loadscreen)} with a loading screen: "
        + ", ".join(result.with_loadscreen or ["none"])
    )
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    from codport.bo2.schema import describe_capabilities
    from codport.plugins import REGISTRY, support_tier

    toolchain = _toolchain(args)
    print(f"{APP_NAME} {__version__}\n")

    print("Tools:")
    for tool in toolchain.tools:
        mark = "OK " if tool.available else "-- "
        location = str(tool.path) if tool.path else "not found"
        print(f"  {mark} {tool.label:<34} {location}")
        if not tool.available and tool.note:
            print(f"      {tool.note}")

    print("\nGames found:")
    if not toolchain.games:
        print("  none")
    for engine, game in sorted(toolchain.games.items()):
        print(f"  {engine:<5} {game.label:<40} {game.root}")

    print("\nCapabilities:")
    for name, ok in toolchain.capabilities().items():
        print(f"  {'yes' if ok else 'no ':<4} {name}")

    print("\nSource plugins:")
    for plugin in REGISTRY.all():
        if plugin.engine == "*":
            continue
        print(f"  {plugin.engine:<5} {plugin.label:<40} {support_tier(plugin.engine)}")
    print("  *     Extracted asset dump (any game)             dump only")

    if args.verbose:
        print("\nBlack Ops II backend:")
        capabilities = describe_capabilities()
        print("  Can build:")
        for asset, how in capabilities["buildable"].items():
            print(f"    {asset:<16} {how}")
        print("  Cannot build:")
        for asset, why in capabilities["not_buildable"].items():
            print(f"    {asset:<16} {why}")

    if toolchain.plutonium_storage:
        print(f"\nPlutonium storage: {toolchain.plutonium_storage}")

    toolchain.save(settings_path())
    print(f"\nSettings saved to {settings_path()}")

    missing = toolchain.missing_requirements()
    if missing:
        print("\nMissing required tools: " + ", ".join(missing))
        return EXIT_PROBLEMS
    return EXIT_OK


def cmd_db(args: argparse.Namespace) -> int:
    from codport.bo2 import db as bo2db_module

    toolchain = _toolchain(args)
    scratch = Path(args.scratch) if args.scratch else Path(".codport_dbwork")

    database = bo2db_module.load_or_build(
        toolchain, scratch, force=args.rebuild,
        progress=ConsoleProgress(args.quiet, True),
    )
    print(json.dumps(database.stats(), indent=2))

    if args.list_techsets:
        print("\nMost-used Black Ops II technique sets:")
        for profile in database.most_used(30):
            semantics = "+".join(sorted(str(s) for s in profile.dominant_semantics())) or "-"
            print(f"  {profile.usage:5d}  {profile.name:<44} {semantics}")

    return EXIT_PROBLEMS if database.degraded else EXIT_OK


# ---------------------------------------------------------------------------
# wiring
# ---------------------------------------------------------------------------


def _workspace_for(args: argparse.Namespace, detection) -> Workspace:
    if args.project:
        root = Path(args.project)
    else:
        name = detection.map_name or Path(args.source).stem or "port"
        root = default_project_root(name)

    if Workspace.is_workspace(root):
        return Workspace.open(root)

    config = ProjectConfig(
        name=root.name,
        source_path=str(args.source),
        source_game=detection.engine,
        source_game_confidence=detection.confidence,
        source_map=detection.map_name,
        source_map_type=detection.map_type,
        profile=getattr(args, "profile", None) or str(Profile.FULL_PORT),
    )
    return Workspace.create(root, config)


def cmd_packages(args):
    from codport.formats.packages import scan_packages
    report = scan_packages(Path(args.source))
    text = json.dumps(report, indent=2)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(text, encoding='utf-8')
    print(text)
    return EXIT_PROBLEMS if any(p['status'] == 'unsupported_or_invalid' for p in report['packages']) else EXIT_OK


def cmd_extract_sound(args):
    from codport.formats.soundbank import extract_bank
    report = extract_bank(Path(args.source), Path(args.output), args.limit)
    print(f"Extracted {report['extracted_count']} entries; alias names remain unresolved. See soundbank-manifest.json.")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codport",
        description=f"{APP_NAME} -- port Call of Duty maps into Black Ops II.",
        epilog="Operates only on files you already have. Ships no game assets.",
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-q", "--quiet", action="store_true", help="only errors")
    common.add_argument("-v", "--verbose", action="store_true", help="per-asset progress")
    common.add_argument("--oat", metavar="DIR", help="OpenAssetTools directory")
    common.add_argument("--gsc-tool", metavar="EXE", help="path to gsc-tool.exe")
    common.add_argument("--bo2", metavar="DIR", help="Black Ops II install directory")

    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser('packages', help='inspect local fastfiles, sound banks, IPAKs and BSP inventory')
    p.add_argument('source')
    p.add_argument('--output', help='write JSON inventory')
    p.set_defaults(func=cmd_packages)

    p = sub.add_parser('extract-sound', help='extract PC T6 SABS/SABL audio with hash-ID manifest')
    p.add_argument('source')
    p.add_argument('--output', required=True, help='empty destination folder')
    p.add_argument('--limit', type=int, help='extract only the first N entries')
    p.set_defaults(func=cmd_extract_sound)

    p = sub.add_parser("analyze", parents=[common], aliases=["analyse"],
                       help="non-destructive analysis of a source map")
    p.add_argument("source")
    p.add_argument("--project", metavar="DIR", help="project directory to use")
    p.add_argument("--detect-only", action="store_true",
                   help="identify the game and stop")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("convert", parents=[common], help="convert a map to Black Ops II")
    p.add_argument("source")
    p.add_argument("--target", default="bo2", help="destination game (only bo2)")
    p.add_argument("--profile", choices=[str(x) for x in Profile],
                   help="conversion profile")
    p.add_argument("--project", metavar="DIR", help="project directory to create or reuse")
    p.add_argument("--zone-name", default="", metavar="NAME",
                   help="fastfile zone name (leave as 'mod' unless you know why)")
    p.add_argument("--map-name", default="", metavar="NAME",
                   help="the map's name in Black Ops II, when not the source map's own (its usermaps folder, "
                        "fastfile and world): build a zombies map for multiplayer beside its zombies port")
    p.add_argument("--no-build", action="store_true",
                   help="convert but do not link the fastfile")
    p.add_argument('--world-mesh', help='validated world_mesh.json exported in COD Z-up coordinates')
    p.add_argument("--max-iterations", type=int, default=4,
                   help="repair loop budget")
    p.add_argument("--rebuild-db", action="store_true",
                   help="rebuild the Black Ops II database first")
    p.set_defaults(func=cmd_convert)

    p = sub.add_parser("build", parents=[common], help="link the fastfile for a project")
    p.add_argument("project")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("validate", parents=[common], help="re-run validation")
    p.add_argument("project")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("compare", parents=[common], help="source vs port differential")
    p.add_argument("project")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("report", parents=[common], help="print the fidelity report")
    p.add_argument("project")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("install", parents=[common], help="install the mod into Plutonium")
    p.add_argument("project")
    p.add_argument("--name", help="mod folder name")
    p.set_defaults(func=cmd_install)

    p = sub.add_parser("registry", parents=[common],
                       help="rebuild the shared mod that registers ported maps")
    p.add_argument("projects", nargs="*", help="project directories (default: all)")
    p.add_argument("--search", help="directory to scan for projects")
    p.add_argument("--output", help="where to write mod.ff")
    p.add_argument("--work", help="scratch directory for the zone project")
    p.set_defaults(func=cmd_registry)

    p = sub.add_parser("doctor", parents=[common], help="show tools and capabilities")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("db", parents=[common], help="manage the Black Ops II database")
    p.add_argument("--rebuild", action="store_true")
    p.add_argument("--list-techsets", action="store_true")
    p.add_argument("--scratch", metavar="DIR")
    p.set_defaults(func=cmd_db)

    p = sub.add_parser("gui", parents=[common], help="launch the desktop interface")
    p.set_defaults(func=cmd_gui)

    return parser


def cmd_gui(args: argparse.Namespace) -> int:
    from codport.gui.app import run_gui

    return run_gui()


def main(argv: list[str] | None = None) -> int:
    # A Windows console (or a redirected one) prints in its own code page; a finding that quotes a source
    # string with a character outside it crashed the report at the very end of a conversion (la_2, 2026-09-30).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return EXIT_FAILED
    except SystemExit:
        raise
    except Exception as exc:
        print(f"\n{type(exc).__name__}: {exc}", file=sys.stderr)
        if getattr(args, "verbose", False):
            import traceback

            traceback.print_exc()
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
