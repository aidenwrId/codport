"""
Effects a map's scripts load from the source game's shared zones.

A Black Ops zombies map loads its own zone and the shared ones (`common_zombie`, `patch`, ...), and
its scripts load effects from both: zombie_coast's box beam is its own
(`maps/zombie/fx_zmb_coast_weapon_box_marker`), the flare at its foot is `common_zombie`'s
(`fx_zombie_coast_marker_fl`), as are the dogs' and the neck-shot gibs. The dump only holds the
map's zone, so a shared effect had no package and was fuzzy-matched to a Black Ops II effect -- or
dropped -- although the source game has it.

So before ingest, each effect the map's scripts load that the map's dump lacks is looked up in the
shared zones Black Ops loads for this mode (patches first: a patch overrides what it patches). The
zone is dumped once into the cache (`--include-assets fx,material,xmodel,techniqueset`, seconds), and
the effect's package -- its child effects, materials, technique sets and models with it -- is copied
into the map's dump as if the map had carried it. Images are not copied: Black Ops streams them from
its archives, where the image stage already looks.

An effect in none of those zones was never loaded by the source map either: zombie_coast's scripts
load `env/weather/fx_lightning_flash_single` (only Zombietron's zone has it) and
`fx_zombie_light_elec_room_on` (no zone at all). Those are returned, so the effect stage does not
dress them up as something else.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from codport.formats.fxpkg import FxPackage, FxPackageError

#: The shared zones a map of this game and mode loads (`zone/common/<name>.ff`), patches first.
SHARED_ZONES: dict[str, dict[str, tuple[str, ...]]] = {
    "t5": {"zm": ("common_zombie_patch", "patch", "common_zombie", "common", "code_post_gfx")},
    # World at War: zombies maps load the single-player common zones (`zone/english/<name>.ff`).
    "t4": {"zm": ("common", "code_post_gfx")},
}
#: Where under `zone/` a game's shared zones live.
SHARED_ZONE_DIRS: dict[str, str] = {"t5": "common", "t4": "english"}


def shared_zone_path(game_root: Path, game: str, zone: str) -> Path:
    """A shared zone's fastfile in the source game's install."""
    return Path(game_root) / "zone" / SHARED_ZONE_DIRS.get(game.lower(), "common") / f"{zone}.ff"
DUMP_ASSETS = "fx,material,xmodel,techniqueset"
DUMP_VERSION = 1
_MARKER = ".codport_shared.json"

_LOADFX = re.compile(r'\bloadfx\s*\(\s*"([^"]+)"', re.I)


def shared_script_effects(game: str, mode: str) -> set[str]:
    """
    Effects the source game's own shared scripts load for every map of this mode, which no map script
    names: Black Ops' `_zombiemode_perks` loads the perk machine lights. Without them here, the lights
    came from Black Ops II's donor (zombie_coast v160: Juggernog's 244,138,138 omni lights out to 110
    units where Black Ops' are 128,64,64 at 75 -- "overall perk lighting is too bright").
    """
    if game.lower() == "t5" and mode == "zm":
        from codport.bo2.zombies_perks import PERK_LIGHT_FX

        return set(PERK_LIGHT_FX)
    return set()


def flat(name: str) -> str:
    """The dumper's directory name for an effect."""
    return name.replace("\\", "/").replace("/", "@")


def script_effects(extracted: Path) -> set[str]:
    """Every effect the map's scripts load (`loadfx( "..." )`), server and client."""
    found: set[str] = set()
    root = Path(extracted)
    for pattern in ("**/*.gsc", "**/*.csc"):
        for path in root.glob(pattern):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
            text = re.sub(r"//[^\n]*", "", text)
            found.update(m.replace("\\", "/") for m in _LOADFX.findall(text))
    return found


def ensure_shared_dump(unlinker: Path | None, runner: Any, game_root: Path | None, cache_root: Path,
                       game: str, zone: str) -> Path | None:
    """One shared zone's effects, materials, models and technique sets, dumped once into the cache."""
    folder = Path(cache_root) / "source_shared" / game / zone
    try:
        if json.loads((folder / _MARKER).read_text(encoding="utf-8")).get("version") == DUMP_VERSION:
            if game.lower() == "t4":
                # Packed from the cached w2bfx JSON on every use, so a converter fix reaches effects cached
                # before it (Nuketown's shared blood and dirt trails, packed before the default trail).
                from codport.convert.t4_fx import convert_folder

                convert_folder(folder)
            return folder
    except (OSError, ValueError):
        pass
    source = shared_zone_path(game_root, game, zone) if game_root else None
    if unlinker is None or not Path(unlinker).is_file() or source is None or not source.is_file():
        return None
    staging = folder.with_name(f"{folder.name}.partial")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    runner.run([unlinker, "--include-assets", DUMP_ASSETS, "-o", staging, source],
               timeout=1800, label=f"shared_{zone}")
    if game.lower() == "t4":
        # World at War's effects come out as w2bfx JSON: packed as Black Ops' dumper packs its own.
        from codport.convert.t4_fx import convert_folder

        convert_folder(staging)
    (staging / _MARKER).write_text(json.dumps({"version": DUMP_VERSION, "zone": zone}), encoding="utf-8")
    if folder.exists():
        shutil.rmtree(folder)
    staging.rename(folder)
    return folder


@dataclass
class SharedEffects:
    merged: dict[str, str] = field(default_factory=dict)
    """Effect -> the shared zone it was copied from (child effects included)."""
    absent: list[str] = field(default_factory=list)
    """Effects the scripts load that no zone the source map loads has."""
    materials: int = 0
    models: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"merged": self.merged, "absent": self.absent, "materials": self.materials, "models": self.models}


