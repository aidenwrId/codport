"""
The BO2 compatibility database.

The spec calls for a database describing what Black Ops II expects. The
interesting question is where that description comes from. Hardcoding a table
of technique-set names would be inventing data: T6 techset names carry a hashed
suffix (`mc_sw4_3d_char_cloth_4z8fq5wu`) and no published list is complete or
verifiable.

So the database is **learned by introspecting the user's own Black Ops II
installation**. Unlinker reads the game's stock fastfiles, and every stock
material is a labelled example pairing a technique set with the texture
semantics and render state it is actually used with. A few thousand of those
give a genuine, checkable picture of what BO2 can express -- and it is
automatically correct for whatever version of the game the user has.

Nothing is downloaded and nothing is redistributed. The database is derived
from files already on the user's disk and cached locally.

Without a BO2 install the tool still runs, using `SEED_TECHSETS` -- a small set
of names observed in stock content. That path is flagged as degraded
everywhere, because a matcher choosing between eight candidates is not the same
product as one choosing between nine hundred.
"""

from __future__ import annotations

import json
import shutil
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from codport.codir.entity import CLASSNAME_ROLES
from codport.codir.material import (
    BlendMode,
    Semantic,
    SurfaceClass,
    classify_blend,
    classify_surface,
    normalise_semantic,
)
from codport.core.interfaces import NullProgress
from codport.core.toolchain import Toolchain

#: The learner's output format. A cache written by an older learner is rebuilt on load.
#:   2 -- stock blend modes classified in OpenAssetTools' spelling (codir.material.classify_blend);
#:        version 1 read every blended stock material with an alpha test as alpha-tested.
#:   3 -- each technique set's sampled texture semantics, read off its definition
#:        (TechsetProfile.sampled_semantics).
DATABASE_VERSION = 3

#: Fastfiles worth introspecting, in priority order. `common_mp` and
#: `common_zm` hold the shared technique sets that a mod is allowed to
#: reference, which is exactly the set we want to match against.
INTROSPECT_ZONES: tuple[str, ...] = (
    "zone/all/common_mp.ff",
    "zone/all/common_zm.ff",
    "zone/all/common.ff",
    "zone/all/common_patch_mp.ff",
    "zone/all/code_post_gfx_mp.ff",
    "zone/all/code_post_gfx_zm.ff",
    "zone/all/code_pre_gfx_mp.ff",
    "zone/all/code_pre_gfx_zm.ff",
    # Map zones carry the bulk of the gameplay script vocabulary, which is what
    # makes the include and symbol sets rich enough to be worth checking
    # against. Two are enough; scanning every map would take far longer for
    # very little additional coverage.
    "zone/all/zm_transit.ff",
    "zone/all/mp_nuketown_2020.ff",
)

#: What `Unlinker --list` calls a light definition.
#:
#: Two spellings, because this toolchain runs two OpenAssetTools builds: the
#: public release names the pool `lightdef`, the vendored world-capable fork
#: names it `gfxlightdef`. The database is built with whichever `Unlinker` is
#: configured, so matching only one silently learns nothing -- which is not a
#: missing optimisation here but a `light` entity shipped with a definition the
#: game cannot load, and an access violation during level init.
LIGHTDEF_KINDS: frozenset[str] = frozenset({"lightdef", "gfxlightdef"})

#: Minimal fallback, used only when no BO2 install is configured. Every entry
#: is a technique set observed in stock Black Ops II content.
SEED_TECHSETS: dict[str, dict[str, Any]] = {
    "mc_sw4_3d_char_cloth_4z8fq5wu": {
        "semantics": ["color", "normal", "specular"],
        "blend": "opaque",
        "surface": "model",
    },
    "mc_unlit_blend_588ewzff": {
        "semantics": ["color"],
        "blend": "blend",
        "surface": "model",
    },
    "trivial_9z33feqw": {"semantics": [], "blend": "opaque", "surface": "unknown"},
    "wc_unlit_9z33feqw": {"semantics": ["color"], "blend": "opaque", "surface": "world"},
}


