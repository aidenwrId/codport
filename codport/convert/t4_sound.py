"""
World at War's sound aliases as the alias tables the Black Ops path builds Black Ops II banks from.

The Black Ops path reads one `soundbank/<bank>.aliases.csv` per source bank -- Black Ops II's own alias
columns, written by codport's Unlinker fork from Black Ops' `SndBank` (SndBankDumperT5.cpp) -- and
codport.convert.source_audio decodes each row's audio and writes the banks. World at War has no
SndBank: its aliases are `snd_alias_list_t` assets, which the B2W dumper writes one per file as
`soundaliases/<name>.w2bsnd.json` (the `snd_alias_t` fields as stored). This writes the same table
from those, column for column as the Black Ops dumper fills it, so every later step runs unchanged.

How World at War stores what the mod tools' alias CSV columns say -- recovered from the 1,139 aliases
the stock `nazi_zombie_prototype.ff` dump and the mod tools' `raw/soundaliases/*.csv` both define,
every bit separating its column with no exception:

* `flags` bit 0 `loop`; bit 6 `spatialized` (3d; clear = 2d); bit 8 `distance_lpf`; bit 12 `isbig`;
  bits 13-14 the load type (also `soundFile.type`: 1 loaded, 2 streamed, 3 primed); bits 22-27 the
  `bus`, as its row in `globals/bus.csv`; bits 28-30 `move_type`.
* the four falloff curves are indices into `globals/curves.csv` sorted by name (`alloff` 0, `allon` 1,
  `curve0` 2 ... `default` 8, `defaultmin` 9 ...). Those curves are point for point Black Ops' own, so
  codport.bo2.sound_curves maps them onto Black Ops II's exactly as it maps Black Ops'.
* `speakerMap` indexes `globals/speakermap.csv`'s maps sorted by name (`default` 5, `wpn_all` 14).
* `limitType` / `entityLimitType` are none / oldest / reject / priority, as Black Ops II's.
* `randomizeType` bits: 1 volume, 2 pitch, 4 variant -- Black Ops II's order.
* volumes and the sends are linear 0..1 floats, pitch a ratio: Black Ops II's columns carry dBSPL
  (20 log10 v + 100) and cents (1200 log2 p).

A bus's `volumemod` (`globals/bus.csv`) is World at War's group level. As the Black Ops path does with
its groups (codport.bo2.sound_levels), the difference to Black Ops II's level goes into the alias's own
volume, relative to the player's rifle (`rfl_1st` against `grp_weapon`), so the map's sounds sit around
Black Ops II's guns as World at War's sat around its own.
"""

from __future__ import annotations

import csv
import io
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

#: Black Ops II's alias columns, in the order its loader and the Black Ops dumper write them.
ALIAS_COLUMNS: tuple[str, ...] = (
    "Name", "FileSource", "Secondary", "Storage", "Bus", "VolumeGroup", "DuckGroup", "Duck",
    "ReverbSend", "CenterSend", "VolMin", "VolMax", "DistMin", "DistMaxDry", "DistMaxWet", "DryMinCurve",
    "DryMaxCurve", "WetMinCurve", "WetMaxCurve", "LimitCount", "EntityLimitCount", "LimitType",
    "EntityLimitType", "PitchMin", "PitchMax", "PriorityMin", "PriorityMax", "PriorityThresholdMin",
    "PriorityThresholdMax", "PanType", "Pan", "Looping", "RandomizeType", "Probability", "StartDelay",
    "EnvelopMin", "EnvelopMax", "EnvelopPercent", "OcclusionLevel", "IsBig", "DistanceLpf", "FluxType",
    "FluxTime", "Subtitle", "Doppler", "ContextType", "ContextValue", "Timescale", "IsMusic", "IsCinematic",
    "FadeIn", "FadeOut", "Pauseable", "StopOnEntDeath", "StopOnPlay", "DopplerScale", "FutzPatch",
    "VoiceLimit", "IgnoreMaxDist", "NeverPlayTwice",
)

