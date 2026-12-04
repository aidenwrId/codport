"""
Black Ops' own weapons, carried into a Black Ops zombies port.

Until 2026-09-26 a port took every weapon a Black Ops map names from Black Ops II's stock zombies
maps by name: `ak74u_zm` became Black Ops II's AK-74u (its model, animations and sounds), and the
eight Call of the Dead has that Black Ops II lacks -- CZ75, Spectre, China Lake, crossbow, V-R11,
Scavenger, sickle, Matryoshka dolls -- were dropped. The box then offered Black Ops II's own guns.

The fork now dumps a Black Ops weapon as a Black Ops II weapon file (its `WeaponDumperT5`: every
member both games' `WeaponDef` share, by name; animations, hit locations and surfaces by enumerator
name; damage fall-off onto Black Ops II's six steps). This module:

* dumps the weapons, with the models, animations, materials, images and effects they name, from
  the map's own zone and Black Ops' `common_zombie` (79 weapons; the map's zone has its own, 27 on
  Coast), once into the cache;
* copies the ones the map's scripts include -- with their upgrades, alt and dual-wield weapons -- and
  everything they name into the map's dump before ingest, so the ordinary pipeline converts the
  models and materials;
* reads Black Ops' own `add_zombie_weapon` table (`_zombiemode_weapons.gsc`) for costs, hint strings
  and voice-over keys.

The weapon files and their animations are placed in the project's own `zone_raw`, which the fork's
Linker searches before any donor dump, so a Black Ops weapon wins over a Black Ops II one of the
same name -- and its animations must all be there too, or a Black Ops II animation of the same name
(`viewmodel_ak74u_idle`) would be taken from the donor.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from codport.bo2.weapon_fields import ANIM_FIELDS, FX_FIELDS, MATERIAL_FIELDS, MODEL_FIELDS, SOUND_FIELDS

#: What a weapon pulls in, as the Unlinker names the types.
DUMP_ASSETS = "weapon,xmodel,xanim,material,techniqueset,image,fx,rawfile"
DUMP_VERSION = 2
_MARKER = "codport_t5_weapons.json"

#: The shared zones Black Ops' zombies maps take their common arsenal from, first wins. The `_patch`
#: zone loads after the base one and replaces its files of the same name: zombie_coast v68 read
#: `common_zombie`'s own `_zombiemode_weap_tesla.gsc`, which starts only for an included Wunderwaffe,
#: where the game runs `common_zombie_patch`'s, which also starts for Call of the Dead's powerup
#: (`level.uses_tesla_powerup`). The crossbow, monkey, freeze gun and weapon table differ as well.
COMMON_ZONES: dict[str, tuple[str, ...]] = {"t5": ("common_zombie_patch", "common_zombie")}

#: Weapons whose behaviour script lives in `common_zombie` and is started by Black Ops' own
#: `_zombiemode::main()` (lines 85-89), which a port replaces with Black Ops II's `_zm`: the script
#: is carried with its weapon, and its `init()` called by the adapter. Each returns at once when its
#: weapon is not included.
COMMON_WEAPON_SCRIPTS: dict[str, str] = {
    "crossbow_explosive_zm": "_zombiemode_weap_crossbow",
    "tesla_gun_zm": "_zombiemode_weap_tesla",
    "thundergun_zm": "_zombiemode_weap_thundergun",
    "freezegun_zm": "_zombiemode_weap_freezegun",
    "zombie_cymbal_monkey": "_zombiemode_weap_cymbal_monkey",
}

#: What Black Ops' own `_zombiemode::init_anims()` set up for a carried weapon script, which Black
#: Ops II's `_zm` replaces and never sets. The Wunderwaffe picks each kill's death animation from
#: `level._zombie_tesla_death[ animname ]`; Black Ops II has no such table, so every arc kill read an
#: undefined array. The lines are Black Ops' own (common_zombie_patch `_zombiemode.gsc` 1166-1183),
#: prepended to the weapon script's `init()` before translation, which turns each animation into
#: the zombie animation state it already builds for the V-R11's identical list.
ZOMBIEMODE_SETUP: dict[str, str] = {
    "_zombiemode_weap_tesla": """
	// codport: Black Ops' _zombiemode::init_anims() for the Wunderwaffe (codport/convert/t5_weapons.py).
	if( !isDefined( level._zombie_tesla_death ) )
	{
		level._zombie_tesla_death = [];
	}
	level._zombie_tesla_death["zombie"] = [];
	level._zombie_tesla_death["zombie"][0] = %ai_zombie_tesla_death_a;
	level._zombie_tesla_death["zombie"][1] = %ai_zombie_tesla_death_b;
	level._zombie_tesla_death["zombie"][2] = %ai_zombie_tesla_death_c;
	level._zombie_tesla_death["zombie"][3] = %ai_zombie_tesla_death_d;
	level._zombie_tesla_death["zombie"][4] = %ai_zombie_tesla_death_e;
	if( !isDefined( level._zombie_tesla_crawl_death ) )
	{
		level._zombie_tesla_crawl_death = [];
	}
	level._zombie_tesla_crawl_death["zombie"] = [];
	level._zombie_tesla_crawl_death["zombie"][0] = %ai_zombie_tesla_crawl_death_a;
	level._zombie_tesla_crawl_death["zombie"][1] = %ai_zombie_tesla_crawl_death_b;