@dataclass
class TechsetProfile:
    """
    One BO2 technique set, described by how the game itself uses it.

    Everything here is counted from real stock materials, so `usage` doubles as
    a prior: a techset used by four hundred materials is a far safer landing
    spot than one used by two.
    """

    name: str
    usage: int = 0
    semantics: Counter = field(default_factory=Counter)
    """Texture semantics seen on materials using this techset."""
    blends: Counter = field(default_factory=Counter)
    surfaces: Counter = field(default_factory=Counter)
    camera_regions: Counter = field(default_factory=Counter)
    sort_keys: Counter = field(default_factory=Counter)
    two_sided: int = 0
    decal: int = 0
    example_materials: list[str] = field(default_factory=list)

    state_bits_entry: list[int] = field(default_factory=list)
    """
    The technique index table this technique set requires.

    A property of the TECHNIQUE SET, not of the material: 140 of Black Ops II's
    141 technique sets have exactly one pattern across every material that uses
    them. `-1` means "this technique type does not exist here".

    Writing zeros instead tells the engine all 36 technique types exist and
    share stateBits[0]. The engine then builds draw calls for techniques the
    shader does not have, and Direct3D rejects them with
    E_INVALIDARG (0x80070057) the moment the fastfile loads.
    """

    state_bits: list[dict] = field(default_factory=list)
    """
    The render states the index table points into.

    Taken verbatim from a stock material. The count must match what the index
    table references, or an entry indexes out of bounds.
    """

    state_flags: int | None = None
    """Material state flags; consistent per techset for 118 of 141 techsets."""

    constants: list[dict] = field(default_factory=list)
    """
    The shader constants materials using this technique set must carry.

    A property of the TECHNIQUE SET, exactly like `state_bits_entry`. Across
    2117 stock materials spanning 265 technique sets, **207 always carry
    constants and not one is inconsistent** -- a technique set needs them for
    every material using it, or for none.

    An empty list where the shader expects one is not a missing tint. The
    engine looks the constant up by name hash and searches the table in 32-byte
    strides (`MaterialConstantDef` is `uint nameHash; char name[12];
    float literal[4]`) **with no bounds check**, so an absent constant runs the
    search off the end of a null or short table. The result is `0xC0000005`
    reading address 0, raised long after the map has loaded -- when something
    using that material is first drawn.
    """

    contents_values: Counter = field(default_factory=Counter)
    surface_flags_values: Counter = field(default_factory=Counter)
    """
    Surface content and flag words seen on this technique set's materials.

    Less uniform than the render state -- 238 and 215 of 265 technique sets
    respectively -- because they also encode per-material surface type and
    collision contents. Used only as a default where the source says nothing,
    which still beats the constants `1` and `0`: a skybox needs `contents 4`
    and `surfaceFlags 393264`, and with zeros it renders as a black void.
    """

    texture_slots: Counter = field(default_factory=Counter)
    """
    The texture slot names this technique set's shader binds, counted.

    The `name` of a texture is the **shader's slot**, not a description: a
    material's textures are searched by a hash of it. Black Ops II's own
    materials show the slot set is a property of the technique set --
    `mc_lit_sm_r0c0d0n0s0_qwq4q449` always has
    `colorMap, detailMap, normalMap, specularMap`, and
    `sw4_2d_compass_map_static_2feeq903` always has
    `BlockNoise, CompassMap, Lookup2`, which are not semantic names at all.

    Emitting the wrong set is the same unbounded-search failure as a missing
    constant. `MaterialTextureDef` is 16 bytes, the engine scans for the hash
    it wants with no bounds check, and a slot the shader expects but the
    material lacks runs the search off the end of the table -- an access
    violation the first time the material is drawn.
    """

    slot_semantics: dict = field(default_factory=dict)
    """
    Texture slot name -> the semantic Black Ops II pairs it with.

    The two are NOT the same string. The engine's semantic is an enum it uses
    to decide how to sample; the slot name is what the shader looks up. Stock
    materials pair `colorDetailMap` with the semantic `color10Map`,
    `radiantDiffuseMap` with `colorMap`, and `Normal_Map` with `normalMap`.
    Writing the slot name into the semantic field invents an enum value that
    does not exist.
    """

    sampled_semantics: list[str] | None = None
    """
    The semantics of the slots this technique set's shaders actually sample, read off its own
    technique arguments (material pixel samplers, by slot-name hash); None when its definition
    was not available.

    What stock materials *bind* is not what the shader *reads*: `mc_lit_sm_r0c0s0_12zz9q21`'s one
    stock material binds a normal map the shader never samples, so it "matched" colour + normal +
    specular sources and won them over `mc_lit_sm_r0c0n0s0` -- zombie_coast's mystery box, desk
    and frosted windows lost their normal maps (v50).
    """

    def semantic_for(self, slot: str, default: str = "colorMap") -> str:
        return self.slot_semantics.get(slot, default)

    def dominant_camera_region(self, default: str = "lit") -> str:
        """
        The camera region this technique set's materials use.

        263 of 265 technique sets use exactly one, so this is effectively a
        property of the set. It matters: a skybox is `emissiveOpaque`, and
        calling it `lit` asks the engine to light the sky.
        """
        if not self.camera_regions:
            return default
        return self.camera_regions.most_common(1)[0][0] or default

    def dominant_contents(self) -> int | None:
        if not self.contents_values:
            return None
        try:
            return int(self.contents_values.most_common(1)[0][0])
        except (TypeError, ValueError):
            return None

    def dominant_surface_flags(self) -> int | None:
        if not self.surface_flags_values:
            return None
        try:
            return int(self.surface_flags_values.most_common(1)[0][0])
        except (TypeError, ValueError):
            return None

    def required_slots(self) -> list[str]:
        """The slot set the shader expects, as most stock materials spell it."""
        if not self.texture_slots:
            return []
        best = self.texture_slots.most_common(1)[0][0]
        return list(best) if isinstance(best, tuple) else []

    # ---- derived views the matcher scores against ------------------------

    def dominant_semantics(self, threshold: float = 0.5) -> set[Semantic]:
        """Semantics present on at least `threshold` of this techset's uses."""
        if not self.usage:
            return set()
        return {
            Semantic(s)
            for s, n in self.semantics.items()
            if n / self.usage >= threshold and self._sampled(s)
        }

    def all_semantics(self) -> set[Semantic]:
        return {Semantic(s) for s in self.semantics if self._sampled(s)}

    def _sampled(self, semantic: str) -> bool:
        return self.sampled_semantics is None or semantic in self.sampled_semantics

    def dominant_blend(self) -> BlendMode:
        if not self.blends:
            return BlendMode.OPAQUE
        return BlendMode(self.blends.most_common(1)[0][0])

    def dominant_surface(self) -> SurfaceClass:
        if not self.surfaces:
            return SurfaceClass.UNKNOWN
        return SurfaceClass(self.surfaces.most_common(1)[0][0])

    @property
    def two_sided_ratio(self) -> float:
        return self.two_sided / self.usage if self.usage else 0.0

    @property
    def decal_ratio(self) -> float:
        return self.decal / self.usage if self.usage else 0.0

    def observe(
        self,
        semantics: Iterable[Semantic],
        blend: BlendMode,
        surface: SurfaceClass,
        camera_region: str,
        sort_key: int,
        two_sided: bool,
        decal: bool,
        material_name: str,
        state_bits_entry: list[int] | None = None,
        state_bits: list[dict] | None = None,
        state_flags: int | None = None,
        constants: list[dict] | None = None,
        texture_slots: tuple[str, ...] | None = None,
        slot_semantics: dict | None = None,
        contents: int | None = None,
        surface_flags: int | None = None,
    ) -> None:
        self.usage += 1
        for s in semantics:
            self.semantics[str(s)] += 1
        self.blends[str(blend)] += 1
        self.surfaces[str(surface)] += 1
        self.camera_regions[camera_region] += 1
        self.sort_keys[str(sort_key)] += 1
        self.two_sided += int(two_sided)
        self.decal += int(decal)
        if len(self.example_materials) < 5:
            self.example_materials.append(material_name)

        # First observation wins: these are techset properties, so any material
        # using it is a valid template.
        if not self.state_bits_entry and state_bits_entry:
            self.state_bits_entry = list(state_bits_entry)
        if not self.state_bits and state_bits:
            self.state_bits = [dict(b) for b in state_bits]
        if self.state_flags is None and state_flags is not None:
            self.state_flags = state_flags
        if not self.constants and constants:
            self.constants = [dict(c) for c in constants]
        if texture_slots:
            self.texture_slots[tuple(texture_slots)] += 1
        for slot, semantic in (slot_semantics or {}).items():
            self.slot_semantics.setdefault(slot, semantic)
        if contents is not None:
            self.contents_values[str(contents)] += 1
        if surface_flags is not None:
            self.surface_flags_values[str(surface_flags)] += 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "usage": self.usage,
            "semantics": dict(self.semantics),
            "blends": dict(self.blends),
            "surfaces": dict(self.surfaces),
            "camera_regions": dict(self.camera_regions),
            "sort_keys": dict(self.sort_keys),
            "two_sided": self.two_sided,
            "decal": self.decal,
            "example_materials": self.example_materials,
            "state_bits_entry": self.state_bits_entry,
            "state_bits": self.state_bits,
            "state_flags": self.state_flags,
            "constants": self.constants,
            "texture_slots": {"|".join(k): v for k, v in self.texture_slots.items()},
            "slot_semantics": self.slot_semantics,
            "contents_values": dict(self.contents_values),
            "surface_flags_values": dict(self.surface_flags_values),
            "sampled_semantics": self.sampled_semantics,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TechsetProfile":
        p = cls(name=d["name"], usage=d.get("usage", 0))
        p.semantics = Counter(d.get("semantics") or {})
        p.blends = Counter(d.get("blends") or {})
        p.surfaces = Counter(d.get("surfaces") or {})
        p.camera_regions = Counter(d.get("camera_regions") or {})
        p.sort_keys = Counter(d.get("sort_keys") or {})
        p.two_sided = d.get("two_sided", 0)
        p.decal = d.get("decal", 0)
        p.example_materials = list(d.get("example_materials") or [])
        p.state_bits_entry = list(d.get("state_bits_entry") or [])
        p.state_bits = [dict(b) for b in (d.get("state_bits") or [])]
        p.state_flags = d.get("state_flags")
        p.constants = list(d.get("constants") or [])
        p.slot_semantics = dict(d.get("slot_semantics") or {})
        p.contents_values = Counter(d.get("contents_values") or {})
        p.surface_flags_values = Counter(d.get("surface_flags_values") or {})
        p.texture_slots = Counter(
            {tuple(k.split("|")): v for k, v in (d.get("texture_slots") or {}).items()}
        )
        sampled = d.get("sampled_semantics")
        p.sampled_semantics = list(sampled) if sampled is not None else None
        return p

    def learn_sampled_semantics(self, techset: dict[str, Any]) -> None:
        """Set `sampled_semantics` from this set's dumped definition."""
        from codport.bo2.schema import r_hash_string
        from codport.validate.output_audit import techset_material_arguments

        hashes = techset_material_arguments(techset)["textures"]
        slots = set(self.slot_semantics) | {s for key in self.texture_slots for s in key if s}
        sampled = {
            str(normalise_semantic(self.slot_semantics.get(slot) or slot))
            for slot in slots
            if r_hash_string(slot) in hashes
        }
        sampled.discard(str(Semantic.UNKNOWN))
        self.sampled_semantics = sorted(sampled)


