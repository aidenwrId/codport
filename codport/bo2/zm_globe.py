"""
Ported zombies maps on Black Ops II's map-select globe.

The zombies lobby builds its globe from two stringtables, not from its menus (the compiled LUI in
patch_ui_zm.ff -- `selectmapzombie`, `selectstartloczombie`, `gameglobezombie` -- only call
`Engine.GetMaps()` and `GetStartLocsZombie`):

* `zm/mapstable.csv` -- one row per map: load name, the two factions, the name and description
  strings, the signpost material, the map's index, the DLC pack (0 needs none), and its place on the
  globe (longitude, latitude); `maxnum_map` counts the rows.
* `zm/gametypestable.csv` -- `5,...` rows, one per start location (the location's strings, its
  image on the map screen and where it sits there; `maxnum_startloc`), and `6,...` rows, which game
  modes each location offers (`startloc_gamemode_map`).

Both ship in patch_zm.ff. The shared registry mod (`codport.bo2.registry`) carries copies of the
stock tables with a row per ported zombies map, the strings they name, and the two materials -- the
map's loading screen serves as its signpost and its map-screen image. The lobby then starts the map
as `zclassic` at the location the map's own script registers (`codport.gsc.zombies_adapter`).
"""

from __future__ import annotations

import csv
import io
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from codport.gsc.zombies_adapter import location_name

STOCK_ZONE = "patch_zm"
TABLES = ("zm/mapstable.csv", "zm/gametypestable.csv")
_MARKER = ".codport_tables.json"
_VERSION = 1

#: Display names for Black Ops' zombies maps; any other map is named after itself.
TITLES: dict[str, str] = {
    "zombie_coast": "Call of the Dead",
    "zombie_cosmodrome": "Ascension",
    "zombie_theater": "Kino der Toten",
    "zombie_pentagon": "Five",
    "zombie_temple": "Shangri-La",
    "zombie_moon": "Moon",
    "zombie_cod5_prototype": "Nacht der Untoten",
    "zombie_cod5_asylum": "Verrückt",
    "zombie_cod5_sumpf": "Shi No Numa",
    "zombie_cod5_factory": "Der Riese",
}

#: Where each map is set, for the loading screen's location line and the lobby card under the title.
LOCATIONS: dict[str, str] = {
    "zombie_coast": "Siberian Lighthouse",
    "zombie_cosmodrome": "Soviet Cosmodrome",
    "zombie_theater": "Kino der Toten",
    "zombie_pentagon": "The Pentagon",
    "zombie_temple": "Shangri-La",
    "zombie_moon": "Griffin Station",
}

#: The map's description on the globe and the start location's panel.
DESCRIPTIONS: dict[str, str] = {
    "zombie_coast": "Four film stars are stranded at an icebound Siberian lighthouse. "
                    "Survive the horde, and the director who will not stay dead.",
    "zombie_cosmodrome": "A Soviet launch complex overrun by the undead. Restore power and escape.",
}

#: Where a map sits on the globe (the table's longitude, latitude). The stock rows follow the real
#: world with the longitude negated -- Alcatraz 122, 35; Origins in France -11, 49.
PLACES: dict[str, tuple[int, int]] = {
    "zombie_coast": (-150, 62),        # the Siberian coast
    "zombie_cosmodrome": (-63, 46),    # Baikonur
    "zombie_theater": (-13, 52),       # Germany
    "zombie_pentagon": (77, 38),
    "zombie_temple": (-90, 28),        # the Himalaya
}