""",
}


def with_zombiemode_setup(name: str, source: str) -> str:
    """
    `source` with ZOMBIEMODE_SETUP's lines opening its `init()`, when `name` is such a server
    script. The client half shares the name (`clientscripts/_zombiemode_weap_tesla.csc`) and has no
    animtree: v70 gave it the lines and it failed to compile.
    """
    path = Path(str(name).replace("\\", "/"))
    if path.suffix.lower() != ".gsc" or "clientscripts" in (p.lower() for p in path.parts):
        return source
    setup = ZOMBIEMODE_SETUP.get(path.stem.lower())
    if setup is None or "_zombiemode::init_anims()" in source:
        return source
    head = re.search(r"^init\s*\(\s*\)\s*\{", source, re.M)
    if head is None:
        return source
    return source[:head.end()] + setup + source[head.end():]


#: Effects Black Ops II's own scripts play for a carried weapon, by a path no zone a usermap loads
#: has. `_zm::init_fx` loads `level._effect["tesla_head_light"]` from Black Ops' own path (t6
#: decompiled, line 1193) for the Wunderwaffe's head kills; zombie_coast's dump has it.
STOCK_SCRIPT_EFFECTS: dict[str, tuple[str, ...]] = {
    "tesla_gun_zm": ("maps/zombie/fx_zombie_tesla_neck_spurt",),
}

#: Weapon-file fields that name another weapon the first one needs, spelt as the weapon file does
#: (OpenAssetTools' T6 WeaponFields.h). `dualWieldWeapon` matched nothing -- the file says
#: `DualWieldWeapon` -- so no akimbo gun carried its left hand (zombie_coast v73: CZ75 DW, Mustang &
#: Sally, the upgraded HS10 and PM63 drew one gun on two-handed arms).
WEAPON_FIELDS: tuple[str, ...] = ("altWeapon", "DualWieldWeapon", "grenadeWeapon")

_INCLUDE = re.compile(r'include_weapon\s*\(\s*"(\w+)"')
_REGISTER = re.compile(
    r'add_zombie_weapon\s*\(\s*"(\w+)"\s*,\s*(?:"(\w+)"|undefined)\s*,\s*&"(\w+)"\s*,\s*(\d+)\s*,\s*"([^"]*)"\s*,'
    r'\s*"([^"]*)"\s*,\s*(\w+)\s*\)')


def read_weapon_file(path: Path) -> dict[str, str]:
    """A weapon file's fields (`WEAPONFILE\\key\\value\\...`)."""
    parts = Path(path).read_text(encoding="latin-1").split("\\")
    return dict(zip(parts[1::2], parts[2::2]))