@dataclass
class Bo2Database:
    """Everything learned about the destination engine."""

    built_from: list[str] = field(default_factory=list)
    built_at: float = 0.0
    game_root: str = ""
    degraded: bool = True
    """True when this is the seed fallback rather than a real introspection."""

    techsets: dict[str, TechsetProfile] = field(default_factory=dict)
    stock_materials: dict[str, str] = field(default_factory=dict)
    """
    Material name -> technique set, across every zone scanned.

    Used to answer "what shader does Black Ops II use for a material of this
    name", which is worth knowing from any zone. NOT a statement that the
    material can be referenced -- see `linkable_materials`.
    """

    linkable_materials: set[str] = field(default_factory=set)
    """
    Materials Black Ops II can supply **at link time**.

    The same distinction as `stock_images`, and it matters for the same reason:
    a material that exists only inside some map's own fastfile cannot be
    referenced by a mod, and pretending otherwise produces an unresolvable
    reference that fails the build.
    """
    stock_images: set[str] = field(default_factory=set)
    """
    Images Black Ops II can supply **at link time**.

    Deliberately narrower than "every image Black Ops II has". An asset is only
    usable as a zone reference if it lives in one of the fastfiles the linker
    loads (see `Toolchain.LOAD_ZONES`). A texture that exists in some map's own
    fastfile is real, but referencing it produces a reference the linker cannot
    resolve -- which fails the whole build. So only assets from loadable zones
    are recorded here, even though more zones are scanned for material learning.
    """
    stock_fx: set[str] = field(default_factory=set)
    """
    Effects Black Ops II contains in its loadable zones.

    FX definitions cannot be decoded or authored by any public tool, so a
    ported effect can only ever be *substituted* with one of Black Ops II's
    own. Effect path conventions survived between generations
    (`impacts/fx_flesh_hit_splat` exists in both Black Ops and Black Ops II),
    which makes matching genuinely effective rather than a guess.
    """

    stock_sounds: set[str] = field(default_factory=set)
    """
    Sound alias names Black Ops II ships.

    Read from the alias CSVs inside the game's sound banks. Only *map* zones
    carry real alias rows -- the shared zones dump a header and nothing else,
    which is why the catalogue is built from map fastfiles.
    """

    sound_ubiquity: dict[str, int] = field(default_factory=dict)
    """
    Alias name -> how many sound banks define it.

    Aliases are loaded per map, so one that appears in several banks is far
    more likely to be resident whatever map the mod runs on. The matcher
    prefers those.
    """

    linkable_models: set[str] = field(default_factory=set)
    """
    Models Black Ops II can supply **at link time**.

    The same loadable-zone restriction as `linkable_materials`. This is what lets
    a script keep precaching one of the game's own models instead of that reading
    as a missing asset: `tag_origin` is named by almost every map script and is
    not something a port should have to supply.
    """

    stock_collision_models: set[str] = field(default_factory=set)
    """
    Black Ops II's stock invisible collision primitives
    (`collision_clip_*`, `collision_geo_*`).

    These are how a mod makes geometry solid without a BSP compiler.
    """

    linkable_lightdefs: set[str] = field(default_factory=set)
    """
    Light definitions a `light` entity may name in its `def` key.

    Same loadable-zone restriction as `linkable_materials`, and it bites hard
    here: Black Ops II keeps almost every `gfxlightdef` inside an individual
    map's fastfile -- `white_light` and `gobo_fluorescent_light` are in
    `mp_dockside.ff` -- so a custom map cannot reach them. Only
    `code_post_gfx_mp`/`_zm` carry one, `light_dynamic`, and those zones are
    always loaded.

    This matters because a `light` entity naming a definition the game cannot
    load does not degrade, it **aborts the level**: the engine's `makelight`
    never turns the entity into a light, and the script that follows up with
    `MakeMixerLight` dies with an access violation. OpenAssetTools has zone
    code for `GfxLightDef` but no T6 loader or dumper, so one cannot be built
    into the port either.
    """

    entity_classnames: set[str] = field(default_factory=set)
    surface_types: set[str] = field(default_factory=set)

    script_symbols: set[str] = field(default_factory=set)
    """
    Every identifier appearing in Black Ops II's own scripts.

    Read from the symbol tables of the game's compiled scripts, so it mixes
    definitions, call sites and literals. That makes it the right answer to
    "is this name part of Black Ops II's script vocabulary", and the wrong
    answer to "is this name a function BO2 defines" -- the translator only
    asks the first question.
    """
    script_includes: set[str] = field(default_factory=set)
    """Include paths that exist in Black Ops II, e.g. maps\\mp\\zombies\\_zm."""

    # ---- queries ---------------------------------------------------------

    def has_techset(self, name: str) -> bool:
        return name in self.techsets

    def techset_names(self) -> list[str]:
        return sorted(self.techsets)

    def most_used(self, n: int = 20) -> list[TechsetProfile]:
        return sorted(self.techsets.values(), key=lambda p: -p.usage)[:n]

    def supports_classname(self, classname: str) -> bool:
        """
        Does BO2 have this entity class?

        Falls back to the static role table when the database is degraded, so
        an answer is always available -- but `degraded` tells the caller how
        much to trust it.
        """
        if self.entity_classnames:
            return classname in self.entity_classnames
        return classname in CLASSNAME_ROLES

    def stats(self) -> dict[str, Any]:
        return {
            "degraded": self.degraded,
            "built_at": self.built_at,
            "built_from": self.built_from,
            "game_root": self.game_root,
            "techsets": len(self.techsets),
            "stock_materials": len(self.stock_materials),
            "linkable_materials": len(self.linkable_materials),
            "stock_images": len(self.stock_images),
            "stock_fx": len(self.stock_fx),
            "stock_sounds": len(self.stock_sounds),
            "linkable_models": len(self.linkable_models),
            "stock_collision_models": len(self.stock_collision_models),
            "linkable_lightdefs": len(self.linkable_lightdefs),
            "entity_classnames": len(self.entity_classnames),
            "surface_types": len(self.surface_types),
            "script_symbols": len(self.script_symbols),
            "script_includes": len(self.script_includes),
            "total_material_observations": sum(p.usage for p in self.techsets.values()),
        }

    def knows_symbol(self, name: str) -> bool | None:
        """
        Does this identifier appear anywhere in Black Ops II's scripts?

        Returns None when no script data was learned, which callers must treat
        as "unknown" rather than as "no".
        """
        if not self.script_symbols:
            return None
        return name.lower() in self.script_symbols

    # ---- persistence -----------------------------------------------------

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": DATABASE_VERSION,
            "built_from": self.built_from,
            "built_at": self.built_at,
            "game_root": self.game_root,
            "degraded": self.degraded,
            "techsets": {k: v.to_dict() for k, v in self.techsets.items()},
            "stock_materials": self.stock_materials,
            "linkable_materials": sorted(self.linkable_materials),
            "stock_images": sorted(self.stock_images),
            "stock_fx": sorted(self.stock_fx),
            "stock_sounds": sorted(self.stock_sounds),
            "sound_ubiquity": self.sound_ubiquity,
            "linkable_models": sorted(self.linkable_models),
            "stock_collision_models": sorted(self.stock_collision_models),
            "linkable_lightdefs": sorted(self.linkable_lightdefs),
            "entity_classnames": sorted(self.entity_classnames),
            "surface_types": sorted(self.surface_types),
            "script_symbols": sorted(self.script_symbols),
            "script_includes": sorted(self.script_includes),
        }
        path.write_text(json.dumps(payload, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Bo2Database | None":
        if not path.is_file():
            return None
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if int(d.get("version") or 0) < DATABASE_VERSION:
            # Built by an older learner: rebuilt rather than trusted (see DATABASE_VERSION).
            return None
        db = cls(
            built_from=list(d.get("built_from") or []),
            built_at=d.get("built_at", 0.0),
            game_root=d.get("game_root", ""),
            degraded=d.get("degraded", True),
        )
        db.techsets = {k: TechsetProfile.from_dict(v) for k, v in (d.get("techsets") or {}).items()}
        db.stock_materials = dict(d.get("stock_materials") or {})
        db.linkable_materials = set(d.get("linkable_materials") or [])
        db.stock_images = set(d.get("stock_images") or [])
        db.stock_fx = set(d.get("stock_fx") or [])
        db.stock_sounds = set(d.get("stock_sounds") or [])
        db.sound_ubiquity = dict(d.get("sound_ubiquity") or {})
        db.linkable_models = set(d.get("linkable_models") or [])
        db.stock_collision_models = set(d.get("stock_collision_models") or [])
        db.linkable_lightdefs = set(d.get("linkable_lightdefs") or [])
        db.entity_classnames = set(d.get("entity_classnames") or [])
        db.surface_types = set(d.get("surface_types") or [])
        db.script_symbols = set(d.get("script_symbols") or [])
        db.script_includes = set(d.get("script_includes") or [])
        return db

    @classmethod
    def seed(cls) -> "Bo2Database":
        """The fallback used when no BO2 install is available."""
        db = cls(degraded=True, built_from=["built-in seed data"], built_at=time.time())
        for name, spec in SEED_TECHSETS.items():
            p = TechsetProfile(name=name, usage=1)
            for s in spec["semantics"]:
                p.semantics[s] = 1
            p.blends[spec["blend"]] = 1
            p.surfaces[spec["surface"]] = 1
            db.techsets[name] = p
        db.entity_classnames = set(CLASSNAME_ROLES)
        return db


def default_cache_path() -> Path:
    import os

    return Path(os.path.expandvars(r"%LOCALAPPDATA%\codport")) / "bo2_database.json"


class Bo2DatabaseBuilder:
    """
    Builds the database by reading the user's Black Ops II installation.

    Takes a couple of minutes the first time and is then cached. Re-run it
    after the user changes their BO2 install.
    """

    def __init__(self, toolchain: Toolchain, progress: Any = None) -> None:
        self.tc = toolchain
        self.progress = progress or NullProgress()

    def build(self, scratch: Path, zones: Iterable[str] = INTROSPECT_ZONES) -> Bo2Database:
        game = self.tc.games.get("t6")
        if game is None or not self.tc.unlinker.available:
            self.progress.message(
                "No Black Ops II install or Unlinker configured; using seed data. "
                "Material matching will be much weaker.",
                "warning",
            )
            return Bo2Database.seed()

        db = Bo2Database(degraded=False, game_root=str(game.root), built_at=time.time())
        scratch = Path(scratch)
        scratch.mkdir(parents=True, exist_ok=True)

        present = [game.root / z for z in zones if (game.root / z).is_file()]
        if not present:
            self.progress.message(
                f"No introspectable fastfiles found under {game.root}; using seed data.",
                "warning",
            )
            return Bo2Database.seed()

        # Only assets from zones the linker will load can be referenced by a
        # mod. Zones scanned purely to learn material behaviour must not
        # contribute to the "Black Ops II can supply this" sets.
        loadable = {p.name for p in self.tc.bo2_load_zones()}

        for i, zone in enumerate(present, 1):
            self.progress.stage("BO2 database", f"reading {zone.name} ({i}/{len(present)})")
            self._ingest_zone(db, zone, scratch, linkable=zone.name in loadable)
            db.built_from.append(str(zone))

        if not db.techsets:
            self.progress.message("Introspection produced nothing usable; using seed data.", "warning")
            return Bo2Database.seed()

        read = learn_sampled_semantics(db, stock_techset_roots())
        self.progress.message(f"BO2 database: read what {read} technique sets sample from their definitions", "info")

        self.progress.message(
            f"BO2 database: {len(db.techsets)} technique sets learned from "
            f"{sum(p.usage for p in db.techsets.values())} stock materials.",
            "info",
        )
        return db

    # ---- one zone --------------------------------------------------------

    def _ingest_zone(
        self, db: Bo2Database, zone: Path, scratch: Path, *, linkable: bool = True
    ) -> None:
        # Asset names come from --list, which is fast and needs no disk output.
        listing = self.tc.runner.run(
            [self.tc.unlinker.require(), "--list", zone],
            timeout=900,
            label=f"list_{zone.stem}",
        )
        if listing.ok:
            self._parse_listing(db, listing.lines(), linkable=linkable)

        # Material bodies need a real dump. Restricting to one asset type keeps
        # this to seconds rather than minutes.
        out = scratch / f"db_{zone.stem}"
        if out.is_dir():
            shutil.rmtree(out, ignore_errors=True)

        dump = self.tc.runner.run(
            [
                self.tc.unlinker.require(),
                "-o", out,
                "--include-assets", "material",
                zone,
            ],
            timeout=1800,
            label=f"dump_{zone.stem}",
        )
        if not dump.ok:
            self.progress.message(f"could not dump materials from {zone.name}", "warning")
            return

        count = 0
        materials_root = out / "materials"
        root = materials_root if materials_root.is_dir() else out
        for js in out.rglob("*.json"):
            if self._ingest_material(db, js, root, linkable=linkable):
                count += 1
        self.progress.message(f"{zone.name}: learned from {count} materials", "info")

        shutil.rmtree(out, ignore_errors=True)

        self._ingest_scripts(db, zone, scratch)
        self._ingest_entities(db, zone, scratch)
        self._ingest_sounds(db, zone, scratch)

    def _ingest_sounds(self, db: Bo2Database, zone: Path, scratch: Path) -> None:
        """
        Learn Black Ops II's sound alias names.

        Scripts reference audio by alias (`playSound("amb_bird_call")`), never
        by filename, so the alias names are exactly what a port needs in order
        to make sound work: a source alias can be substituted for a Black Ops II
        one and the call then plays something.

        Only map fastfiles carry real alias rows -- the shared zones dump a CSV
        header and nothing else. A single map zone yields a couple of thousand
        aliases, which is why scanning even two of them is worthwhile.
        """
        import csv

        out = scratch / f"db_snd_{zone.stem}"
        if out.is_dir():
            shutil.rmtree(out, ignore_errors=True)

        dump = self.tc.runner.run(
            [self.tc.unlinker.require(), "-o", out, "--include-assets", "soundbank", zone],
            timeout=1800,
            label=f"dump_sound_{zone.stem}",
        )
        if not dump.ok:
            shutil.rmtree(out, ignore_errors=True)
            return

        before = len(db.stock_sounds)
        banks = 0

        for path in out.rglob("*aliases.csv"):
            names: set[str] = set()
            try:
                with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
                    for row in csv.DictReader(fh):
                        alias = (row.get("Name") or "").strip()
                        if alias:
                            names.add(alias)
            except OSError:
                continue

            if not names:
                continue  # header-only CSV, as the shared zones produce
            banks += 1
            db.stock_sounds |= names
            for alias in names:
                db.sound_ubiquity[alias] = db.sound_ubiquity.get(alias, 0) + 1

        learned = len(db.stock_sounds) - before
        if learned:
            self.progress.message(
                f"{zone.name}: {learned} new sound aliases from {banks} bank(s)", "info"
            )
        shutil.rmtree(out, ignore_errors=True)

    def _ingest_entities(self, db: Bo2Database, zone: Path, scratch: Path) -> None:
        """
        Learn which entity classnames Black Ops II actually uses.

        Read from the mapents of the game's own maps, so "does BO2 have this
        entity class" becomes a checkable fact rather than a guess. Only map
        zones carry a mapents asset; common zones are skipped harmlessly.
        """
        from codport.codir.entity import parse_mapents

        out = scratch / f"db_ents_{zone.stem}"
        if out.is_dir():
            shutil.rmtree(out, ignore_errors=True)

        dump = self.tc.runner.run(
            [self.tc.unlinker.require(), "-o", out, "--include-assets", "mapents", zone],
            timeout=900,
            label=f"dump_ents_{zone.stem}",
        )
        if not dump.ok:
            shutil.rmtree(out, ignore_errors=True)
            return

        before = len(db.entity_classnames)
        for ents in out.rglob("*.ents"):
            try:
                text = ents.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for entity in parse_mapents(text):
                if entity.classname:
                    db.entity_classnames.add(entity.classname)
                # Surface types drive footstep and bullet-impact behaviour and
                # are worth knowing when translating materials.
                if surface := entity.keys.get("surfacetype"):
                    db.surface_types.add(surface)

        learned = len(db.entity_classnames) - before
        if learned:
            self.progress.message(f"{zone.name}: {learned} new entity classnames", "info")
        shutil.rmtree(out, ignore_errors=True)

    def _ingest_scripts(self, db: Bo2Database, zone: Path, scratch: Path) -> None:
        """
        Learn Black Ops II's script vocabulary.

        BO2 ships compiled bytecode, not GSC source, so this reads the symbol
        table out of each compiled script rather than parsing it. Source
        rawfiles, where a zone happens to contain them, are parsed properly.
        """
        from codport.formats.gscbin import (
            include_to_script_path,
            is_compiled_script,
            read_script_symbols,
        )
        from codport.gsc.parser import parse

        out = scratch / f"db_scripts_{zone.stem}"
        if out.is_dir():
            shutil.rmtree(out, ignore_errors=True)

        dump = self.tc.runner.run(
            [self.tc.unlinker.require(), "-o", out, "--include-assets", "script,rawfile", zone],
            timeout=1800,
            label=f"dump_scripts_{zone.stem}",
        )
        if not dump.ok:
            return

        compiled = source = 0
        before = len(db.script_symbols)

        for script in out.rglob("*"):
            if not script.is_file() or script.suffix.lower() not in (".gsc", ".csc", ".gsh"):
                continue

            # The dump path is itself an include path BO2 recognises.
            rel = script.relative_to(out).with_suffix("")
            db.script_includes.add(str(rel).replace("/", "\\").lower())

            if is_compiled_script(script):
                compiled += 1
                symbols = read_script_symbols(script)
                db.script_symbols |= symbols.identifiers
                for inc in symbols.includes:
                    db.script_includes.add(include_to_script_path(inc))
                continue

            source += 1
            try:
                text = script.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            result = parse(text, str(script))
            for func in result.script.functions:
                db.script_symbols.add(func.name.lower())

        if compiled or source:
            self.progress.message(
                f"{zone.name}: {len(db.script_symbols) - before} new script symbols "
                f"from {compiled} compiled and {source} source scripts",
                "info",
            )
        shutil.rmtree(out, ignore_errors=True)

    def _parse_listing(
        self, db: Bo2Database, lines: list[str], *, linkable: bool = True
    ) -> None:
        """
        Read `--list` output, distinguishing contained assets from references.

        Unlinker prints two shapes:

            image, name          the zone CONTAINS this asset
            image, , name        the zone REFERENCES it; the data is elsewhere

        The difference matters a great deal. `stock_images` is used to decide
        "can Black Ops II supply this texture", and an asset that every zone
        merely references is one no zone actually contains -- so listing it as
        available produces a reference the linker cannot resolve, and the whole
        build fails on it. Only contained assets are recorded.
        """
        for line in lines:
            raw = line.strip()
            if "," not in raw:
                continue
            parts = [p.strip() for p in raw.split(",")]
            if len(parts) < 2:
                continue

            kind = parts[0]
            name = parts[-1]
            if not name or not kind.isalpha():
                continue

            # Three fields with an empty middle one is the reference form.
            is_reference = len(parts) >= 3 and not parts[1]

            if kind == "techniqueset":
                # Technique sets are always referenced by a mod rather than
                # embedded, so both forms are worth knowing about.
                db.techsets.setdefault(name, TechsetProfile(name=name))
            elif kind == "image" and not is_reference and linkable:
                db.stock_images.add(name)
            elif kind == "fx" and not is_reference and linkable:
                db.stock_fx.add(name)
            elif kind == "xmodel":
                if name.startswith(("collision_clip", "collision_geo")):
                    # Stock collision primitives. Recorded from any zone: they are
                    # shared assets present in the common fastfiles too.
                    db.stock_collision_models.add(name)
                if not is_reference and linkable:
                    # Models a mod can reference. Without these, a script that
                    # precaches one of Black Ops II's own models -- `tag_origin`
                    # appears in practically every map script -- reads as a missing
                    # asset and blocks the build even though the game ships it.
                    db.linkable_models.add(name)
            elif kind in LIGHTDEF_KINDS and not is_reference and linkable:
                db.linkable_lightdefs.add(name)
            elif kind in ("sound", "soundbank") and not is_reference and linkable:
                db.stock_sounds.add(name)

    def _ingest_material(
        self, db: Bo2Database, path: Path, root: Path | None = None, *, linkable: bool = True
    ) -> bool:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False

        if data.get("_type") != "material":
            return False

        techset = data.get("techniqueSet") or ""
        if not techset:
            return False

        # A material's asset name includes its folder -- materials/mc/foo.json
        # is the asset "mc/foo". Storing the bare stem would stop a source
        # material from ever matching a stock one by name.
        if root is not None:
            try:
                name = path.relative_to(root).with_suffix("").as_posix()
            except ValueError:
                name = path.stem
        else:
            name = path.stem
        db.stock_materials[name] = techset
        if linkable:
            db.linkable_materials.add(name)

        semantics = {
            normalise_semantic(t.get("semantic") or t.get("name"))
            for t in data.get("textures", [])
        }
        semantics.discard(Semantic.UNKNOWN)

        state_bits = data.get("stateBits") or [{}]
        first = state_bits[0] if state_bits else {}
        blend = classify_blend(
            first.get("srcBlendRgb", "one"),
            first.get("dstBlendRgb", "zero"),
            first.get("blendOpRgb", "disabled"),
            first.get("alphaTest", "disabled"),
        )
        two_sided = first.get("cullFace", "back") == "none"
        decal = first.get("polygonOffset", "offset0") not in ("", "offset0")
        camera_region = data.get("cameraRegion", "lit")
        sort_key = data.get("sortKey", 0)

        surface = classify_surface(name, techset)

        profile = db.techsets.setdefault(techset, TechsetProfile(name=techset))
        profile.observe(
            semantics=semantics,
            blend=blend,
            surface=surface,
            camera_region=camera_region,
            sort_key=sort_key,
            two_sided=two_sided,
            decal=decal,
            material_name=name,
            state_bits_entry=data.get("stateBitsEntry"),
            constants=data.get("constants"),
            # ORDER IS PRESERVED, deliberately. 257 of Black Ops II's 258
            # texture-bearing technique sets use exactly one order across every
            # material, and it is not alphabetical --
            # `specularMap, normalMap, occlusionMap, colorMap, colorDetailMap`.
            # The engine scans the table for the slot it wants, so sorting the
            # names here produced a table the search walks straight past.
            texture_slots=tuple(
                (tex.get("name") or "")
                for tex in (data.get("textures") or [])
                if tex.get("name")
            ),
            contents=data.get("contents"),
            surface_flags=data.get("surfaceFlags"),
            slot_semantics={
                tex["name"]: tex.get("semantic") or "colorMap"
                for tex in (data.get("textures") or [])
                if tex.get("name")
            },
            state_bits=state_bits,
            state_flags=data.get("stateFlags"),
        )
        return True


def stock_techset_roots() -> list[Path]:
    """Where dumped stock technique sets are cached (per zone: `<root>/<zone>/techniquesets/`)."""
    base = default_cache_path().parent
    return [base / "techsets", base / "reference" / "t6"]


def learn_sampled_semantics(db: Bo2Database, roots: Iterable[Path]) -> int:
    """Fill every profile's `sampled_semantics` whose definition is cached; the count read."""
    found: dict[str, Path] = {}
    for root in roots:
        for path in Path(root).glob("*/techniquesets/*.json"):
            found.setdefault(path.stem, path)
    read = 0
    for name, profile in db.techsets.items():
        path = found.get(name)
        if path is None:
            continue
        try:
            profile.learn_sampled_semantics(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
        read += 1
    return read


def load_or_build(
    toolchain: Toolchain,
    scratch: Path,
    *,
    cache: Path | None = None,
    force: bool = False,
    progress: Any = None,
) -> Bo2Database:
    """
    Get the database, building it once and caching it.

    A cached degraded database is rebuilt whenever a real BO2 install has since
    become available, so configuring the game path in Settings fixes matching
    without the user having to know to clear a cache.
    """
    cache = cache or default_cache_path()

    if not force:
        existing = Bo2Database.load(cache)
        if existing is not None:
            can_do_better = existing.degraded and "t6" in toolchain.games and toolchain.unlinker.available
            if not can_do_better:
                return existing

    db = Bo2DatabaseBuilder(toolchain, progress).build(scratch)
    try:
        db.save(cache)
    except OSError:
        pass  # a read-only cache location must not break the run
    return db
