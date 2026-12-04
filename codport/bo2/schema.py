"""
What Black Ops II expects.

Static, verifiable knowledge about the T6 backend: which asset types exist,
what the linker will accept, the hard engine limits, and the things that are
known to fail in ways that produce no error message at all.

Anything in this module is a property of the engine or of OpenAssetTools, not
of a particular map. Map-specific knowledge learned by introspecting the user's
install lives in `db.py` instead.

The `INCOMPATIBILITIES` table is the most valuable part: every entry is a
failure mode that costs hours to diagnose from scratch, because BO2 responds to
most of them with a black screen and a silent log.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any


class AssetType(enum.StrEnum):
    """
    T6 asset types the linker can build, spelled the way a .zone file spells
    them. The zone parser is case-sensitive and unforgiving.
    """

    IMAGE = "image"
    MATERIAL = "material"
    TECHNIQUE_SET = "techniqueset"
    XMODEL = "xmodel"
    XANIM = "xanim"
    FX = "fx"
    SOUND = "sound"
    SOUND_BANK = "soundbank"
    RAWFILE = "rawfile"
    SCRIPT = "script"
    """
    A compiled GSC/CSC script (ScriptParseTree).

    The zone keyword is `script`, not `scriptparsetree`, and the file behind it
    is **compiled T6 bytecode** (magic ``80 47 53 43`` = ``\\x80GSC``), not
    source text. Dumping any stock map shows `script, maps/mp/<map>.gsc`.

    Listing a `.gsc` as RAWFILE instead embeds the source text under an asset
    type the script engine never reads, so the file is effectively absent and
    every function in it reports as `Unresolved external ... at line 1`.
    """
    SCRIPTPARSETREE = "scriptparsetree"
    STRINGTABLE = "stringtable"
    LOCALIZE = "localize"
    MAP_ENTS = "mapents"
    GFXWORLD = "gfxworld"
    COMWORLD = "comworld"
    CLIPMAP = "clipmap"
    LIGHTDEF = "lightdef"
    PHYSPRESET = "physpreset"
    PHYSCONSTRAINTS = "physconstraints"
    WEAPON = "weapon"
    ATTACHMENT = "attachment"
    MENU = "menu"
    FONT = "font"
    VEHICLE = "vehicle"
    TRACER = "tracer"
    FOOTSTEP_TABLE = "footsteptable"
    XGLOBALS = "xglobals"
    DESTRUCTIBLEDEF = "destructibledef"
    ADDON_MAP_ENTS = "addonmapents"
    ZBARRIER = "zbarrier"
    """A zombies barrier or mystery box: board models, tear and repair animations."""


#: Asset types codport can actually generate for BO2 today, and how.
#: Being explicit here is what keeps the UI honest about scope.
BUILDABLE: dict[AssetType, str] = {
    AssetType.IMAGE: "DDS re-encoded to IWI via OpenAssetTools ImageConverter",
    AssetType.MATERIAL: "OAT material JSON with a matched stock technique set",
    AssetType.XMODEL: "OAT xmodel JSON referencing GLB level-of-detail meshes",
    AssetType.SCRIPT: "translated GSC compiled to T6 bytecode via gsc-tool",
    AssetType.RAWFILE: "vision files, configs and other verbatim raw assets",
    AssetType.STRINGTABLE: "CSV written directly",
    AssetType.LOCALIZE: "localize entries written directly",
    AssetType.MAP_ENTS: "entity list re-emitted in Radiant key/value syntax",
}

#: Asset types that exist in BO2 but which this tool deliberately does not
#: fabricate, with the reason. The reason is shown in the UI next to the
#: affected source assets rather than hidden in documentation.
NOT_BUILDABLE: dict[AssetType, str] = {
    AssetType.TECHNIQUE_SET: (
        "T6 shaders are compiled bytecode and no T6 shader compiler exists. "
        "Technique sets must be referenced from the game's own fastfiles, "
        "never rebuilt."
    ),
    AssetType.GFXWORLD: (
        "GfxWorld is BSP-compiler output. Black Ops II never received official "
        "mod tools and no public T6 world compiler exists, so visible world "
        "geometry is re-expressed as static xmodels instead."
    ),
    AssetType.CLIPMAP: (
        "ClipMap is compiler output for the same reason as GfxWorld. Collision "
        "is carried per-model or emitted as a .map for the user to compile."
    ),
    AssetType.COMWORLD: "Compiler output; the lighting it carries is translated into entities instead.",
    AssetType.XANIM: (
        "The T6 XAnim binary layout is not writable by OpenAssetTools. "
        "Animations are reported and left to be re-authored."
    ),
    AssetType.SOUND_BANK: (
        "T6 sound banks are a proprietary container; aliases are emitted but "
        "waveforms must be supplied through the user's own sound pipeline."
    ),
    AssetType.WEAPON: "Weapon files reference animation and attachment graphs that do not port.",
}


@dataclass(slots=True)
class Limit:
    """One hard engine limit."""

    name: str
    value: int
    applies_to: str
    consequence: str
    can_work_around: bool = False
    workaround: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "value": self.value,
            "applies_to": self.applies_to,
            "consequence": self.consequence,
            "can_work_around": self.can_work_around,
            "workaround": self.workaround,
        }


#: Verified against OpenAssetTools, which reports both xmodel limits directly.
LIMITS: tuple[Limit, ...] = (
    Limit(
        "max_vertices_per_lod", 65535, "xmodel LOD",
        "The linker refuses the model outright.",
        can_work_around=True,
        workaround=(
            "Split the mesh into several xmodels spawned at the same origin. "
            "The budget is per model, so an N-way split multiplies it. This "
            "limit binds before the face limit in practice, because UV seams "
            "and split normals duplicate vertices."
        ),
    ),
    Limit(
        "max_faces_per_surface", 65535, "xmodel surface",
        "The linker refuses the model outright.",
        can_work_around=True,
        workaround="Split the surface, or assign part of it a second material.",
    ),
    Limit(
        "max_lods", 4, "xmodel",
        "LODs past the fourth are dropped.",
        can_work_around=True,
        workaround="Keep the four most distinct LODs and discard the rest.",
    ),
    Limit(
        "max_surfaces_per_lod", 32, "xmodel LOD",
        "Surfaces past the limit are dropped silently.",
        can_work_around=True,
        workaround="Merge surfaces that share a material.",
    ),
)


@dataclass(slots=True)
class Incompatibility:
    """
    A known way to produce a broken BO2 mod.

    `silent` marks the ones that fail with no log output at all -- those are
    the expensive ones, and the validator treats them as errors rather than
    warnings precisely because the game will not tell the user.
    """

    code: str
    title: str
    detail: str
    remedy: str
    silent: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "title": self.title,
            "detail": self.detail,
            "remedy": self.remedy,
            "silent": self.silent,
        }


INCOMPATIBILITIES: tuple[Incompatibility, ...] = (
    Incompatibility(
        "ZONE_NAME_MISMATCH",
        "Fastfile zone name must match the name the game loads it as",
        "A fastfile embeds its own zone name. Plutonium loads "
        "mods/<folder>/mod.ff and asks the engine for the fastfile 'mod'. "
        "Building the project under any other name produces a zone whose "
        "internal name disagrees with the request.",
        "Build the zone project as 'mod'.",
        silent=True,
    ),
    Incompatibility(
        "EMBEDDED_SHARED_TECHSET",
        "Never embed a shared technique set",
        "Shared technique sets such as mc_sw4_3d_char_cloth_4z8fq5wu are used "
        "by many stock materials. Embedding a rebuilt copy overrides the "
        "game's own copy globally.",
        "Mark the techset as a reference with a double comma in the .zone "
        "(techniqueset,,name) and pass --load <game>/zone/all/common_mp.ff so "
        "the linker can resolve it.",
        silent=True,
    ),
    Incompatibility(
        "UNCOMPRESSED_DDS",
        "DDS input must be block compressed",
        "Pillow's default DDS output is uncompressed ARGB with no FourCC. "
        "ImageConverter rejects it.",
        "Encode as DXT5 (or DXT1 where alpha is not needed) before conversion.",
    ),
    Incompatibility(
        "SCRIPT_MODEL_NOT_SOLID",
        "Spawned script_models are not solid to players",
        "A model spawned from script has no collision against players by "
        "default. Every stock use of setContents turns solidity off, so the "
        "value that turns it on is unproven.",
        "Place invisible solid brush geometry, or accept that world models "
        "spawned this way are walk-through.",
    ),
    Incompatibility(
        "STALE_FASTFILE_NEARBY",
        "Unlinker reports bogus inflate errors when a stale mod.ff is nearby",
        "Verification runs pick up an older fastfile in the same folder and "
        "report corruption that is not there.",
        "Verify built fastfiles in a clean, empty directory.",
    ),
    Incompatibility(
        "LOOSE_IWI_REQUIRED",
        "Textures should also ship as loose .iwi",
        "Working BO2 map mods keep image headers in the fastfile and the "
        "pixel data in mods/<folder>/images/. A fastfile-only build can "
        "unlink with 'Could not find data for image'.",
        "Copy every converted .iwi next to the mod as well as into the zone.",
    ),
)


#: Length of a T6 material's `stateBitsEntry` array.
#:
#: This is an engine constant, not a convention, and it differs between
#: generations: Black Ops uses 130 entries, Black Ops II uses 36. Emitting a
#: T5-length array produces a material the T6 loader rejects. Verified against
#: all 1395 materials in Black Ops II's common_mp.ff -- every one is exactly 36.
T6_STATE_BITS_ENTRY_COUNT = 36

#: The technique index a plain material uses when nothing better is known.
#:
#: Index 2 is the single non-negative entry in the most common stateBitsEntry
#: pattern in Black Ops II -- 450 of 1395 stock materials use exactly
#: [-1, -1, 0, -1 x33]. Used only as a fallback; the learned per-techset
#: pattern is always preferred.
T6_DEFAULT_TECHNIQUE_INDEX = 2

#: Default `layeredSurfaceTypes`. Observed on 1144 of 1395 stock materials.
T6_DEFAULT_LAYERED_SURFACE_TYPES = 536870912


@dataclass
class AssetSchema:
    """Field-level expectations for one BO2 asset type."""

    asset_type: AssetType
    required: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()
    defaults: dict[str, Any] = field(default_factory=dict)
    references: tuple[str, ...] = ()
    """Fields whose values name other assets."""

    def validate(self, payload: dict[str, Any]) -> list[str]:
        return [f"missing required field {f!r}" for f in self.required if f not in payload]

    def apply_defaults(self, payload: dict[str, Any]) -> dict[str, Any]:
        out = dict(self.defaults)
        out.update(payload)
        if self.asset_type is AssetType.MATERIAL:
            for table in ("constants", "textures"):
                if isinstance(out.get(table), list):
                    out[table] = sorted(out[table], key=material_entry_hash)
        return out


def r_hash_string(name: str, value: int = 0) -> int:
    """R_HashString: the name hash material constants, textures and shader arguments are keyed by."""
    for ch in name:
        value = ((33 * value) ^ (ord(ch) | 0x20)) & 0xFFFFFFFF
    return value


def material_entry_hash(entry: dict[str, Any]) -> int:
    """
    The hash a material constant or texture is stored under, which orders its table.

    Black Ops II binds a pass's material arguments by walking the material's table forward from
    the last match (t6zm.exe r5346: constants 0x77c248, 32-byte entries; textures 0x77c150, 16-byte
    entries) with no bound, and the arguments come in ascending hash order. So both tables must be
    sorted ascending by hash, as every stock material is. zombie_coast v46's sea had its constants in
    name order: after waterNormalScrollSpeed the search for waterLoNormalScroll ran off the table and
    the renderer faulted at 0x77c253.
    """
    if entry.get("nameHash") is not None:
        return int(entry["nameHash"])
    return r_hash_string(str(entry.get("name") or ""))


#: Schemas for what codport writes. Field names follow the OpenAssetTools
#: JSON schemas, which are the actual contract the linker enforces.
SCHEMAS: dict[AssetType, AssetSchema] = {
    AssetType.XMODEL: AssetSchema(
        asset_type=AssetType.XMODEL,
        required=("_game", "_type", "_version", "lods"),
        optional=("collLod", "flags", "rootBoneName", "type",
                  "lightingOriginOffset", "lightingOriginRange",
                  # codport OAT fork: the source model's own collision surfaces,
                  # which is what a Black Ops II static model collides through.
                  "contents", "collSurfs"),
        defaults={
            "$schema": "http://openassettools.dev/schema/xmodel.v1.json",
            "_game": "t6",
            "_type": "xmodel",
            "_version": 2,
            "type": "rigid",
            "flags": 0,
            "collLod": -1,
            "lightingOriginRange": 0.0,
            "lightingOriginOffset": {"x": 0.0, "y": 0.0, "z": 0.0},
        },
    ),
    AssetType.MATERIAL: AssetSchema(
        asset_type=AssetType.MATERIAL,
        # Verified against all 1395 materials in Black Ops II's common_mp.ff:
        # every one carries exactly these keys. The T6 loader is strict, and a
        # missing key fails the whole material with
        # "Failed to parse json of material: key '...' not found".
        required=(
            "_game", "_type", "_version", "cameraRegion", "constants",
            "contents", "gameFlags", "layeredSurfaceTypes", "sortKey",
            "stateBits", "stateBitsEntry", "stateFlags", "surfaceFlags",
            "surfaceTypeBits", "techniqueSet", "textureAtlas", "textures",
        ),
        optional=("thermalMaterial",),
        defaults={
            "$schema": "http://openassettools.dev/schema/material.v1.json",
            "_game": "t6",
            "_type": "material",
            "_version": 1,
            "cameraRegion": "lit",
            "constants": [],
            "contents": 1,
            "gameFlags": [],
            # 536870912 is the value on 1144 of 1395 stock materials.
            "layeredSurfaceTypes": T6_DEFAULT_LAYERED_SURFACE_TYPES,
            "sortKey": 4,
            "stateFlags": 0,
            "surfaceFlags": 0,
            "surfaceTypeBits": 0,
            "textureAtlas": {"columns": 1, "rows": 1},
        },
        references=("techniqueSet", "textures"),
    ),
}


def limit(name: str) -> Limit | None:
    for l in LIMITS:
        if l.name == name:
            return l
    return None


def incompatibility(code: str) -> Incompatibility | None:
    for i in INCOMPATIBILITIES:
        if i.code == code:
            return i
    return None


def describe_capabilities() -> dict[str, Any]:
    """What the BO2 backend can and cannot do. Rendered on the Dashboard."""
    return {
        "buildable": {str(k): v for k, v in BUILDABLE.items()},
        "not_buildable": {str(k): v for k, v in NOT_BUILDABLE.items()},
        "limits": [l.to_dict() for l in LIMITS],
        "incompatibilities": [i.to_dict() for i in INCOMPATIBILITIES],
    }
