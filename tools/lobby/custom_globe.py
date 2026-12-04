"""
The lobby mod's second globe: every custom zombies map in usermaps, on its own globe.

Scroll right past the last map on Black Ops II's globe and it rolls out while the custom globe rolls in
(custom_globe.lua, merged into the mod's ui/t6/mainlobby.lua between markers). This script keeps it current:

- scans storage/t6/usermaps for zombies maps (a folder holding `<folder>.ff`, named zombie* or zm_*);
- gives every one a row in the mod's zm/mapstable.csv (an existing row -- the user's own art and placement --
  is never changed; a new map gets the stock signpost and a spot spread round the globe);
- links the custom globe's material (`ui_globe_zm_codport`, Black Ops II's globe material on the custom
  picture `codport_globe_custom`) into the mod's mod.ff, relinked from its own dump with nothing else changed;
- writes the custom map list into the Lua.

The mod is the user's (codport_maps): it is backed up first, merged onto, never regenerated. The game must be
closed. Run by hand, or after each map install (build_install.sh):

    python tools/lobby/custom_globe.py                    # rescan and update
    python tools/lobby/custom_globe.py --picture globe.png  # also set the custom globe's picture
    python tools/lobby/custom_globe.py --dry-run          # show what would change
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1].parent
sys.path.insert(0, str(ROOT))

STORAGE = Path(os.environ.get("LOCALAPPDATA", "")) / "Plutonium" / "storage" / "t6"
MOD = STORAGE / "mods" / "codport_maps"
USERMAPS = STORAGE / "usermaps"
GLOBE_IMAGE = "codport_globe_custom"
GLOBE_MATERIAL = "ui_globe_zm_codport"
STOCK_GLOBE_MATERIAL = "ui_globe_zm"
PICTURE_STORE = Path(os.environ.get("USERPROFILE", "")) / "Documents" / "codport" / "lobby" / "custom_globe.png"
BACKUPS = Path(os.environ.get("USERPROFILE", "")) / "Documents" / "codport" / "lobby" / "backups"
#: The Unlinker aborts when its output path is deep (output_audit), so the work happens near the drive root.
WORK = Path("C:/cp_globe")
BEGIN = "-- codport_custom_globe BEGIN (tools/lobby/custom_globe.py writes this block; edits here are replaced)"
END = "-- codport_custom_globe END"
DEFAULT_ICON = "menu_zm_map_signpost"
#: Latitude of a new map's signpost, and how far apart new maps sit round the custom globe.
DEFAULT_LATITUDE = 30


def zone_dir() -> Path:
    from codport.core.toolchain import Toolchain, settings_path

    t6 = Toolchain.load(settings_path()).games.get("t6")
    if t6 is None:
        raise SystemExit("Black Ops II's install is not set in the codport toolchain")
    return Path(t6.root) / "zone" / "all"


def oat(name: str) -> Path:
    for folder in (ROOT / "tools" / "oat-world", ROOT / "dist" / "codport" / "_internal" / "tools" / "oat-world"):
        if (folder / f"{name}.exe").is_file():
            return folder / f"{name}.exe"
    raise SystemExit(f"no OpenAssetTools {name}.exe")


def game_running() -> bool:
    return "plutonium-bootstrapper" in subprocess.run(["tasklist"], capture_output=True, text=True).stdout.lower()


SETTINGS = PICTURE_STORE.with_name("custom_globe.json")


def load_only() -> list[str] | None:
    """The maps the custom globe is limited to (`--only`, remembered for later rescans), or None for all."""
    try:
        only = json.loads(SETTINGS.read_text(encoding="utf-8")).get("only")
    except (OSError, ValueError):
        return None
    return [str(m) for m in only] if only else None


#: Where each custom map's signpost lands on the custom globe: (longitude, latitude) columns of the map table.
#: The globe shader brings texture longitude -col16, latitude col17 to the front, where the signpost is drawn
#: (gameglobezombie / selectmapzombie, verified against Tranzit and Origins on the stock globe): col16 = -(u*360-180),
#: col17 = (v-0.5)*180. 3.45, 0.30 is the island at pixel (870, 445) of the far-out overview picture (1774x887).
POSITIONS = {"zombie_coast": ("3.45", "0.30")}


def apply_positions(rows: list[list[str]], maps: list[str]) -> None:
    try:
        saved = json.loads(SETTINGS.read_text(encoding="utf-8")).get("positions") or {}
    except (OSError, ValueError):
        saved = {}
    positions = {**POSITIONS, **{k: tuple(str(x) for x in v) for k, v in saved.items()}}
    for r in rows:
        if r and r[0] in maps and r[0] in positions and len(r) > 18:
            r[16], r[17] = positions[r[0]]
            r[18] = "0"


def custom_maps() -> list[str]:
    """The zombies maps in usermaps (a folder with its own fastfile, named zombie* or zm_*), limited by `--only`."""
    only = load_only()
    return [m for m in _usermaps_zombies() if only is None or m in only]


def _usermaps_zombies() -> list[str]:
    out = []
    if not USERMAPS.is_dir():
        return out
    for folder in sorted(USERMAPS.iterdir()):
        name = folder.name
        if not folder.is_dir() or not (folder / f"{name}.ff").is_file():
            continue
        if name.lower().startswith(("zombie", "zm_")):
            out.append(name)
    return out


def read_table(text: str) -> list[list[str]]:
    return [row for row in csv.reader(io.StringIO(text))]


def write_table(rows: list[list[str]]) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue()


def plan_rows(rows: list[list[str]], maps: list[str]) -> tuple[list[list[str]], list[str]]:
    """The map table with a row for every custom map (existing rows untouched); the maps added."""
    width = len(rows[0])
    names = {r[0] for r in rows if r}
    default_index = next((i for i, r in enumerate(rows) if r and r[0] == "default"), len(rows))
    template = next((r for r in rows if r and r[0] == "zombie_coast"), None) or \
        next(r for r in rows if r and r[0].startswith("zm_"))
    used = [float(r[16]) for r in rows if r and r[0] in maps and len(r) > 16 and r[16].lstrip("-").replace(".", "").isdigit()]
    added = []
    new_rows = []
    next_index = 1 + max((int(r[5]) for r in rows if len(r) > 5 and r[5].isdigit()), default=0)
    missing = [m for m in maps if m not in names]
    for n, name in enumerate(missing):
        row = list(template) + [""] * (width - len(template))
        longitude = -180 + (n + 0.5) * 360 / max(1, len(missing))
        while any(abs(longitude - u) < 12 for u in used):
            longitude += 13
        used.append(longitude)
        key = re.sub(r"[^A-Z0-9]", "_", name.upper())
        row[0] = name
        row[3] = f"ZMUI_{key}"
        row[4] = DEFAULT_ICON
        row[5] = str(next_index)
        row[6] = f"ZMUI_DESC_MAP_{key}"
        row[16] = f"{((longitude + 180) % 360) - 180:.0f}"
        row[17] = str(DEFAULT_LATITUDE)
        row[18] = "0"
        new_rows.append(row[:width])
        next_index += 1
        added.append(name)
    out = rows[:default_index] + new_rows + rows[default_index:]
    for r in out:
        if r and r[0] == "maxnum_map":
            r[1] = str(sum(1 for x in out if x and x[0] not in ("a0", "maxnum_map", "default")))
    return out, added


#: Names for the Black Ops maps players will recognise; anything else is titled from its folder name.
KNOWN_NAMES = {
    "zm_asylum": "Verruckt", "zm_cosmodrome": "Ascension", "zombie_cosmodrome": "Ascension",
    "zm_factory": "Der Riese", "zm_moon": "Moon", "zm_pentagon": "Five", "zombie_pentagon": "Five",
    "zm_prototype": "Nacht der Untoten", "zombie_cod5_prototype": "Nacht der Untoten",
    "zm_sumpf": "Shi No Numa", "zm_temple": "Shangri-La", "zm_theater": "Kino der Toten",
    "zombie_coast": "Call of the Dead", "zombietron": "Zombietron",
}


def map_key(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "_", name.upper())


def map_title(name: str) -> str:
    if name in KNOWN_NAMES:
        return KNOWN_NAMES[name]
    short = re.sub(r"^(zm_|zombie_|zombie)", "", name)
    return short.replace("_", " ").title() or name


def map_location(name: str) -> str:
    """The start location a map registers under, by the porter's own rule (zombie_coast -> coast)."""
    from codport.gsc.zombies_adapter import location_name

    return location_name(name)


