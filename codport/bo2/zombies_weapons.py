"""
Zombies weapons and core scripts, built into a ported map from a stock Black Ops II zombies zone.

Every zombies map needs a core set of weapons -- `defaultweapon_mp`, the player's fists and knife,
the starting pistol and grenade, and the two death sequences. Measured 2026-09-15 against the zone
index: all of them live only inside stock zombies *map* zones (zm_transit, zm_nuked, zm_buried,
zm_highrise, zm_prison, zm_tomb) and in no zone a custom zombies map loads. Referencing them links
and then dies in game: zombie_coast stopped at load with
`Could not load default asset 'defaultweapon_mp' ... Tried to load asset 'death_self_zm'`.

So they are built into the map, from a dump of one stock zombies zone used as an extra asset search
path. The weapons pull in view and world models, viewmodel animations (carried by the fork's
XAnimParts passthrough, verified byte-identical over zm_nuked's 1,711 animations), effects, materials,
images and physics presets. Measured while linking the core set:

* images must be dumped as IWI -- the Linker's image loader does not read the DDS the Unlinker
  writes by default;
* world models need their physics preset (`weapon`), which no runtime zone contains.

The same holds for three scripts. patch_zm's `_zm_weapons` and `_zm_powerups` call into
`_zm_melee_weapon`, `_zm_weap_ballistic_knife` and `_zm_weap_claymore`, which every stock zombies map
zone carries (8 of 8 indexed) and no runtime zone does. zombie_coast v29 stopped at load on
`Unresolved external : "give_ballistic_knife" with 2 parameters in "maps/mp/zombies/_zm_powerups.gsc"`.

Those scripts must be the **patch** zone's copies. `zm_nuked_patch.ff` overrides `zm_nuked.ff`, and
only its `_zm_melee_weapon` defines `add_stub`, which patch_zm's `_zm_weapons` calls. zombie_coast v30
carried the base copy and its script link check stopped the install on exactly that call.

Assets the runtime zones already contain are referenced by the Linker rather than rebuilt.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

#: The core set every stock zombies map declares, taken from zm_nuked's own zone.
CORE_WEAPONS: tuple[str, ...] = (
    "defaultweapon_mp",
    "zombie_fists_zm",
    "death_throe_zm",
    "death_self_zm",
    "m1911_zm",
    "frag_grenade_zm",
    "knife_zm",
)

def kept_beside_source_arsenal(name: str) -> bool:
    """
    A donor weapon still built when the port carries the source map's own guns: the core set and
    the items Black Ops II's own scripts precache or give by name (perk bottles, knuckle crack,
    flourishes, fists, the syrette, the death and default weapons; read from all 147 t6 zombies
    scripts, 2026-09-26). zombie_coast v71 built 60 of zm_nuked's guns beside its 84 Black Ops ones
    -- none reachable, but their sounds took bank space the map's own needed.
    """
    return name in CORE_WEAPONS or name.startswith(("zombie_", "syrette", "death_", "defaultweapon"))


#: Stock scripts every zombies map carries in its own fastfile, which the runtime zones call into.
CORE_SCRIPTS: tuple[str, ...] = (
    "maps/mp/zombies/_zm_melee_weapon.gsc",
    "maps/mp/zombies/_zm_weap_ballistic_knife.gsc",
    "maps/mp/zombies/_zm_weap_claymore.gsc",
)

#: The stock zone the weapons, and everything they pull in, are taken from.
DONOR_ZONE = "zm_nuked"

#: Effects Black Ops II's shared zombie scripts load unconditionally that no zone a usermap loads
#: carries. Audited on zombie_coast (2026-09-17, every `loadfx` in `_zm.gsc`/`_zm.csc`): a
#: missing one loads as a null handle, and playing it is the fault at 0x00577734. The rest of
#: that audit is handled where it arises -- perk lights with the perks, the water rise and the
#: upgrade effect by the flags stock zm_nuked sets.
STOCK_ZOMBIES_FX: tuple[str, ...] = (
    "maps/zombie/fx_zmb_tranzit_marker_glow",  # level._effect["chest_light"]
)


@dataclass(frozen=True)
class WeaponRegistration:
    """One `add_zombie_weapon` call, as a stock map makes it."""

    name: str
    upgrade: str | None
    hint: str
    cost: int
    vox: str
    vox_response: str = ""
    ammo_cost: int | None = None
    create_vox: int | None = None

    def call_args(self) -> str:
        """The call's argument list in GSC."""
        args = [
            f'"{self.name}"',
            f'"{self.upgrade}"' if self.upgrade else "undefined",
            f'&"{self.hint}"',
            str(self.cost),
            f'"{self.vox}"',
            f'"{self.vox_response}"',
            str(self.ammo_cost) if self.ammo_cost is not None else "undefined",
        ]
        if self.create_vox is not None:
            args.append(str(self.create_vox))
        return ", ".join(args)