def one_zoom_fov(fields: dict[str, str]) -> bool:
    """
    A sight without a scope overlay zooms one way: all three `adsZoomFov` levels set to the first.

    Black Ops' AUG ACOG carries 50/50/40, and Black Ops II read the uneven levels as a variable zoom
    (master list: "BO1 Aug scope is not working as expected (weird fov)"). Black Ops II's own fixed sights
    carry one value three times (type95_zm 50/50/50); only scoped snipers, with an overlay, zoom in steps.
    Returns whether anything changed.
    """
    first = fields.get("adsZoomFov1", "")
    if not first or fields.get("adsOverlayReticle", "none") not in ("", "none"):
        return False
    changed = False
    for key in ("adsZoomFov2", "adsZoomFov3"):
        if key in fields and fields[key] != first:
            fields[key] = first
            changed = True
    return changed


def write_weapon_file(path: Path, fields: dict[str, str]) -> None:
    Path(path).write_text("WEAPONFILE\\" + "\\".join(f"{k}\\{v}" for k, v in fields.items()), encoding="latin-1")


def weapon_references(fields: dict[str, str]) -> dict[str, set[str]]:
    """Assets a weapon file names: models, animations, materials, effects, sounds, weapons."""
    def named(keys: Iterable[str]) -> set[str]:
        return {fields[k].strip() for k in keys if fields.get(k, "").strip()}

    return {
        "model": named(MODEL_FIELDS),
        "anim": named(ANIM_FIELDS),
        "material": named(MATERIAL_FIELDS),
        "fx": {f.replace("\\", "/") for f in named(FX_FIELDS)},
        "sound": named(SOUND_FIELDS),
        "weapon": named(WEAPON_FIELDS),
    }


def included_weapons(extracted: Path) -> list[str]:
    """Every weapon the map's scripts include, in order."""
    names: dict[str, None] = {}
    for script in sorted(Path(extracted).rglob("*.gsc")):
        try:
            text = script.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # Line comments first: one can hold a `/*` that would otherwise open a block to a later `*/`.
        text = re.sub(r"/\*.*?\*/", "", re.sub(r"//[^\n]*", "", text), flags=re.S)
        for name in _INCLUDE.findall(text):
            names.setdefault(name, None)
    return list(names)


@dataclass(frozen=True)
class Registration:
    """One Black Ops `add_zombie_weapon` row."""

    name: str
    upgrade: str | None
    hint: str
    cost: int
    vox: str
    vox_response: str
    ammo_cost: int | None


def registrations(scripts: Iterable[Path]) -> dict[str, Registration]:
    """Black Ops' own `add_zombie_weapon` rows (`_zombiemode_weapons.gsc` and the map's)."""
    rows: dict[str, Registration] = {}
    for script in scripts:
        try:
            text = Path(script).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = re.sub(r"/\*.*?\*/", "", re.sub(r"//[^\n]*", "", text), flags=re.S)
        for name, upgrade, hint, cost, vox, response, ammo in _REGISTER.findall(text):
            rows[name] = Registration(name, upgrade or None, hint, int(cost), vox, response,
                                      int(ammo) if ammo.isdigit() else None)
    return rows