def plan_gametypes(rows: list[list[str]], maps: list[str]) -> tuple[list[list[str]], dict[str, str]]:
    """Start-location rows (5) and their game-mode rows (6) for maps without them; map -> its location."""
    width = len(rows[0])
    starts = [r for r in rows if r and r[0] == "5"]
    modes = [r for r in rows if r and r[0] == "6"]
    location = {r[2]: r[3] for r in starts}
    new_starts, new_modes = [], []
    for name in maps:
        if name not in location:
            loc = map_location(name)
            key = map_key(name)
            row = ["5", "", name, loc, f"ZMUI_{key}_STARTLOC_CAPS", f"ZMUI_{key}_STARTLOC_DESC",
                   DEFAULT_ICON, "1", "0", "0", "180", "-50", "", "", "", "", f"ZMUI_{key}_STARTLOC", "100", "-90"]
            new_starts.append((row + [""] * width)[:width])
            location[name] = loc
        if not any(r[2] == name for r in modes):
            new_modes.append((["6", "", name, location[name], "zclassic", "0", "right", "YES"] + [""] * width)[:width])
    out: list[list[str]] = []
    last5 = max((i for i, r in enumerate(rows) if r and r[0] == "5"), default=None)
    last6 = max((i for i, r in enumerate(rows) if r and r[0] == "6"), default=None)
    for i, r in enumerate(rows):
        out.append(r)
        if i == last5:
            out.extend(new_starts)
        if i == last6:
            out.extend(new_modes)
    n5 = n6 = 0
    for r in out:
        if r and r[0] == "5":
            r[1] = str(n5)
            n5 += 1
        elif r and r[0] == "6":
            r[1] = str(n6)
            n6 += 1
    for r in out:
        if r and r[0] == "maxnum_startloc":
            r[1] = str(n5)
        elif r and r[0] == "startloc_gamemode_map":
            r[1] = str(n6)
    return out, location