#: World at War's buses, in `raw/soundaliases/globals/bus.csv` row order: name -> volumemod.
T4_BUSES: tuple[tuple[str, float], ...] = (
    ("full_vol", 1.0), ("music", 0.92), ("ambience", 0.534), ("voice", 1.0), ("pis_1st", 0.85),
    ("pis_3rd", 0.8), ("smg_1st", 0.72), ("smg_3rd", 0.585), ("rfl_1st", 0.92), ("rfl_3rd", 0.615),
    ("decay", 0.7), ("projectile", 0.776), ("explosion", 0.7585), ("vehicle", 0.654), ("character", 0.48),
    ("physics", 0.28), ("hvy_wpn", 0.735), ("ui", 1.0), ("dist_wpn", 0.68), ("dist_hmg", 0.553),
    ("banzai", 0.5901), ("vehicle_mp", 0.6487), ("reload", 0.94),
)

#: World at War's curves by index: `globals/curves.csv` sorted by name.
T4_CURVES: tuple[str, ...] = tuple(sorted((
    "default", "defaultmin", "rdefault", "curve0", "rcurve0", "curve1", "rcurve1", "curve2", "rcurve2",
    "curve3", "rcurve3", "curve4", "rcurve4", "curve5", "rcurve5", "allon", "alloff", "real2",
    "log0", "log1", "log2", "log3",
)))

#: World at War's speaker maps by index: `globals/speakermap.csv`'s maps sorted by name.
T4_PANS: tuple[str, ...] = tuple(sorted((
    "amb_front", "amb_rear", "ambience", "announcer", "music", "radio", "tewsnd", "wiz_left", "wiz_right",
    "wpn_all", "wpn_fnt", "wpn_rear", "default", "all_center", "music_all", "music_fnt", "music_rear",
)))

#: World at War's move types, by `flags` bits 28-30.
T4_MOVE_TYPES: tuple[str, ...] = ("none", "left_player", "right_player", "left_shot", "right_shot")

T6_PANS = frozenset((
    "default", "music", "wpn_all", "wpn_fnt", "wpn_rear", "wpn_left", "wpn_right", "music_all", "fly_foot_all",
    "front", "back", "front_mostly", "back_mostly", "all", "center", "front_and_center", "lfe", "quad",
    "front_mostly_some_center", "front_halfback", "halffront_back", "test", "brass_right", "brass_left",
    "veh_back", "tst_left", "tst_center", "tst_right", "tst_surround_left", "tst_surround_right", "tst_lfe",
    "pip", "movie_vo",
))
T6_MOVE_TYPES = frozenset(("none", "left_player", "center_player", "right_player", "random", "left_shot",
                           "center_shot", "right_shot"))
LIMIT_TYPES: tuple[str, ...] = ("none", "oldest", "reject", "priority")
LOAD_TYPES: tuple[str, ...] = ("unknown", "loaded", "streamed", "primed")
RANDOMIZE_TYPES: tuple[str, ...] = ("volume", "pitch", "variant")

#: World at War's speaker maps Black Ops II lacks, as the nearest it has.
PAN_STAND_INS = {"music_fnt": "music", "music_rear": "music_all", "announcer": "center",
                 "all_center": "center", "radio": "center", "amb_front": "front_mostly",
                 "amb_rear": "back_mostly", "wiz_left": "wpn_left", "wiz_right": "wpn_right"}

#: The player's rifle is the reference, as the Black Ops path takes its player rifle (sound_levels.ANCHOR).
ANCHOR_BUS = "rfl_1st"


def group_for_bus(bus: str) -> str:
    """A World at War bus as the Black Ops II volume group its sounds belong to, by meaning."""
    if bus in ("pis_1st", "pis_3rd", "smg_1st", "smg_3rd", "rfl_1st", "rfl_3rd", "hvy_wpn", "dist_wpn",
               "dist_hmg", "decay"):
        return "grp_weapon"
    return {
        "music": "grp_music", "ambience": "grp_ambience", "voice": "grp_voice", "banzai": "grp_voice",
        "projectile": "grp_impacts", "explosion": "grp_explosion", "vehicle": "grp_vehicle",
        "vehicle_mp": "grp_vehicle", "character": "grp_foley", "reload": "grp_foley",
        "physics": "grp_physics", "ui": "grp_menu", "full_vol": "grp_hdrfx",
    }.get(bus, "grp_ambience")


