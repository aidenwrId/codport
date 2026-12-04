"""
A second arsenal -- Black Ops II's own guns -- beside a Black Ops map's own, chosen when a game starts.

The user's ask (zombie_coast, 2026-09-27): at the start of a game the host picks Black Ops or Black Ops
II weapons (the Ray Gun Mark II only with Black Ops II's), and Double Tap 1.0 or 2.0. Black Ops II's
set is stock zm_nuked's, as its own `custom_add_weapons()` registers it (`STOCK_REGISTRATIONS`), with
Nuketown's patch zone over it (the game loads `zm_nuked_patch.ff` over `zm_nuked.ff`; it holds the
Mark II and newer definitions of eleven other guns). The map's wonder weapons stay in both.

**Both arsenals are built into one fastfile.** A fastfile holds one asset per name, and thirteen
Black Ops II guns share a name with a Black Ops one (`ak74u_zm`, `m14_zm`, `python_zm`, ...). The
Black Ops II copies of those are renamed -- `<gun>_t6_zm`, `<gun>_t6_upgraded_zm` -- and every weapon
file that names one (alt weapons, dual-wield halves) is rewritten to match. Guns that are the same
item in both games and not part of either box (the starting pistol, the Ray Gun, grenades,
claymores, the ballistic knife) keep the map's own. Black Ops II allows 256 weapon variants
(`bg_weaponVariantDefs[256]`); the plan reports its total.

**Everything is registered at init, and only the box and the walls change at the choice.** The box
rolls a weapon while `level.zombie_weapons[w].is_in_box` is set (`treasure_chest_canplayerreceive
weapon` -> `get_is_in_box`), and a wall trigger reads `zombie_weapon_upgrade` and its cost on every
purchase (`weapon_spawn_think`), so both can be switched after the host picks.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable

from codport.bo2.zombies_weapons import STOCK_OUT_OF_BOX, STOCK_REGISTRATIONS, WeaponRegistration

#: Black Ops II rows kept out of the second arsenal: the same item in both games (the map's own
#: copy serves both), or equipment a Black Ops map has its own of.
SHARED_ITEMS: frozenset[str] = frozenset({
    # Not the Ray Gun: Black Ops II's is its own gun (model, sounds), carried renamed (ray_gun_t6_zm) for
    # its arsenal's box (master list: "BO2 Ray Gun doesn't exist").
    "frag_grenade_zm", "sticky_grenade_zm", "claymore_zm",
    "knife_ballistic_zm", "knife_ballistic_bowie_zm", "knife_ballistic_no_melee_zm",
    "cymbal_monkey_zm", "tazer_knuckles_zm",
})

#: Weapon-file fields that name another weapon.
WEAPON_REF_FIELDS: tuple[str, ...] = (
    "altWeapon", "DualWieldWeapon", "grenadeWeapon", "parentWeaponName", "mmsWeapon",
    "dualWieldWeapon", "weaponCamoWeapon",
)

#: Black Ops wall guns -> the Black Ops II gun of the same class a wall sells instead (the user chose
#: "BO2 equivalents"; prices stay Black Ops'). Names before renaming.
WALL_EQUIVALENTS: dict[str, str] = {
    "ak74u_zm": "ak74u_zm",
    "mp5k_zm": "mp5k_zm",
    "m14_zm": "m14_zm",
    "m16_zm": "m16_zm",
    "rottweil72_zm": "rottweil72_zm",
    "ithaca_zm": "870mcs_zm",
    "mp40_zm": "qcw05_zm",
    "mpl_zm": "beretta93r_zm",
    "pm63_zm": "fiveseven_zm",
    "spectre_zm": "qcw05_zm",
    "python_zm": "python_zm",
    "galil_zm": "galil_zm",
    "fnfal_zm": "fnfal_zm",
    "famas_zm": "type95_zm",
    "commando_zm": "hk416_zm",
    "spas_zm": "saiga12_zm",
    "hs10_zm": "srm1216_zm",
    "cz75_zm": "kard_zm",
    "l96a1_zm": "dsr50_zm",
    "dragunov_zm": "barretm82_zm",
    "rpk_zm": "rpd_zm",
    "hk21_zm": "lsat_zm",
    "m72_law_zm": "usrpg_zm",
    "china_lake_zm": "m32_zm",
}

RENAME_TAG = "_t6"


def renamed(name: str) -> str:
    """`ak74u_zm` -> `ak74u_t6_zm`, `ak74u_upgraded_zm` -> `ak74u_t6_upgraded_zm`."""
    if name.endswith("_upgraded_zm"):
        return name[: -len("_upgraded_zm")] + RENAME_TAG + "_upgraded_zm"
    if name.endswith("_zm"):
        return name[: -len("_zm")] + RENAME_TAG + "_zm"
    return name + RENAME_TAG


def read_weapon(path: Path) -> list[str]:
    """A weapon file's `WEAPONFILE\\key\\value...` tokens (the leading tag kept)."""
    return path.read_text(encoding="latin-1").split("\\")


