"""
Every image a built fastfile names, present in the project's own images folder.

A Black Ops II fastfile built by OpenAssetTools carries only each image's header; the pixels are
streamed from a loose `images/<name>.iwi` beside the installed fastfile. The installers copy
`zone_raw/<zone>/images`, because that is what the zone was linked against -- but a link with extra
asset search paths (a zombies map's weapon donor, a stock zone dump) also builds images out of those
folders, and those never reached the game. Measured on zombie_coast, 2026-09-19: 647 of the 1,756
images its fastfile named had no pixels in game, among them every perk HUD icon, the view hands and
the barrier boards, which drew as nothing or black. No error anywhere says so.

`materialize` copies each such image from the search path the linker read it from into the
project's images folder, so every installer that copies that folder ships it. The project's own
files are never overwritten: they are what the linker preferred.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_IMAGE = re.compile(r"^image,\s*(.+?)\s*$", re.M)


def listed_images(listing: str) -> list[str]:
    """Image names an `Unlinker --list` output names as part of the zone (not ',name' references)."""
    text = _ANSI.sub("", listing)
    return sorted({name for name in _IMAGE.findall(text) if not name.startswith(",")})


@dataclass
class ImageMaterialization:
    listed: int = 0
    already_present: int = 0
    copied: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "listed": self.listed,
            "already_present": self.already_present,
            "copied": len(self.copied),
            "copied_names": self.copied[:200],
            "missing": self.missing[:200],
        }


# Images the engine or a stock zone provides; they never have a loose file.
BUILTIN_IMAGES = frozenset({"$black", "$white", "$identitynormalmap", "sw_radiant_default", "~-gblack_8x8"})


def materialize(names: list[str], project_images: Path, search_paths: list[Path]) -> ImageMaterialization:
    """Copy each named image missing from `project_images` out of the first search path holding it."""
    report = ImageMaterialization(listed=len(names))
    project_images = Path(project_images)
    for name in names:
        target = project_images / f"{name}.iwi"
        if target.is_file():
            report.already_present += 1
            continue
        source = next((Path(p) / "images" / f"{name}.iwi" for p in search_paths
                       if (Path(p) / "images" / f"{name}.iwi").is_file()), None)
        if source is None:
            if name not in BUILTIN_IMAGES:
                report.missing.append(name)
            continue
        project_images.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        report.copied.append(name)
    return report