def ensure_dump(unlinker: Path | None, runner: Any, source: Path | None, cache_root: Path, game: str,
                zone: str, search_paths: Iterable[Path] = ()) -> Path | None:
    """
    One zone's weapons and what they pull in, dumped once into the cache. `search_paths` are the
    game's zone folders and `main/`: Black Ops streams most image data from its `.iwd` archives,
    and without them the Unlinker writes no image at all.
    """
    folder = Path(cache_root) / "t5_weapons" / game / zone
    try:
        if json.loads((folder / _MARKER).read_text(encoding="utf-8")).get("version") == DUMP_VERSION:
            return folder
    except (OSError, ValueError):
        pass
    if unlinker is None or not Path(unlinker).is_file() or source is None or not Path(source).is_file():
        return None
    staging = folder.with_name(f"{folder.name}.partial")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    argv: list[Any] = [unlinker, "--model-format", "GLB", "--image-format", "DDS", "--include-assets", DUMP_ASSETS,
                       "-o", staging]
    folders = [str(p) for p in search_paths if Path(p).is_dir()]
    if folders:
        argv += ["--search-path", ";".join(folders)]
    runner.run([*argv, source], timeout=1800, label=f"t5_weapons_{zone}")
    (staging / _MARKER).write_text(json.dumps({"version": DUMP_VERSION, "zone": zone}), encoding="utf-8")
    if folder.exists():
        shutil.rmtree(folder)
    staging.rename(folder)
    return folder


@dataclass
class MergedWeapons:
    weapons: dict[str, str] = field(default_factory=dict)
    """weapon -> the dump it came from."""
    missing: list[str] = field(default_factory=list)
    """Weapons the scripts include that no dump has."""
    copied: dict[str, int] = field(default_factory=dict)
    anims: set[str] = field(default_factory=set)
    sounds: set[str] = field(default_factory=set)
    fx: set[str] = field(default_factory=set)
    unfound: dict[str, list[str]] = field(default_factory=dict)
    """Assets a weapon names that no dump has, by kind."""

    def to_dict(self) -> dict[str, Any]:
        return {"weapons": self.weapons, "missing": self.missing, "copied": self.copied,
                "anims": len(self.anims), "sounds": len(self.sounds), "fx": len(self.fx),
                "unfound": {k: v[:20] for k, v in self.unfound.items()}}


def merge_weapon_scripts(extracted: Path, weapons: Iterable[str], dumps: list[Path]) -> list[str]:
    """
    Copy the common behaviour script of each carried weapon (COMMON_WEAPON_SCRIPTS), server and
    client halves, into the map's dump. Returns the scripts whose `init()` the port must call.
    """
    extracted = Path(extracted)
    started: list[str] = []
    for weapon in weapons:
        script = COMMON_WEAPON_SCRIPTS.get(weapon)
        if script is None or script in started:
            continue
        found = False
        for folder, suffix in (("maps", ".gsc"), ("clientscripts", ".csc")):
            rel = Path(folder) / f"{script}{suffix}"
            source = first_found(dumps, rel)
            if source is not None:
                _refresh_merged(extracted / rel, source, [Path(d) / rel for d in dumps])
                _copy(source, extracted / rel)
                found = found or suffix == ".gsc"
        if found:
            started.append(script)
    return started


def first_found(dumps: Iterable[Path], rel: str | Path) -> Path | None:
    """The copy of `rel` the game runs: the first dump, in priority order, that has it."""
    return next((Path(d) / rel for d in dumps if (Path(d) / rel).is_file()), None)


_GIVEN = re.compile(r'\b(?:precacheitem|giveweapon)\s*\(\s*"(\w+)"', re.I)


def weapons_given_by_map_scripts(extracted: Path, dumps: list[Path]) -> list[str]:
    """
    Weapons the map's own scripts precache or give by name that a dump has. Call of the Dead never
    includes the Wunderwaffe or the Death Machine -- George's powerups give them -- but precaches
    both (`PreCacheItem( "tesla_gun_zm" )`), and Black Ops II's powerup script gives the same names.
    """
    names: dict[str, None] = {}
    for script in sorted(Path(extracted).glob("maps/*.gsc")):
        try:
            text = script.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = re.sub(r"/\*.*?\*/", "", re.sub(r"//[^\n]*", "", text), flags=re.S)
        for name in _GIVEN.findall(text):
            if any((d / "weapons" / name).is_file() for d in dumps):
                names.setdefault(name, None)
    return list(names)