def weapon_fields(tokens: list[str]) -> dict[str, str]:
    body = tokens[1:]
    return dict(zip(body[0::2], body[1::2]))


@dataclass
class AltArsenal:
    """What the second arsenal adds to the zone and to the map's script."""

    weapons: dict[str, Path] = field(default_factory=dict)
    """Zone weapon name -> the donor file it is written from."""
    renames: dict[str, str] = field(default_factory=dict)
    registrations: list[WeaponRegistration] = field(default_factory=list)
    box: list[str] = field(default_factory=list)
    """The second arsenal's box, under the zone's names."""
    walls: dict[str, str] = field(default_factory=dict)
    """Map wall weapon -> the second arsenal's weapon it sells instead."""
    wall_shifts: dict[str, tuple[float, float, float]] = field(default_factory=dict)
    """Map wall weapon -> how far its model moves (model space: forward, left, up) when the second arsenal's
    gun hangs there, so that gun's middle lands where the map's gun had its middle, over the chalk."""
    start_weapon: str | None = None
    """The second arsenal's starting pistol (Black Ops II's M1911), given in place of the map's."""
    doubletap1_icon: str | None = None
    """Black Ops' Double Tap icon material, drawn for Double Tap 1.0."""
    doubletap2_machine: tuple[str, str] | None = None
    """Black Ops II's Double Tap 2.0 machine (off, on), put in place of the map's for Double Tap 2.0."""
    camos: dict[str, Path] = field(default_factory=dict)
    anim_renames: dict[str, str] = field(default_factory=dict)
    """Donor view animation -> the name it is carried under, where the map has its own of that name."""
    notes: list[str] = field(default_factory=list)

    @property
    def enabled(self) -> bool:
        return bool(self.registrations)


def _find(name: str, folders: list[Path]) -> Path | None:
    for folder in folders:
        path = folder / "weapons" / name
        if path.is_file():
            return path
    return None


def plan_alt_arsenal(map_weapons: Iterable[str], donors: list[Path],
                     map_walls: Iterable[str] = ()) -> AltArsenal:
    """
    The Black Ops II arsenal beside `map_weapons` (the zone's own), from `donors` in priority order
    (Nuketown's patch dump before its base dump).
    """
    own = set(map_weapons)
    plan = AltArsenal()
    folders = [Path(d) for d in donors if d and Path(d).is_dir()]
    if not folders:
        return plan

    wanted: list[str] = []
    for row in STOCK_REGISTRATIONS:
        if row.name in SHARED_ITEMS:
            continue
        names = [row.name] + ([row.upgrade] if row.upgrade else [])
        if not all(_find(n, folders) for n in names):
            continue
        wanted.append(row.name)

    # Every weapon those need: themselves, their upgrades, and what their files name.
    closure: list[str] = []
    queue = [n for row in STOCK_REGISTRATIONS if row.name in wanted
             for n in [row.name] + ([row.upgrade] if row.upgrade else [])]
    while queue:
        name = queue.pop(0)
        if name in closure:
            continue
        path = _find(name, folders)
        if path is None:
            continue
        closure.append(name)
        fields = weapon_fields(read_weapon(path))
        for key in WEAPON_REF_FIELDS:
            ref = (fields.get(key) or "").strip()
            if ref and ref != name and ref not in closure:
                queue.append(ref)

    for name in closure:
        zone_name = renamed(name) if name in own else name
        if zone_name != name:
            plan.renames[name] = zone_name
        plan.weapons[zone_name] = _find(name, folders)  # type: ignore[assignment]

    for row in STOCK_REGISTRATIONS:
        if row.name not in wanted:
            continue
        r = replace(row, name=plan.renames.get(row.name, row.name),
                    upgrade=plan.renames.get(row.upgrade, row.upgrade) if row.upgrade else None)
        plan.registrations.append(r)
        if row.name not in STOCK_OUT_OF_BOX:
            plan.box.append(r.name)

    registered = {r.name for r in plan.registrations}
    start = plan.renames.get("m1911_zm", "m1911_zm")
    if start in registered:
        plan.start_weapon = start
    for wall in map_walls:
        target = WALL_EQUIVALENTS.get(wall)
        if target is None:
            continue
        zone_name = plan.renames.get(target, target)
        if zone_name in registered:
            plan.walls[wall] = zone_name

    for folder in folders:
        camo_dir = folder / "camo"
        if not camo_dir.is_dir():
            continue
        for zone_name, path in plan.weapons.items():
            camo = (weapon_fields(read_weapon(path)).get("camo") or "").strip()
            if camo and camo not in plan.camos and (camo_dir / f"{camo}.json").is_file():
                plan.camos[camo] = camo_dir / f"{camo}.json"

    total = len(own | set(plan.weapons))
    plan.notes.append(f"{len(plan.weapons)} Black Ops II weapons ({len(plan.renames)} renamed), "
                      f"{total} weapons in all of Black Ops II's 256")
    return plan


