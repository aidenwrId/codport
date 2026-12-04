"""
World at War's own weapons, carried into a Black Ops II zombies port the way codport.convert.t5_weapons
carries Black Ops'.

World at War keeps its weapons as the same `WEAPONFILE\\key\\value` infostrings Black Ops' dumper writes,
and over the 80 weapons Five Nights ships, 1,023 of their keys are Black Ops II's own with values its
loader (OAT WeaponInfoStringLoaderT6) accepts. What differs:

* `playerAnimType`: World at War still has Call of Duty 4's per-class names (`smg`, `pistol`,
  `autorifle`, `rocketlauncher`, `grenade`, ...). Black Ops II folds them all into `default`, as Black
  Ops' own dumped weapons show (52 of 107 are `default`, including its M72 LAW, frag and M1911).
* `adsZoomFov` is Black Ops II's `adsZoomFov1` (with 2 and 3 the same: World at War has one zoom).
* `knifeModel`, `worldKnifeModel` and `enhanced` have no Black Ops II field.

Its weapon table is `add_zombie_weapon( name, &"hint", cost, "vox", variations[, ammo_cost] )` -- no
upgrade argument; an upgrade is the weapon of the same name with `_upgraded`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from codport.convert.t5_weapons import Registration

#: Black Ops II's playerAnimType names (OAT T6 WeaponStrings.h playerAnimTypeNames).
T6_PLAYER_ANIM_TYPES = frozenset((
    "none", "default", "other", "sniper", "m203", "hold", "briefcase", "reviver", "radio", "dualwield",
    "remotecontrol", "crossbow", "minigun", "beltfed", "g11", "rearclip", "handleclip", "rearclipsniper",
    "ballisticknife", "singleknife", "nopump", "hatchet", "grimreaper", "zipline", "riotshield", "tablet",
    "turned", "screecher", "staff",
))
#: World at War keys with no Black Ops II field.
DROPPED_KEYS = frozenset(("knifeModel", "worldKnifeModel", "enhanced"))
#: World at War key -> the Black Ops II keys that take its value.
RENAMED_KEYS = {"adsZoomFov": ("adsZoomFov1", "adsZoomFov2", "adsZoomFov3")}


def parse_infostring(text: str) -> tuple[str, list[tuple[str, str]]]:
    parts = text.split("\\")
    return parts[0], list(zip(parts[1::2], parts[2::2]))


def normalise_weapon_text(text: str) -> tuple[str, list[str]]:
    """A World at War weapon file in the keys and values Black Ops II's loader reads, with what changed."""
    head, pairs = parse_infostring(text)
    if head != "WEAPONFILE":
        return text, []
    out: list[tuple[str, str]] = []
    present = {k for k, _ in pairs}
    changes: list[str] = []
    for key, value in pairs:
        if key in DROPPED_KEYS:
            changes.append(f"dropped {key}")
            continue
        if key in RENAMED_KEYS:
            for target in RENAMED_KEYS[key]:
                if target not in present:
                    out.append((target, value))
            changes.append(f"{key} -> {'/'.join(RENAMED_KEYS[key])}")
            continue
        if key == "playerAnimType" and value not in T6_PLAYER_ANIM_TYPES:
            changes.append(f"playerAnimType {value} -> default")
            value = "default"
        out.append((key, value))
    return "\\".join([head] + [f"{k}\\{v}" for k, v in out]), changes


@dataclass
class NormalisedWeapons:
    weapons: dict[str, list[str]] = field(default_factory=dict)


def normalise_folder(root: Path) -> NormalisedWeapons:
    """Every `weapons/<name>` under `root` rewritten in place for Black Ops II."""
    report = NormalisedWeapons()
    folder = Path(root) / "weapons"
    if not folder.is_dir():
        return report
    for path in sorted(p for p in folder.iterdir() if p.is_file()):
        try:
            text = path.read_text(encoding="latin-1")
        except OSError:
            continue
        new, changes = normalise_weapon_text(text)
        if changes:
            path.write_text(new, encoding="latin-1", newline="")
            report.weapons[path.name] = changes
    return report


_REGISTER = re.compile(
    r'add_zombie_weapon\s*\(\s*"(\w+)"\s*,\s*&"(\w+)"\s*,\s*(\d+)\s*,\s*"([^"]*)"\s*(?:,\s*(\w+)\s*)?(?:,\s*(\w+)\s*)?\)')


def registrations(scripts: Iterable[Path], dumps: Iterable[Path] = ()) -> dict[str, Registration]:
    """World at War's `add_zombie_weapon` rows as Black Ops' Registration (upgrade: `<name>_upgraded`)."""
    dumps = [Path(d) for d in dumps]
    rows: dict[str, Registration] = {}
    for script in scripts:
        try:
            text = Path(script).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = re.sub(r"/\*.*?\*/", "", re.sub(r"//[^\n]*", "", text), flags=re.S)
        for name, hint, cost, vox, _variations, ammo in _REGISTER.findall(text):
            upgrade = f"{name}_upgraded"
            has_upgrade = any((d / "weapons" / upgrade).is_file() for d in dumps)
            rows[name] = Registration(name, upgrade if has_upgrade else None, hint, int(cost), vox, "",
                                      int(ammo) if ammo.isdigit() else None)
    return rows