def plan_strings(text: str, maps: list[str]) -> tuple[str, list[str]]:
    """The mod's English strings with names for new maps (existing references untouched)."""
    have = set(re.findall(r"^REFERENCE\s+(\S+)", text, re.M))
    added = []
    lines = []
    for name in maps:
        key, title = map_key(name), map_title(name)
        for ref, value in ((f"ZMUI_{key}", title), (f"ZMUI_{key}_CAPS", title.upper()),
                           (f"ZMUI_DESC_MAP_{key}", f"{title}. A custom map from your usermaps folder."),
                           (f"ZMUI_{key}_STARTLOC", title), (f"ZMUI_{key}_STARTLOC_CAPS", title.upper()),
                           (f"ZMUI_{key}_STARTLOC_DESC", f"Survive {title}.")):
            if ref not in have:
                lines.append(f'\nREFERENCE           {ref}\nLANG_ENGLISH        "{value}"\n')
                have.add(ref)
                added.append(ref)
    end = text.rfind("ENDMARKER")
    body = "".join(lines)
    text = text[:end] + body.lstrip("\n") + "\n" + text[end:] if end >= 0 else text.rstrip("\n") + "\n" + body
    return text, added


def lua_block(maps: list[str]) -> str:
    code = (Path(__file__).with_name("custom_globe.lua")).read_text(encoding="utf-8")
    listing = "\n".join(f'\tCoD.codport_customMaps["{m}"] = true' for m in maps)
    return (f"{BEGIN}\npcall( function()\n\tif CoD == nil then\n\t\treturn\n\tend\n\tCoD.codport_customMaps = {{}}\n"
            f"{listing}\nend )\n{code.rstrip()}\n{END}\n")


def merge_lua(text: str, block: str) -> str:
    if BEGIN in text and END in text:
        start = text.index(BEGIN)
        end = text.index(END) + len(END)
        rest = text[end:].lstrip("\n")
        return text[:start] + block + (("\n" + rest) if rest else "")
    return text.rstrip("\n") + "\n\n" + block


def backup() -> Path:
    BACKUPS.mkdir(parents=True, exist_ok=True)
    target = BACKUPS / f"codport_maps-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for path in MOD.rglob("*"):
            if path.is_file() and not path.name.endswith(".log") and "bak" not in path.name:
                z.write(path, path.relative_to(MOD))
    return target


def stage_picture(picture: Path | None) -> Path:
    from PIL import Image

    if picture is not None:
        PICTURE_STORE.parent.mkdir(parents=True, exist_ok=True)
        Image.open(picture).convert("RGBA").resize((2048, 1024), Image.LANCZOS).save(PICTURE_STORE)
    if not PICTURE_STORE.is_file():
        raise SystemExit(f"no custom globe picture yet: run once with --picture <image> (kept at {PICTURE_STORE})")
    return PICTURE_STORE