#: Stock zm_nuked's `custom_add_weapons()`, verbatim (decompiled from the game's own script):
#: every weapon it registers, with its upgrade, hint string, cost and voice-over keys. A port
#: registers the rows whose weapons its zone carries, so no cost or name is invented.
STOCK_REGISTRATIONS: tuple[WeaponRegistration, ...] = (
    WeaponRegistration("m1911_zm", "m1911_upgraded_zm", "ZOMBIE_WEAPON_M1911", 50, ""),
    WeaponRegistration("python_zm", "python_upgraded_zm", "ZOMBIE_WEAPON_PYTHON", 50, "wpck_python", create_vox=1),
    WeaponRegistration("judge_zm", "judge_upgraded_zm", "ZOMBIE_WEAPON_JUDGE", 50, "wpck_judge", create_vox=1),
    WeaponRegistration("kard_zm", "kard_upgraded_zm", "ZOMBIE_WEAPON_KARD", 50, "wpck_kap", create_vox=1),
    WeaponRegistration("fiveseven_zm", "fiveseven_upgraded_zm", "ZOMBIE_WEAPON_FIVESEVEN", 50, "wpck_57", create_vox=1),
    WeaponRegistration("beretta93r_zm", "beretta93r_upgraded_zm", "ZOMBIE_WEAPON_BERETTA93r", 1000, ""),
    WeaponRegistration("fivesevendw_zm", "fivesevendw_upgraded_zm", "ZOMBIE_WEAPON_FIVESEVENDW", 50, "wpck_duel57", create_vox=1),
    WeaponRegistration("ak74u_zm", "ak74u_upgraded_zm", "ZOMBIE_WEAPON_AK74U", 1200, "smg"),
    WeaponRegistration("mp5k_zm", "mp5k_upgraded_zm", "ZOMBIE_WEAPON_MP5K", 1000, "smg"),
    WeaponRegistration("qcw05_zm", "qcw05_upgraded_zm", "ZOMBIE_WEAPON_QCW05", 50, "wpck_chicom", create_vox=1),
    WeaponRegistration("870mcs_zm", "870mcs_upgraded_zm", "ZOMBIE_WEAPON_870MCS", 1500, "shotgun"),
    WeaponRegistration("rottweil72_zm", "rottweil72_upgraded_zm", "ZOMBIE_WEAPON_ROTTWEIL72", 500, "shotgun"),
    WeaponRegistration("saiga12_zm", "saiga12_upgraded_zm", "ZOMBIE_WEAPON_SAIGA12", 50, "wpck_saiga12", create_vox=1),
    WeaponRegistration("srm1216_zm", "srm1216_upgraded_zm", "ZOMBIE_WEAPON_SRM1216", 50, "wpck_m1216", create_vox=1),
    WeaponRegistration("m14_zm", "m14_upgraded_zm", "ZOMBIE_WEAPON_M14", 500, "rifle"),
    WeaponRegistration("saritch_zm", "saritch_upgraded_zm", "ZOMBIE_WEAPON_SARITCH", 50, "wpck_sidr", create_vox=1),
    WeaponRegistration("m16_zm", "m16_gl_upgraded_zm", "ZOMBIE_WEAPON_M16", 1200, "burstrifle"),
    WeaponRegistration("xm8_zm", "xm8_upgraded_zm", "ZOMBIE_WEAPON_XM8", 50, "wpck_m8a1", create_vox=1),
    WeaponRegistration("type95_zm", "type95_upgraded_zm", "ZOMBIE_WEAPON_TYPE95", 50, "wpck_type25", create_vox=1),
    WeaponRegistration("tar21_zm", "tar21_upgraded_zm", "ZOMBIE_WEAPON_TAR21", 50, "wpck_x95l", create_vox=1),
    WeaponRegistration("galil_zm", "galil_upgraded_zm", "ZOMBIE_WEAPON_GALIL", 50, "wpck_galil", create_vox=1),
    WeaponRegistration("fnfal_zm", "fnfal_upgraded_zm", "ZOMBIE_WEAPON_FNFAL", 50, "wpck_fal", create_vox=1),
    WeaponRegistration("dsr50_zm", "dsr50_upgraded_zm", "ZOMBIE_WEAPON_DR50", 50, "wpck_dsr50", create_vox=1),
    WeaponRegistration("barretm82_zm", "barretm82_upgraded_zm", "ZOMBIE_WEAPON_BARRETM82", 50, "sniper"),
    WeaponRegistration("rpd_zm", "rpd_upgraded_zm", "ZOMBIE_WEAPON_RPD", 50, "wpck_rpd", create_vox=1),
    WeaponRegistration("hamr_zm", "hamr_upgraded_zm", "ZOMBIE_WEAPON_HAMR", 50, "wpck_hamr", create_vox=1),
    WeaponRegistration("frag_grenade_zm", None, "ZOMBIE_WEAPON_FRAG_GRENADE", 250, "grenade", ammo_cost=250),
    WeaponRegistration("sticky_grenade_zm", None, "ZOMBIE_WEAPON_STICKY_GRENADE", 250, "grenade", ammo_cost=250),
    WeaponRegistration("claymore_zm", None, "ZOMBIE_WEAPON_CLAYMORE", 1000, "grenade"),
    WeaponRegistration("usrpg_zm", "usrpg_upgraded_zm", "ZOMBIE_WEAPON_USRPG", 50, "wpck_rpg", create_vox=1),
    WeaponRegistration("m32_zm", "m32_upgraded_zm", "ZOMBIE_WEAPON_M32", 50, "wpck_m32", create_vox=1),
    WeaponRegistration("cymbal_monkey_zm", None, "ZOMBIE_WEAPON_SATCHEL_2000", 2000, "wpck_monkey", create_vox=1),
    WeaponRegistration("ray_gun_zm", "ray_gun_upgraded_zm", "ZOMBIE_WEAPON_RAYGUN", 10000, "wpck_ray", create_vox=1),
    WeaponRegistration("knife_ballistic_zm", "knife_ballistic_upgraded_zm", "ZOMBIE_WEAPON_KNIFE_BALLISTIC", 10, "sickle"),
    WeaponRegistration("knife_ballistic_bowie_zm", "knife_ballistic_bowie_upgraded_zm", "ZOMBIE_WEAPON_KNIFE_BALLISTIC", 10, "wpck_knife", create_vox=1),
    WeaponRegistration("knife_ballistic_no_melee_zm", "knife_ballistic_no_melee_upgraded_zm", "ZOMBIE_WEAPON_KNIFE_BALLISTIC", 10, "sickle"),
    WeaponRegistration("tazer_knuckles_zm", None, "ZOMBIE_WEAPON_TAZER_KNUCKLES", 100, "tazerknuckles"),
    WeaponRegistration("hk416_zm", "hk416_upgraded_zm", "ZOMBIE_WEAPON_HK416", 100, ""),
    WeaponRegistration("lsat_zm", "lsat_upgraded_zm", "ZOMBIE_WEAPON_LSAT", 100, ""),
    WeaponRegistration("raygun_mark2_zm", "raygun_mark2_upgraded_zm", "ZOMBIE_WEAPON_RAYGUN_MARK2", 10000, "raygun_mark2"),
)