def bus_t6(group: str) -> str:
    """Black Ops II's bus for a group (SndBankDumperT5 BusT6)."""
    if group in ("grp_voice", "grp_announcer"):
        return "bus_voice"
    if group == "grp_music":
        return "bus_music"
    if group == "grp_menu":
        return "bus_ui"
    if group in ("grp_impacts", "grp_explosion", "grp_hdrfx"):
        return "bus_hdrfx"
    return "bus_fx"


def duck_group_t6(group: str, two_d: bool) -> str:
    """Black Ops II's duck group for a group (SndBankDumperT5 DuckGroupT6)."""
    if group == "grp_weapon":
        return "snp_wpn_1p" if two_d else "snp_wpn_3p"
    return {
        "grp_foley": "snp_foley", "grp_impacts": "snp_impacts", "grp_explosion": "snp_explosion",
        "grp_hdrfx": "snp_hdrfx", "grp_voice": "snp_voice", "grp_announcer": "snp_voice",
        "grp_music": "snp_music", "grp_menu": "snp_menu", "grp_destructible": "snp_destructible",
        "grp_physics": "snp_destructible", "grp_vehicle": "snp_vehicle",
        "grp_scripted_moment": "snp_scripted_moment",
    }.get(group, "snp_ambience")


def linear_to_dbspl(linear: float) -> float:
    """Black Ops II's dBSPL for a linear volume (T6 Common::LinearToDbspl), held to its 0-100 range."""
    db = 20.0 * math.log10(max(float(linear), 0.0000152879))
    return min(100.0, max(0.0, db + 100.0)) if db > -95.0 else 0.0


def ratio_to_cents(ratio: float) -> float:
    """Black Ops II's cents for a pitch ratio (T6 Common::HertzToCents), as the Black Ops dumper clamps it."""
    if ratio <= 0.0:
        return 0.0
    return min(1200.0, max(-2400.0, 1200.0 * math.log2(ratio)))


def bus_level_db(bus: str) -> float:
    """
    The dB a bus's sounds move by so they sit against Black Ops II's groups as World at War's sat
    against its buses: the bus's level over the player rifle's, less the Black Ops II group's over
    grp_weapon's.
    """
    from codport.bo2.sound_levels import T6_LEVELS

    mods = dict(T4_BUSES)
    own = mods.get(bus)
    anchor = mods[ANCHOR_BUS]
    t6 = T6_LEVELS.get(group_for_bus(bus))
    t6_anchor = T6_LEVELS["grp_weapon"]
    if not own or not t6:
        return 0.0
    return 20.0 * math.log10(own / anchor) - 20.0 * math.log10(t6 / t6_anchor)


def _curve(index: Any) -> str:
    """A World at War curve index as the Black Ops II curve nearest its shape."""
    from codport.bo2.sound_curves import nearest_t6

    try:
        name = T4_CURVES[int(index)]
    except (TypeError, ValueError, IndexError):
        return "default"
    return nearest_t6(name) or "default"


def _pan(index: Any) -> str:
    try:
        name = T4_PANS[int(index)]
    except (TypeError, ValueError, IndexError):
        return "default"
    if name in T6_PANS:
        return name
    return PAN_STAND_INS.get(name, "default")


def file_source(sound_file: dict[str, Any]) -> str:
    """Where an alias's audio lives, as the path the archives and the extraction both use."""
    name = str(sound_file.get("name") or "").replace("\\", "/").strip("/")
    if not name:
        return ""
    folder = str(sound_file.get("dir") or "").replace("\\", "/").strip("/")
    path = f"{folder}/{name}" if folder else name
    if not path.lower().endswith((".wav", ".flac")):
        path += ".wav"
    return "sound/" + path