def weapons_named_by_weapon_scripts(extracted: Path, dumps: list[Path]) -> list[str]:
    """
    Weapons the carried weapon scripts (`_zombiemode_weap_*`) name that a dump has: the sickle's
    `sickle_knife_zm` and `zombie_sickle_flourish` are given by its script, never included.
    """
    names: dict[str, None] = {}
    for script in sorted(Path(extracted).glob("maps/_zombiemode_weap_*.gsc")):
        try:
            text = script.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for literal in re.findall(r'"(\w+)"', text):
            if any((d / "weapons" / literal).is_file() for d in dumps):
                names.setdefault(literal, None)
    return list(names)


def _refresh_merged(dst: Path, source: Path, copies: list[Path]) -> None:
    """
    Drop `dst` when an earlier merge copied it from a dump that no longer wins (v68 carried
    `common_zombie`'s crossbow script before `common_zombie_patch` was read). A copy that matches
    no dump is the map's own and stays.
    """
    try:
        have = dst.read_bytes()
        if have == source.read_bytes():
            return
        if any(c.is_file() and c.read_bytes() == have for c in copies):
            dst.unlink()
    except OSError:
        return


def _copy(src: Path, dst: Path) -> bool:
    if dst.exists() or not src.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def _material_files(root: Path, name: str) -> list[Path]:
    rel = Path("materials") / (name.replace("\\", "/") + ".json")
    path = root / rel
    if not path.is_file():
        return []
    files = [rel]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return files
    if data.get("techniqueSet"):
        files.append(Path("techniquesets") / f"{data['techniqueSet']}.json")
    for texture in data.get("textures") or []:
        image = texture.get("image")
        if image:
            files.append(Path("images") / f"{image}.dds")
    return files


def _model_files(root: Path, name: str) -> tuple[list[Path], list[str]]:
    """A model's files and the materials its meshes name."""
    rel = Path("xmodel") / f"{name}.json"
    if not (root / rel).is_file():
        return [], []
    files = [rel, *(glb.relative_to(root) for glb in (root / "model_export").glob(f"{name}_lod*.glb"))]
    materials: list[str] = []
    try:
        data = json.loads((root / rel).read_text(encoding="utf-8"))
        for lod in data.get("lods") or []:
            glb = root / str(lod.get("file", ""))
            if glb.is_file():
                materials.extend(_glb_materials(glb))
    except (OSError, ValueError):
        pass
    return files, materials


def _glb_materials(path: Path) -> list[str]:
    import struct

    blob = path.read_bytes()
    length = struct.unpack_from("<I", blob, 12)[0]
    data = json.loads(blob[20:20 + length])
    return [m.get("name", "") for m in data.get("materials") or [] if m.get("name")]


