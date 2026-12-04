"""
The per-map UI assets a Black Ops II map needs but never contains.

A map fastfile holds the world. It does **not** hold the pictures the game draws
*about* the map -- the minimap, the loading screen -- and those do not live in
the game's shared fastfiles either, because they are per-map. Every stock map
therefore assumes an asset named after it exists somewhere, and a ported map
that does not provide one leaves the engine holding nothing.

The minimap is the dangerous one, because the map's own script asks for it by
name on the very first line of `main()`::

    maps\\mp\\_compass::setupMiniMap( "compass_map_mp_area51" );

Black Ops II registers the result as a config string carrying the material name
and its world bounds -- the shape is visible in any stock map's config-string
table::

    "compass_map_mp_hijacked" 3272.000000 3576.000000 -3904.000000 -3600.000000

Hand that a material the game does not have and the string is built from
nothing. The map then dies in a string walk, `mov bl, byte ptr [esi]` with
`esi` holding 1 rather than an address, reported only as an access violation
reading 0x00000001.

Where these come from
---------------------

The source game has them; they are simply not in the map's fastfile. Black Ops
keeps loose textures in `main/*.iwd`, which are ordinary zip archives, so the
originals are recovered from the user's own installation -- the same place
every other texture in the port comes from. Nothing is downloaded and nothing
ships with this tool.

The material wrapped around each one is a flat 2D UI material, and its shape is
read from the game rather than assumed: Black Ops II's own
`compass_map_mp_hijacked` and `loadscreen_mp_nuketown_2020` are both the
technique set `trivial_9z33feqw`, one clamped `colorMap` at semantic `2D`, and
a `stateBitsEntry` of all -1 except index 2. They differ only in sort key.
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from codport.bo2.schema import AssetType
from codport.core.errors import Category, FindingLog, Severity

#: Technique set every flat 2D UI material in Black Ops II uses.
UI_TECHSET: str = "trivial_9z33feqw"

#: Index 2 is the only technique a `trivial_` shader implements. Every other
#: entry must be -1, meaning "this technique type does not exist here" -- zeros
#: instead claim all 36 exist and crash the game on load.
UI_STATE_BITS_ENTRY_INDEX: int = 2


@dataclass(frozen=True)
class ShellAsset:
    """One image-plus-material pair a map is expected to provide."""

    template: str
    sort_key: int
    purpose: str
    required: bool = False
    """True if a stock map cannot load without it."""
    scrambled_variant: bool = False
    """True if Black Ops II also expects a `_scrambled` companion."""

    def name_for(self, map_name: str) -> str:
        return self.template.format(name=map_name)


#: What Black Ops II expects to find named after the map.
SHELL_ASSETS: tuple[ShellAsset, ...] = (
    ShellAsset(
        "compass_map_{name}",
        sort_key=40,
        purpose="the minimap, requested by name from the map script's first line",
        required=True,
        scrambled_variant=True,
    ),
    ShellAsset(
        "compass_map_{name}_wager",
        sort_key=40,
        purpose="the wager-match minimap, used when xblive_wagermatch is set",
    ),
    ShellAsset(
        "loadscreen_{name}",
        sort_key=4,
        purpose="the loading screen picture, drawn while the map loads",
    ),
)


@dataclass
class ShellResult:
    built: dict[str, str] = field(default_factory=dict)
    """Asset name -> where its pixels came from."""
    missing: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"built": self.built, "missing": self.missing}


# ---------------------------------------------------------------------------
# recovering the original image
# ---------------------------------------------------------------------------


def iwd_archives(game_root: Path) -> list[Path]:
    """The source game's loose-asset archives, newest last.

    Later archives override earlier ones in the engine's search order, so the
    highest-numbered copy of a name is the one the game actually uses.
    """
    main = Path(game_root) / "main"
    if not main.is_dir():
        return []
    return sorted(main.glob("*.iwd"))


def source_iwd_archives(source: str | Path | None) -> list[Path]:
    """
    A custom map's own IWDs: the mod folder beside its fastfiles (`zombie_r4.iwd`,
    `zombie_minecraf_weapons.iwd`). Black Ops' mod tools put the map's images, sounds, raw weapon
    files and script sources there, not in the fastfile; the game mounts them after `main/`.
    """
    if not source:
        return []
    folder = Path(source)
    if folder.is_file():
        folder = folder.parent
    if not folder.is_dir():
        return []
    return sorted({*folder.glob("*.iwd"), *folder.glob("*/*.iwd")})


def all_iwd_archives(game_root: Path | None, source: str | Path | None) -> list[Path]:
    """The install's archives, then the map's own: a later copy of a name wins, as in the engine."""
    stock = iwd_archives(game_root) if game_root else []
    return stock + [a for a in source_iwd_archives(source) if a not in stock]


def find_in_iwds(name: str, archives: Iterable[Path]) -> tuple[Path, str] | None:
    """Locate `images/<name>.iwi` in the archives, preferring the last match."""
    wanted = f"images/{name}.iwi".lower()
    found: tuple[Path, str] | None = None
    for archive in archives:
        try:
            with zipfile.ZipFile(archive) as zf:
                for entry in zf.namelist():
                    if entry.lower() == wanted:
                        found = (archive, entry)
        except (zipfile.BadZipFile, OSError):
            continue
    return found


def extract_iwi(archive: Path, entry: str, destination: Path) -> Path | None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive) as zf:
            destination.write_bytes(zf.read(entry))
    except (zipfile.BadZipFile, KeyError, OSError):
        return None
    return destination


#: OAT ImageConverter's game for each IWI version it reads. World at War writes CoD4's version 6 and
#: the converter has no `--t4`: asked for one it converted nothing, and every World at War image
#: recovered from the archives was lost (Nuketown, 2026-10-05).
IWI_CONVERTER_GAMES: dict[int, str] = {6: "iw3", 8: "iw4", 13: "t5", 27: "t6"}


def iwi_converter_game(iwi: Path, engine: str) -> str:
    """The ImageConverter game for this file: by its own version byte, else the engine's name."""
    try:
        with open(iwi, "rb") as handle:
            head = handle.read(4)
    except OSError:
        head = b""
    if head[:3] == b"IWi" and len(head) == 4 and head[3] in IWI_CONVERTER_GAMES:
        return IWI_CONVERTER_GAMES[head[3]]
    return engine


