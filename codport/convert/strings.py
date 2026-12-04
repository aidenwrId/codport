"""
The source map's own text: localized strings its scripts use that Black Ops II lacks.

Scripts ask for text by key -- `&"ZOMBIE_COAST_ZIPLINE_ACTIVATE"` -- and the
engine looks the key up among the localize assets it has loaded. A key no
loaded zone defines shows as the raw key, or as nothing. Black Ops keeps a
map's strings in its `en_<map>` zone and the shared ones in `en_common*`,
`en_patch*` and `en_code_*`, none of which a Black Ops II map loads.

So every key the map's scripts use is resolved in this order:

1. a zone Black Ops II loads with every map of this mode defines it -- left
   alone, so no stock text changes. The set is the English counterpart of each
   zone in `codport.bo2.runtime_zones` (observed in Plutonium's console logs);
2. otherwise its text comes from the source map's own extracted strings,
3. then from the source game's shared English zones (the mode's own first),
4. then from Black Ops II's stock map zones -- a Black Ops II weapon the port
   uses names itself there, and those zones are not loaded with a usermap.

The result is one `.str` file listed as `localize,<zone>`. OpenAssetTools reads
`english/localizedstrings/<zone>.str`, and a zone with no language is English.
Keys are written as the scripts spell them: the loader adds no file prefix.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from codport.bo2.schema import AssetType
from codport.core.errors import Category, Severity

#: One English entry of a StringEd file. The value keeps its quotes and escapes.
ENTRY = re.compile(r'REFERENCE\s+(\S+)\s*\n\s*LANG_ENGLISH\s+("(?:[^"\\]|\\.)*")', re.M)

#: A localized-string literal in GSC/CSC.
KEY = re.compile(r'&"([A-Za-z0-9_]+)"')

#: StringEd files are single-byte text; latin-1 round-trips every byte.
ENCODING = "latin-1"

CACHE_VERSION = 1


def read_entries(text: str) -> dict[str, str]:
    """Key -> quoted English value. A key repeated in one file keeps its last value."""
    return {key: value for key, value in ENTRY.findall(text)}


def script_keys(scripts: Iterable[Any]) -> set[str]:
    """Every `&"KEY"` in the original and translated text of these scripts."""
    keys: set[str] = set()
    for script in scripts:
        for text in (getattr(script, "source", ""), getattr(script, "translated", "")):
            if text:
                keys.update(KEY.findall(text))
    return keys


def render(entries: Iterable[tuple[str, str]], note: str) -> str:
    """A StringEd file OpenAssetTools' localize loader reads."""
    lines = [
        f"// {note}",
        'VERSION             "1"',
        'CONFIG              "C:/projects/cod/t6/bin/StringEd.cfg"',
        'FILENOTES           ""',
        "",
    ]
    for key, value in entries:
        # Values arrive as StringEd literals; a bare one fails the whole file's parse and the
        # zone loses every string (Five Nights, 2026-10-04: LANG_ENGLISH Cymbal Monkey).
        if not ENTRY.match(f"REFERENCE {key}\nLANG_ENGLISH {value}"):
            value = '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
        lines += [f"REFERENCE           {key}", f"LANG_ENGLISH        {value}", ""]
    lines.append("ENDMARKER")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# which zones
# ---------------------------------------------------------------------------


def _english_dir(game_root: Path) -> Path | None:
    zone = Path(game_root) / "zone"
    if not zone.is_dir():
        return None
    for child in zone.iterdir():
        if child.is_dir() and child.name.lower() == "english":
            return child
    return None


def target_runtime_zones(game_root: Path | None, gamemode: str,
                         plutonium_storage: Path | None = None) -> list[Path]:
    """The English zones Black Ops II loads with every map of this mode."""
    from codport.bo2.runtime_zones import runtime_zone_paths

    paths: list[Path] = []
    english = _english_dir(game_root) if game_root else None
    for runtime in runtime_zone_paths(game_root, gamemode, plutonium_storage):
        for folder in (english, runtime.parent):
            if folder is not None and (candidate := folder / f"en_{runtime.name}").is_file():
                if candidate not in paths:
                    paths.append(candidate)
                break
    return paths


def target_map_zones(game_root: Path | None, gamemode: str) -> list[Path]:
    """Black Ops II's stock map English zones for this mode, which a usermap does not load."""
    english = _english_dir(game_root) if game_root else None
    if english is None:
        return []
    patterns = ("en_zm_*.ff", "en_so_*.ff") if gamemode == "zm" else ("en_mp_*.ff",)
    return sorted({p for pattern in patterns for p in english.glob(pattern)})