@dataclass
class GlobeMap:
    name: str
    title: str
    location: str
    longitude: int = 0
    latitude: int = 30
    blit_rect: tuple[int, int, int, int] | None = None
    place: str = ""
    """Where the map is set, as the loading screen names it."""
    description: str = ""
    """Where the start location's piece sits on the map screen: x, y, width, height."""

    @property
    def key(self) -> str:
        return self.name.upper()

    @property
    def signpost(self) -> str:
        return f"menu_zm_map_signpost_{self.name}"

    @property
    def blit(self) -> str:
        return f"menu_zm_map_{self.name}_blit_{self.location}"

    def strings(self) -> dict[str, str]:
        title = self.title
        place = self.place or title
        about = self.description or f"Survive {title}."
        return {
            f"ZMUI_{self.key}": title,
            f"ZMUI_DESC_MAP_{self.key}": about,
            f"ZMUI_{self.key}_STARTLOC": title,
            f"ZMUI_{self.key}_STARTLOC_CAPS": title.upper(),
            f"ZMUI_{self.key}_STARTLOC_DESC": about,
            # The loading screen (UI_DrawConnectScreen): the map's name is the maps table's name key
            # + _CAPS, its location that key + _LOC, and the mode "<mode name>_<location key>_CAPS",
            # the mode name being the first line of maps/mp/gametypes_zm/<mode>.txt (ZMUI_ZCLASSIC);
            # missing, it fell back to that file's caps name, "TRANZIT" (v91, v92).
            f"ZMUI_{self.key}_CAPS": title.upper(),
            f"ZMUI_{self.key}_LOC": place,
            f"ZMUI_ZCLASSIC_ZMUI_{self.key}_LOC_CAPS": "CLASSIC",
            f"ZMUI_ZSTANDARD_ZMUI_{self.key}_LOC_CAPS": "SURVIVAL",
            # The mode panel beside the map screen builds its keys from the mode, map and location
            # (seen unresolved in game: ZMUI_zclassic_zombie_coast_CAPS, ZMUI_CLASSIC_DESC_coast).
            f"ZMUI_ZCLASSIC_{self.key}_CAPS": place.upper(),
            f"ZMUI_CLASSIC_DESC_{self.location.upper()}": about,
            # The mode's name as the lobby card and scoreboard show it: stock maps name zclassic per
            # location and per map (ZMUI_CLASSIC_ROOFTOP / ZMUI_CLASSIC_ZM_HIGHRISE = "Die Rise");
            # without them it fell back to ZMUI_CLASSIC, "TranZit" (v88 lobby and scoreboard).
            # Named as the mode, not the map: the lobby card and the scoreboard put it beside the map's
            # own name ("CALL OF THE DEAD / CALL OF THE DEAD" in v92).
            f"ZMUI_CLASSIC_{self.location.upper()}": "Classic",
            f"ZMUI_CLASSIC_{self.location.upper()}_CAPS": "CLASSIC",
            f"ZMUI_CLASSIC_{self.key}": "Classic",
            f"ZMUI_CLASSIC_{self.key}_CAPS": "CLASSIC",
            f"ZMUI_ZCLASSIC_{self.key}": "Classic",
            f"ZMUI_ZCLASSIC_{self.location.upper()}": "Classic",
            f"ZMUI_ZCLASSIC_{self.location.upper()}_CAPS": "CLASSIC",
            f"ZMUI_ZSTANDARD_{self.key}_CAPS": "SURVIVAL",
            f"ZMUI_STANDARD_DESC_{self.location.upper()}": about,
        }


def globe_map(name: str) -> GlobeMap:
    longitude, latitude = PLACES.get(name, (0, 30))
    title = TITLES.get(name) or name.replace("zombie_", "").replace("zm_", "").replace("_", " ").title()
    return GlobeMap(name=name, title=title, location=location_name(name), longitude=longitude, latitude=latitude,
                    place=LOCATIONS.get(name, ""), description=DESCRIPTIONS.get(name, ""))


def _rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text.replace("\r\n", "\n"))))


def _text(rows: list[list[str]]) -> str:
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(rows)
    return buffer.getvalue()


def _count_row(rows: list[list[str]], key: str) -> int:
    return next(i for i, r in enumerate(rows) if r and r[0] == key)


def add_to_mapstable(text: str, maps: Iterable[GlobeMap]) -> str:
    """The maps table with a row per map it does not list yet, and `maxnum_map` counting them."""
    rows = _rows(text)
    width = len(rows[0])
    at = _count_row(rows, "maxnum_map")
    present = {r[0] for r in rows if r}
    count = int(rows[at][1])
    default = next((i for i, r in enumerate(rows) if r and r[0] == "default"), len(rows))
    new = []
    for m in maps:
        if m.name in present:
            continue
        present.add(m.name)
        row = [m.name, "cdc", "cia", f"ZMUI_{m.key}", m.signpost, str(count), f"ZMUI_DESC_MAP_{m.key}",
               "compass_overlay_map_nuked", "SMALL", "NO", "YES", "0", "ZMUI_CDC_SHORT", "ZMUI_CIA_SHORT",
               "faction_cdc", "faction_cia", str(m.longitude), str(m.latitude), "0", "top"]
        new.append(row + [""] * (width - len(row)))
        count += 1
    rows[at][1] = str(count)
    rows[default:default] = new
    return _text(rows)