def iwi_to_dds(toolchain, iwi: Path, engine: str) -> Path | None:
    """
    Convert a source-engine IWI to DDS so the normal texture path can take it.

    The IWI header version differs per engine -- Black Ops writes 0x0D where
    Black Ops II writes 0x1B -- so this cannot be a copy.
    """
    if not toolchain.image_converter.available:
        return None
    exe = toolchain.image_converter.require()
    flag = f"--{iwi_converter_game(iwi, engine)}"
    toolchain.runner.run(
        [exe, flag, iwi.name], cwd=iwi.parent, timeout=120.0, label=f"iwi_{iwi.stem}"
    )
    dds = iwi.with_suffix(".dds")
    return dds if dds.is_file() else None


# ---------------------------------------------------------------------------
# the material
# ---------------------------------------------------------------------------


def ui_material(name: str, image: str, sort_key: int, context: Any) -> dict[str, Any]:
    """
    A flat 2D UI material, shaped like Black Ops II's own.

    The render state comes from whatever the database learned for
    `trivial_9z33feqw`; the fallback below is what the game's own compass and
    loadscreen materials contain, so it is a copy of observed fact rather than
    a guess.
    """
    from codport.bo2.schema import SCHEMAS, T6_STATE_BITS_ENTRY_COUNT

    database = getattr(context, "bo2db", None)
    profile = database.techsets.get(UI_TECHSET) if database else None

    entry = list(profile.state_bits_entry) if profile and profile.state_bits_entry else []
    if len(entry) != T6_STATE_BITS_ENTRY_COUNT or not any(v >= 0 for v in entry):
        entry = [-1] * T6_STATE_BITS_ENTRY_COUNT
        entry[UI_STATE_BITS_ENTRY_INDEX] = 0

    bits = list(profile.state_bits) if profile and profile.state_bits else []
    if not bits:
        bits = [
            {
                "alphaTest": "disabled",
                "blendOpAlpha": "disabled",
                "blendOpRgb": "disabled",
                "colorWriteAlpha": True,
                "colorWriteRgb": True,
                "cullFace": "back",
                "depthTest": "disabled",
                "depthWrite": False,
                "dstBlendAlpha": "zero",
                "dstBlendRgb": "zero",
                "polygonOffset": "offset0",
                "polymodeLine": False,
                "srcBlendAlpha": "one",
                "srcBlendRgb": "one",
            }
        ]

    return SCHEMAS[AssetType.MATERIAL].apply_defaults(
        {
            "techniqueSet": UI_TECHSET,
            "cameraRegion": "none",
            "contents": 1,
            "sortKey": sort_key,
            "stateBits": bits,
            "stateBitsEntry": entry,
            "stateFlags": profile.state_flags if profile and profile.state_flags else 0,
            "textures": [
                {
                    "image": image,
                    "isMatureContent": False,
                    "name": "colorMap",
                    "samplerState": {
                        "clampU": True,
                        "clampV": True,
                        "clampW": True,
                        "filter": "linear",
                        "mipMap": "disabled",
                    },
                    "semantic": "2D",
                }
            ],
        }
    )