PATCH_DONOR_ZONE = "zm_nuked_patch"

#: A small stock patch zone holding the images Nuketown's patch names but does not carry (the Mark
#: II's camo pattern `t6_camo_viper_pattern`, its impact's `~-gimpact_metal05_blend`; zone index).
PATCH_IMAGE_FILL_ZONE = "zm_highrise_patch"

#: Every zone the patch donor's images are filled from, in order: the Mark II's third texture set
#: (`*_raygun2_col3`, `_nml3`, `_sp`, `_ir3`) is only in the common `patch_zm` (v88: seven images the
#: fastfile named without pixels -- a black Mark II).
PATCH_IMAGE_FILL_ZONES = (PATCH_IMAGE_FILL_ZONE, "patch_zm")
PATCH_DONOR_VERSION = 2


def _fill_images_from_donors(staging: Path, donors_root: Path) -> int:
    """
    Images the dump's materials and camos name that it lacks, copied from the other cached donor
    dumps (the stock zones keep some image data outside their fastfile; another full dump has it).
    """
    import json as _json

    images = staging / "images"
    images.mkdir(exist_ok=True)
    wanted: set[str] = set()

    def walk(value) -> None:
        if isinstance(value, str):
            wanted.add(value)
        elif isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)

    for path in list((staging / "materials").rglob("*.json")) + list((staging / "camo").glob("*.json")):
        try:
            walk(_json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    added = 0
    others = [d / "images" for d in sorted(donors_root.iterdir()) if d.is_dir() and d != staging and (d / "images").is_dir()]
    for name in sorted(wanted):
        target = images / f"{name}.iwi"
        if not name or target.exists() or "/" in name or "\\" in name:
            continue
        for other in others:
            source = other / f"{name}.iwi"
            if source.is_file():
                shutil.copy2(source, target)
                added += 1
                break
    return added


def _fill_images_from(unlinker: Path, runner, source: Path, staging: Path) -> int:
    """Copy into `staging/images` the images of `source` the dump does not already have."""
    if not source.is_file():
        return 0
    scratch = staging.with_name(f"{staging.name}.fill-{source.stem}")
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(parents=True)
    added = 0
    try:
        runner.run([unlinker, "--include-assets", "image", "--image-format", "IWI", "-o", scratch, source],
                   timeout=1800, label=f"image_fill_{source.stem}")
        images = staging / "images"
        images.mkdir(exist_ok=True)
        for image in (scratch / "images").glob("*.iwi") if (scratch / "images").is_dir() else ():
            if not (images / image.name).exists():
                shutil.copy2(image, images / image.name)
                added += 1
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return added


def ensure_patch_donor(unlinker: Path | None, runner, game_root: Path | None, cache_root: Path) -> Path | None:
    """
    Nuketown's patch zone dumped once into `cache_root/donors/zm_nuked_patch` (weapons, camos and what
    they pull in; the Mark II's models and animations are in patch_zm, which every zombies map loads).
    """
    from codport.bo2.zombies_weapons import DONOR_ASSET_TYPES, _dlc_load_args, _fill_donor_images, donor_folder

    folder = donor_folder(cache_root, PATCH_DONOR_ZONE)
    marker = folder / "codport_patch_donor.json"
    if marker.is_file() and (folder / "weapons" / "raygun_mark2_zm").is_file():
        try:
            version = json.loads(marker.read_text(encoding="utf-8")).get("version", 1)
        except (OSError, ValueError):
            version = 1
        if version >= PATCH_DONOR_VERSION:
            return folder
        # An older dump: only its image fill is redone.
        if unlinker is not None and Path(unlinker).is_file() and game_root is not None:
            for zone in PATCH_IMAGE_FILL_ZONES:
                _fill_images_from(unlinker, runner, Path(game_root) / "zone" / "all" / f"{zone}.ff", folder)
            marker.write_text(json.dumps({"version": PATCH_DONOR_VERSION, "zone": PATCH_DONOR_ZONE}), encoding="utf-8")
        return folder
    if unlinker is None or not Path(unlinker).is_file() or game_root is None:
        return None
    source = Path(game_root) / "zone" / "all" / f"{PATCH_DONOR_ZONE}.ff"
    if not source.is_file():
        return None
    staging = folder.with_name(f"{folder.name}.partial")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    runner.run([unlinker, "--include-assets", ",".join(DONOR_ASSET_TYPES), "--image-format", "IWI", "-o", staging,
                *_dlc_load_args(game_root, "zm_nuked"), source], timeout=1800, label="weapon_donor_zm_nuked_patch")
    # Images the patch's assets name but keep in other zones (the Mark II's camo pattern, its impact
    # effect's blend map), as the base donor gets them.
    _fill_donor_images(unlinker, runner, game_root, staging)
    for zone in PATCH_IMAGE_FILL_ZONES:
        _fill_images_from(unlinker, runner, Path(game_root) / "zone" / "all" / f"{zone}.ff", staging)
    _fill_images_from_donors(staging, folder.parent)
    if not (staging / "weapons" / "raygun_mark2_zm").is_file():
        return None
    (staging / "codport_patch_donor.json").write_text(json.dumps({"version": PATCH_DONOR_VERSION, "zone": PATCH_DONOR_ZONE}), encoding="utf-8")
    if folder.exists():
        shutil.rmtree(folder)
    staging.rename(folder)
    return folder


#: Black Ops' Double Tap perk icon, shipped under its own name for Double Tap 1.0 (Black Ops II's icon
#: has the same name, `specialty_doubletap_zombies`, and a zone holds one asset per name).
DOUBLETAP1_ICON = "codport_doubletap1_zombies"

#: Double Tap 1.0 is shown in Black Ops II's own perk row through Tombstone's slot (hudperkszombie:
#: clientfield perk_tombstone draws specialty_tombstone_zombies), which a Black Ops map never uses and
#: no stock zone it loads carries: that material is written with Black Ops' icon, and both sides
#: register the field. A script hud element drew over the scoreboard and never matched the row (v91).
DOUBLETAP1_SLOT_FIELD = "perk_tombstone"
DOUBLETAP1_SLOT_MATERIAL = "specialty_tombstone_zombies"

#: Black Ops II's own Double Tap 2.0 machine, off and powered (stock `default_vending_precaching`).
DOUBLETAP2_MACHINE = ("zombie_vending_doubletap2", "zombie_vending_doubletap2_on")


def find_doubletap2_machine(donors: list[Path]) -> tuple[str, str] | None:
    """The Double Tap 2.0 machine when one donor dump holds both its models (zm_nuked does)."""
    for folder in donors:
        if folder is not None and all((Path(folder) / "xmodel" / f"{m}.json").is_file() for m in DOUBLETAP2_MACHINE):
            return DOUBLETAP2_MACHINE
    return None


def build_doubletap1_icon(image_converter: Path | None, runner, zone_raw: Path, cache_root: Path,
                          donor: Path) -> str | None:
    """
    Black Ops' Double Tap icon as `codport_doubletap1_zombies` (image and 2D material): the source is
    Black Ops' common_zombie dump in codport's cache, the material stock Black Ops II's icon material.
    Returns the material name, or None when either is missing.
    """
    source = Path(cache_root) / "t5_weapons" / "t5" / "common_zombie" / "images" / "specialty_doubletap_zombies.dds"
    template = Path(donor) / "materials" / "specialty_doubletap_zombies.json"
    if image_converter is None or not Path(image_converter).is_file() or not source.is_file() or not template.is_file():
        return None
    images = zone_raw / "images"
    images.mkdir(parents=True, exist_ok=True)
    target = images / f"{DOUBLETAP1_ICON}.iwi"
    if not target.is_file():
        staging = zone_raw.parent / ".doubletap1_icon"
        staging.mkdir(parents=True, exist_ok=True)
        dds = staging / f"{DOUBLETAP1_ICON}.dds"
        shutil.copy2(source, dds)
        runner.run([image_converter, "--t6", dds], cwd=staging, timeout=300, label="iwi_doubletap1_icon")
        produced = dds.with_suffix(".iwi")
        if not produced.is_file():
            return None
        shutil.move(str(produced), str(target))
        shutil.rmtree(staging, ignore_errors=True)
    material = json.loads(template.read_text(encoding="utf-8"))
    for texture in material.get("textures", []) or []:
        texture["image"] = DOUBLETAP1_ICON
    (zone_raw / "materials").mkdir(parents=True, exist_ok=True)
    for name in (DOUBLETAP1_ICON, DOUBLETAP1_SLOT_MATERIAL):
        (zone_raw / "materials" / f"{name}.json").write_text(json.dumps(material, indent=2), encoding="utf-8")
    return DOUBLETAP1_ICON


#: The damage a weapon file deals, scaled together when a gun is brought into line.
DAMAGE_FIELDS = ("damage", "damage2", "damage3", "damage4", "damage5", "minDamage", "explosionInnerDamage",
                 "explosionOuterDamage", "projExplosionDamage", "projExplosionDamageMin")
#: A second-arsenal gun measured against a map gun of its own kind: the Ray Gun Mark II against Black Ops'
#: Ray Gun (by class it is a pistol, and the map's pistols include the Python).
BALANCE_REFERENCE = {"raygun_mark2_zm": "ray_gun_zm", "raygun_mark2_upgraded_zm": "ray_gun_upgraded_zm"}
#: How far above the map's strongest gun of its kind a second-arsenal gun may go.
BALANCE_MARGIN = 1.1


def _float(fields: dict[str, str], key: str, default: float = 0.0) -> float:
    try:
        return float(fields.get(key) or default)
    except ValueError:
        return default


#: Seconds between a burst gun's bursts when the gun sets no burstFireDelay: the trigger has to be pulled again.
BURST_RESET = 0.2


def weapon_dps(fields: dict[str, str]) -> float:
    """
    Sustained damage per second: the hit (impact plus blast), times pellets, over the fire cycle. A burst
    gun's cycle includes the pause between bursts. Taking the larger of impact and blast, and ignoring that
    pause, measured the Mark II at 3.7 times the Ray Gun (really 1.4) and left it weaker once scaled
    (zombie_coast v134: 600 a bullet against the Ray Gun's 1000 impact plus 1500 blast).
    """
    hit = _float(fields, "damage") + max(_float(fields, "explosionInnerDamage"), _float(fields, "projExplosionDamage"))
    fire_time = max(_float(fields, "fireTime", 0.1), 0.01)
    shots, cycle = 1, fire_time
    burst = re.match(r"(\d+)-Round Burst", str(fields.get("fireType") or ""))
    if burst:
        shots = int(burst.group(1))
        cycle = shots * fire_time + max(_float(fields, "burstFireDelay"), BURST_RESET)
    return hit * max(1.0, _float(fields, "shotCount", 1.0)) * shots / cycle


def weapon_kind(name: str, fields: dict[str, str]) -> tuple[str, bool]:
    """A gun's kind for balancing (shotguns together, the Judge too) and whether it is Pack-a-Punched."""
    kind = str(fields.get("weaponClass") or "").split()
    kind_name = "spread" if "spread" in kind else (kind[0] if kind else "")
    return kind_name, "_upgraded" in name


def balance_alt_arsenal(plan: AltArsenal, zone_raw: Path, exclude: Iterable[str] = ()) -> dict[str, float]:
    """
    Bring the second arsenal's guns into line with the map's own: none deals more than BALANCE_MARGIN times
    the damage per second of the map's strongest gun of its kind, upgraded against upgraded (wonder weapons
    and `exclude` left out of the reference). Black Ops II's upgraded Mark II and shotguns ran four to five
    times Black Ops' best on zombie_coast: 250,000 of George's health in 15-19 seconds (user, v132).
    Returns each scaled gun and its factor.
    """
    folder = Path(zone_raw) / "weapons"
    exclude = set(exclude)
    reference: dict[tuple[str, bool], float] = {}
    by_name: dict[str, float] = {}
    named = set(BALANCE_REFERENCE.values())
    for path in folder.iterdir() if folder.is_dir() else []:
        if path.name in plan.weapons or (path.name in exclude and path.name not in named):
            continue
        try:
            fields = weapon_fields(read_weapon(path))
        except (OSError, UnicodeDecodeError):
            continue
        rate = weapon_dps(fields)
        by_name[path.name] = rate
        # A wonder weapon is no measure of its kind, but still the named reference for its own counterpart:
        # excluding the Ray Gun outright left the Mark II with nothing to answer to (v133, v134: 3500 a shot).
        if path.name in exclude:
            continue
        key = weapon_kind(path.name, fields)
        reference[key] = max(reference.get(key, 0.0), rate)
    scaled: dict[str, float] = {}
    for name in plan.weapons:
        path = folder / name
        try:
            tokens = read_weapon(path)
        except OSError:
            continue
        fields = weapon_fields(tokens)
        rate = weapon_dps(fields)
        ref_name = BALANCE_REFERENCE.get(name)
        ceiling = by_name.get(ref_name, 0.0) if ref_name else reference.get(weapon_kind(name, fields), 0.0)
        if rate <= 0.0 or ceiling <= 0.0 or rate <= ceiling * BALANCE_MARGIN:
            continue
        factor = ceiling * BALANCE_MARGIN / rate
        body = tokens[1:]
        for i in range(0, len(body) - 1, 2):
            if body[i] in DAMAGE_FIELDS:
                try:
                    body[i + 1] = str(int(round(float(body[i + 1]) * factor)))
                except ValueError:
                    pass
        path.write_text(tokens[0] + "\\" + "\\".join(body), encoding="latin-1")
        scaled[name] = factor
    return scaled


def renamed_cpxa(data: bytes, name: str) -> bytes:
    """A `.cpxa` (OpenAssetTools' raw xanim: `CPXA`, version, uint32 name length, name, ...) under another name."""
    if len(data) < 12 or data[:4] != b"CPXA":
        raise ValueError("not a cpxa")
    length = int.from_bytes(data[8:12], "little")
    encoded = name.encode("latin-1")
    return data[:8] + len(encoded).to_bytes(4, "little") + encoded + data[12 + length:]


def _donor_anim(name: str, roots: list[Path]) -> Path | None:
    for root in roots:
        path = root / "xanim" / f"{name}.cpxa"
        if path.is_file():
            return path
    return None


def write_alt_arsenal(plan: AltArsenal, zone_raw: Path, map_anims: "dict[str, Path] | Iterable[str]" = ()) -> list[str]:
    """
    Write the second arsenal's weapon files (renamed where planned) and camos into zone_raw.

    `map_anims` are the view animations the map's own guns carry. A fastfile holds one xanim per name, and
    the project's copy wins: Black Ops II's M14 named Black Ops' `viewmodel_m14_reload` and played it on its
    own model, whose magazine never left the gun (tester list, 2026-11: "the BO2 M14 reload animation is
    broken": only its empty reload differs from Black Ops'). Such a donor animation is carried under
    `<name>_t6` and the weapon file names that; one byte for byte the map's (most are: Black Ops II's
    zombies reuse Black Ops' animations) stays shared. With names only, every clash is carried.
    """
    from codport.bo2.weapon_fields import ANIM_FIELDS

    map_paths = {str(k).lower(): v for k, v in map_anims.items()} if isinstance(map_anims, dict) else {}
    clashing = set(map_paths) or {str(a).lower() for a in map_anims}
    roots = sorted({p.parent.parent for p in plan.weapons.values()})
    written: list[str] = []
    (zone_raw / "weapons").mkdir(parents=True, exist_ok=True)
    for zone_name, source in plan.weapons.items():
        tokens = read_weapon(source)
        body = tokens[1:]
        for i in range(0, len(body) - 1, 2):
            if body[i] in WEAPON_REF_FIELDS and body[i + 1] in plan.renames:
                body[i + 1] = plan.renames[body[i + 1]]
            elif body[i] in ANIM_FIELDS and body[i + 1] and body[i + 1].lower() in clashing:
                anim = body[i + 1]
                carried = plan.anim_renames.get(anim)
                if carried is None:
                    donor = _donor_anim(anim, [source.parent.parent] + roots)
                    if donor is None:
                        continue
                    ours = map_paths.get(anim.lower())
                    if ours is not None and Path(ours).is_file() and Path(ours).read_bytes() == donor.read_bytes():
                        continue
                    carried = anim + RENAME_TAG
                    (zone_raw / "xanim").mkdir(parents=True, exist_ok=True)
                    (zone_raw / "xanim" / f"{carried}.cpxa").write_bytes(renamed_cpxa(donor.read_bytes(), carried))
                    plan.anim_renames[anim] = carried
                body[i + 1] = carried
        (zone_raw / "weapons" / zone_name).write_text("\\".join([tokens[0]] + body), encoding="latin-1")
        written.append(zone_name)
    if plan.camos:
        (zone_raw / "camo").mkdir(parents=True, exist_ok=True)
        roots = sorted({p.parent.parent for p in plan.camos.values()}) + [zone_raw]
        for camo, source in plan.camos.items():
            target = zone_raw / "camo" / f"{camo}.json"
            target.write_text(json.dumps(_resolvable_camo(json.loads(source.read_text(encoding="utf-8")), roots),
                                         indent=2), encoding="utf-8")
    return written


def _resolvable_camo(camo: dict, roots: list[Path]) -> dict:
    """
    The camo without overrides whose material no donor has. Stock camos also carry the DLC maps'
    Pack-a-Punch materials (`mtl_weapon_camo_zmb_dlc2`, camo indexes 40/45 on Mob of the Dead and
    Origins), which Nuketown's dumps lack and a port never uses: its Pack-a-Punch is index 39.
    """
    def has(material: str) -> bool:
        return any((root / "materials" / f"{material}.json").is_file() for root in roots)

    for group in camo.get("camoMaterials", []) or []:
        for entry in group.get("materials", []) or []:
            entry["materialOverrides"] = [o for o in entry.get("materialOverrides", []) or []
                                          if has(o.get("camoMaterial", "")) and has(o.get("baseMaterial", ""))]
    return camo


def wall_shifts(walls: dict[str, str], source_roots: list[Path], donors: list[Path]) -> dict[str, tuple[float, float, float]]:
    """
    For each wall, the model-space move that puts the second arsenal's gun's middle where the map's own
    gun had its middle. Black Ops II's gun models are not centred where Black Ops' are (the AK-74u's middle
    stands 4 units further back): hung on the map's origin, they missed their chalk (v153).
    """
    from codport.bo2.wall_chalk import _triangles, model_mesh, weapon_world_model

    def middle(weapon: str, roots: list[Path]):
        model = weapon_world_model(weapon, roots)
        mesh = model_mesh(model, roots) if model else None
        if mesh is None:
            return None
        points = _triangles(mesh).reshape(-1, 3)
        if not len(points):
            return None
        centre = (points.min(axis=0) + points.max(axis=0)) / 2.0
        # glTF (barrel x, up y, z) -> the model's own axes (forward x, left y, up z).
        return (float(centre[0]), float(-centre[2]), float(centre[1]))

    out: dict[str, tuple[float, float, float]] = {}
    for source, target in walls.items():
        a, b = middle(source, source_roots), middle(target, donors)
        if a is None or b is None:
            continue
        # Along the barrel and up only: the gun lies flat on its wall, so its own left is into or out of the
        # wall, and a move that way buried the M16 in its board (v155).
        out[source] = (round(a[0] - b[0], 2), 0.0, round(a[2] - b[2], 2))
    return out
