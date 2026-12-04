"""
What Black Ops II actually has loaded while a ported map runs.

A zone reference (`techniqueset,,name`) is a promise that some fastfile the game
has already loaded contains the asset. The linker does not check that promise
for technique sets, and a promise kept only at *link* time is worthless: the
linker is handed whatever fastfiles codport chose to `--load`, while the game
loads its own fixed set.

That gap shipped every Black Ops II port of mp_area51 with no world at all. All
fourteen `wpc_` world technique sets, the sky's `mc_skycubemaphdr_*` and the
minimap's `sw4_2d_compass_map_static_*` exist only inside individual map
fastfiles -- `wpc_lit_sm_r0c0n0s0_1zzj1138` is contained in 38 stock map zones
and in none of the zones a multiplayer map runs with -- so every world surface
pointed at a technique set nothing had loaded. Props drew, because their `mc_`
shaders live in `common_mp` and `patch_mp`; the world and the sky were a black
void.

Stock maps solve this by carrying their own copies, under the original names.
That is safe precisely because no runtime zone holds those names: a map-local
technique set unloads with the map and overrides nothing. The old rule "never
embed a technique set" is only true for names a runtime zone *does* contain,
where an embedded copy would replace the game's own and black-screen the menu.

So each technique set a port uses is resolved against the real runtime set:

* contained in a runtime zone  -> stays a reference;
* contained only in stock map zones -> embedded, dumped from a stock donor zone
  (`techniquesets/<name>.json` + `shader_bin/*.cso`, the format OpenAssetTools'
  own T6 loader reads);
* contained nowhere -> a FATAL finding. A world surface with no technique set
  does not draw, and there is nothing honest to substitute.

The runtime set for multiplayer is the one Plutonium's console log records
loading before and with `mp_area51` (2026-09-15): code_pre_gfx_mp, patch_mp,
plutonium_mp, Plutonium's ffotd_tu17_mp_147, code_post_gfx_mp, common_mp,
common_patch_mp and the dlc*_load_mp zones. `ui_mp` is excluded because it is
unloaded before the map loads, and the faction zones because which ones load
depends on the teams.

The zombies set is the one `storage/t6/main/console_zm.log` records for
`devmap zombie_coast` (2026-09-14): patch_zm, plutonium_zm, code_post_gfx_zm,
ffotd_tu17_zm_147, common_zm and the dlc*_load_zm zones, with `ui_zm` unloaded
first. It is not simply the multiplayer structure: there is no common_patch_zm.
The ffotd zones hold only stringtables, rawfiles and scripts (listed 2026-09-15).
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from codport.bo2.schema import AssetType
from codport.core.errors import Category, FindingLog, Severity

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

#: Fastfiles loaded while a map runs, relative to the Black Ops II install.
RUNTIME_ZONES: dict[str, tuple[str, ...]] = {
    "mp": (
        "zone/all/code_pre_gfx_mp.ff",
        "zone/all/patch_mp.ff",
        "zone/all/code_post_gfx_mp.ff",
        "zone/all/common_mp.ff",
        "zone/all/common_patch_mp.ff",
        "zone/all/dlc0_load_mp.ff",
        "zone/all/dlczm0_load_mp.ff",
        "zone/all/dlc1_load_mp.ff",
        "zone/all/dlc2_load_mp.ff",
        "zone/all/dlc3_load_mp.ff",
        "zone/all/dlc4_load_mp.ff",
        "zone/all/dlc0dd_load_mp.ff",
        "zone/all/seasonpass_load_mp.ff",
    ),
    # Observed in storage/t6/main/console_zm.log for `devmap zombie_coast`
    # (Plutonium r5346, 2026-09-14). code_pre_gfx_zm is not in that log, but it
    # loads before that log opens: code_pre_gfx_mp is likewise missing from
    # console_mp.log yet is the first zone in the fuller console.log of the same
    # multiplayer session. There is no common_patch_zm on disk; the earlier guess
    # listed one. Zones missing from an install are skipped by runtime_zone_paths.
    "zm": (
        "zone/all/code_pre_gfx_zm.ff",
        "zone/all/patch_zm.ff",
        "zone/all/code_post_gfx_zm.ff",
        "zone/all/common_zm.ff",
        "zone/all/dlc0_load_zm.ff",
        "zone/all/dlczm0_load_zm.ff",
        "zone/all/dlc1_load_zm.ff",
        "zone/all/dlc2_load_zm.ff",
        "zone/all/dlc3_load_zm.ff",
        "zone/all/dlc4_load_zm.ff",
        "zone/all/dlc0dd_load_zm.ff",
        "zone/all/seasonpass_load_zm.ff",
    ),
}

#: Zones Plutonium itself adds, relative to its t6 storage folder. Glob patterns are
#: allowed: both logs load Plutonium's own patch zone (`ffotd_tu17_mp_147`,
#: `ffotd_tu17_zm_147`) before common_*, and its name carries a version.
PLUTONIUM_RUNTIME_ZONES: dict[str, tuple[str, ...]] = {
    "mp": ("zone/plutonium_mp.ff", "zone/ffotd_*_mp_*.ff"),
    "zm": ("zone/plutonium_zm.ff", "zone/ffotd_*_zm_*.ff"),
}

INDEX_VERSION = 1


def runtime_zone_paths(
    game_root: Path | None, gamemode: str, plutonium_storage: Path | None = None
) -> list[Path]:
    """The runtime zones for a mode that exist on this machine, in load order."""
    mode = "zm" if gamemode == "zm" else "mp"
    paths: list[Path] = []
    if game_root is not None:
        paths += [p for rel in RUNTIME_ZONES[mode] if (p := Path(game_root) / rel).is_file()]
    if plutonium_storage is not None:
        for rel in PLUTONIUM_RUNTIME_ZONES[mode]:
            if any(ch in rel for ch in "*?["):
                paths += sorted(p for p in Path(plutonium_storage).glob(rel) if p.is_file())
            elif (p := Path(plutonium_storage) / rel).is_file():
                paths.append(p)
    return paths


def runtime_contained(toolchain: Any, gamemode: str, kind: str) -> set[str]:
    """
    Every asset of `kind` that a zone loaded with a map of `gamemode` contains.

    Empty when the zones cannot be listed. Listings come from the shared on-disk index, so
    after the first build on a machine this costs no Unlinker run.
    """
    from codport.bo2.db import default_cache_path

    games = getattr(toolchain, "games", None) or {}
    game = games.get("t6")
    unlinker = toolchain.source_unlinker()
    index = ZoneIndex(
        unlinker.path if unlinker.available else None,
        toolchain.runner,
        default_cache_path().parent / "zone_index_t6.json",
    )
    found: set[str] = set()
    storage = getattr(toolchain, "plutonium_storage", None)
    for path in runtime_zone_paths(game.root if game else None, gamemode, storage):
        listing = index.listing(path)
        if listing is not None:
            found |= listing.contained.get(kind, set())
    index.save()
    return found


def donor_zone_paths(
    game_root: Path | None, gamemode: str, exclude: Iterable[Path] = ()
) -> list[Path]:
    """
    Stock fastfiles a map-local asset can be taken from, best first.

    Same-mode maps first, then the other mode's maps, then every other zone the
    map does not run with. That last group matters: for a multiplayer map,
    `code_post_gfx_zm` is such a zone -- it is only loaded for zombies -- and it
    is the only place `flamethrowerfx_color_distort_overlay_bloom_*` exists. A
    copy taken from a zone the map never loads overrides nothing.

    `exclude` is the runtime set for the mode: an asset a runtime zone holds must
    be referenced, never copied. Order within a group is alphabetical so a
    rebuild picks the same donor.
    """
    if game_root is None:
        return []
    zone_dir = Path(game_root) / "zone" / "all"
    if not zone_dir.is_dir():
        return []
    excluded = {Path(p).stem.lower() for p in exclude}
    prefix = "zm_" if gamemode == "zm" else "mp_"

    def rank(path: Path) -> tuple[int, str]:
        stem = path.stem.lower()
        if stem.startswith(prefix):
            return (0, stem)
        if stem.startswith(("mp_", "zm_")):
            return (1, stem)
        return (2, stem)

    candidates = [p for p in zone_dir.glob("*.ff") if p.stem.lower() not in excluded]
    return sorted(candidates, key=rank)


# ---------------------------------------------------------------------------
# zone listings
# ---------------------------------------------------------------------------


@dataclass
class ZoneListing:
    """What one fastfile contains and what it only references, by asset type."""

    path: str
    contained: dict[str, set[str]] = field(default_factory=dict)
    referenced: dict[str, set[str]] = field(default_factory=dict)

    def contains(self, kind: str, name: str) -> bool:
        return name in self.contained.get(kind, ())

    def to_dict(self) -> dict[str, Any]:
        return {
            "contained": {k: sorted(v) for k, v in sorted(self.contained.items())},
            "referenced": {k: sorted(v) for k, v in sorted(self.referenced.items())},
        }

    @classmethod
    def from_dict(cls, path: str, data: dict[str, Any]) -> "ZoneListing":
        return cls(
            path=path,
            contained={k: set(v) for k, v in (data.get("contained") or {}).items()},
            referenced={k: set(v) for k, v in (data.get("referenced") or {}).items()},
        )


def parse_listing(lines: Iterable[str], path: str = "") -> ZoneListing:
    """
    Read `Unlinker --list` output.

    Two shapes, after stripping the ANSI colour OpenAssetTools emits even when
    asked not to::

        techniqueset, sw4_2d_alphafont_3q76z816     contained
        techniqueset, ,trivial_9z33feqw             referenced
    """
    listing = ZoneListing(path=path)
    for raw in lines:
        line = ANSI_RE.sub("", raw).strip()
        if "," not in line:
            continue
        kind, rest = line.split(",", 1)
        kind = kind.strip()
        if not kind or not kind.isalpha():
            continue
        rest = rest.strip()
        if rest.startswith(","):
            name = rest[1:].strip()
            if name:
                listing.referenced.setdefault(kind, set()).add(name)
        elif rest:
            listing.contained.setdefault(kind, set()).add(rest)
    return listing


class ZoneIndex:
    """
    Listings of Black Ops II fastfiles, cached on disk by path, size and mtime.

    Listing a map zone takes a second or two; a donor search touches fifty of
    them, so the cache is what makes this cheap enough to run on every build.
    """

    def __init__(self, unlinker: Path | None, runner: Any, cache_path: Path) -> None:
        self.unlinker = unlinker
        self.runner = runner
        self.cache_path = Path(cache_path)
        self._cache: dict[str, Any] = {"version": INDEX_VERSION, "zones": {}}
        self._dirty = False
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict) and data.get("version") == INDEX_VERSION:
            self._cache = data

    def save(self) -> None:
        if not self._dirty:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._cache), encoding="utf-8")
        tmp.replace(self.cache_path)
        self._dirty = False

    @property
    def available(self) -> bool:
        return self.unlinker is not None and Path(self.unlinker).is_file()

    def listing(self, ff: Path) -> ZoneListing | None:
        ff = Path(ff)
        try:
            stat = ff.stat()
        except OSError:
            return None
        key = str(ff.resolve()).lower()
        cached = self._cache["zones"].get(key)
        if cached and cached.get("size") == stat.st_size and cached.get("mtime") == stat.st_mtime_ns:
            return ZoneListing.from_dict(str(ff), cached)
        if not self.available:
            return None
        proc = self.runner.run(
            [self.unlinker, "--list", ff], timeout=900, label=f"list_{ff.stem}"
        )
        listing = parse_listing(proc.lines(), str(ff))
        # An Unlinker that could not open the file still exits 0 and prints
        # nothing, so an empty listing is not cached as a fact about the zone.
        if not listing.contained and not listing.referenced:
            return listing
        entry = listing.to_dict()
        entry.update({"size": stat.st_size, "mtime": stat.st_mtime_ns})
        self._cache["zones"][key] = entry
        self._dirty = True
        return listing


# ---------------------------------------------------------------------------
# technique sets
# ---------------------------------------------------------------------------


def shader_files_for(techset_json: dict[str, Any]) -> list[str]:
    """
    Shader side-car paths a dumped technique set needs, relative to zone_raw.

    Mirrors `shader::GetFileNameFor{Pixel,Vertex}ShaderAssetName`, which
    OpenAssetTools' T6 dumper and loader both use.
    """
    files: list[str] = []
    for technique in techset_json.get("techniques") or []:
        if not technique:
            continue
        for shader_pass in technique.get("passArray") or []:
            for key, prefix in (("vertexShader", "vs"), ("pixelShader", "ps")):
                name = (shader_pass.get(key) or {}).get("name")
                if name:
                    path = f"shader_bin/{prefix}_{name}.cso"
                    if path not in files:
                        files.append(path)
    return files


@dataclass
class TechsetResolution:
    """How every technique set in a zone was resolved, and what could not be."""

    referenced: dict[str, str] = field(default_factory=dict)
    """name -> runtime zone that contains it"""
    embedded: dict[str, str] = field(default_factory=dict)
    """name -> stock donor zone it was copied from"""
    unresolved: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    unverified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "referenced": dict(sorted(self.referenced.items())),
            "embedded": dict(sorted(self.embedded.items())),
            "unresolved": sorted(self.unresolved),
            "conflicts": sorted(self.conflicts),
            "unverified": self.unverified,
        }


class TechsetDumper:
    """Dumps a donor zone's technique sets once and serves copies from the dump."""

    def __init__(self, unlinker: Path | None, runner: Any, cache_root: Path) -> None:
        self.unlinker = unlinker
        self.runner = runner
        self.cache_root = Path(cache_root)

    def dump_dir(self, zone: Path) -> Path | None:
        target = self.cache_root / Path(zone).stem
        if (target / "techniquesets").is_dir():
            return target
        if self.unlinker is None:
            return None
        target.mkdir(parents=True, exist_ok=True)
        self.runner.run(
            [self.unlinker, "--include-assets", "techniqueset", "-o", target, zone],
            timeout=1800,
            label=f"dump_techsets_{Path(zone).stem}",
        )
        return target if (target / "techniquesets").is_dir() else None