#: Stock zm_nuked's `include_weapons()`: whether each weapon goes in the mystery box. Its
#: `include_weapon( name, 0 )` calls are the weapons it keeps out -- the start pistol, the
#: equipment, every upgrade, Tazer Knuckles and two of the three ballistic knives.
STOCK_OUT_OF_BOX: frozenset[str] = frozenset({
    "knife_zm", "frag_grenade_zm", "claymore_zm", "sticky_grenade_zm", "m1911_zm",
    "beretta93r_zm", "ak74u_zm", "mp5k_zm", "870mcs_zm", "rottweil72_zm", "m14_zm", "m16_zm",
    "tazer_knuckles_zm", "knife_ballistic_no_melee_zm", "knife_ballistic_bowie_zm",
})

#: Stock zombies map zones, in the order a weapon is looked for. Measured against the zone
#: index on 2026-09-15: the zones a custom zombies map actually loads contain **one** weapon
#: between them, while each stock zombies map's own zone carries 86 to 129 (zm_nuked 98,
#: zm_transit 107, zm_highrise 108, zm_buried 109, zm_tomb 129, zm_prison 86). Building an
#: arsenal of that size into a port is not bloat -- it is what every stock map does.
#:
#: zm_nuked is first because the core set already comes from it, so most ports need no second
#: dump. The rest follow in release order, which is also roughly smallest-first.
DONOR_ZONE_ORDER: tuple[str, ...] = (
    "zm_nuked", "zm_transit", "zm_prison", "zm_highrise", "zm_buried", "zm_tomb",
)