def alias_row(alias: dict[str, Any]) -> dict[str, str] | None:
    """One World at War alias as Black Ops II's alias row, or None when it names no audio."""
    sound_file = alias.get("soundFile") or {}
    source = file_source(sound_file)
    name = str(alias.get("aliasName") or "")
    if not name or not source:
        return None
    flags = int(alias.get("flags") or 0)
    storage = int(sound_file.get("type") or ((flags >> 13) & 3))
    bus_index = (flags >> 22) & 0x3F
    bus = T4_BUSES[bus_index][0] if bus_index < len(T4_BUSES) else "full_vol"
    group = group_for_bus(bus)
    two_d = not (flags >> 6) & 1
    level = bus_level_db(bus)
    move = (flags >> 28) & 7
    flux = T4_MOVE_TYPES[move] if move < len(T4_MOVE_TYPES) else "none"
    randomize = " ".join(n for bit, n in enumerate(RANDOMIZE_TYPES)
                         if int(alias.get("randomizeType") or 0) & (1 << bit))
    entity_limit = int(alias.get("entityLimitType") or 0)

    def volume(value: Any, shift: float = 0.0) -> str:
        db = linear_to_dbspl(float(value or 0.0))
        return f"{min(100.0, max(0.0, db + shift)) if db > 0 else 0.0:.4f}"

    def norm(value: Any) -> str:
        return f"{min(1.0, max(0.0, float(value or 0.0))):.4f}"

    def limit(value: Any) -> str:
        v = int(value or 0)
        return LIMIT_TYPES[v] if 0 <= v < len(LIMIT_TYPES) else "none"

    def no_yes(value: int) -> str:
        return "yes" if value else "no"

    row = {
        "Name": name,
        "FileSource": source,
        "Secondary": str(alias.get("secondaryAliasName") or ""),
        "Storage": LOAD_TYPES[storage] if 0 <= storage < len(LOAD_TYPES) else "unknown",
        "Bus": bus_t6(group),
        "VolumeGroup": group,
        "DuckGroup": duck_group_t6(group, two_d),
        "Duck": "",
        "ReverbSend": volume(alias.get("reverbSend")),
        "CenterSend": volume(alias.get("centerPercentage")),
        "VolMin": volume(alias.get("volMin"), level),
        "VolMax": volume(alias.get("volMax"), level),
        "DistMin": f"{float(alias.get('distMin') or 0):g}",
        "DistMaxDry": f"{float(alias.get('distMax') or 0):g}",
        "DistMaxWet": f"{float(alias.get('distReverbMax') or 0):g}",
        "DryMinCurve": _curve(alias.get("volumeMinFalloffCurve")),
        "DryMaxCurve": _curve(alias.get("volumeFalloffCurve")),
        "WetMinCurve": _curve(alias.get("reverbMinFalloffCurve")),
        "WetMaxCurve": _curve(alias.get("reverbFalloffCurve")),
        "LimitCount": str(min(int(alias.get("limitCount") or 0), 128)),
        "EntityLimitCount": str(min(int(alias.get("entityLimitCount") or 0), 128)),
        "LimitType": limit(alias.get("limitType")),
        # Black Ops' per-entity "reject" became "oldest" (SndBankDumperT5); World at War's the same.
        "EntityLimitType": limit(1 if entity_limit == 2 else entity_limit),
        "PitchMin": f"{ratio_to_cents(float(alias.get('pitchMin') or 1.0)):.4f}",
        "PitchMax": f"{ratio_to_cents(float(alias.get('pitchMax') or 1.0)):.4f}",
        "PriorityMin": str(min(int(float(alias.get("minPriority") or 0)), 128)),
        "PriorityMax": str(min(int(float(alias.get("maxPriority") or 0)), 128)),
        "PriorityThresholdMin": norm(alias.get("minPriorityThreshold")),
        "PriorityThresholdMax": norm(alias.get("maxPriorityThreshold")),
        "PanType": "2d" if two_d else "3d",
        "Pan": _pan(alias.get("speakerMap")),
        "Looping": "looping" if flags & 1 else "nonlooping",
        "RandomizeType": randomize,
        "Probability": norm(alias.get("probability", 1.0)),
        "StartDelay": str(int(alias.get("startDelay") or 0)),
        "EnvelopMin": f"{float(alias.get('envelopMin') or 0):g}",
        "EnvelopMax": f"{float(alias.get('envelopMax') or 0):g}",
        "EnvelopPercent": volume(alias.get("envelopPercentage")),
        "OcclusionLevel": norm(alias.get("occlusionLevel")),
        "IsBig": no_yes((flags >> 12) & 1),
        "DistanceLpf": no_yes((flags >> 8) & 1),
        "FluxType": flux if flux in T6_MOVE_TYPES else "none",
        "FluxTime": str(int(round(float(alias.get("moveTime") or 0.0) * 1000.0))),
        "Subtitle": str(alias.get("subtitle") or ""),
        "Doppler": "no",
        "ContextType": "0",
        "ContextValue": "0",
        "Timescale": "no",
        "IsMusic": no_yes(bus == "music"),
        "IsCinematic": "no",
        "FadeIn": "0",
        "FadeOut": "0",
        "Pauseable": "yes",
        "StopOnEntDeath": "no",
        "StopOnPlay": "",
        "DopplerScale": "0",
        "FutzPatch": "",
        "VoiceLimit": "no",
        "IgnoreMaxDist": "no",
        "NeverPlayTwice": "no",
    }
    return fit_t6_columns(row)