def merge_weapons(extracted: Path, wanted: Iterable[str], dumps: list[Path],
                  registration: dict[str, Registration] | None = None) -> MergedWeapons:
    """
    Copy the weapons in `wanted` -- with their upgrades, the weapons they name, and every model,
    animation, material, image and effect they name -- from `dumps` (in priority order) into the
    map's dump, taking nothing the map's dump already has.
    """
    extracted = Path(extracted)
    report = MergedWeapons()
    todo = list(dict.fromkeys(wanted))
    for name in list(todo):
        row = (registration or {}).get(name)
        if row is not None and row.upgrade:
            todo.append(row.upgrade)
    seen: set[str] = set()
    counts = {"weapon": 0, "model": 0, "material": 0, "image": 0, "anim": 0, "fx": 0}

    def copy_files(root: Path, files: Iterable[Path], kind: str) -> None:
        for rel in files:
            if _copy(root / rel, extracted / rel):
                counts["image" if rel.parts[0] == "images" else kind] += 1

    while todo:
        name = todo.pop(0)
        if name in seen:
            continue
        seen.add(name)
        root = next((d for d in dumps if (d / "weapons" / name).is_file()), None)
        if root is None:
            if not (extracted / "weapons" / name).is_file():
                report.missing.append(name)
            continue
        if _copy(root / "weapons" / name, extracted / "weapons" / name):
            counts["weapon"] += 1
        report.weapons[name] = root.name
        refs = weapon_references(read_weapon_file(extracted / "weapons" / name))
        todo.extend(w for w in refs["weapon"] if w not in seen)
        report.sounds |= refs["sound"]
        report.anims |= refs["anim"]
        report.fx |= refs["fx"]

        materials: set[str] = set(refs["material"])
        for model in refs["model"]:
            source = next((d for d in dumps if (d / "xmodel" / f"{model}.json").is_file()), None)
            if source is None:
                if not (extracted / "xmodel" / f"{model}.json").is_file():
                    report.unfound.setdefault("model", []).append(model)
                continue
            files, mesh_materials = _model_files(source, model)
            copy_files(source, files, "model")
            materials.update(mesh_materials)
        for material in materials:
            source = next((d for d in dumps if _material_files(d, material)), None)
            if source is None:
                if not (extracted / "materials" / f"{material}.json").is_file():
                    report.unfound.setdefault("material", []).append(material)
                continue
            copy_files(source, _material_files(source, material), "material")
        for anim in refs["anim"]:
            rel = Path("xanim") / f"{anim}.cpxa"
            source = next((d for d in dumps if (d / rel).is_file()), None)
            if source is None:
                if not (extracted / rel).is_file():
                    report.unfound.setdefault("anim", []).append(anim)
                continue
            copy_files(source, [rel], "anim")
        for effect in refs["fx"]:
            folder = Path("fxpkg") / effect.replace("/", "@")
            source = next((d for d in dumps if (d / folder / "effect.json").is_file()), None)
            if source is None:
                continue  # left to the shared-effects merge, which searches every shared zone
            for item in (source / folder).iterdir():
                copy_files(source, [item.relative_to(source)], "fx")

    report.copied = counts
    report.missing.sort()
    return report


def animation_strings(data: bytes) -> set[str]:
    """
    The names an animation file carries -- bone names and notetracks -- read as XAnimDumperT5 writes them: a
    uint32 length, then that many bytes.

    A pattern over the raw bytes ran each name into its neighbour (`wpn_ray_reload_opena`,
    `wpn_ray_reload_battery_out_`), so no Ray Gun reload notetrack named a real alias and Black Ops' Ray Gun reloaded
    in silence (zombie_coast v175 testers).
    """
    import struct

    found: set[str] = set()
    for i in range(0, max(0, len(data) - 4)):
        length = struct.unpack_from("<I", data, i)[0]
        if not 4 <= length <= 63 or i + 4 + length > len(data):
            continue
        raw = data[i + 4:i + 4 + length]
        if raw[:1].isalpha() and all(c in (35, 95) or 48 <= c <= 57 or 97 <= c <= 122 for c in raw):
            text = raw.decode("ascii")
            # A sound notetrack is `sndnt#<alias>`: the alias is what the sound stage looks for.
            found.add(text.split("#", 1)[1] if "#" in text else text)
    return found


def sound_notetracks(data: bytes) -> set[str]:
    """Only the sounds an animation plays by notetrack (`sndnt#<alias>`)."""
    import struct

    found: set[str] = set()
    for i in range(0, max(0, len(data) - 4)):
        length = struct.unpack_from("<I", data, i)[0]
        if not 7 <= length <= 69 or i + 4 + length > len(data):
            continue
        raw = data[i + 4:i + 4 + length]
        if raw.startswith(b"sndnt#") and all(c == 95 or 48 <= c <= 57 or 97 <= c <= 122 for c in raw[6:]):
            found.add(raw[6:].decode("ascii"))
    return found