#: Asset types a weapon pulls in, as the Unlinker names them, plus the core scripts.
DONOR_ASSET_TYPES: tuple[str, ...] = (
    "weapon", "attachment", "attachmentunique", "camo", "tracer",
    "xmodel", "xanim", "physpreset", "physconstraints",
    "fx", "material", "techniqueset", "image", "script", "rawfile",
)

#: Bumped whenever the dump would differ, so an older donor is rebuilt rather than trusted.
DONOR_VERSION = 6

MARKER = "codport_donor.json"

#: The load zone each DLC map's images are reached through. A DLC map's image data is in its
#: own `.ipak` (zm_tomb: dlczm4.ipak), which the Unlinker opens only for a zone that names it;
#: loading the DLC's load zone first makes it do so. zm_tomb dumped alone lacked the Deadshot
#: bottle's colour map and 1,203 other images (2026-09-19).
DLC_LOAD_ZONES: dict[str, str] = {
    "zm_highrise": "dlc1_load_zm",
    "zm_prison": "dlc2_load_zm",
    "zm_buried": "dlc3_load_zm",
    "zm_tomb": "dlc4_load_zm",
}


def _dlc_load_args(game_root: Path | None, zone: str) -> list[Any]:
    load = DLC_LOAD_ZONES.get(zone)
    path = Path(game_root) / "zone" / "all" / f"{load}.ff" if load and game_root else None
    return ["--load", path] if path is not None and path.is_file() else []


@dataclass
class WeaponDonor:
    """A stock zone dump ready to link weapons from, or why there is none."""

    path: Path | None = None
    built: bool = False
    reason: str = ""

    @property
    def ready(self) -> bool:
        return self.path is not None


def donor_folder(cache_root: Path, zone: str = DONOR_ZONE) -> Path:
    """
    Where codport keeps its dump of `zone`.

    A folder of that name that codport did not build (no marker -- a hand-made dump another
    build links against) is left exactly as it is, and codport's own goes beside it.
    """
    folder = Path(cache_root) / "donors" / zone
    if folder.exists() and not (folder / MARKER).is_file():
        return folder.with_name(f"{zone}.codport")
    return folder


def _complete(folder: Path) -> bool:
    folder = Path(folder)
    return (
        (folder / "weapons").is_dir()
        and any((folder / "images").glob("*.iwi"))
        and any((folder / "xanim").glob("*.cpxa"))
        and all((folder / script).is_file() for script in CORE_SCRIPTS)
    )


def donor_ready(folder: Path) -> bool:
    """Whether `folder` holds a complete dump from this version of the recipe."""
    marker = Path(folder) / MARKER
    if not marker.is_file():
        return False
    try:
        recorded = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (
        recorded.get("version") == DONOR_VERSION
        and tuple(recorded.get("asset_types") or ()) == DONOR_ASSET_TYPES
        and _complete(folder)
    )


