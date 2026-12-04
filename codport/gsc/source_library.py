"""
The source game's own script library, so a translated map keeps the helpers it calls.

A Black Ops map calls library functions Black Ops II no longer ships -- `array_remove`,
`array_add`, `array_remove_nokeys`, `array_removeUndefined` (common_scripts\\utility),
`flag_wait_all` (maps\\_utility), ... The translator used to delete those calls, and a deleted
call is not a missing feature but broken logic: `zones = array_remove( zones, zone );` gone means
`zones` never shrinks. zombie_coast lost 20 array-helper calls that way (zones, ambience, the cave
slide) and 109 others.

Those functions are plain GSC. Black Ops' fastfiles carry their source (library zones in
`zone/common`), so they are dumped once and indexed here, and the translator carries a definition
into the script that calls it -- translated by the same rules, and only when that translation is
clean (see `GscTranslator._carry`).
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

LIBRARY_VERSION = 1
MARKER = "codport_source_library.json"

#: The library zones, in load order: a later zone's copy of a script replaces an earlier one's,
#: as the game loads them (the patch zones last).
LIBRARY_ZONES: dict[str, tuple[str, ...]] = {
    "t5": ("code_pre_gfx", "code_post_gfx", "common", "common_zombie", "patch", "common_zombie_patch"),
}

#: The only scripts a definition is carried from: general-purpose helpers. A feature script's
#: functions (`_zombiemode_ai_director`, a weapon's) belong to a system the port replaces or drops,
#: and carrying one piece of it would run half of that system.
LIBRARY_SCRIPTS: frozenset[str] = frozenset({
    "common_scripts/utility",
    "maps/_utility",
    "maps/_zombiemode_utility",
    "animscripts/utility",
    "animscripts/zombie_utility",
    "clientscripts/_utility",
    # Black Ops' post-process filters (frost on zombie_coast), on Black Ops II's own filter builtins.
    "clientscripts/_filter",
})

#: A function header. Black Ops indents some top-level functions -- `_filter.csc` defines every
#: filter (`init_filter_frost`, ...) one tab in -- so leading whitespace is allowed; the scan
#: skips each body it finds, so only top-level text is ever searched.
_HEADER = re.compile(r"^[ \t]*([A-Za-z_]\w*)\s*\(([^)]*)\)\s*(?://[^\n]*)?\n?\s*\{", re.M)


@dataclass(frozen=True)
class Definition:
    name: str
    script: str
    """Library script path, lower case, forward slashes, no extension (`common_scripts/utility`)."""
    client: bool
    text: str
    """The whole function, header to closing brace."""


def _body_end(text: str, open_brace: int) -> int:
    """Index just past the brace matching `text[open_brace]`, skipping strings and comments."""
    depth, i, n = 0, open_brace, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


def functions_in(text: str) -> dict[str, str]:
    """Top-level function name (lower case) -> its full text, from a script's source."""
    out: dict[str, str] = {}
    text = text.replace("\r\n", "\n")
    position = 0
    while True:
        match = _HEADER.search(text, position)
        if not match:
            return out
        brace = match.end() - 1
        end = _body_end(text, brace)
        if end < 0:
            return out
        name = match.group(1)
        if name.lower() not in ("if", "while", "for", "switch", "foreach"):
            out.setdefault(name.lower(), text[match.start(1):end])
        position = end


@dataclass
class SourceLibrary:
    by_name: dict[tuple[str, bool], dict[str, Definition]] = field(default_factory=dict)

    @classmethod
    def from_roots(cls, roots: Iterable[Path]) -> "SourceLibrary":
        scripts: dict[tuple[str, bool], str] = {}
        for root in roots:
            root = Path(root)
            if not root.is_dir():
                continue
            for path in list(root.rglob("*.gsc")) + list(root.rglob("*.csc")):
                rel = path.relative_to(root).with_suffix("").as_posix().lower()
                scripts[(rel, path.suffix.lower() == ".csc")] = path.read_text(encoding="utf-8", errors="replace")
        library = cls()
        for (rel, client), text in scripts.items():
            for name, body in functions_in(text).items():
                library.by_name.setdefault((name, client), {})[rel] = Definition(name, rel, client, body)
        return library

    def definition(self, name: str, client: bool, included: Iterable[str] = ()) -> Definition | None:
        """
        The definition a bare call to `name` resolved to in the source: from a script the caller
        included, else the only one there is. Ambiguous or absent: None.
        """
        candidates = {script: d for script, d in (self.by_name.get((name.lower(), client)) or {}).items()
                      if script in LIBRARY_SCRIPTS}
        wanted = [i.replace("\\", "/").lower() for i in included]
        for script in wanted:
            if script in candidates:
                return candidates[script]
        return next(iter(candidates.values())) if len(candidates) == 1 else None

    def __len__(self) -> int:
        return len(self.by_name)


def library_folder(cache_root: Path, game: str) -> Path:
    return Path(cache_root) / "source_library" / game


def ensure_source_library(unlinker: Path | None, runner: Any, game_root: Path | None, cache_root: Path,
                          game: str = "t5") -> SourceLibrary | None:
    """The source game's library scripts, dumped once into the cache and indexed; None if unavailable."""
    zones = LIBRARY_ZONES.get(game)
    if not zones:
        return None
    folder = library_folder(cache_root, game)
    try:
        ready = json.loads((folder / MARKER).read_text(encoding="utf-8")).get("version") == LIBRARY_VERSION
    except (OSError, ValueError):
        ready = False
    if not ready:
        if unlinker is None or not Path(unlinker).is_file() or game_root is None:
            return None
        staging = folder.with_name(f"{folder.name}.partial")
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        dumped = []
        for zone in zones:
            source = Path(game_root) / "zone" / "common" / f"{zone}.ff"
            if not source.is_file():
                continue
            runner.run([unlinker, "--include-assets", "rawfile", "-o", staging / zone, source],
                       timeout=900, label=f"source_library_{zone}")
            dumped.append(zone)
        if not dumped:
            return None
        (staging / MARKER).write_text(json.dumps({"version": LIBRARY_VERSION, "zones": dumped}), encoding="utf-8")
        if folder.exists():
            shutil.rmtree(folder)
        staging.rename(folder)
    return SourceLibrary.from_roots(folder / zone for zone in zones)
