"""
The scripts a World at War mod keeps loose in its `.iwd` archives, added to the map's dump.

A World at War mod compiles most of its scripts into `mod.ff`, but a mod framework can ship the rest
only as loose files: Five Nights' fastfile scripts call `maps\\_utility::` 38 times and `ugxm_*` /
`ugx_*` scripts (UGX's boss, challenges, powerups, HUD), and every one of those lives only in
`ugx_mod.iwd`, `ugxm_guns.iwd` or the map's own `.iwd`. The game finds them because the script loader
falls back from the fastfiles to the search path. Left out, each call into them was unresolved.

Precedence, as the game resolves a name:

* a script the fastfiles have wins (`useFastFile 1` looks there first). Five Nights' iwds also hold
  older copies of 20 fastfile scripts (`_zombiemode_weapons.gsc`, `_load.gsc`, ...), and those are not
  what runs;
* between archives, the one later in name order is searched first (the file system mounts `.iwd`s
  so the alphabetically last wins), so it supplies a name more than one has.
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

#: Loose files the script stage and its readers take from an archive.
SCRIPT_SUFFIXES = (".gsc", ".csc", ".csv", ".vision")


@dataclass
class IwdScripts:
    added: dict[str, str] = field(default_factory=dict)
    """Dump-relative path -> the archive it came from."""
    shadowed: list[str] = field(default_factory=list)
    """Archive scripts the fastfiles already have (theirs runs)."""


def merge_iwd_scripts(extracted: Path, archives: Iterable[Path]) -> IwdScripts:
    """Copy every script only the archives have into `extracted`, the alphabetically last archive first."""
    extracted = Path(extracted)
    report = IwdScripts()
    present_before: dict[str, bool] = {}
    for archive in sorted((Path(a) for a in archives), key=lambda p: p.name.lower(), reverse=True):
        try:
            zf = zipfile.ZipFile(archive)
        except (zipfile.BadZipFile, OSError):
            continue
        with zf:
            for entry in zf.namelist():
                rel = entry.replace("\\", "/").lstrip("/")
                if not rel.lower().endswith(SCRIPT_SUFFIXES) or rel.endswith("/"):
                    continue
                key = rel.lower()
                target = extracted / rel
                if key not in present_before:
                    present_before[key] = target.is_file()
                if present_before[key]:
                    if key not in report.shadowed:
                        report.shadowed.append(key)
                    continue
                if key in {k.lower() for k in report.added}:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(entry))
                report.added[rel] = archive.name
    report.shadowed.sort()
    return report