# ---------------------------------------------------------------------------
# the stage
# ---------------------------------------------------------------------------


def build_shell_assets(context: Any, zone: Any, findings: FindingLog) -> ShellResult:
    """
    Recover and build the per-map UI assets, and list them in the zone.

    Anything already converted is left alone -- a source map whose fastfile did
    carry its own minimap needs nothing here.
    """
    import json

    from codport.codir.image import CodirImage, Semantic
    from codport.convert.images import ImageConverter

    result = ShellResult()
    workspace = context.workspace
    map_name = workspace.config.source_map or ""
    if not map_name:
        return result
    # Recovered under the source map's names, built under the port's own (build.output_map): Black Ops II
    # asks for `loadscreen_<map>` and the entry script for `compass_map_<map>` by the map it loaded.
    output_name = getattr(workspace.config, "output_map_name", lambda: "")() or map_name

    zone_raw = workspace.zone_raw
    already = {e.name for e in zone.entries if e.asset_type is AssetType.MATERIAL}

    source_game = workspace.config.source_game
    archives = _source_archives(context)
    scratch = workspace.path("shell")
    converter = ImageConverter()

    for shell in SHELL_ASSETS:
        name = shell.name_for(output_name)
        if name in already:
            continue

        dds = _recover_image(shell.name_for(map_name), archives, scratch, context, source_game)
        if dds is None:
            result.missing.append(name)
            required = shell.required and _minimap_requested(context)
            findings.emit(
                "SHELL_ASSET_MISSING",
                Category.MATERIAL,
                Severity.ERROR if required else Severity.WARNING,
                f"{name} could not be recovered: {shell.purpose}",
                source_asset=name,
                likely_cause=(
                    "The source game keeps this outside the map's fastfile and "
                    "no copy was found in its loose archives."
                ),
                suggested_fix=(
                    "Supply the image by hand as an asset replacement, or accept "
                    "that this part of the interface is blank."
                )
                if not required
                else (
                    "The map script asks for this by name; without it the map "
                    "cannot finish loading."
                ),
                auto_repairable=False,
            )
            continue

        image = CodirImage(
            name=name,
            source_game=source_game,
            source_path=str(dds),
            file_path=str(dds),
            semantic=Semantic.UNKNOWN,
            byte_size=dds.stat().st_size,
        )
        converted = converter.convert(image, context)
        findings.extend(converted.findings)
        if converted.value is None or not converted.value.iwi_path:
            result.missing.append(name)
            continue

        payload = ui_material(name, name, shell.sort_key, context)
        path = zone_raw / "materials" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=4), encoding="utf-8")

        zone.add(AssetType.IMAGE, name)
        zone.add(AssetType.MATERIAL, name)
        zone.add(AssetType.TECHNIQUE_SET, UI_TECHSET, reference=True)
        result.built[name] = str(dds)

        if shell.scrambled_variant:
            _write_scrambled(name, zone_raw, zone, context, result)

    _build_script_materials(context, zone, result, archives, scratch, converter, already)

    if result.built:
        findings.emit(
            "SHELL_ASSETS_BUILT",
            Category.MATERIAL,
            Severity.NOTE,
            f"{len(result.built)} per-map interface assets were recovered from "
            "the source game's archives",
            detail={"assets": sorted(result.built)},
        )
    return result