#: Every numeric column of Black Ops II's alias table, with the type and range OAT's soundbank loader
#: (LoaderSoundBankT6 ReadColumn*) accepts. A value outside one fails its whole bank: Nuketown's
#: DistMin 500000 (2026-10-05) left `nuketown.all` unloadable, and the link with it.
T6_COLUMN_RANGES: dict[str, tuple[str, float, float]] = {
    **{c: ("float", 0.0, 100.0) for c in ("ReverbSend", "CenterSend", "VolMin", "VolMax", "EnvelopPercent")},
    **{c: ("uint", 0, 65535) for c in ("DistMin", "DistMaxDry", "DistMaxWet", "StartDelay", "EnvelopMin",
                                       "EnvelopMax", "FluxTime")},
    **{c: ("uint", 0, 128) for c in ("LimitCount", "EntityLimitCount", "PriorityMin", "PriorityMax")},
    **{c: ("float", -2400.0, 1200.0) for c in ("PitchMin", "PitchMax")},
    **{c: ("float", 0.0, 1.0) for c in ("PriorityThresholdMin", "PriorityThresholdMax", "Probability",
                                        "OcclusionLevel")},
    "FadeIn": ("int", 0, 32767),
    "FadeOut": ("int", 0, 32767),
    "DopplerScale": ("int", -100, 100),
}


def fit_t6_columns(row: dict[str, str]) -> dict[str, str]:
    """`row` with every numeric column in the form and range Black Ops II's loader reads."""
    for column, (kind, low, high) in T6_COLUMN_RANGES.items():
        if column not in row:
            continue
        try:
            value = float(row[column] or 0)
            readable = value == value and value not in (float("inf"), float("-inf"))
        except ValueError:
            value, readable = 0.0, False
        if not readable:
            value = low if low > 0 else 0.0
        fitted = min(max(value, low), high)
        if readable and fitted == value and (kind == "float" or row[column].lstrip("-").isdigit()):
            continue
        value = fitted
        row[column] =str(int(round(value))) if kind in ("uint", "int") else f"{value:.4f}".rstrip("0").rstrip(".")
    return row


@dataclass
class T4AliasTables:
    banks: dict[str, int] = field(default_factory=dict)
    rows: int = 0
    skipped: int = 0
    storage: dict[str, int] = field(default_factory=dict)