def copy_techset(dump_root: Path, name: str, zone_raw: Path) -> list[str]:
    """
    Copy one dumped technique set and its shaders into a zone project.

    Returns problems; empty means the copy is complete. A shader already present
    with different bytes is a conflict and is never overwritten -- two technique
    sets naming one shader with two bodies cannot both be right.
    """
    problems: list[str] = []
    src_json = dump_root / "techniquesets" / f"{name}.json"
    if not src_json.is_file():
        return [f"{name}: not in the dump at {dump_root}"]
    data = json.loads(src_json.read_text(encoding="utf-8"))

    dest_json = zone_raw / "techniquesets" / f"{name}.json"
    dest_json.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src_json, dest_json)

    for rel in shader_files_for(data):
        src = dump_root / rel
        dest = zone_raw / rel
        if not src.is_file():
            problems.append(f"{name}: shader {rel} missing from the donor dump")
            continue
        if dest.is_file():
            if dest.read_bytes() != src.read_bytes():
                problems.append(f"{name}: {rel} already exists with different bytes")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    return problems


def resolve_techsets(
    zone: Any,
    *,
    index: ZoneIndex,
    runtime_zones: list[Path],
    donor_zones: list[Path],
    dumper: TechsetDumper,
    zone_raw: Path,
    findings: FindingLog,
) -> TechsetResolution:
    """
    Make every technique set in `zone` available when the map actually runs.

    Mutates the zone's entries: a technique set is a reference only when a
    runtime zone contains it, and embedded from a donor otherwise.
    """
    result = TechsetResolution()
    entries = [e for e in zone.entries if e.asset_type is AssetType.TECHNIQUE_SET]
    if not entries:
        return result

    runtime: dict[str, str] = {}
    listed_runtime = 0
    for path in runtime_zones:
        listing = index.listing(path)
        if listing is None or not listing.contained:
            continue
        listed_runtime += 1
        for name in listing.contained.get("techniqueset", ()):
            runtime.setdefault(name, Path(path).stem)

    if listed_runtime == 0:
        result.unverified = True
        findings.emit(
            "RUNTIME_ZONES_UNAVAILABLE",
            Category.DEPENDENCY,
            Severity.ERROR,
            "the zones Black Ops II loads at runtime could not be listed, so no "
            "technique set reference can be checked",
            likely_cause="No Black Ops II install or Unlinker is configured.",
            suggested_fix="Configure both in Settings; without them a map can ship "
                          "with world shaders the game never loads.",
            auto_repairable=False,
        )
        return result

    for entry in entries:
        name = entry.name
        if name in runtime:
            entry.reference = True
            entry.comment = f"contained in {runtime[name]}, loaded at runtime"
            result.referenced[name] = runtime[name]
            continue

        # A technique set codport compiled itself (codport.shaders): its own name, which no game zone
        # has and so cannot shadow, with its shaders already in zone_raw -- embedded as it is.
        if name.startswith("codport_") and (Path(zone_raw) / "techniquesets" / f"{name}.json").is_file():
            entry.reference = False
            entry.comment = "codport's own technique set, compiled for this map"
            result.embedded[name] = "codport"
            continue

        donor_used = ""
        for donor in donor_zones:
            listing = index.listing(donor)
            if listing is None or not listing.contains("techniqueset", name):
                continue
            dump_root = dumper.dump_dir(donor)
            if dump_root is None:
                continue
            problems = copy_techset(dump_root, name, zone_raw)
            if problems:
                result.conflicts.extend(problems)
                continue
            donor_used = Path(donor).stem
            break

        if donor_used:
            entry.reference = False
            entry.comment = (
                f"map-local technique set; embedded from stock {donor_used} because no "
                "runtime zone contains it"
            )
            result.embedded[name] = donor_used
        else:
            result.unresolved.append(name)

    index.save()

    if result.embedded:
        findings.emit(
            "TECHSET_EMBEDDED_MAP_LOCAL",
            Category.MATERIAL,
            Severity.INFO,
            f"{len(result.embedded)} technique sets exist only inside stock map "
            "fastfiles and were embedded from a donor map, as stock maps do",
            detail={"embedded": dict(sorted(result.embedded.items()))},
            confidence=1.0,
        )
    if result.unresolved:
        findings.emit(
            "TECHSET_NOT_AVAILABLE_AT_RUNTIME",
            Category.MATERIAL,
            Severity.FATAL,
            f"{len(result.unresolved)} technique sets are in no zone loaded at runtime "
            "and in no stock map to embed from",
            likely_cause="Materials using them would have no shader when the map runs; "
                         "world surfaces using them do not draw at all.",
            suggested_fix="Choose a technique set a runtime zone or a stock map contains.",
            auto_repairable=False,
            detail={"names": sorted(result.unresolved)},
        )
    if result.conflicts:
        findings.emit(
            "TECHSET_EMBED_CONFLICT",
            Category.MATERIAL,
            Severity.ERROR,
            f"{len(result.conflicts)} problems copying donor technique sets",
            detail={"problems": result.conflicts[:50]},
            auto_repairable=False,
        )
    return result


def audit_references(
    zone_text: str, index: ZoneIndex, runtime_zones: list[Path]
) -> list[tuple[str, str]]:
    """
    Every `type,,name` reference in a zone file that no runtime zone contains.

    `$`-prefixed names are engine-generated at runtime and exempt. Returned as
    (type, name) pairs; empty means every reference resolves when the map runs.
    """
    contained: dict[str, set[str]] = {}
    for path in runtime_zones:
        listing = index.listing(path)
        if listing is None:
            continue
        for kind, names in listing.contained.items():
            contained.setdefault(kind, set()).update(names)

    missing: list[tuple[str, str]] = []
    for raw in zone_text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if not line or line.startswith(">") or ",," not in line:
            continue
        kind, name = line.split(",,", 1)
        kind, name = kind.strip(), name.strip()
        if not name or name.startswith("$"):
            continue
        if name not in contained.get(kind, ()):
            missing.append((kind, name))
    return missing