#: HUD materials Black Ops II's engine draws by name in a mode that no zone of that mode carries, built from the
#: source game's own copy like a script-precached icon. Zombies: `waypoint_revive`, the icon over a downed player
#: (CG_RegisterGraphics registers it as the last-stand waypoint in zombies; Black Ops II's zombies zones have only
#: `waypoint_revive_zm`, Black Ops kept it in localized_English_iw00.iwd) -- zombie_coast v162: "No Revive symbol
#: in co op".
ENGINE_HUD_MATERIALS: dict[str, tuple[str, ...]] = {"zm": ("waypoint_revive",)}


def _build_script_materials(context, zone, result, archives, scratch, converter, already) -> None:
    """
    Build the HUD icons a map script precaches but no zone provides, from the source archives.

    Call of the Dead precaches `zom_hud_icon_fuse`, `zom_hud_icon_bottle` and `zom_hud_icon_vril`
    for its Easter egg. They are in no fastfile of either game, only as images in Black Ops'
    `main/iw_29.iwd`. Unrecovered they left zombie_coast v27 with SCR_MISSING_MATERIAL. They get
    the same flat 2D material the minimap does. A name Black Ops II can already supply, or one
    this port converted, is left alone. The engine's own (`ENGINE_HUD_MATERIALS`) are wanted too.
    """
    import re

    from codport.codir.image import CodirImage, Semantic

    package = getattr(context, "package", None)
    scripts = getattr(package, "scripts", None) or {}
    wanted: set[str] = set()
    call = re.compile(r'precacheshader\s*\(\s*"([^"]+)"', re.IGNORECASE)
    for script in scripts.values():
        wanted.update(call.findall(str(getattr(script, "source", "") or "")))
    try:
        wanted.update(ENGINE_HUD_MATERIALS.get(context.workspace.config.gamemode(), ()))
    except (AttributeError, ValueError):
        pass

    database = getattr(context, "bo2db", None)
    converted = context.scratch.get("material_converter")
    have = set(already) | set(result.built)
    have |= set(getattr(converted, "converted", None) or ())
    have |= set(getattr(database, "linkable_materials", None) or ())

    workspace = context.workspace
    for name in sorted(wanted - have):
        if name.startswith("$"):
            continue
        # The material's own colour map when the source carries the material: Five Nights' freddy_jumpscare draws
        # the image freddy_scare, and looking the image up under the material's name found nothing (2026-10-04).
        # Call of the Dead's HUD icons exist only as images, named like the material.
        image_name = name
        source_material = (getattr(package, "materials", None) or {}).get(name)
        for binding in getattr(source_material, "textures", None) or ():
            if binding.image:
                image_name = binding.image
                break
        dds = _recover_image(image_name, archives, scratch, context, workspace.config.source_game)
        if dds is None and image_name != name:
            dds = _recover_image(name, archives, scratch, context, workspace.config.source_game)
        if dds is None:
            continue
        image = CodirImage(
            name=name,
            source_game=workspace.config.source_game,
            source_path=str(dds),
            file_path=str(dds),
            semantic=Semantic.UNKNOWN,
            byte_size=dds.stat().st_size,
        )
        converted_image = converter.convert(image, context)
        if converted_image.value is None or not converted_image.value.iwi_path:
            continue
        path = workspace.zone_raw / "materials" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        import json

        path.write_text(json.dumps(ui_material(name, name, 4, context), indent=4), encoding="utf-8")
        zone.add(AssetType.IMAGE, name)
        zone.add(AssetType.MATERIAL, name)
        zone.add(AssetType.TECHNIQUE_SET, UI_TECHSET, reference=True)
        result.built[name] = str(dds)


def _minimap_requested(context: Any) -> bool:
    """
    Whether any source script really calls setupMiniMap. Unknown scripts count as a call.

    Call of the Dead comments its call out -- `//maps\\_compass::setupMiniMap("menu_map_zombie_coast");`
    -- because zombies has no minimap, so a missing compass image cannot crash it the way it
    crashes a multiplayer map. zombie_coast v27 was blocked on that image all the same.
    """
    import re

    package = getattr(context, "package", None)
    scripts = getattr(package, "scripts", None)
    if not scripts:
        return True
    call = re.compile(r"^[^/\n]*setupminimap\s*\(", re.IGNORECASE | re.MULTILINE)
    return any(call.search(str(getattr(script, "source", "") or "")) for script in scripts.values())