def source_shared_zones(game_root: Path | None, gamemode: str) -> list[Path]:
    """
    The source game's shared English zones, the mode's own first.

    Shared zones are the common, patch and code ones -- map zones are named after
    their map. For zombies a `_mp` zone ranks last; for multiplayer, first.
    """
    english = _english_dir(game_root) if game_root else None
    if english is None:
        return []
    shared = [p for p in english.glob("en_*.ff")
              if p.stem[3:].lower().startswith(("common", "patch", "code_"))]

    def rank(path: Path) -> tuple[int, str]:
        mp = path.stem.lower().endswith("_mp")
        return (int(mp) if gamemode == "zm" else int(not mp), path.stem.lower())

    return sorted(shared, key=rank)


# ---------------------------------------------------------------------------
# reading zones
# ---------------------------------------------------------------------------


class StringLibrary:
    """
    The English strings of fastfiles, dumped once and cached.

    A cache entry is keyed by the fastfile's size and modification time, so an
    updated game is re-read without anyone having to clear anything.
    """

    def __init__(self, unlinker: Path | None, runner: Any, cache_path: Path, scratch: Path) -> None:
        self.unlinker = unlinker
        self.runner = runner
        self.cache_path = Path(cache_path)
        self.scratch = Path(scratch)
        self._cache: dict[str, Any] = {}
        self._dirty = False
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if data.get("version") == CACHE_VERSION:
                self._cache = data.get("zones", {})
        except (OSError, ValueError):
            pass

    def strings(self, zone: Path) -> dict[str, str] | None:
        """Key -> quoted value for one fastfile, or None when it cannot be read."""
        try:
            stat = zone.stat()
        except OSError:
            return None
        stamp = [stat.st_size, int(stat.st_mtime)]
        cached = self._cache.get(str(zone))
        if cached and cached.get("stamp") == stamp:
            return cached["entries"]
        if self.unlinker is None:
            return None
        out = self.scratch / zone.stem
        result = self.runner.run(
            [self.unlinker, "-o", out, "--include-assets", "localize", zone],
            timeout=300, label=f"strings-{zone.stem}",
        )
        if not result.ok:
            return None
        entries: dict[str, str] = {}
        for path in sorted(out.rglob("localizedstrings/*.str")):
            entries.update(read_entries(path.read_text(encoding=ENCODING)))
        self._cache[str(zone)] = {"stamp": stamp, "entries": entries}
        self._dirty = True
        return entries

    def save(self) -> None:
        if not self._dirty:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(
                json.dumps({"version": CACHE_VERSION, "zones": self._cache}), encoding="utf-8"
            )
        except OSError:
            pass  # a read-only cache must not break the build


# ---------------------------------------------------------------------------
# the build
# ---------------------------------------------------------------------------


@dataclass
class StringsResult:
    used: int = 0
    already_defined: int = 0
    added: dict[str, str] = field(default_factory=dict)
    """Key -> where its text came from."""
    missing: list[str] = field(default_factory=list)
    unread_zones: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        by_source: dict[str, int] = {}
        for origin in self.added.values():
            by_source[origin] = by_source.get(origin, 0) + 1
        return {
            "keys_used": self.used,
            "already_defined": self.already_defined,
            "added": len(self.added),
            "added_by_source": by_source,
            "missing": self.missing[:60],
            "missing_count": len(self.missing),
            "unread_zones": self.unread_zones,
            "runtime_verified": False,
        }