def add_to_gametypestable(text: str, maps: Iterable[GlobeMap], modes: tuple[str, ...] = ("zclassic",)) -> str:
    """The gametypes table with each map's start location, and the modes it offers there."""
    rows = _rows(text)
    maps = list(maps)
    width = max(len(r) for r in rows)
    known = {(r[2], r[3]) for r in rows if len(r) > 3 and r[0] == "5"}
    locs = _count_row(rows, "maxnum_startloc")
    loc_count = int(rows[locs][1])
    last_loc = max(i for i, r in enumerate(rows) if r and r[0] == "5")
    new_locs = []
    for m in maps:
        if (m.name, m.location) in known:
            continue
        known.add((m.name, m.location))
        row = ["5", str(loc_count), m.name, m.location, f"ZMUI_{m.key}_STARTLOC_CAPS", f"ZMUI_{m.key}_STARTLOC_DESC",
               # Columns 8-9 centre the start location's piece on the map screen (1280 x 720 from
               # the middle): Nuketown's 0, 0 drew Coast's lighthouse mid-screen, off the real one (v91).
               m.blit, "1", *(str(v) for v in (m.blit_rect[:2] if m.blit_rect else (0, 0))), "180", "-50", "", "", "", "", f"ZMUI_{m.key}_STARTLOC", "100", "-90",
               *(str(v) for v in (m.blit_rect or ()))]
        new_locs.append(row + [""] * (width - len(row)))
        loc_count += 1
    rows[locs][1] = str(loc_count)
    rows[last_loc + 1:last_loc + 1] = new_locs

    offered = {(r[2], r[3], r[4]) for r in rows if len(r) > 4 and r[0] == "6"}
    pairs = _count_row(rows, "startloc_gamemode_map")
    pair_count = int(rows[pairs][1])
    last_pair = max(i for i, r in enumerate(rows) if r and r[0] == "6")
    new_pairs = []
    for m in maps:
        for n, mode in enumerate(modes):
            if (m.name, m.location, mode) in offered:
                continue
            offered.add((m.name, m.location, mode))
            row = ["6", str(pair_count), m.name, m.location, mode, "0", "right", "YES" if n == 0 else "NO"]
            new_pairs.append(row + [""] * (width - len(row)))
            pair_count += 1
    rows[pairs][1] = str(pair_count)
    rows[last_pair + 1:last_pair + 1] = new_pairs
    return _text(rows)


def ensure_stock_tables(unlinker: Path | None, runner: Any, game_root: Path | None, cache_root: Path) -> Path | None:
    """Black Ops II's own copies of the two tables (patch_zm.ff), dumped once into the cache."""
    folder = Path(cache_root) / "stock_tables" / STOCK_ZONE
    try:
        if json.loads((folder / _MARKER).read_text(encoding="utf-8")).get("version") == _VERSION:
            return folder
    except (OSError, ValueError):
        pass
    source = Path(game_root) / "zone" / "all" / f"{STOCK_ZONE}.ff" if game_root else None
    if unlinker is None or not Path(unlinker).is_file() or source is None or not source.is_file():
        return None
    staging = folder.with_name(f"{folder.name}.partial")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    runner.run([unlinker, "--include-assets", "stringtable", "-o", staging, source], timeout=900,
               label="stock_tables_patch_zm")
    if not all((staging / t).is_file() for t in TABLES):
        shutil.rmtree(staging, ignore_errors=True)
        return None
    (staging / _MARKER).write_text(json.dumps({"version": _VERSION}), encoding="utf-8")
    shutil.rmtree(folder, ignore_errors=True)
    staging.rename(folder)
    return folder


#: The material Black Ops II's zombies scoreboard draws behind the players on a classic map it does not
#: know (`faction_` + the map, else `faction_tranzit`); only zm_transit's fastfile carries it, so a
#: ported map showed a checkerboard there (v91).
SCOREBOARD_ICON = "faction_tranzit"


def add_scoreboard_icon(project: Path, zone_raw: Path, map_name: str) -> str | None:
    """
    The map's own scoreboard icon, carried in its fastfile as `faction_tranzit`: `<project>/globe/
    faction.iwi` if there is one, else the start location's piece from the map screen. Returns the
    image it used, or None when the project has neither (or no UI material to copy).
    """
    from codport.formats.iwi_image import read_iwi_image, write_iwi_image

    globe = Path(project) / "globe"
    location = location_name(map_name)
    sources = [globe / "faction.iwi", globe / f"menu_zm_map_{map_name}_blit_{location}.iwi"]
    source = next((p for p in sources if p.is_file()), None)
    template = Path(zone_raw) / "materials" / f"loadscreen_{map_name}.json"
    if source is None or not template.is_file():
        return None
    picture = read_iwi_image(source)
    if picture is None:
        return None
    write_iwi_image(picture, Path(zone_raw) / "images" / f"{SCOREBOARD_ICON}.iwi", max_size=256)
    data = json.loads(template.read_text(encoding="utf-8"))
    for texture in data.get("textures") or []:
        texture["image"] = SCOREBOARD_ICON
        texture.setdefault("samplerState", {})["mipMap"] = "linear"
    (Path(zone_raw) / "materials" / f"{SCOREBOARD_ICON}.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    return source.name