#: Zones dumped for images alone, to fill gaps in a weapon donor.
#:
#: A weapon's material can name an image the weapon's own zone does not hold the data for.
#: zm_nuked's dump produced 1,419 images and `hud_mp_firerate_auto` was not among them, so
#: `hk416_upgraded_zm` could not link -- "Cannot load material: Could not find textureDef
#: image" -- and with it the HK416, the LSAT and the Ray Gun, each lost to a HUD icon.
#:
#: Passing the Unlinker `--search-path` over the game's zone folders does **not** recover
#: these: it was tried, the dump produced the same 1,419 images, and the Unlinker reported
#: "Could not find data for image". The data is in another fastfile. common_mp holds it --
#: dumping images from it yields 1,522, including all eight `hud_mp_firerate_*`.
DONOR_IMAGE_FILL_ZONES: tuple[str, ...] = ("common_mp", "common_zm")


def _fill_donor_images(unlinker: Path, runner: Any, game_root: Path | None, staging: Path) -> int:
    """
    Copy in images the donor zone references but does not carry the data for.

    Only images the dump does not already have are copied, so the donor zone's own version of
    an image always wins. Returns how many were added. A fill zone that will not dump is
    skipped: a missing image costs one weapon, and failing the whole donor would cost the map.
    """
    if game_root is None:
        return 0
    images = staging / "images"
    images.mkdir(exist_ok=True)
    have = {p.name for p in images.glob("*.iwi")}
    added = 0

    for zone in DONOR_IMAGE_FILL_ZONES:
        source = Path(game_root) / "zone" / "all" / f"{zone}.ff"
        if not source.is_file():
            continue
        scratch = staging.with_name(f"{staging.name}.fill-{zone}")
        if scratch.exists():
            shutil.rmtree(scratch)
        scratch.mkdir(parents=True)
        try:
            runner.run(
                [unlinker, "--include-assets", "image", "--image-format", "IWI", "-o", scratch, source],
                timeout=1800,
                label=f"weapon_donor_images_{zone}",
            )
            for found in (scratch / "images").glob("*.iwi"):
                if found.name not in have:
                    shutil.copy2(found, images / found.name)
                    have.add(found.name)
                    added += 1
        except Exception:
            continue
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    return added


_NOTETRACK_KEY = b"notetrackSoundMap\\"


def reflow_notetrack_maps(weapons: Path) -> tuple[int, list[str]]:
    """
    Put every weapon file's notetrack sound map one pair per line, in place.

    The Unlinker writes several pairs on a line --
    `ray_reload_open ray_reload_open ray_reload_battery_out ray_reload_battery_out` -- and the
    Linker's T6 weapon loader reads the field as pairs, exactly two tokens a line:
    `Failed to parse notetracksoundmap as pairs`, then `Failed to parse weapon`. That lost the
    Ray Gun (2026-09-17) and the perk bottles (2026-09-18) on zombie_coast.

    Idempotent, so it runs on every donor use and fixes dumps made before it existed. A value
    with an odd number of tokens is not guessed at: the file is left alone and named.
    Returns (files rewritten, files left alone).
    """
    changed, odd = 0, []
    if not Path(weapons).is_dir():
        return changed, odd
    for path in sorted(Path(weapons).iterdir()):
        if not path.is_file():
            continue
        data = path.read_bytes()
        start = data.find(_NOTETRACK_KEY)
        if start < 0:
            continue
        begin = start + len(_NOTETRACK_KEY)
        end = data.find(b"\\", begin)
        end = len(data) if end < 0 else end
        value = data[begin:end]
        if all(len(line.split()) <= 2 for line in value.split(b"\n")):
            continue
        tokens = value.split()
        if len(tokens) % 2:
            odd.append(path.name)
            continue
        pairs = b"\n".join(tokens[i] + b" " + tokens[i + 1] for i in range(0, len(tokens), 2))
        path.write_bytes(data[:begin] + pairs + data[end:])
        changed += 1
    return changed, odd