def _copy(src: Path, dst: Path) -> bool:
    if dst.exists() or not src.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def _copy_material(root: Path, extracted: Path, name: str) -> bool:
    rel = Path("materials") / (name.replace("\\", "/") + ".json")
    if not _copy(root / rel, extracted / rel):
        return False
    try:
        techset = json.loads((root / rel).read_text(encoding="utf-8")).get("techniqueSet") or ""
    except (OSError, ValueError):
        techset = ""
    if techset:
        _copy(root / "techniquesets" / f"{techset}.json", extracted / "techniquesets" / f"{techset}.json")
    return True


def _copy_model(root: Path, extracted: Path, name: str) -> bool:
    if not _copy(root / "xmodel" / f"{name}.json", extracted / "xmodel" / f"{name}.json"):
        return False
    for glb in (root / "model_export").glob(f"{name}_lod*.glb"):
        _copy(glb, extracted / "model_export" / glb.name)
    return True


def merge_shared_effects(extracted: Path, wanted: Iterable[str],
                         zones: Iterable[str], zone_has_effect: Callable[[str, str], bool],
                         dump: Callable[[str], Path | None],
                         target_loads: Callable[[str], bool] = lambda effect: False) -> SharedEffects:
    """
    Copy the shared effects in `wanted` the map's dump lacks into it, with what they need.

    `zones` in priority order; `zone_has_effect(zone, effect)` from the zones' listings; `dump(zone)`
    the zone's cached dump, or None. An effect `target_loads` -- one a zone Black Ops II loads with
    every map of this mode already has, like the zombie eye glow -- is left to that one: a second
    asset of the same name is a duplicate, and Black Ops II's own scripts play it too.
    """
    extracted = Path(extracted)
    report = SharedEffects()
    zones = list(zones)
    dumps: dict[str, Path | None] = {}
    todo = sorted({w for w in wanted if not (extracted / "fxpkg" / flat(w) / "effect.json").is_file()})
    seen: set[str] = set()
    while todo:
        effect = todo.pop(0)
        if effect in seen:
            continue
        seen.add(effect)
        if (extracted / "fxpkg" / flat(effect) / "effect.json").is_file() or target_loads(effect):
            continue
        zone = next((z for z in zones if zone_has_effect(z, effect)), None)
        if zone is None:
            report.absent.append(effect)
            continue
        if zone not in dumps:
            dumps[zone] = dump(zone)
        root = dumps[zone]
        source = root / "fxpkg" / flat(effect) if root else None
        if source is None or not (source / "effect.json").is_file():
            report.absent.append(effect)
            continue
        try:
            package = FxPackage.read(source)
        except FxPackageError:
            report.absent.append(effect)
            continue
        target = extracted / "fxpkg" / source.name
        target.mkdir(parents=True, exist_ok=True)
        for item in package.files():
            _copy(item, target / item.name)
        report.merged[effect] = zone
        report.materials += sum(_copy_material(root, extracted, m) for m in package.materials())
        report.models += sum(_copy_model(root, extracted, m) for m in package.models())
        todo.extend(c.replace("\\", "/") for c in package.child_effects() if c not in seen)
    report.absent.sort()
    return report


@dataclass
class SharedVisuals:
    materials: dict[str, str] = field(default_factory=dict)
    """Material -> the shared zone it was copied from."""
    models: dict[str, str] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    """Materials and models the effects name that no shared zone's dump has."""

    def to_dict(self) -> dict[str, Any]:
        return {"materials": self.materials, "models": self.models, "missing": self.missing}


def merge_shared_visuals(extracted: Path, zones: Iterable[str], dump: Callable[[str], Path | None],
                         target_loads: Callable[[str], bool] = lambda name: False) -> SharedVisuals:
    """
    Copy the materials and models the map's own effects only reference into its dump.

    A Black Ops map's zone names a material its effects share with the common zones as a reference
    (`,gfx_fxt_smk_gen_z20`): Black Ops loads it from `common_zombie`. The dump then has the effect but
    not the material, and the Linker took Black Ops II's material of the same name from a
    multiplayer map -- another flipbook on another texture, drawn as dark squares (zombie_coast v105:
    the Pack-a-Punch smoke, the Porter's X2 flash). Each such material or model is taken from the
    first shared zone that has it, patches first, as Black Ops loads it. One `target_loads` -- a zone
    Black Ops II loads with every map of this mode has it -- is left to that zone.
    """
    extracted = Path(extracted)
    report = SharedVisuals()
    zones = list(zones)
    roots = [r for r in (dump(z) for z in zones)]
    pairs = [(z, r) for z, r in zip(zones, roots) if r is not None]
    wanted_mats: set[str] = set()
    wanted_models: set[str] = set()
    fx_root = extracted / "fxpkg"
    for folder in sorted(fx_root.iterdir()) if fx_root.is_dir() else ():
        if not (folder / "effect.json").is_file():
            continue
        try:
            package = FxPackage.read(folder)
        except FxPackageError:
            continue
        wanted_mats.update(package.materials())
        wanted_models.update(package.models())
    for name in sorted(wanted_mats):
        rel = Path("materials") / (name.replace("\\", "/") + ".json")
        if (extracted / rel).is_file() or target_loads(name):
            continue
        zone = next((z for z, r in pairs if (r / rel).is_file()), None)
        if zone is None:
            report.missing.append(name)
            continue
        if _copy_material(dict(pairs)[zone], extracted, name):
            report.materials[name] = zone
    for name in sorted(wanted_models):
        rel = Path("xmodel") / f"{name}.json"
        if (extracted / rel).is_file() or target_loads(name):
            continue
        zone = next((z for z, r in pairs if (r / rel).is_file()), None)
        if zone is None:
            report.missing.append(name)
            continue
        if _copy_model(dict(pairs)[zone], extracted, name):
            report.models[name] = zone
    return report
