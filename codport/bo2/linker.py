"""
Driving OpenAssetTools' Linker, and understanding what it says.

The linker is the only thing that can turn a zone project into a BO2 fastfile,
and its output is the highest-quality error signal in the whole pipeline: it
knows exactly which asset was missing and why. Turning that text into
structured findings is what makes the iterative repair loop possible -- a loop
that cannot classify its failures cannot fix them.

Message formats were captured by running the real linker, not taken from
documentation:

    ERROR: Missing asset "name" of type "type"
    WARN: Could not load indirectly referenced asset "name" of type "type"
    Failed with N warnings, N errors
    Finished with N warnings, N errors

Anything unrecognised still becomes a finding. A parser that silently drops
messages it does not understand is worse than no parser, because the build
looks cleaner than it is.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codport.bo2.zone_writer import ZoneFile
from codport.core.errors import Category, Finding, FindingLog, Severity
from codport.core.process import ProcResult
from codport.core.toolchain import Toolchain

# ---------------------------------------------------------------------------
# message patterns
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Pattern:
    regex: re.Pattern[str]
    code: str
    category: Category
    severity: Severity
    summary: str
    """`{}`-formatted with the named capture groups."""
    likely_cause: str = ""
    suggested_fix: str = ""
    auto_repairable: bool = False


PATTERNS: tuple[Pattern, ...] = (
    Pattern(
        re.compile(r'ERROR:\s*Missing asset "(?P<name>[^"]+)" of type "(?P<type>[^"]+)"'),
        "LINK_MISSING_ASSET",
        Category.ZONE,
        Severity.ERROR,
        'the zone lists {type} "{name}" but no source file for it was found',
        likely_cause=(
            "The converter listed the asset but did not write it, or wrote it "
            "under a different name or into the wrong folder."
        ),
        suggested_fix=(
            "Drop the asset from the zone if nothing needs it, or substitute a "
            "stock BO2 asset of the same type."
        ),
        auto_repairable=True,
    ),
    Pattern(
        re.compile(
            r'WARN:\s*Could not load indirectly referenced asset "(?P<name>[^"]+)" '
            r'of type "(?P<type>[^"]+)"'
        ),
        "LINK_MISSING_INDIRECT",
        Category.DEPENDENCY,
        Severity.WARNING,
        'indirectly referenced {type} "{name}" could not be loaded',
        likely_cause=(
            "Something in the zone references this asset without listing it. "
            "It will be absent at runtime."
        ),
        suggested_fix=(
            "Add it to the zone as a reference (double comma) and link against "
            "the game's common fastfile, or list it for embedding."
        ),
        auto_repairable=True,
    ),
    Pattern(
        re.compile(r'ERROR:\s*Could not find file "(?P<name>[^"]+)"'),
        "LINK_FILE_NOT_FOUND",
        Category.BUILD,
        Severity.ERROR,
        'input file "{name}" does not exist',
        likely_cause="A path in the zone project points somewhere that was never written.",
        suggested_fix="Re-run conversion for the owning asset.",
    ),
    Pattern(
        re.compile(r"Unknown IWI format:\s*(?P<code>\d+)"),
        "IMG_BAD_IWI_FORMAT",
        Category.IMAGE,
        Severity.ERROR,
        "ImageConverter rejected a texture with IWI format code {code}",
        likely_cause=(
            "The DDS was not block compressed. Pillow's default DDS output is "
            "uncompressed ARGB with no FourCC, which reads back as format 0."
        ),
        suggested_fix="Re-encode the texture as DXT5 (or DXT1 where alpha is unused).",
        auto_repairable=True,
    ),
    Pattern(
        re.compile(r"(?P<count>\d+)\s+(?:vertices|verts).{0,40}?65535", re.IGNORECASE),
        "MDL_VERTEX_LIMIT",
        Category.MODEL,
        Severity.ERROR,
        "a model LOD exceeds the 65535 vertex limit ({count})",
        likely_cause=(
            "BO2 stores vertex indices as 16-bit. The limit is per LOD, and UV "
            "seams plus split normals duplicate vertices well beyond the "
            "triangle count."
        ),
        suggested_fix=(
            "Split the mesh into several xmodels spawned at a shared origin; "
            "the budget is per model."
        ),
        auto_repairable=True,
    ),
    Pattern(
        re.compile(r"(?P<count>\d+)\s+faces.{0,40}?65535", re.IGNORECASE),
        "MDL_FACE_LIMIT",
        Category.MODEL,
        Severity.ERROR,
        "a model surface exceeds the 65535 face limit ({count})",
        suggested_fix="Split the surface, or give part of it a second material.",
        auto_repairable=True,
    ),
    Pattern(
        re.compile(
            r'Cannot load material "(?P<name>[^"]+)": Could not find textureDef '
            r'image: (?P<image>\S+)'
        ),
        "MAT_TEXTURE_UNRESOLVED",
        Category.MATERIAL,
        Severity.ERROR,
        'material "{name}" binds image "{image}", which the zone does not provide',
        likely_cause=(
            "The image was not converted, or it is an engine-generated image that "
            "should be referenced from the game rather than rebuilt."
        ),
        suggested_fix=(
            "Reference the image from the game's own fastfiles, or drop the material."
        ),
        auto_repairable=True,
    ),
    Pattern(
        re.compile(r'Failed to load xmodel "(?P<name>[^"]+)"'),
        "MDL_LOAD_FAILED",
        Category.MODEL,
        Severity.ERROR,
        'xmodel "{name}" could not be loaded',
        likely_cause=(
            "One of the materials the model's surfaces use was dropped, so the "
            "model has a surface with nothing to render it."
        ),
        suggested_fix="Drop the model, or supply the missing material.",
        auto_repairable=True,
    ),
    Pattern(
        re.compile(r'Could not load asset "(?P<name>[^"]+)" of type "(?P<type>[^"]+)"'),
        "LINK_ASSET_LOAD_FAILED",
        Category.ZONE,
        Severity.ERROR,
        '{type} "{name}" could not be loaded',
        likely_cause="One of its dependencies was missing or failed to load.",
        suggested_fix="Resolve the dependency, or drop this asset from the zone.",
        auto_repairable=True,
    ),
    Pattern(
        re.compile(r"Could not (?:open|create) techniqueSet '(?P<name>[^']+)'"),
        "MAT_TECHSET_UNRESOLVED",
        Category.MATERIAL,
        Severity.ERROR,
        'technique set "{name}" could not be resolved',
        likely_cause=(
            "The techset is listed as a reference but the game fastfile that "
            "defines it was not loaded."
        ),
        suggested_fix=(
            "Pass --load <game>/zone/all/common_mp.ff so the linker can resolve "
            "referenced technique sets, or pick a techset that common_mp defines."
        ),
        auto_repairable=True,
    ),
)

_SUMMARY_RE = re.compile(
    r"(?P<verdict>Finished|Failed) with (?P<warnings>\d+) warnings?, (?P<errors>\d+) errors?"
)

#: OpenAssetTools colours some messages even with NO_COLOR set. Left in, the reset
#: code ends up inside captured asset names: zombie_coast's findings named the image
#: "fxt_env_snow_flake_cloud_01[0m".
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

#: Lines that are pure progress noise.
_NOISE_RE = re.compile(
    r"^(Adding (asset|gdt|source) search path|Reading zone definition|"
    r"Processing zone definition|Loaded (zone|search path|IWD)|Unloaded )",
)


# ---------------------------------------------------------------------------
# results
# ---------------------------------------------------------------------------


@dataclass
class LinkResult:
    ok: bool = False
    fastfile: Path | None = None
    byte_size: int = 0
    duration: float = 0.0
    reported_errors: int = 0
    reported_warnings: int = 0
    findings: FindingLog = field(default_factory=FindingLog)
    raw_output: str = ""
    argv: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "fastfile": str(self.fastfile) if self.fastfile else None,
            "byte_size": self.byte_size,
            "megabytes": round(self.byte_size / 1048576.0, 2) if self.byte_size else 0,
            "duration": round(self.duration, 2),
            "reported_errors": self.reported_errors,
            "reported_warnings": self.reported_warnings,
            "findings": self.findings.to_list(),
            "argv": self.argv,
        }


def parse_linker_output(result: ProcResult) -> tuple[FindingLog, int, int]:
    """
    Turn linker output into findings.

    Returns (findings, reported_errors, reported_warnings). The reported counts
    come from the linker's own summary line and are cross-checked against the
    findings we managed to classify -- a mismatch means the pattern table has a
    gap, and that gap is itself reported.
    """
    findings = FindingLog()
    errors = warnings = 0
    classified_errors = 0

    for line in result.lines():
        stripped = _ANSI_RE.sub("", line).strip()
        if not stripped or _NOISE_RE.match(stripped):
            continue

        if m := _SUMMARY_RE.search(stripped):
            warnings = int(m.group("warnings"))
            errors = int(m.group("errors"))
            continue

        matched = False
        for pattern in PATTERNS:
            m = pattern.regex.search(stripped)
            if not m:
                continue
            groups = m.groupdict()
            findings.emit(
                pattern.code,
                pattern.category,
                pattern.severity,
                pattern.summary.format(**groups),
                source_asset=groups.get("name"),
                dest_asset=groups.get("name"),
                likely_cause=pattern.likely_cause,
                suggested_fix=pattern.suggested_fix,
                auto_repairable=pattern.auto_repairable,
                detail={"line": stripped, **groups},
            )
            if pattern.severity >= Severity.ERROR:
                classified_errors += 1
            matched = True
            break

        if matched:
            continue

        # Unrecognised, but clearly a complaint: keep it rather than drop it.
        lowered = stripped.lower()
        if lowered.startswith("error") or "error:" in lowered:
            findings.emit(
                "LINK_UNCLASSIFIED_ERROR",
                Category.BUILD,
                Severity.ERROR,
                stripped[:200],
                likely_cause="codport does not have a pattern for this linker message yet.",
                suggested_fix="Read the full linker log in logs/ for context.",
                detail={"line": stripped},
            )
            classified_errors += 1
        elif lowered.startswith("warn"):
            findings.emit(
                "LINK_UNCLASSIFIED_WARNING",
                Category.BUILD,
                Severity.WARNING,
                stripped[:200],
                detail={"line": stripped},
            )

    if errors > classified_errors:
        findings.emit(
            "LINK_UNACCOUNTED_ERRORS",
            Category.BUILD,
            Severity.WARNING,
            f"the linker reported {errors} errors but only {classified_errors} "
            "could be attributed to a specific message",
            likely_cause="Output was truncated, or a message format is not yet recognised.",
            suggested_fix="Check the raw linker log in logs/.",
        )

    return findings, errors, warnings


class Bo2Linker:
    """Builds the BO2 fastfile."""

    def __init__(self, toolchain: Toolchain, *, native_world: bool = False) -> None:
        self.tc = toolchain
        self.native_world = native_world
        """
        Use the world-capable Linker build.

        The stock OpenAssetTools release has no BSP creator, so linking a zone
        that declares `>map` with it produces a fastfile containing no world at
        all -- which loads without error and is not a map. They must not be
        confused for each other.
        """

    def link(
        self,
        base_folder: Path,
        zone_name: str = "mod",
        *,
        load_zones: list[Path] | None = None,
        asset_search_paths: list[Path] | None = None,
        verbose: bool = True,
        timeout: float = 3600.0,
    ) -> LinkResult:
        """
        Run the linker over a prepared zone project.

        `load_zones` are fastfiles loaded first so their assets can be
        *referenced* rather than rebuilt. Passing the game's common_mp.ff is
        what makes `techniqueset,,name` resolve.

        `asset_search_paths` are extra folders assets may be built from, on top of
        the project's own `zone_raw`: a stock zone's dump, for instance, which is
        where a zombies map's weapons and everything they pull in come from.
        """
        exe = (
            self.tc.world_linker.require() if self.native_world
            else self.tc.linker.require()
        )
        argv: list[str | Path] = [exe]
        if verbose:
            argv.append("-v")
        argv += ["--base-folder", base_folder]

        for folder in asset_search_paths or []:
            if Path(folder).is_dir():
                argv += ["--add-asset-search-path", folder]

        for zone in load_zones or []:
            if Path(zone).is_file():
                argv += ["--load", zone]

        argv.append(zone_name)

        # The previous build's fastfile goes first: a linker that dies without writing one left it
        # in place, and it was reported as this build's (zombie_coast v106: v105's hash, "succeeded").
        stale = Path(base_folder) / "zone_out" / zone_name / f"{zone_name}.ff"
        try:
            stale.unlink(missing_ok=True)
        except OSError:
            pass

        proc = self.tc.runner.run(argv, timeout=timeout, label=f"link_{zone_name}")
        findings, errors, warnings = parse_linker_output(proc)

        result = LinkResult(
            duration=proc.duration,
            reported_errors=errors,
            reported_warnings=warnings,
            findings=findings,
            raw_output=proc.output,
            argv=[str(a) for a in argv],
        )

        ff = Path(base_folder) / "zone_out" / zone_name / f"{zone_name}.ff"
        if ff.is_file():
            result.fastfile = ff
            result.byte_size = ff.stat().st_size
            # The linker can emit a fastfile and still report errors; trust the
            # error count over the file's existence.
            result.ok = errors == 0
        else:
            result.ok = False
            if not findings.blocking():
                findings.emit(
                    "BUILD_NO_OUTPUT",
                    Category.BUILD,
                    Severity.FATAL,
                    f"the linker exited {proc.returncode} without producing {ff.name}",
                    likely_cause="The zone project is incomplete or the linker crashed.",
                    suggested_fix="Check the raw linker log in logs/.",
                    detail={"exit_code": proc.returncode, "expected": str(ff)},
                )

        return result

    # ---- verification ----------------------------------------------------

    def verify(self, fastfile: Path, scratch: Path) -> tuple[bool, list[str], str]:
        """
        Confirm a built fastfile is readable, by unlinking it.

        Done in a **clean empty directory**: a stale mod.ff sitting next to the
        one under test makes Unlinker report inflate errors that are not real.

        Returns (ok, listed assets, message).
        """
        if not self.tc.unlinker.available:
            return True, [], "Unlinker not configured; verification skipped"

        clean = Path(scratch) / "verify"
        if clean.exists():
            shutil.rmtree(clean, ignore_errors=True)
        clean.mkdir(parents=True, exist_ok=True)

        staged = clean / fastfile.name
        shutil.copy2(fastfile, staged)

        proc = self.tc.runner.run(
            [self.tc.unlinker.require(), "--list", staged],
            cwd=clean,
            timeout=600,
            label="verify_fastfile",
        )

        assets: list[str] = []
        for line in proc.lines():
            if "," in line and not _NOISE_RE.match(line.strip()):
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 2 and parts[0].isalpha() and parts[-1]:
                    assets.append(f"{parts[0]}:{parts[-1]}")

        shutil.rmtree(clean, ignore_errors=True)

        if not proc.ok:
            return False, assets, proc.tail(10)
        return True, assets, f"{len(assets)} assets listed"


def install_to_plutonium(
    fastfile: Path,
    toolchain: Toolchain,
    mod_name: str,
    *,
    loose_iwi: Path | None = None,
) -> tuple[bool, str]:
    """
    Copy a built mod into Plutonium's storage.

    The fastfile is installed as `mods/<mod_name>/mod.ff`, which is the path
    Plutonium loads and the reason the zone must be built under the name "mod".
    Loose .iwi files go alongside in `images/`, matching how working BO2 map
    mods ship: the fastfile holds image headers and the pixel data lives loose.
    """
    storage = toolchain.plutonium_storage
    if storage is None:
        return False, "Plutonium storage folder not found"

    if fastfile.stem != "mod":
        return False, (
            f"refusing to install {fastfile.name}: Plutonium requests the fastfile "
            "'mod', and a zone built under another name will black-screen."
        )

    target = storage / "mods" / mod_name
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(fastfile, target / "mod.ff")

    copied = 0
    if loose_iwi and loose_iwi.is_dir():
        images = target / "images"
        images.mkdir(exist_ok=True)
        for iwi in loose_iwi.glob("*.iwi"):
            shutil.copy2(iwi, images / iwi.name)
            copied += 1

    manifest = target / "mod.json"
    if not manifest.is_file():
        manifest.write_text(
            '{\n  "name": "%s",\n  "description": "Map porter project by aidenwrld",\n'
            '  "author": "codport",\n  "version": "1.0"\n}\n' % mod_name,
            encoding="utf-8",
        )

    detail = f"installed to {target}"
    if copied:
        detail += f" with {copied} loose .iwi"
    return True, detail
