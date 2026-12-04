"""
Stack several Plutonium mods into one: Plutonium runs a single `mods/<name>` folder, so the mods are merged
into a new one.

* `mod.ff`: each is unpacked with OpenAssetTools' Unlinker and every asset relinked into one zone with its
  Linker (materials, technique sets and shaders, string tables, rawfiles, scripts, localized strings...). An
  asset two mods both carry comes from the one listed first; localized strings are merged entry by entry.
  The result is unpacked again and checked against the inputs, asset by asset.
* loose files (scripts/, ui/, images/, sound/, *.iwd...): copied, the first-listed mod winning a clash; an
  .iwd of the same name as another is renamed, since every .iwd in the folder loads.
* the source mods are only read. The output folder carries a marker, and only a folder with that marker is
  ever replaced.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

MARKER = ".codport_stack.json"
#: Loose files never carried over: the mod's own fastfile and description (rebuilt), the game's logs, backups.
SKIP_FILES = re.compile(r"(^mod\.ff$|^mod\.json$|\.log$|\.bak(-[\w-]+)?$|\.bak-|^" + re.escape(MARKER) + r"$)",
                        re.IGNORECASE)
LOCALIZE_DIR = Path("english") / "localizedstrings"


@dataclass
class StackResult:
    ok: bool = False
    output: Path | None = None
    assets: int = 0
    loose_files: int = 0
    conflicts: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)


def plutonium_mods(storage_t6: Path) -> list[Path]:
    """The mods Plutonium lists (folders with a mod.ff or loose content), stacks included."""
    root = Path(storage_t6) / "mods"
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and ".bak" not in p.name and any(p.iterdir()))


def _zone_lines(zone_file: Path) -> list[str]:
    out = []
    for line in zone_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.split("//", 1)[0].strip()
        if line and not line.startswith(">"):
            out.append(line)
    return out


def _asset_key(line: str) -> tuple[str, str]:
    kind, _, name = line.partition(",")
    return kind.strip(), name.strip().lstrip(",")


def _read_localize(path: Path) -> list[tuple[str, str]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    return re.findall(r"REFERENCE\s+(\S+)\s*\n\s*LANG_ENGLISH\s+(\".*\")", text)


def _write_localize(path: Path, entries: dict[str, str]) -> None:
    # As OpenAssetTools dumps and reads it.
    lines = ['VERSION             "1"', 'CONFIG              "C:/projects/cod/t6/bin/StringEd.cfg"',
             'FILENOTES           ""', ""]
    for key, value in entries.items():
        lines += [f"REFERENCE           {key}", f"LANG_ENGLISH        {value}", ""]
    lines.append("ENDMARKER")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def _unlink(unlinker: Path, runner, fastfile: Path, mod_folder: Path, out: Path) -> Path | None:
    """Unpack `fastfile` into `out`; returns its zone file. Images the mod streams from its folder are found there."""
    staging = out.parent / f"{out.name}_in"
    staging.mkdir(parents=True, exist_ok=True)
    shutil.copy2(fastfile, staging / "mod.ff")         # never run the tool against the mod's own folder
    runner.run([unlinker, "--search-path", mod_folder, "-o", out, staging / "mod.ff"], timeout=1800,
               label=f"unlink_{mod_folder.name}")
    zone = out / "zone_source" / "mod.zone"
    return zone if zone.is_file() else None


def stack(mods: list[Path], output: Path, toolchain, gamemode: str = "zm") -> StackResult:
    """Merge `mods` (first listed wins a clash) into the mod folder `output`."""
    result = StackResult(output=Path(output))
    mods = [Path(m) for m in mods]
    output = Path(output)
    if len(mods) < 2:
        result.messages.append("pick at least two mods to stack")
        return result
    if any(output.resolve() == m.resolve() for m in mods):
        result.messages.append("the stack cannot be written over one of the mods it is made from")
        return result
    if output.exists() and not (output / MARKER).is_file():
        result.messages.append(f"{output} exists and was not made by the stacker; pick another name")
        return result

    linker = Path(toolchain.linker.require())
    unlinker = linker.with_name("Unlinker.exe")
    if not unlinker.is_file():
        result.messages.append(f"OpenAssetTools' Unlinker was not found beside {linker}")
        return result

    with tempfile.TemporaryDirectory(prefix="codport_stack_") as tmp:
        tmp = Path(tmp)
        build = tmp / "build"
        zone_raw = build / "zone_raw" / "mod"
        zone_raw.mkdir(parents=True)
        (build / "zone_source").mkdir()
        stage = tmp / "stage"
        stage.mkdir()

        # Fastfiles, lowest priority first so the first-listed mod's copy of an asset is written last.
        owners: dict[tuple[str, str], str] = {}
        order: list[str] = []
        localize: dict[str, str] = {}
        localize_owner: dict[str, str] = {}
        inputs: dict[str, Path] = {}
        with_ff = [m for m in mods if (m / "mod.ff").is_file()]
        for mod in reversed(with_ff):
            dump = tmp / "dump" / mod.name
            zone = _unlink(unlinker, toolchain.runner, mod / "mod.ff", mod, dump)
            if zone is None:
                result.messages.append(f"{mod.name}: its mod.ff could not be unpacked")
                return result
            inputs[mod.name] = dump
            for line in _zone_lines(zone):
                key = _asset_key(line)
                if key[0] == "localize":
                    continue
                if key in owners and owners[key] != mod.name:
                    result.conflicts.append(f"{key[0]} {key[1]}: {mod.name} over {owners[key]}")
                if key not in owners:
                    order.append(line)
                owners[key] = mod.name
            for str_file in (dump / LOCALIZE_DIR).glob("*.str") if (dump / LOCALIZE_DIR).is_dir() else []:
                for ref, value in _read_localize(str_file):
                    if ref in localize and localize[ref] != value:
                        result.conflicts.append(f"string {ref}: {mod.name} over {localize_owner[ref]}")
                    localize[ref], localize_owner[ref] = value, mod.name
            for source in dump.rglob("*"):
                rel = source.relative_to(dump)
                if source.is_file() and rel.parts[0] != "zone_source" and rel.parent != LOCALIZE_DIR:
                    target = zone_raw / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
        # Streamed images a mod keeps beside its fastfile, for the Linker to find.
        for mod in reversed(with_ff):
            for image in (mod / "images").glob("*.iwi") if (mod / "images").is_dir() else []:
                (zone_raw / "images").mkdir(parents=True, exist_ok=True)
                shutil.copy2(image, zone_raw / "images" / image.name)

        lines = [">game,T6", ""]
        if localize:
            _write_localize(zone_raw / LOCALIZE_DIR / "mod.str", localize)
            lines.append("localize,mod")
        lines += order
        (build / "zone_source" / "mod.zone").write_text("\n".join(lines) + "\n", encoding="utf-8")
        result.assets = len(order) + (1 if localize else 0)

        if with_ff:
            argv = [linker, "--base-folder", build]
            for zone_path in toolchain.bo2_load_zones(gamemode):
                if Path(zone_path).is_file():
                    argv += ["--load", zone_path]
            argv.append("mod")
            proc = toolchain.runner.run(argv, timeout=3600, label="link_stack")
            fastfile = build / "zone_out" / "mod" / "mod.ff"
            if not fastfile.is_file():
                tail = [l for l in (proc.output or "").splitlines() if "ERROR" in l.upper()][:10]
                result.messages += ["the stacked mod.ff could not be linked"] + tail
                return result
            missing = _verify(unlinker, toolchain.runner, fastfile, mods[0], tmp / "check", order)
            if missing:
                result.messages += [f"missing from the stacked mod.ff: {m}" for m in missing[:20]]
                return result
            shutil.copy2(fastfile, stage / "mod.ff")

        # Loose files, first-listed mod last so it wins; .iwd archives never replace one another.
        placed: dict[Path, str] = {}
        for mod in reversed(mods):
            for source in sorted(p for p in mod.rglob("*") if p.is_file()):
                rel = source.relative_to(mod)
                if SKIP_FILES.search(source.name) or source.suffix.lower() == ".zip":
                    continue
                if source.suffix.lower() == ".iwd" and rel in placed:
                    rel = rel.with_name(f"{mod.name}_{rel.name}")
                if rel in placed and placed[rel] != mod.name:
                    result.conflicts.append(f"file {rel.as_posix()}: {mod.name} over {placed[rel]}")
                target = stage / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                placed[rel] = mod.name
        result.loose_files = len(placed)

        names = [m.name for m in mods]
        descriptions = []
        for mod in mods:
            try:
                meta = json.loads((mod / "mod.json").read_text(encoding="utf-8"))
                descriptions.append(f"{meta.get('name') or mod.name}")
            except (OSError, ValueError):
                descriptions.append(mod.name)
        (stage / "mod.json").write_text(json.dumps({
            "name": "Stack: " + " + ".join(descriptions),
            "author": "codport mod stacker",
            "description": "Stacked mods (first listed wins a clash): " + ", ".join(names),
            "version": "1.0",
        }, indent=4), encoding="utf-8")
        (stage / MARKER).write_text(json.dumps({"mods": names, "conflicts": result.conflicts}, indent=2),
                                    encoding="utf-8")

        # Into place file by file: a running game holds the folder's log open.
        output.mkdir(parents=True, exist_ok=True)
        wanted = {p.relative_to(stage) for p in stage.rglob("*") if p.is_file()}
        for old in [p for p in output.rglob("*") if p.is_file()]:
            rel = old.relative_to(output)
            if rel not in wanted and not SKIP_FILES.search(old.name):
                try:
                    old.unlink()
                except OSError:
                    pass
        for rel in sorted(wanted):
            target = output / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(stage / rel, target)
            except PermissionError:
                result.messages.append(f"in use (close the game and stack again): {target}")
                return result
    result.ok = True
    return result


def _verify(unlinker: Path, runner, fastfile: Path, search: Path, out: Path, order: list[str]) -> list[str]:
    """Every asset the zone lists, back out of the linked fastfile."""
    staging = out / "in"
    staging.mkdir(parents=True, exist_ok=True)
    shutil.copy2(fastfile, staging / "mod.ff")
    proc = runner.run([unlinker, "--list", staging / "mod.ff"], timeout=600, label="list_stack")
    listed = set()
    for line in (proc.output or "").splitlines():
        kind, sep, name = line.partition(",")
        if sep:
            listed.add((kind.strip(), name.strip().lstrip(",")))
    # A reference (`type,,name`) is another zone's asset: the fastfile only names it.
    wanted = [_asset_key(l) for l in order if ",," not in l]
    return [f"{k} {n}" for k, n in wanted if (k, n) not in listed]