def resolve(
    used: set[str],
    defined: set[str],
    sources: list[tuple[str, dict[str, str]]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """
    ([(key, value, origin)], missing) for the keys that need adding.

    `sources` are (origin, entries) in priority order: the first that defines a
    key supplies its text.

    Keys match without regard to case, as the engine's asset lookup does: stock
    zm_nuked asks for `&"ZOMBIE_WEAPON_BERETTA93r"` and en_patch_zm defines
    `ZOMBIE_WEAPON_BERETTA93R`, which the game finds.
    """
    added: list[tuple[str, str, str]] = []
    missing: list[str] = []
    have = {k.lower() for k in defined}
    folded = [(origin, {k.lower(): v for k, v in entries.items()}) for origin, entries in sources]
    for key in sorted(k for k in used if k.lower() not in have):
        for origin, entries in folded:
            if key.lower() in entries:
                added.append((key, entries[key.lower()], origin))
                break
        else:
            missing.append(key)
    return added, missing


WEAPON_HINT_PREFIX = "ZOMBIE_WEAPON_"
WEAPON_HINT_FORMAT = "Hold ^3[{+activate}]^7 for %s [Cost: &&1]"


def weapon_name_from_key(key: str) -> str:
    """A readable weapon name from its string key: ZOMBIE_CYMBAL_MONKEY -> "Cymbal Monkey"."""
    words = [w for w in key.split("_") if w and w.upper() not in ("ZOMBIE", "ZOMBIES", "WEAPON", "ZM")]
    return " ".join(w.capitalize() for w in words) or key


def weapon_hint_texts(missing: list[str], context: Any, scripts: list[Any],
                      texts: list[dict[str, str]]) -> list[tuple[str, str]]:
    """
    (key, text) for each missing `ZOMBIE_WEAPON_*` buy prompt whose weapon is known: the weapon
    registered with that hint, its display name read from its weapon file and resolved in `texts`
    (falling back to the key made readable).
    """
    from codport.bo2.zombies_weapons import STOCK_REGISTRATIONS

    wanted = {k.upper(): k for k in missing if k.upper().startswith(WEAPON_HINT_PREFIX)}
    if not wanted:
        return []
    by_hint: dict[str, str] = {}
    rows = list(STOCK_REGISTRATIONS)
    scratch = getattr(context, "scratch", {}) or {}
    rows += list((scratch.get("t5_weapon_registrations") or {}).values()) if isinstance(
        scratch.get("t5_weapon_registrations"), dict) else list(scratch.get("t5_weapon_registrations") or [])
    alt = (scratch.get("zombies") or {}).get("alt_arsenal")
    rows += list(getattr(alt, "registrations", None) or [])
    for row in rows:
        hint = str(getattr(row, "hint", "") or "").upper()
        if hint and hint not in by_hint:
            by_hint[hint] = row.name
    for script in scripts:
        text = str(getattr(script, "source", None) or getattr(script, "text", None) or script)
        for weapon, hint in re.findall(r'add_zombie_weapon\(\s*"(\w+)"\s*,[^,]*,\s*&"(\w+)"', text, re.I):
            by_hint.setdefault(hint.upper(), weapon)
    folded = [{k.lower(): v for k, v in t.items()} for t in texts]

    def lookup(key: str) -> str | None:
        for table in folded:
            if key.lower() in table:
                return table[key.lower()]
        return None

    out = []
    for upper, key in sorted(wanted.items()):
        weapon = by_hint.get(upper)
        name = None
        if weapon:
            display = _weapon_display_key(context, weapon)
            name = lookup(display) if display else None
        if not name:
            name = key[len(WEAPON_HINT_PREFIX):].replace("_", " ").title()
        # Entries read from string tables keep their quotes, and a .str value must be one quoted
        # string: v90 wrote `Hold ... for "DSR 50" [...]` unquoted and the Linker refused the file.
        name = name.strip().strip('"').replace('"', "'")
        out.append((key, '"' + WEAPON_HINT_FORMAT % name + '"'))
    return out


def _weapon_display_key(context: Any, weapon: str) -> str | None:
    """The `displayName` key of `weapon`'s weapon file, from the project or a donor dump."""
    scratch = getattr(context, "scratch", {}) or {}
    roots = [Path(context.workspace.zone_raw) / "weapons"]
    roots += [Path(p) / "weapons" for p in scratch.get("extra_donors", []) or []]
    if scratch.get("weapon_donor_path"):
        roots.append(Path(scratch["weapon_donor_path"]) / "weapons")
    for root in roots:
        path = root / weapon
        if path.is_file():
            parts = path.read_text(encoding=ENCODING, errors="replace").split("\\")[1:]
            return dict(zip(parts[0::2], parts[1::2])).get("displayName") or None
    return None


#: Weapon-file fields whose value is a localize key the HUD draws.
WEAPON_STRING_FIELDS: tuple[str, ...] = ("displayName",)


def weapon_keys(context: Any, zone: Any) -> set[str]:
    """
    The localize keys of every weapon the zone builds (`displayName`, the name the HUD shows next to
    the ammo). Read from the weapon files the Linker will take: the project's own (zone_raw/weapons,
    Black Ops' guns) first, then each donor dump's. zombie_coast v79 showed "WEAPON_L96A1": only
    keys the scripts spell out were resolved, never the weapons' own.
    """
    from codport.bo2.schema import AssetType as _Asset

    roots = [Path(context.workspace.zone_raw) / "weapons"]
    scratch = getattr(context, "scratch", {}) or {}
    roots += [Path(p) / "weapons" for p in scratch.get("extra_donors", []) or []]
    donor = scratch.get("weapon_donor_path")
    if donor:
        roots.append(Path(donor) / "weapons")
    keys: set[str] = set()
    entries = zone.of_type(_Asset.WEAPON) if hasattr(zone, "of_type") else []
    for entry in entries:
        # The engine's fallback weapon: never held, and Black Ops II does not name it either.
        if entry.name == "defaultweapon_mp":
            continue
        for root in roots:
            path = root / entry.name
            if not path.is_file():
                continue
            parts = path.read_text(encoding=ENCODING, errors="replace").split("\\")[1:]
            fields = dict(zip(parts[0::2], parts[1::2]))
            for name in WEAPON_STRING_FIELDS:
                value = (fields.get(name) or "").strip()
                if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", value) and value.upper() == value:
                    keys.add(value)
            break
    return keys


def build_strings(package: Any, context: Any, zone: Any, findings: Any) -> StringsResult:
    """Write the strings the map's scripts and weapons need and Black Ops II lacks, and list them."""
    result = StringsResult()
    scripts = list(getattr(package, "scripts", {}).values())
    used = script_keys(scripts) | weapon_keys(context, zone)
    result.used = len(used)
    if not used:
        return result

    from codport.bo2.db import default_cache_path

    toolchain = context.toolchain
    config = context.workspace.config
    gamemode = config.gamemode()
    games = getattr(toolchain, "games", {}) or {}
    target = games.get("t6")
    source = games.get(config.source_game)
    unlinker = toolchain.source_unlinker()
    library = StringLibrary(
        unlinker.path if unlinker.available else None,
        toolchain.runner,
        default_cache_path().parent / "strings_cache.json",
        context.workspace.path("scratch", "strings"),
    )

    def read(paths: list[Path]) -> list[tuple[str, dict[str, str]]]:
        out = []
        for path in paths:
            entries = library.strings(path)
            if entries is None:
                result.unread_zones.append(path.name)
                continue
            out.append((path.stem, entries))
        return out

    runtime = read(target_runtime_zones(target.root if target else None, gamemode,
                                        getattr(toolchain, "plutonium_storage", None)))
    defined = set().union(*(entries for _, entries in runtime)) if runtime else set()
    result.already_defined = len({k.lower() for k in used} & {k.lower() for k in defined})

    own: dict[str, str] = {}
    for path in sorted(context.workspace.extracted.rglob("localizedstrings/*.str")):
        own.update(read_entries(path.read_text(encoding=ENCODING)))
    sources = [("source map", own)]
    sources += read(source_shared_zones(source.root if source else None, gamemode))
    sources += read(target_map_zones(target.root if target else None, gamemode))
    library.save()

    if not runtime:
        findings.emit(
            "STR_TARGET_UNKNOWN", Category.SCRIPT, Severity.WARNING,
            "Black Ops II's own English strings could not be read, so no source "
            "text is added: any key might already exist and would be overridden",
        )
        return result

    added, missing = resolve(used, defined, sources)
    # A weapon's buy prompt no game defines (Black Ops' own names, or Black Ops II guns it never
    # sold on a wall): written in Black Ops II's own form from the gun's display name.
    texts = [entries for _, entries in runtime] + [entries for _, entries in sources]
    for key, value in weapon_hint_texts(missing, context, scripts, texts):
        added.append((key, value, "codport (weapon buy prompt)"))
        missing.remove(key)
    # A weapon's display name no installed game defines (World at War's DLC weapons, whose strings ship only with
    # the DLC: Five Nights' ZOMBIE_CYMBAL_MONKEY): written from the key, rather than drawn on the HUD as the key.
    for key in sorted(set(missing) & weapon_keys(context, zone)):
        added.append((key, '"' + weapon_name_from_key(key) + '"', "codport (weapon name from its key)"))
        missing.remove(key)
    result.added = {key: origin for key, _, origin in added}
    result.missing = missing
    if added:
        name = config.effective_zone_name()
        path = context.workspace.zone_raw / "english" / "localizedstrings" / f"{name}.str"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            render(((k, v) for k, v, _ in added),
                   "codport: text the map's scripts use that Black Ops II does not define"),
            encoding=ENCODING,
        )
        zone.add(AssetType.LOCALIZE, name)
        findings.emit(
            "STR_SOURCE_TEXT_ADDED", Category.SCRIPT, Severity.INFO,
            f"{len(added)} of the {len(used)} string keys the map's scripts use were "
            f"added from the source game ({result.already_defined} Black Ops II already "
            "defines); runtime unverified",
        )
    weapon_missing = sorted(set(missing) & weapon_keys(context, zone))
    if weapon_missing:
        # A weapon whose name resolves nowhere is drawn on the HUD as its raw key (v79: "WEAPON_L96A1").
        findings.emit(
            "STR_WEAPON_NAME_UNDEFINED", Category.SCRIPT, Severity.ERROR,
            f"{len(weapon_missing)} weapon display names are defined nowhere and would show as raw keys: "
            + ", ".join(weapon_missing[:12]),
        )
    if missing:
        findings.emit(
            "STR_KEYS_UNDEFINED", Category.SCRIPT, Severity.WARNING,
            f"{len(missing)} string keys the scripts use are defined nowhere and will "
            "show as raw keys: " + ", ".join(missing[:12]) + (" ..." if len(missing) > 12 else ""),
        )
    context.scratch["strings"] = result.to_dict()
    return result