def read_alias_lists(folder: Path) -> Iterable[dict[str, Any]]:
    """Every alias in the B2W dump's `soundaliases/*.w2bsnd.json`, in file order."""
    for path in sorted(Path(folder).glob("*.w2bsnd.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for alias in data.get("aliases") or []:
            yield alias


def write_alias_tables(extracted: Path, bank: str) -> T4AliasTables:
    """
    Write `soundbank/<bank>.aliases.csv` from the dump's World at War aliases: the table
    codport.plugins.audio.ingest_audio reads and codport.convert.source_audio builds banks from.
    """
    extracted = Path(extracted)
    result = T4AliasTables()
    rows: list[dict[str, str]] = []
    for alias in read_alias_lists(extracted / "soundaliases"):
        row = alias_row(alias)
        if row is None:
            result.skipped += 1
            continue
        rows.append(row)
        result.storage[row["Storage"]] = result.storage.get(row["Storage"], 0) + 1
    if not rows:
        return result
    out = extracted / "soundbank" / f"{bank}.aliases.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(ALIAS_COLUMNS), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    out.write_text(buffer.getvalue(), encoding="utf-8")
    result.rows = len(rows)
    result.banks[bank] = len(rows)
    return result


def mod_tools_raw_roots() -> list[Path]:
    """
    The World at War mod tools' `raw` folders: their `raw/sound` holds the stock audio (2,322 files) a
    custom map's aliases may name without carrying it. Found from `CODPORT_T4_MODTOOLS`, the
    `t4_mod_tools` key of %LOCALAPPDATA%/codport/toolchain.json, or a folder under the user's Downloads
    holding the mod tools' `raw/soundaliases/globals/bus.csv`.
    """
    import os

    candidates: list[Path] = []
    env = os.environ.get("CODPORT_T4_MODTOOLS")
    if env:
        candidates.append(Path(env))
    try:
        config = Path(os.path.expandvars(r"%LOCALAPPDATA%")) / "codport" / "toolchain.json"
        value = json.loads(config.read_text(encoding="utf-8")).get("t4_mod_tools") if config.is_file() else None
        if value:
            candidates.append(Path(value))
    except (OSError, ValueError):
        pass
    downloads = Path.home() / "Downloads"
    if downloads.is_dir():
        candidates += sorted(p for p in downloads.iterdir() if p.is_dir())
    roots: list[Path] = []
    for candidate in candidates:
        raw = candidate / "raw"
        if (raw / "soundaliases" / "globals" / "bus.csv").is_file() and raw not in roots:
            roots.append(raw)
    return roots


#: World at War's shared zones a zombies map plays sounds from (`zone/<folder>/<zone>.ff`): its single-
#: player common (player pain, breathing, tinnitus, UI) and the code post-gfx zone. Black Ops' are
#: codport.convert.source_audio.COMMON_SOUND_ZONES.
T4_COMMON_SOUND_ZONES: dict[str, tuple[str, ...]] = {"zm": ("english/common", "english/code_post_gfx")}
#: 1: alias lists and loaded audio (`--include-assets sound,loaded_sound`), alias table written.
T4_COMMON_SOUND_VERSION = 1
_MARKER = ".codport_sound.json"


def ensure_t4_common_sound(unlinker: Path | None, runner: Any, game_root: Path | None, cache_root: Path,
                           mode: str) -> list[Path]:
    """
    World at War's shared sound zones for `mode`, dumped once into the cache with the T4 Unlinker, each
    with the alias table the Black Ops path reads (`soundbank/<zone>.all.aliases.csv`).
    """
    import shutil

    roots: list[Path] = []
    for zone in T4_COMMON_SOUND_ZONES.get(mode, ()):
        name = zone.rsplit("/", 1)[-1]
        folder = Path(cache_root) / "source_sound" / "t4" / name
        try:
            ready = json.loads((folder / _MARKER).read_text(encoding="utf-8")).get("version") == T4_COMMON_SOUND_VERSION
        except (OSError, ValueError):
            ready = False
        if not ready:
            source = Path(game_root) / "zone" / f"{zone}.ff" if game_root else None
            if unlinker is None or not Path(unlinker).is_file() or source is None or not source.is_file():
                continue
            staging = folder.with_name(f"{folder.name}.partial")
            if staging.exists():
                shutil.rmtree(staging)
            staging.mkdir(parents=True)
            runner.run([unlinker, "--include-assets", "sound,loaded_sound", "-o", staging, source],
                       timeout=1800, label=f"t4_common_sound_{name}")
            tables = write_alias_tables(staging, f"{name}.all")
            if not tables.rows:
                shutil.rmtree(staging, ignore_errors=True)
                continue
            (staging / _MARKER).write_text(json.dumps({"version": T4_COMMON_SOUND_VERSION, "zone": zone}),
                                           encoding="utf-8")
            if folder.exists():
                shutil.rmtree(folder)
            staging.rename(folder)
        roots.append(folder)
    return roots
