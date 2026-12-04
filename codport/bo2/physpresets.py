"""
Make sure every physics preset a ported model names actually ships with the map.

A model's physics preset is what Black Ops II reads when it launches the model as a physics
object: a gibbed zombie limb (`createdynentandlaunch` with the actor's `gibspawn` model), a
destructible's pieces, a dropped weapon. A model that names no preset -- or names one the zone
does not carry -- leaves a null pointer there, and the engine faults on it:

    0x006A39E0 -> 0x00590D90 -> 0x008E8C70
    0x008E8CF2  movss xmm0, dword ptr [esi + 8]      ; esi = physPreset = 0

That was zombie_coast's mid-round crash on 2026-09-18: all 327 ported models had lost their
preset, including the six limb models every Coast zombie throws (Black Ops gives them "gib").

Black Ops and Black Ops II name presets the same way, so a preset is resolved by name, in order:

1. the map's own `zone_raw/physic/<name>`;
2. an extra asset search path the link uses (the zombies weapon donor carries zm_nuked's 20,
   including "gib");
3. a zone the game loads with the map (e.g. common_zm's "brick") -- referenced, never copied;
4. a stock Black Ops II zone that has it, dumped once into a cache and copied into zone_raw.

What resolves at step 4 is Black Ops II's preset of that name, not the source game's values: the
OpenAssetTools fork has no Black Ops preset dumper. A preset nothing provides is reported, because
the model will crash the game the first time it is launched.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

#: Where OpenAssetTools reads and writes a T6 physics preset, relative to a search path.
PRESET_FOLDER = "physic"


@dataclass
class PhysPresetReport:
    referenced: dict[str, list[str]] = field(default_factory=dict)
    """preset -> models that name it"""
    local: list[str] = field(default_factory=list)
    search_path: list[str] = field(default_factory=list)
    runtime: list[str] = field(default_factory=list)
    staged: dict[str, str] = field(default_factory=dict)
    """preset -> the stock zone it was copied from"""
    unresolved: dict[str, list[str]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.unresolved

    def to_dict(self) -> dict[str, Any]:
        return {
            "referenced": {k: len(v) for k, v in sorted(self.referenced.items())},
            "local": sorted(self.local),
            "search_path": sorted(self.search_path),
            "runtime": sorted(self.runtime),
            "staged": dict(sorted(self.staged.items())),
            "unresolved": {k: v[:10] for k, v in sorted(self.unresolved.items())},
        }


def referenced_physpresets(zone_raw: Path) -> dict[str, list[str]]:
    """Every preset named by an xmodel JSON under `zone_raw/xmodel`, with the models naming it."""
    out: dict[str, list[str]] = {}
    folder = Path(zone_raw) / "xmodel"
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        name = str(data.get("physPreset") or "").strip() if isinstance(data, dict) else ""
        if name:
            out.setdefault(name, []).append(path.stem)
    return out


def resolve_physpresets(
    zone_raw: Path,
    search_paths: Iterable[Path] = (),
    runtime_presets: Iterable[str] = (),
    fetch: Callable[[str], tuple[Path, str] | None] | None = None,
) -> PhysPresetReport:
    """
    Resolve every referenced preset, copying stock ones into `zone_raw/physic` where needed.

    `fetch(name)` returns `(dumped preset file, zone it came from)` or None; it is only asked for
    presets nothing closer provides.
    """
    zone_raw = Path(zone_raw)
    report = PhysPresetReport(referenced=referenced_physpresets(zone_raw))
    runtime = {str(n).lower() for n in runtime_presets}
    folders = [Path(p) for p in search_paths]

    for name, models in sorted(report.referenced.items()):
        if (zone_raw / PRESET_FOLDER / name).is_file():
            report.local.append(name)
            continue
        if any((folder / PRESET_FOLDER / name).is_file() for folder in folders):
            report.search_path.append(name)
            continue
        if name.lower() in runtime:
            report.runtime.append(name)
            continue
        found = fetch(name) if fetch else None
        if found is not None and Path(found[0]).is_file():
            target = zone_raw / PRESET_FOLDER / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(found[0], target)
            report.staged[name] = found[1]
            continue
        report.unresolved[name] = models
    return report


def stock_preset_fetcher(toolchain: Any, gamemode: str, cache_root: Path) -> Callable[[str], tuple[Path, str] | None]:
    """
    A `fetch` for `resolve_physpresets` that dumps presets from stock Black Ops II zones.

    Zones are tried in `donor_zone_paths` order and each zone is dumped (physpresets only) at most
    once, into `cache_root/donors/physpresets/<zone>`.
    """
    from codport.bo2.runtime_zones import ZoneIndex, donor_zone_paths, runtime_zone_paths

    games = getattr(toolchain, "games", None) or {}
    game = games.get("t6")
    game_root = game.root if game else None
    unlinker = toolchain.source_unlinker()
    index = ZoneIndex(
        unlinker.path if unlinker.available else None,
        toolchain.runner,
        Path(cache_root) / "zone_index_t6.json",
    )
    storage = getattr(toolchain, "plutonium_storage", None)
    runtime = runtime_zone_paths(game_root, gamemode, storage)
    candidates = donor_zone_paths(game_root, gamemode, exclude=runtime)

    def fetch(name: str) -> tuple[Path, str] | None:
        for zone in candidates:
            listing = index.listing(zone)
            if listing is None or name not in listing.contained.get("physpreset", set()):
                continue
            dump = Path(cache_root) / "donors" / "physpresets" / zone.stem
            preset = dump / PRESET_FOLDER / name
            if not preset.is_file() and unlinker.available:
                dump.mkdir(parents=True, exist_ok=True)
                try:
                    toolchain.runner.run(
                        [unlinker.path, "--include-assets", "physpreset", "-o", dump, zone],
                        timeout=900,
                        label=f"physpresets_{zone.stem}",
                    )
                except Exception:
                    continue
            if preset.is_file():
                index.save()
                return preset, zone.stem
        index.save()
        return None

    return fetch