def _source_archives(context: Any) -> list[Path]:
    """The source game's IWD archives, if its install can be located, then the map's own."""
    toolchain = context.toolchain
    engine = context.workspace.config.source_game
    install = getattr(toolchain, "games", {}).get(engine)
    return all_iwd_archives(install.root if install is not None else None,
                            getattr(getattr(context.workspace, "config", None), "source_path", ""))


def _recover_image(
    name: str, archives: list[Path], scratch: Path, context: Any, engine: str
) -> Path | None:
    """Get a DDS for `name`, from the extracted dump or the source archives."""
    extracted = context.workspace.path("extracted", "images", f"{name}.dds")
    if extracted.is_file():
        return extracted

    located = find_in_iwds(name, archives)
    if located is None:
        return None

    archive, entry = located
    iwi = extract_iwi(archive, entry, scratch / f"{name}.iwi")
    if iwi is None:
        return None
    return iwi_to_dds(context.toolchain, iwi, engine)


def source_archives(context: Any) -> list[Path]:
    """The source game's IWD archives, if its install can be located."""
    return _source_archives(context)


def recover_source_image(name: str, archives: list[Path], scratch: Path, context: Any) -> Path | None:
    """A DDS for `name`, from the extracted dump or the source game's own archives."""
    return _recover_image(name, archives, scratch, context, context.workspace.config.source_game)


#: Technique set behind the scrambled minimap, and the two stock images the
#: effect is built from. Read off Black Ops II's own
#: `compass_map_mp_hijacked_scrambled`, which layers them over the map's
#: ordinary compass image -- so no new artwork is needed, only the material.
SCRAMBLED_TECHSET: str = "sw4_2d_compass_map_static_2feeq903"

#: Slot name -> the image bound to it, read off Black Ops II's own
#: `compass_map_mp_hijacked_scrambled`.
#:
#: The slot names are the shader's, not descriptions, and they are nothing like
#: the usual `colorMap`. Writing `colorMap` three times -- which is what the
#: `semantic` field says, and what an earlier version of this copied -- leaves
#: the shader hunting for `CompassMap` in a table that does not contain it,
#: scanning 16-byte entries with no bounds check until it leaves mapped memory.
SCRAMBLED_SLOTS: tuple[tuple[str, str], ...] = (
    ("Lookup2", "tv_lookup"),
    ("BlockNoise", "sam_block_noise"),
    ("CompassMap", ""),  # filled with the map's own compass image
)
SCRAMBLED_OVERLAYS: tuple[str, ...] = ("tv_lookup", "sam_block_noise")


def _write_scrambled(base: str, zone_raw, zone, context, result) -> None:
    """
    Emit the `_scrambled` minimap the scrambler killstreak asks for.

    Its absence is only a warning -- `Could not load material
    "compass_map_mp_area51_scrambled"` -- but every stock map has one, and it
    costs nothing: the material layers two stock images over the compass
    picture already built.
    """
    import json as _json

    from codport.bo2.schema import SCHEMAS, T6_STATE_BITS_ENTRY_COUNT

    name = f"{base}_scrambled"
    entry = [-1] * T6_STATE_BITS_ENTRY_COUNT
    entry[UI_STATE_BITS_ENTRY_INDEX] = 0

    def texture(slot: str, image: str) -> dict:
        return {
            "image": image,
            "isMatureContent": False,
            "name": slot,
            "samplerState": {
                "clampU": True, "clampV": True, "clampW": True,
                "filter": "linear", "mipMap": "disabled",
            },
            # Stock pairs all three of these slots with `colorMap`, not the
            # `2D` the flat UI materials use.
            "semantic": "colorMap",
        }

    payload = SCHEMAS[AssetType.MATERIAL].apply_defaults(
        {
            "techniqueSet": SCRAMBLED_TECHSET,
            "cameraRegion": "none",
            "contents": 1,
            "sortKey": 40,
            "stateBits": ui_material(base, base, 40, context)["stateBits"],
            "stateBitsEntry": entry,
            "textures": [
                texture(slot, image or base) for slot, image in SCRAMBLED_SLOTS
            ],
        }
    )

    path = zone_raw / "materials" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json.dumps(payload, indent=4), encoding="utf-8")

    zone.add(AssetType.MATERIAL, name)
    zone.add(AssetType.TECHNIQUE_SET, SCRAMBLED_TECHSET, reference=True)
    for image in SCRAMBLED_OVERLAYS:
        zone.add(AssetType.IMAGE, image, reference=True)
    result.built[name] = "derived from " + base