def ensure_weapon_donor(
    unlinker: Path | None,
    runner: Any,
    game_root: Path | None,
    cache_root: Path,
    zone: str = DONOR_ZONE,
) -> WeaponDonor:
    """
    The donor dump for `zone`, built once into `cache_root/donors/<zone>` and reused after.

    The dump is written to a staging folder and only moved into place once it holds weapons, IWI
    images, animations and the core scripts, so an interrupted dump is never mistaken for a complete
    one. The zone's `_patch` fastfile, where it exists, is dumped over it for scripts, as the game
    loads it over the base zone.
    """
    folder = donor_folder(cache_root, zone)
    if donor_ready(folder):
        reflow_notetrack_maps(folder / "weapons")
        return WeaponDonor(path=folder)

    if unlinker is None or not Path(unlinker).is_file():
        return WeaponDonor(reason="no Unlinker is available to dump the stock zombies zone")
    source = Path(game_root) / "zone" / "all" / f"{zone}.ff" if game_root else None
    if source is None or not source.is_file():
        return WeaponDonor(reason=f"the stock zone {zone}.ff was not found in the Black Ops II install")

    staging = folder.with_name(f"{folder.name}.partial")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    runner.run(
        [unlinker, "--include-assets", ",".join(DONOR_ASSET_TYPES), "--image-format", "IWI", "-o", staging,
         *_dlc_load_args(game_root, zone), source],
        timeout=3600,
        label=f"weapon_donor_{zone}",
    )
    _fill_donor_images(unlinker, runner, game_root, staging)
    patch = source.with_name(f"{zone}_patch.ff")
    if patch.is_file():
        runner.run(
            [unlinker, "--include-assets", "script", "-o", staging, patch],
            timeout=900,
            label=f"weapon_donor_{zone}_patch",
        )
    if not _complete(staging):
        # Animations come only from codport's own OpenAssetTools build (the XAnimParts
        # passthrough); a stock Unlinker leaves them out, and every weapon then fails to link.
        return WeaponDonor(
            reason=f"dumping {zone}.ff produced no weapons, IWI images, animations or core zombies scripts "
                   "(the Unlinker must be codport's OpenAssetTools build)"
        )
    reflow_notetrack_maps(staging / "weapons")

    (staging / MARKER).write_text(
        json.dumps(
            {
                "version": DONOR_VERSION,
                "zone": zone,
                "patch_zone": patch.name if patch.is_file() else None,
                "asset_types": list(DONOR_ASSET_TYPES),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    if folder.exists():
        shutil.rmtree(folder)
    staging.rename(folder)
    return WeaponDonor(path=folder, built=True)


#: The stock zone ZBarriers are built from. zm_nuked carries no window boards; zm_transit
#: carries both the mystery box (`zmcore_magicbox`) and the wooden window barrier
#: (`zmcore_basicwoodbarrier`), with their board models and animations.
ZBARRIER_DONOR_ZONE = "zm_transit"

#: What a ZBarrier pulls in: the asset, its board models and animations, and what those draw with.
ZBARRIER_ASSET_TYPES: tuple[str, ...] = ("zbarrier", "xmodel", "xanim", "material", "techniqueset", "image")

ZBARRIER_DONOR_VERSION = 1


def ensure_zbarrier_donor(
    unlinker: Path | None,
    runner: Any,
    game_root: Path | None,
    cache_root: Path,
    zone: str = ZBARRIER_DONOR_ZONE,
) -> WeaponDonor:
    """
    A dump of `zone`'s ZBarriers and everything they draw with, built once and cached.

    Black Ops II tears window boards and opens the mystery box only through ZBarrier assets
    (`_zm_blockers`, `_zm_magicbox`); a Black Ops map has neither. Staged and marked like
    `ensure_weapon_donor`, so an interrupted dump is never used.
    """
    folder = Path(cache_root) / "donors" / f"{zone}_zbarrier"
    marker = folder / MARKER
    try:
        recorded = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else {}
    except (OSError, ValueError):
        recorded = {}
    if recorded.get("version") == ZBARRIER_DONOR_VERSION and any((folder / "zbarrier").glob("*")):
        return WeaponDonor(path=folder)

    if unlinker is None or not Path(unlinker).is_file():
        return WeaponDonor(reason="no Unlinker is available to dump the stock zone's ZBarriers")
    source = Path(game_root) / "zone" / "all" / f"{zone}.ff" if game_root else None
    if source is None or not source.is_file():
        return WeaponDonor(reason=f"the stock zone {zone}.ff was not found in the Black Ops II install")

    staging = folder.with_name(f"{folder.name}.partial")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    runner.run(
        [unlinker, "--include-assets", ",".join(ZBARRIER_ASSET_TYPES), "--image-format", "IWI", "-o", staging, source],
        timeout=3600,
        label=f"zbarrier_donor_{zone}",
    )
    if not any((staging / "zbarrier").glob("*")):
        return WeaponDonor(reason=f"dumping {zone}.ff produced no ZBarrier assets")
    (staging / MARKER).write_text(
        json.dumps({"version": ZBARRIER_DONOR_VERSION, "zone": zone,
                    "asset_types": list(ZBARRIER_ASSET_TYPES)}, indent=2),
        encoding="utf-8",
    )
    if folder.exists():
        shutil.rmtree(folder)
    staging.rename(folder)
    return WeaponDonor(path=folder, built=True)


@dataclass
class WeaponDonorSet:
    """Every donor dump a map's weapons are built from, and what each supplies."""

    donors: list[WeaponDonor] = None  # type: ignore[assignment]
    built: dict[str, str] = None  # type: ignore[assignment]
    """weapon -> the stock zone it is built from."""
    unavailable: list[str] = None  # type: ignore[assignment]
    """Names no Black Ops II zone contains; these cannot be built at all."""
    reason: str = ""

    def __post_init__(self) -> None:
        if self.donors is None:
            self.donors = []
        if self.built is None:
            self.built = {}
        if self.unavailable is None:
            self.unavailable = []

    @property
    def ready(self) -> bool:
        return bool(self.donors) and all(d.ready for d in self.donors)

    @property
    def paths(self) -> list[Path]:
        return [d.path for d in self.donors if d.path is not None]


def resolve_weapon_zones(
    names: Iterable[str],
    index: Any,
    game_root: Path | None,
    zone_order: Iterable[str] = DONOR_ZONE_ORDER,
) -> tuple[dict[str, str], list[str]]:
    """
    Which stock zone each weapon can be built from.

    Returns `(weapon -> zone, names no zone contains)`. A weapon is looked for in
    `zone_order`, so a map needing only the core set still dumps zm_nuked alone.

    Names Black Ops II does not have anywhere are returned rather than guessed at: on
    zombie_coast those are Call of the Dead's own arsenal -- the CZ75, Spectre, China Lake,
    crossbow, V-R11, Scavenger, sickle and Matryoshka dolls -- which exist only in Black Ops
    and need porting, not copying.
    """
    wanted = list(dict.fromkeys(names))
    if index is None or game_root is None:
        return {}, wanted

    found: dict[str, str] = {}
    for zone in zone_order:
        remaining = [n for n in wanted if n not in found]
        if not remaining:
            break
        ff = Path(game_root) / "zone" / "all" / f"{zone}.ff"
        if not ff.is_file():
            continue
        listing = index.listing(ff)
        if listing is None:
            continue
        for name in remaining:
            if listing.contains("weapon", name):
                found[name] = zone
    return found, [n for n in wanted if n not in found]


def ensure_weapon_donors(
    names: Iterable[str],
    unlinker: Path | None,
    runner: Any,
    game_root: Path | None,
    cache_root: Path,
    index: Any = None,
) -> WeaponDonorSet:
    """
    Dumps every stock zone the wanted weapons live in, once each, and says what came from where.

    This is `ensure_weapon_donor` widened from one zone to as many as the map needs. The core
    set all lives in zm_nuked, so a map that wants nothing else still costs one dump; a map
    that wants the full zombies arsenal pulls from up to six.
    """
    resolved, unavailable = resolve_weapon_zones(names, index, game_root)
    zones = sorted(set(resolved.values()), key=lambda z: DONOR_ZONE_ORDER.index(z)
                   if z in DONOR_ZONE_ORDER else len(DONOR_ZONE_ORDER))
    if not zones:
        zones = [DONOR_ZONE]

    donors: list[WeaponDonor] = []
    for zone in zones:
        donor = ensure_weapon_donor(unlinker, runner, game_root, cache_root, zone)
        donors.append(donor)
        if not donor.ready:
            return WeaponDonorSet(donors=donors, built={}, unavailable=unavailable,
                                  reason=donor.reason)
    return WeaponDonorSet(donors=donors, built=resolved, unavailable=unavailable)