def relink(maps: list[str], picture: Path, dry_run: bool) -> dict:
    from codport.formats.iwi_image import write_iwi_image
    from PIL import Image

    zones = zone_dir()
    if WORK.exists():
        shutil.rmtree(WORK)
    (WORK / "base" / "zone_source").mkdir(parents=True)
    raw = WORK / "base" / "zone_raw" / "mod"
    subprocess.run([str(oat("Unlinker")), "--image-format", "IWI", "-o", str(WORK / "dump"), str(MOD / "mod.ff")],
                   capture_output=True)
    dump = WORK / "dump"
    if not (dump / "zone_source" / "mod.zone").is_file():
        raise SystemExit("could not unpack the lobby mod's mod.ff; nothing changed")
    shutil.copytree(dump, raw, ignore=shutil.ignore_patterns("zone_source"))
    zone_lines = (dump / "zone_source" / "mod.zone").read_text(encoding="utf-8").splitlines()

    table_path = raw / "zm" / "mapstable.csv"
    rows, added = plan_rows(read_table(table_path.read_text(encoding="utf-8")), maps)
    apply_positions(rows, maps)
    table_path.write_text(write_table(rows), encoding="utf-8")
    types_path = raw / "zm" / "gametypestable.csv"
    types, _locations = plan_gametypes(read_table(types_path.read_text(encoding="utf-8")), maps)
    types_path.write_text(write_table(types), encoding="utf-8")
    strings_path = raw / "english" / "localizedstrings" / "mod.str"
    strings, _new_strings = plan_strings(strings_path.read_text(encoding="utf-8"), maps)
    strings_path.write_text(strings, encoding="utf-8")

    # The custom globe: Black Ops II's globe material on the custom picture.
    subprocess.run([str(oat("Unlinker")), "--include-assets", "material", "-o", str(WORK / "ui_zm"),
                    str(zones / "ui_zm.ff")], capture_output=True)
    stock = json.loads((WORK / "ui_zm" / "materials" / f"{STOCK_GLOBE_MATERIAL}.json").read_text(encoding="utf-8"))
    for texture in stock.get("textures") or []:
        texture["image"] = GLOBE_IMAGE
    (raw / "materials").mkdir(exist_ok=True)
    (raw / "materials" / f"{GLOBE_MATERIAL}.json").write_text(json.dumps(stock, indent=4), encoding="utf-8")
    images = raw / "images"
    images.mkdir(exist_ok=True)
    for iwi in (MOD / "images").glob("*.iwi"):
        shutil.copyfile(iwi, images / iwi.name)
    write_iwi_image(Image.open(picture), images / f"{GLOBE_IMAGE}.iwi")
    for line in (f"image,{GLOBE_IMAGE}", f"material,{GLOBE_MATERIAL}"):
        if line not in zone_lines:
            zone_lines.append(line)
    (WORK / "base" / "zone_source" / "mod.zone").write_text("\n".join(zone_lines) + "\n", encoding="utf-8")

    proc = subprocess.run([str(oat("Linker")), "-l", str(zones / "patch_mp.ff"), "-l", str(zones / "ui_zm.ff"),
                           "--base-folder", str(WORK / "base"), "mod"], capture_output=True, text=True)
    built = WORK / "base" / "zone_out" / "mod" / "mod.ff"
    if not built.is_file():
        raise SystemExit("relinking the lobby mod failed; nothing changed:\n" + (proc.stdout + proc.stderr)[-1500:])
    return {"ff": built, "image": images / f"{GLOBE_IMAGE}.iwi", "added": added, "table": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--picture", type=Path, help="the custom globe's picture (an equirectangular world map)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only", nargs="*", metavar="MAP",
                        help="limit the custom globe to these maps (remembered); --only with no names lists every map")
    args = parser.parse_args()
    if args.only is not None:
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps({"only": args.only}, indent=2), encoding="utf-8")
    if not (MOD / "mod.ff").is_file():
        print(f"no lobby mod at {MOD}; nothing to do")
        return 0
    if game_running() and not args.dry_run:
        print("Black Ops II is running: close it, then run this again")
        return 1
    maps = custom_maps()
    picture = stage_picture(args.picture)
    result = relink(maps, picture, args.dry_run)
    lua_path = MOD / "ui" / "t6" / "mainlobby.lua"
    merged = merge_lua(lua_path.read_text(encoding="utf-8"), lua_block(maps))
    print(f"custom maps ({len(maps)}): {', '.join(maps) or 'none'}")
    print(f"map table rows added: {', '.join(result['added']) or 'none'}")
    if args.dry_run:
        print("dry run: the lobby mod was not changed")
        return 0
    saved = backup()
    shutil.copyfile(result["ff"], MOD / "mod.ff")
    (MOD / "images").mkdir(exist_ok=True)
    shutil.copyfile(result["image"], MOD / "images" / result["image"].name)
    lua_path.write_text(merged, encoding="utf-8")
    print(f"updated {MOD} (backup: {saved})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
